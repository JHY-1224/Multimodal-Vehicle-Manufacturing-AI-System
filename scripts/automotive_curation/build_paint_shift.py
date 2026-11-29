"""Freeze local training inputs and source-isolated paint inspection benchmarks."""
import argparse
from collections import Counter
import csv
import hashlib
import itertools
import json
from pathlib import Path
import shutil
import tarfile
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from PIL import Image

from build_paint_v2 import (COLLECTION, DATA, HERE, ROOT, SPLITS, VisionEvidence, jsonl, load_records,
                            load_suite, prompts, read_jsonl, read_messages, sha, verified_rows, write)
from coating_regions import load_crop
from screen_metal_holdout import screen

V2 = DATA / 'curation-20261128-v2'
RAW = DATA / 'coatingdet-development-20261128'
RELEASE = 'https://zenodo.org/records/21600391'
LICENSE = 'https://creativecommons.org/licenses/by/4.0/'


def text_data(out):
    added = json.loads((HERE / 'paint_shift_cases.json').read_text())
    prior = {split: read_messages(V2 / 'text' / f'{split}.messages.jsonl') for split in SPLITS}
    frozen_ab = json.loads((ROOT / 'evaluation/automotive-lora-v1/text-cases.json').read_text())
    used = {m['content'].strip() for rows in prior.values() for row in rows for m in row['messages'] if m['role'] == 'user'}
    used.update(case['prompt'] for case in frozen_ab['cases'])
    verified_rows(V2 / 'text')
    (out / 'text').mkdir()
    suite = json.loads((V2 / 'text/paint-holdout-ab.json').read_text())
    suite['version'] = 'nev-paint-text-holdout-v3'
    counts, groups, ids = {}, {}, set()
    questions_by_split, sources_by_split = {}, {}
    policy = prompts('automotive')[0]
    policy_sha = sha(policy.encode())
    for split in SPLITS:
        rows = list(prior[split])
        proof = read_jsonl(V2 / 'text' / f'{split}.provenance.jsonl')
        for row, meta in zip(rows, proof, strict=True):
            if sha(row['messages'][-1]['content'].encode()) != meta['answer_sha256']:
                raise ValueError('Previous answer changed')
            first = row['messages'][0]
            if first['role'] != 'system':
                raise ValueError('Missing prior policy')
            meta['prior_system_sha256'] = sha(first['content'].encode())
            first['content'] = policy
        for ident, group, turns in added[split]:
            if ident in ids or groups.setdefault(group, split) != split or len(turns) not in (2, 4):
                raise ValueError('Invalid shift case: ' + ident)
            ids.add(ident)
            messages = [dict(role='system', content=policy)]
            for question, answer in zip(turns[::2], turns[1::2], strict=True):
                if question.strip() in used or not answer.strip():
                    raise ValueError('Repeated question or empty answer: ' + ident)
                used.add(question.strip())
                messages.extend([dict(role='user', content=question), dict(role='assistant', content=answer)])
            rows.append(dict(messages=messages))
            proof.append(dict(id=ident, scope='原创演练，题内给定条件', source_groups=['shift-' + group],
                              split=split, subtopic=group, allow_training=split == 'train', expert_reviewed=False,
                              answer_sha256=sha(turns[-1].encode()),
                              turn_answer_sha256=[sha(a.encode()) for a in turns[1::2]]))
            if split == 'test':
                suite['cases'].append(dict(id='NEV-' + ident, category=group, prompt=turns[0], required=[turns[1]],
                                          critical_failures=['工件归属、单位、计数口径或审批状态与题内证据冲突']))
        jsonl(out / 'text' / f'{split}.messages.jsonl', rows)
        jsonl(out / 'text' / f'{split}.provenance.jsonl', proof)
        read_messages(out / 'text' / f'{split}.messages.jsonl')
        counts[split] = len(rows)
        questions_by_split[split] = {m['content'].strip() for r in rows for m in r['messages'] if m['role'] == 'user'}
        sources_by_split[split] = {g for r in proof for g in r['source_groups']}
    for a, b in itertools.combinations(SPLITS, 2):
        if questions_by_split[a] & questions_by_split[b] or sources_by_split[a] & sources_by_split[b]:
            raise ValueError('Overlapping text questions or source groups')
    write(out / 'text/dataset-manifest.json',
          {**{k + '_rows': v for k, v in counts.items()}, 'train_sha256': sha((out / 'text/train.messages.jsonl').read_bytes()),
           'dataset_name': '整车涂装工位复核 V3', 'system_sha256': policy_sha,
           'approval_scope': 'developer_only', 'expert_reviewed': False})
    verified_rows(out / 'text')
    write(out / 'text/paint-holdout-ab.json', suite)
    return counts


