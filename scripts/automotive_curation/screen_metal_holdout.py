"""Check the reviewed metal-photo cases against every publisher training image."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from PIL import Image


def screen(suite, archive, destination):
    cases_file = suite / 'cases.jsonl'
    card = json.loads((suite / 'dataset-card.json').read_text())
    if sha256(cases_file.read_bytes()).hexdigest() != card['cases_sha256']:
        raise ValueError('Case inventory changed')
    cases = [json.loads(line) for line in cases_file.read_text().splitlines()]
    review = {row['id']: row for row in map(json.loads, (suite / 'primary-review.jsonl').read_text().splitlines())}
    by_member, pixels_to_labels = {}, defaultdict(set)
    with ZipFile(archive) as source:
        for entry in source.infolist():
            name = entry.filename
            if entry.is_dir():
                continue
            label, split, filename = name.split('/')
            if (label not in ('conforme-res', 'nconforme-res') or split not in ('train', 'test')
                    or not filename or name in by_member):
                raise ValueError('Unexpected source member: ' + name)
            blob = source.read(entry)
            with Image.open(BytesIO(blob)) as image:
                rgb = image.convert('RGB')
                gray = rgb.convert('L').resize((17, 8), Image.Resampling.LANCZOS).tobytes()
                bits = [gray[y*17+x] > gray[y*17+x+1] for y in range(8) for x in range(16)]
                signature = int(''.join('1' if b else '0' for b in bits), 2)
                pix = (rgb.size, sha256(rgb.tobytes()).hexdigest())
            by_member[name] = (sha256(blob).hexdigest(), pix, signature)
            pixels_to_labels[pix].add(label)
    train = {k: v for k, v in by_member.items() if k.split('/')[1] == 'train'}
    if not train or len(by_member) == len(train):
        raise ValueError('Missing source partition')
    checks, blocked = [], set()
    for case in cases:
        name = case['member']
        digest, pixels, sig = by_member[name]
        image = case['image']
        path = (suite / image['path']).resolve()
        if (name.split('/')[:2] != [case['upstream_label'], 'test'] or not path.is_relative_to(suite.resolve())
                or digest != image['sha256'] or digest != sha256(path.read_bytes()).hexdigest()):
            raise ValueError('Case, publisher partition or image mismatch: ' + name)
        raw_matches = [k for k, v in train.items() if v[0] == digest]
        pix_matches = [k for k, v in train.items() if v[1] == pixels]
        distance, nearest = min(((v[2] ^ sig).bit_count(), k) for k, v in train.items())
        conflict = len(pixels_to_labels[pixels]) > 1
        if pix_matches or raw_matches or distance <= 6 or conflict:
            blocked.add(case['visual_scene_group'])
        checks.append(dict(id=case['id'], scene=case['visual_scene_group'], source_member=name,
                           source_train_exact=raw_matches, source_train_pixels=pix_matches,
                           nearest_train_dhash128_distance=distance, nearest_train_member=nearest,
                           source_conflicting_pixel_labels=conflict))
    primary = [r for r in cases if r['primary_scoring'] and r['visual_scene_group'] not in blocked]
    if not primary or len({r['visual_scene_group'] for r in primary}) != len(primary):
        raise ValueError('Invalid source-screened scene representatives')
    result = dict(source_train=len(train), source_test=len(by_member)-len(train), checked=len(cases),
                  byte_exact=sum(bool(r['source_train_exact']) for r in checks),
                  pixel_exact=sum(bool(r['source_train_pixels']) for r in checks),
                  near_only=sum(not r['source_train_pixels'] and r['nearest_train_dhash128_distance'] <= 6 for r in checks),
                  eligible_images=sum(r['scene'] not in blocked for r in checks), primary_scenes=len(primary),
                  selected_label_counts=dict(Counter(r['upstream_label'] for r in primary)),
                  conflicting_labels_in_reviewed_cases=sum(r['source_conflicting_pixel_labels'] for r in checks),
                  cases_sha256=card['cases_sha256'], scope='external proxy only; part identity unknown',
                  source=cases[0]['source_url'], model_evaluated=False)
    if destination.exists():
        raise FileExistsError(destination)
    with TemporaryDirectory(dir=destination.parent) as temp:
        output = Path(temp) / 'screened'
        (output / 'images').mkdir(parents=True)
        for r in primary:
            relative = r['image']['path']
            shutil.copyfile(suite / relative, output / relative)
        for filename, rows in [('cases.jsonl', primary), ('inputs.jsonl', [
                {k: r[k] for k in ('id','image','question')} for r in primary]),
                ('review.jsonl', [review[r['id']] for r in primary]), ('source-overlap.jsonl', checks)]:
            (output / filename).write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))
        (output / 'dataset-card.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
        (output / 'ATTRIBUTION.txt').write_text(
            'Josimar Hendrio. Chapas Metalicas — Defeitos na Pintura. Mendeley Data v1.\n'
            'https://doi.org/10.17632/446vz2thw3.1\nCC BY 4.0: https://creativecommons.org/licenses/by/4.0/\n'
            'Images are original, unmodified photographs. Project descriptions and screening added.\n')
        if destination.exists():
            raise FileExistsError(destination)
        output.rename(destination)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('suite', type=Path)
    parser.add_argument('archive', type=Path)
    parser.add_argument('new_output', type=Path)
    args = parser.parse_args()
    print(json.dumps(screen(args.suite, args.archive, args.new_output), ensure_ascii=False, indent=2))
