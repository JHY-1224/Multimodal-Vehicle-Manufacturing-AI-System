"""Select review crops from locally archived, publisher-labeled CoatingDet photos."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from PIL import Image


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def local(region, crop):
    return [region[0] - crop[0], region[1] - crop[1],
            region[2] - crop[0], region[3] - crop[1]]


def crop_for(row, raw):
    width, height = raw.size
    boxes = row['official_boxes']
    if boxes:
        kind, cx, cy, bw, bh = min(boxes, key=lambda box: (box[0], -box[3] * box[4]))
        x, y, aw, ah = cx * width, cy * height, bw * width, bh * height
        region = [max(0, int(x - aw / 2)), max(0, int(y - ah / 2)),
                  min(width, int(x + aw / 2)), min(height, int(y + ah / 2))]
        size = min(width, height, max(480, int(3 * max(aw, ah)) + 2))
    else:
        kind, region, x, y, size = None, None, width / 2, height / 2, min(width, height, 480)
    left = max(0, min(int(x - size / 2), width - size))
    top = max(0, min(int(y - size / 2), height - size))
    crop = [left, top, left + size, top + size]
    return kind, region, crop


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('sources', type=Path, nargs='+')
    args = parser.parse_args()
    output = args.output.resolve()
    (output / 'crops').mkdir(parents=True, exist_ok=False)
    collected, ids, hashes = [], set(), set()
    for supplied in args.sources:
        folder = supplied.resolve()
        contents = (folder / 'source.samples.jsonl').read_text(encoding='utf-8').splitlines()
        for line in contents:
            row = json.loads(line)
            image = folder / row['image']['path']
            annotation = folder / row['annotation']['path']
            code = row['source_metadata']
            if (not image.resolve().is_relative_to(folder) or not annotation.resolve().is_relative_to(folder)
                    or row['id'] in ids or row['image']['sha256'] in hashes or code['set'] != 'train'
                    or digest(image) != row['image']['sha256'] or digest(annotation) != row['annotation']['sha256']):
                raise ValueError('Duplicate, untrusted, or non-training source item: ' + row['id'])
            ids.add(row['id'])
            hashes.add(row['image']['sha256'])
            destination = output / 'crops' / (row['id'] + '.png')
            with Image.open(image) as raw:
                kind, region, crop = crop_for(row, raw)
                raw.convert('RGB').crop(tuple(crop)).save(destination)
            collection = folder.name + '/source.samples.jsonl'
            collected.append({
                'id': row['id'], 'source': collection, 'source_group': row['source_group'],
                'source_acquisition': {key: code[key] for key in ('code', 'focal', 'balance', 'contrast')},
                'original_label': code['label'], 'selected_box_class': kind,
                'crop_image': {'path': destination.relative_to(output).as_posix(), 'sha256': digest(destination),
                               'source_pixel_bounds_xyxy': crop, 'source_parent_sha256': row['image']['sha256']},
                'publisher_box_in_crop_xyxy': local(region, crop) if region else None,
                'review_question': '记录局部可见现象、位置和可判读状态，并与发布方框标注核对。',
                'human_review_status': 'pending', 'allow_training_after_review': True,
            })
    with (output / 'review-queue.jsonl').open('x', encoding='utf-8') as file:
        for result in collected:
            file.write(json.dumps(result, ensure_ascii=False) + '\n')
    state = dict(raw_photos=len(collected), crops=len(collected),
                 matched_session_20250311=dict(Counter(
                     row['selected_box_class'] for row in collected if row['source_acquisition']['code'] == '20250311')),
                 observed_model_accuracy=None, scope='wind tower coating. Candidate for review only.')
    (output / 'review-checks.json').write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(state, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