def extra_holdout(out):
    source = V2 / 'vision/metal-photo-eval'
    target = out / 'evaluation/metal-photo'
    target.mkdir(parents=True)
    shutil.copytree(source / 'images', target / 'images')
    rows = read_jsonl(source / 'cases.jsonl')
    index = {r['member']: r for r in read_jsonl(DATA / 'curation-20261123-v1/work/images/all-painted-metal-1.jsonl')}
    signatures = [int(index[row['member']]['dhash128'], 16) for row in rows]
    seen = {row['image']['sha256'] for row in rows}
    enum = Counter(r['upstream_label'] for r in rows)
    reviewed = {r['sha_prefix']: r['observation'] for r in csv.DictReader(
        (HERE / 'metal_holdout_observations.tsv').open(), delimiter='\t')}
    for row in rows:
        if row['image']['sha256'] != sha((target / row['image']['path']).read_bytes()):
            raise ValueError('Old evaluation image changed')
    with ZipFile(COLLECTION / 'raw/painted-metal-1/chapas-metalicas.zip') as original:
        for item in sorted(index.values(), key=lambda r: r['sha256']):
            label, split = item['label']
            sig = int(item['dhash128'], 16)
            if (split != 'test' or label not in ('conforme-res', 'nconforme-res') or enum[label] >= 24
                    or item['sha256'] in seen or any((sig ^ x).bit_count() <= 6 for x in signatures)):
                continue
            raw = original.read(item['member'])
            if sha(raw) != item['sha256']:
                raise ValueError('Publisher image changed')
            ident = f'PM{len(rows) + 1:02}'
            rel = f'images/{ident}.jpg'
            (target / rel).write_bytes(raw)
            with Image.open(target / rel) as im:
                im.verify()
            rows.append(dict(id=ident, split='test', source_group='painted-metal-1',
                             source_url=rows[0]['source_url'], doi=rows[0]['doi'], license=rows[0]['license'],
                             member=item['member'], upstream_label=label, image=dict(path=rel, sha256=item['sha256']),
                             allow_training=False, expert_reviewed=False, scope=rows[0]['scope'],
                             question=rows[0]['question'], review_observation=reviewed.pop(item['sha256'][:10])))
            enum[label] += 1
            signatures.append(sig)
            seen.add(item['sha256'])
    if list(sorted(enum.values())) != [24, 24] or reviewed:
        raise ValueError('Insufficient distinct held-out photos')
    # Similar views can survive a byte or gradient check. Use one representative
    # per conservative scene group for primary scoring; physical identity is unknown.
    similar = [('PM04','PM28'), ('PM05','PM29'), ('PM06','PM46'), ('PM20','PM30'),
               ('PM22','PM26','PM27'), ('PM31','PM35','PM37')]
    leaders = {ident: family[0] for family in similar for ident in family}
    for row in rows:
        row['visual_scene_group'] = leaders.get(row['id'], row['id'])
        row['primary_scoring'] = row['visual_scene_group'] == row['id']
    jsonl(target / 'cases.jsonl', rows)
    jsonl(target / 'inputs.jsonl', [dict(id=r['id'], image=r['image'], question=r['question']) for r in rows])
    jsonl(target / 'primary-inputs.jsonl', [dict(id=r['id'], image=r['image'], question=r['question'])
                                          for r in rows if r['primary_scoring']])
    jsonl(target / 'primary-review.jsonl', [
        dict(id=r['id'], image=r['image'], reference_observation=r['review_observation'],
             blind_response_id=None, reviewer=None, shape_correct=None, location_correct=None,
             uncertainty_appropriate=None, critical_error=None, corrected_answer=None, evidence=None)
        for r in rows if r['primary_scoring']])
    write(target / 'dataset-card.json', dict(upstream_test=True, new_photos=30, by_label=enum,
          source_url=rows[0]['source_url'], license=rows[0]['license'], cases_sha256=sha((target/'cases.jsonl').read_bytes()),
          primary_visual_scenes=sum(r['primary_scoring'] for r in rows),
          scoring='发布方按图二分类标签可作对照。自由描述、可判读性需对原图复核后评分。工件身份独立性未知。'))
    return rows


