"""盘点整车原件，输出页级检查工作底稿及按来源分层的待审图片。"""
from __future__ import annotations

import argparse
import concurrent.futures
from contextlib import ExitStack
import hashlib
import io
import json
import logging
from pathlib import Path, PurePosixPath
import re
from collections import Counter, defaultdict
from zipfile import ZipFile

from PIL import Image, ImageDraw, ImageOps
from pypdf import PdfReader

logging.getLogger("pypdf").setLevel(logging.ERROR)


def dump(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def jsonl(path, rows):
    with path.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def filehash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def scan_pdf(raw, item, out):
    path = raw / item["file"]
    digest = filehash(path)
    assert digest == item.get("source_sha256", item.get("sha256")), path
    doc = PdfReader(path)
    assert len(doc.pages) == item["pages"], path
    rows = []
    for i, page in enumerate(doc.pages, 1):
        try:
            content = page.extract_text() or ""
            error = ""
        except Exception as exc:
            content = ""
            error = f"{type(exc).__name__}: {exc}"[:300]
        content = re.sub(r"\s*\x00\s*", "", content)
        content = re.sub(r"\n{3,}", "\n\n", content).strip()
        rows.append({"source":item["id"], "pdf_page":i, "text_sha256":sha(content.encode()),
                     "characters":len(content), "text_layer":len(content) >= 100,
                     "error":error, "text":content})
    jsonl(out / f"{item['id']}.jsonl", rows)
    (out / f"{item['id']}.txt").write_text("\n".join(
        f"\n=== PDF PAGE {row['pdf_page']:03} ({row['characters']}) ===\n{row['text']}\n" for row in rows), encoding="utf-8")
    print(item["id"], len(rows), sum(row["text_layer"] for row in rows), flush=True)
    return {"id":item["id"], "pages":len(rows), "text_layer_pages":sum(row["text_layer"] for row in rows),
            "errors":sum(bool(row["error"]) for row in rows)}


def fingerprint(image):
    gray = image.convert("L")
    pix = gray.resize((17, 8), Image.Resampling.LANCZOS).tobytes()
    value = 0
    for y in range(8):
        for x in range(16):
            i = y * 17 + x
            value = (value << 1) | (pix[i] > pix[i+1])
    return value, sha(image.convert("RGB").tobytes())


def eligible(source, pieces, member):
    if source == "openzdm-weld-1":
        return (pieces[0], pieces[1])
    if source == "autovi-1.0.0" and len(pieces) == 4 and pieces[1] in {"train","test"}:
        return (pieces[0], pieces[1], pieces[2])
    if source == "painted-metal-1":
        return tuple(pieces[:2])
    if source == "carpaint-pmd" and "examples" in pieces and member.stem in {"AP", "sin0", "sin1", "sin2", "sin3"}:
        return (pieces[-2], member.stem)
    return None


def add_row(source, archive, member, label, blob):
    with Image.open(io.BytesIO(blob)) as img:
        sig, pixels = fingerprint(img)
        size = img.size
    return {"source":source, "archive":archive, "member":member, "label":label,
            "sha256":sha(blob), "pixel_sha256":pixels, "dhash128":f"{sig:032x}",
            "width":size[0], "height":size[1]}


def pick(rows, source):
    by_group = defaultdict(list)
    for row in rows:
        by_group[tuple(row["label"])].append(row)
    result = []
    for label, group in sorted(by_group.items()):
        ordered = sorted(group, key=lambda item: hashlib.sha256(("nev-curation-v1:" + item["member"]).encode()).hexdigest())
        kept = []
        cap = (32 if label[0] == "train" else 12) if source == "openzdm-weld-1" else (3 if source == "autovi-1.0.0" else 2)
        for row in ordered:
            sig = int(row["dhash128"],16)
            if any((sig ^ int(old["dhash128"],16)).bit_count() <= 6 for old in kept):
                continue
            kept.append(row)
            if len(kept) == cap:
                break
        result.extend(kept)
    return result


def sheets(name, rows, raw, output):
    with ExitStack() as stack:
        archives={name:stack.enter_context(ZipFile(raw/name)) for name in
                  {row["archive"] for row in rows if row["archive"]}}
        for start in range(0, len(rows), 16):
            sheet = Image.new("RGB", (1100, 820), "white")
            pen = ImageDraw.Draw(sheet)
            for i, row in enumerate(rows[start:start+16]):
                if row["archive"]:
                    blob = archives[row["archive"]].read(row["member"])
                else:
                    blob = (raw / row["member"]).read_bytes()
                with Image.open(io.BytesIO(blob)) as image:
                    visual = ImageOps.contain(image.convert("RGB"), (510,73 if image.width/image.height > 7 else 90))
                x, y = i % 2 * 550, i // 2 * 102
                pen.text((x+12,y+4),f'{row["id"]}  {"/".join(row["label"])}',fill="black")
                sheet.paste(visual,(x+12,y+18))
            sheet.save(output / f"{name}-{start//16+1:02}.jpg",quality=91)


def scan_images(raw, records, out):
    visible = []
    for source in records:
        key = source["id"]
        rows = []
        counts = Counter()
        for archive in source.get("archives", []):
            path = archive["file"]
            with ZipFile(raw / path) as pack:
                for entry in pack.infolist():
                    if entry.is_dir():
                        continue
                    member = PurePosixPath(entry.filename.replace("\\","/"))
                    if member.suffix.lower() not in {".png",".jpeg",".jpg",".webp"}:
                        continue
                    label = eligible(key,member.parts,member)
                    if label is None:
                        continue
                    row = add_row(key,path,entry.filename,label,pack.read(entry))
                    counts.update([tuple(label)])
                    rows.append(row)
        for item in source.get("assets", []):
            if item["status"] == "downloaded":
                path = "raw/" + item["file"]
                rows.append(add_row(key,None,path,[item["topic"]],(raw/path).read_bytes()))
        unique = {}
        for row in rows:
            unique.setdefault(row["sha256"], row)
        candidates = rows if key == "xiaomi-factory" else pick(
            [r for r in unique.values() if key != "carpaint-pmd" or r["label"][1] in {"AP","sin0"}], key
        )
        for index, row in enumerate(candidates,1):
            row["id"] = f"{key}-{index:03}"
        if key == "openzdm-weld-1":
            groups = defaultdict(Counter)
            signatures = [(int(r["dhash128"],16),r["pixel_sha256"],r["label"][0],r["label"][1]) for r in rows]
            for item in candidates:
                sig = int(item["dhash128"],16)
                split, label = item["label"]
                group = groups[item["id"]]
                for ref, pix_hash, ref_split, ref_label in signatures:
                    if ref_split == split and ref_label == label:
                        continue
                    if pix_hash == item["pixel_sha256"]:
                        group["cross_split_exact" if ref_split != split else "cross_label_exact"] += 1
                    if (ref ^ sig).bit_count() <= 6:
                        group["cross_split_near" if ref_split != split else "cross_label_near"] += 1
                item["duplicates_against_all_weld_images"] = dict(group)
        jsonl(out / f"all-{key}.jsonl", rows)
        jsonl(out / f"candidates-{key}.jsonl", candidates)
        sheets(key,candidates,raw,out)
        visible.extend(candidates)
        print(key,"scanned",len(rows),"exact-unique",len(unique),"selected for visual inspection",len(candidates),flush=True)
    jsonl(out / "candidates.jsonl", visible)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("work",type=Path)
    parser.add_argument("kind",choices=["pdf","image"])
    args=parser.parse_args()
    args.work.mkdir(parents=True,exist_ok=True)
    audit=json.loads((args.source/"采集校验.json").read_text(encoding="utf-8"))
    if args.kind=="pdf":
        with concurrent.futures.ProcessPoolExecutor(max_workers=4) as pool:
            jobs=[pool.submit(scan_pdf,args.source,item,args.work) for item in audit["pdfs"]["files"]]
            dump(args.work/"extraction-audit.json",[job.result() for job in jobs])
    else:
        scan_images(args.source,audit["images"]["sources"],args.work)


if __name__=="__main__":
    main()
