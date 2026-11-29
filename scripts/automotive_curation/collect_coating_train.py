"""Collect a bounded, reproducible training-only sample from the official CoatingDet v2 ZIP."""
import argparse
import csv
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import struct
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import zlib
from zipfile import ZipFile

from PIL import Image

RELEASE = 'https://zenodo.org/records/21600391'
ZIP_URL = RELEASE + '/files/CoatingDet_v2.zip?download=1'
SIZE = 15_203_708_499
BASE = 'CoatingDet_v2/train/raw_data/'


class ReleaseStream(io.RawIOBase):
    def __init__(self):
        self.offset = 0

    def tell(self):
        return self.offset

    def seekable(self):
        return True

    def seek(self, offset, whence=0):
        self.offset = (0, self.offset, SIZE)[whence] + offset
        if self.offset < 0:
            raise ValueError('Negative range')
        return self.offset

    def read(self, size=-1):
        size = min(size if size >= 0 else SIZE, SIZE - self.offset)
        if not size:
            return b''
        if not 0 < size <= 12_000_000:
            raise ValueError('Unexpected range size')
        end = self.offset + size - 1
        req = Request(ZIP_URL, headers={'Range': f'bytes={self.offset}-{end}', 'Accept-Encoding': 'identity'})
        for attempt in range(4):
            try:
                with urlopen(req, timeout=45) as response:
                    if response.status != 206 or response.headers.get('Content-Range') != f'bytes {self.offset}-{end}/{SIZE}':
                        raise ValueError('Official archive range or length changed')
                    chunk = response.read(size + 1)
                break
            except HTTPError as exc:
                if exc.code not in (429, 502, 503, 504) or attempt == 3:
                    raise
                delay = exc.headers.get('Retry-After', str(60 * (attempt + 1)))
                seconds = (int(delay) if delay.isdigit() else
                           (parsedate_to_datetime(delay) - datetime.now(timezone.utc)).total_seconds())
                print(f'Official server requested a pause; retry in {max(1, seconds):.0f} seconds', flush=True)
                time.sleep(max(1, seconds))
        if len(chunk) != size:
            raise ValueError('Incomplete archive range')
        self.offset += size
        return chunk


def member(info):
    reader = ReleaseStream()
    reader.seek(info.header_offset)
    # ZIP stores the local name and possible extra bytes between the header and payload.
    # Reading the header and bounded payload together avoids an extra HTTP call per file.
    block = reader.read(30 + len(info.filename.encode('utf-8')) + 4096 + info.compress_size)
    header = block[:30]
    magic, _, flags, method, _, _, _, _, _, nlen, xlen = struct.unpack('<4s5H3L2H', header)
    if magic != b'PK\x03\x04' or flags & 1 or method not in (0, 8) or method != info.compress_type:
        raise ValueError('Unexpected member header')
    if not 0 <= info.file_size < 12_000_000:
        raise ValueError('Unexpected entry size')
    length = nlen + xlen + info.compress_size
    raw = block[30:30 + length]
    if len(raw) < length:
        raw += reader.read(length - len(raw))
    if raw[:nlen].decode('utf-8' if flags & 2048 else 'cp437') != info.filename:
        raise ValueError('Member name mismatch')
    payload = raw[nlen + xlen:]
    data = zlib.decompress(payload, -15) if method == 8 else payload
    if len(data) != info.file_size or zlib.crc32(data) != info.CRC:
        raise ValueError('Member integrity mismatch')
    return data


def read_lines(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def select(rows, exclusions):
    groups = defaultdict(lambda: defaultdict(list))
    for row in rows:
        if row['set'] == 'train' and row['path'] == './train/raw_data/images/' and row['filename'] not in exclusions:
            groups[row['label']][row['code']].append(row)
    chosen = []
    for label, target in [('pinhole', 12), ('scratch', 14), ('inclusion', 24), ('no_defect', 26)]:
        sessions = [sorted(items, key=lambda r: hashlib.sha256(('nev-v3/' + r['filename']).encode()).digest())
                    for _, items in sorted(groups[label].items())]
        pool = [batch[i] for i in range(max(map(len, sessions))) for batch in sessions if i < len(batch)]
        if len(pool) < target:
            raise ValueError('Insufficient unique source photos: ' + label)
        chosen.extend(pool[:target])
    return chosen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('exclude_manifests', type=Path, nargs='+')
    args = parser.parse_args()
    dest = args.output.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    exclude = {r['source_metadata']['filename'] for path in args.exclude_manifests for r in read_lines(path)}
    with ZipFile(ReleaseStream()) as release:
        meta_name, = [n for n in release.namelist() if n.endswith('/metadata.csv')]
        table = release.read(meta_name).decode('utf-8-sig')
        selected = select(csv.DictReader(table.splitlines(), delimiter=';'), exclude)
        jobs = [(r, release.getinfo(BASE + 'images/' + r['filename']),
                 release.getinfo(BASE + 'labels/' + Path(r['filename']).stem + '.txt')) for r in selected]
    if sum(im.compress_size + label.compress_size for _, im, label in jobs) > 240_000_000:
        raise ValueError('Sample exceeds download budget')

    def collect(job):
        row, im, label = job
        hashes = []
        for folder, entry in [('images', im), ('labels', label)]:
            path = dest / folder / Path(entry.filename).name
            path.parent.mkdir(exist_ok=True)
            data = path.read_bytes() if path.exists() else member(entry)
            if len(data) != entry.file_size or zlib.crc32(data) != entry.CRC:
                raise ValueError('Stored member mismatch: ' + entry.filename)
            if folder == 'images':
                with Image.open(io.BytesIO(data)) as image:
                    if image.format != 'JPEG':
                        raise ValueError('Expected original JPEG')
                    image.verify()
            if not path.exists():
                with path.open('xb') as out:
                    out.write(data)
            hashes.append(hashlib.sha256(data).hexdigest())
        return dict(metadata=row, image_sha256=hashes[0], label_sha256=hashes[1])

    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(pool.map(collect, jobs))
    body = ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in result)
    path = dest / 'source.samples.jsonl'
    if path.exists() and path.read_text() != body:
        raise ValueError('Frozen source inventory differs')
    if not path.exists():
        with path.open('x') as out:
            out.write(body)
    print(f'{len(result)} publisher-labelled training photos verified')


if __name__ == '__main__':
    main()