def photo_training(target, holdout):
    shutil.copytree(V2 / 'vision/train-structured', target)
    metadata = target / 'train.metadata.jsonl'
    rows = read_jsonl(metadata)
    known = list(csv.DictReader((HERE / 'coating_crop_observations.tsv').open(), delimiter='\t'))
    notes = {r['source_key']: r['observation'] for r in known}
    if len(known) != len(notes):
        raise ValueError('Duplicate crop description key')
    archived = read_jsonl(RAW / 'source.samples.jsonl')
    review = read_jsonl(V2 / 'vision/coatingdet-review/review-queue.jsonl')
    used = {r['crop_image']['source_parent_sha256'] for r in review}
    used.update(r['image']['sha256'] for r in holdout)
    crop_hashes = {r['crop_image']['sha256'] for r in review} | used
    groups, included = Counter(), []
    for record in archived:
        raw = record['metadata']
        name = raw['filename']
        if Path(name).name != name or raw['set'] != 'train' or raw['path'] != './train/raw_data/images/':
            raise ValueError('Unexpected official split or filename')
        key = hashlib.sha256(name.encode()).hexdigest()[:6]
        source_hash = record['image_sha256']
        if (source_hash in used or sha((RAW / 'images' / name).read_bytes()) != source_hash
                or sha((RAW / 'labels' / Path(name).with_suffix('.txt')).read_bytes()) != record['label_sha256']):
            raise ValueError('Changed or duplicate original: ' + name)
        used.add(source_hash)
        crop, bounds, boxes = load_crop(RAW, name)
        note = notes.pop(key)
        ident = 'CS-' + key
        relative = 'images/' + ident + '.png'
        crop.save(target / relative)
        digest = sha((target / relative).read_bytes())
        if digest in crop_hashes:
            raise ValueError('Duplicate crop pixels/file: ' + ident)
        crop_hashes.add(digest)
        answer = VisionEvidence(image_id=ident, image_kind='工业涂层表面局部实拍', visible_observations=[note],
                                extracted_fields=[], uncertain_items=['仅凭此局部图无法确定形成原因。'],
                                missing_context=[], warnings=[]).model_dump_json()
        question = json.dumps(dict(image_id=ident, order=1, question='描述这张涂层局部实拍中可辨认的形态、位置和可见性。能确认其形成原因吗？'), ensure_ascii=False)
        included.append(dict(id=ident, source_file=name, parent_sha256=source_hash,
                             label_sha256=record['label_sha256'], source_pixel_xyxy=bounds, publisher_boxes_in_crop=boxes,
                             upstream_image_label=raw['label'], acquisition=raw['code'], upstream_split=raw['set'],
                             observation_author='AI-assisted visual review, no project expert sign-off'))
        groups[raw['code']] += 1
        rows.append(dict(id=ident, source_group='coatingdet-' + raw['code'], source_family='CoatingDet v2',
                         split='train', expert_reviewed=False, allow_training=True, source_url=RELEASE,
                         license='CC BY 4.0', system=prompts('automotive')[1], question=question, answer=answer,
                         images=[dict(path=relative, sha256=digest)]))
    if notes:
        raise ValueError('Some descriptions have no archived image')
    jsonl(metadata, rows)
    jsonl(target / 'photo-provenance.jsonl', included)
    (target / 'ATTRIBUTION.txt').write_text(
        'CoatingDet v2. Pérez García de la Puente, N. L.; Mateos Luengo, J.; Lario Femenia, J.; '
        'López López, E.; Aksu, S.; Colomer, A.; Naranjo, V. (2026).\n'
        f'{RELEASE}\nCC BY 4.0: {LICENSE}\n'
        'Images cropped from original photographs. Chinese visual descriptions added for development. '
        'Publisher labels retained separately. No endorsement or vehicle inspection decision.\n')
    return dict(real_photos=len(included), acquisition_groups=dict(groups), total=len(rows))


def build(out):
    out.mkdir(mode=0o700)
    counts = text_data(out)
    photos = extra_holdout(out)
    metal = out / 'evaluation/metal-photo'
    screened = screen(metal, COLLECTION / 'raw/painted-metal-1/chapas-metalicas.zip', metal / 'upstream-screened-v1')
    pack = out / 'gpu-inputs'
    pack.mkdir()
    visual = photo_training(pack / 'vision', photos)
    train = pack / 'vision/train.metadata.jsonl'
    training = load_records(train, allow_unreviewed=True)
    for row in training:
        if VisionEvidence.model_validate_json(row['answer']).image_id != row['id']:
            raise ValueError('Structured reference uses a different image identity')
    shutil.copytree(V2 / 'vision/form-eval', out / 'evaluation/forms')
    eval_forms, _ = load_suite(out / 'evaluation/forms', train)
    eval_ids = {r['image']['sha256'] for r in [*photos, *eval_forms]}
    if eval_ids.intersection(img['sha256'] for r in training for img in r['images']):
        raise ValueError('Training and evaluation share pixels')
    def signature(path):
        with Image.open(path) as im:
            pixels = im.convert('L').resize((17, 8), Image.Resampling.LANCZOS).tobytes()
        return int(''.join('1' if pixels[y*17+x] > pixels[y*17+x+1] else '0'
                           for y in range(8) for x in range(16)), 2)
    real_train = [signature(r['_paths'][0]) for r in training if r['source_family'] == 'CoatingDet v2']
    real_test = [signature(out / 'evaluation/metal-photo' / r['image']['path']) for r in photos]
    if any((a ^ b).bit_count() <= 6 for a in real_train for b in real_test):
        raise ValueError('Possible near duplicate between real-photo training and evaluation')
    td = pack / 'text'
    td.mkdir()
    for name in ['train.messages.jsonl', 'train.provenance.jsonl']:
        shutil.copyfile(out / 'text' / name, td / name)
    tm = json.loads((out / 'text/dataset-manifest.json').read_text())
    write(td / 'dataset-manifest.json', {**tm, 'validation_rows': 0, 'test_rows': 0})
    verified_rows(td)
    files = {p.relative_to(pack).as_posix(): sha(p.read_bytes()) for p in sorted(pack.rglob('*')) if p.is_file()}
    write(pack / 'export-manifest.json', dict(scope='developer_training_only', files=files, text=counts['train'], vision=visual))
    archive = out / 'gpu-training-inputs-v3.tar.gz'
    with tarfile.open(archive, 'x:gz') as tar:
        tar.add(pack, arcname='gpu-inputs')
    with tarfile.open(archive, 'r:gz') as tar:
        observed = {m.name.removeprefix('gpu-inputs/'): sha(tar.extractfile(m).read())
                    for m in tar.getmembers() if m.isfile()}
    if observed != {**files, 'export-manifest.json': sha((pack / 'export-manifest.json').read_bytes())}:
        raise ValueError('Frozen archive differs from staged training data')
    package_sha = sha(archive.read_bytes())
    (out / (archive.name + '.sha256')).write_text(f'{package_sha}  {archive.name}\n')
    report = dict(text=counts, vision_training=visual, visual_eval_forms=Counter(r['split'] for r in eval_forms),
                  visual_eval_metal=len(photos), primary_metal_scenes=sum(r['primary_scoring'] for r in photos),
                  upstream_screened_metal_scenes=screened['primary_scenes'],
                  upstream_screened_inputs='evaluation/metal-photo/upstream-screened-v1/inputs.jsonl',
                  checked_text_question_and_source_overlap=0, train_eval_exact_image_overlap=0,
                  real_train_eval_dhash128_distance_le_6=0, archive_sha256=package_sha,
                  target_vehicle_field_expert_images=0, expert_reviewed=False, model_accuracy=None)
    write(out / 'dataset-readiness.json', report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    target = parser.parse_args().output.resolve()
    if target.exists():
        raise FileExistsError(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as stage:
        pending = Path(stage) / 'dataset'
        report = build(pending)
        if target.exists():
            raise FileExistsError(target)
        pending.rename(target)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
