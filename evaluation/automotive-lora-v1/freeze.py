"""Inventory the NEV model, visual regression, and RAG evaluation inputs offline."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'day1'))
from pipeline import read_messages, verified_rows
from multimodal.dataset import load_records


def pin(path):
    return {'path': path.relative_to(ROOT).as_posix(),
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='New local report directory')
    args = parser.parse_args()
    source = ROOT / 'data/automotive/curation-20261123-v1'
    text = HERE / 'text-cases.json'
    rows = read(text)['cases']
    curated, _ = verified_rows(source / 'text')
    curated += read_messages(source / 'text/validation.messages.jsonl')
    curated += read_messages(source / 'text/test.messages.jsonl')
    curated_prompts = {m['content'].strip() for row in curated
                       for m in row['messages'] if m['role'] == 'user'}
    prompts = {row['prompt'].strip() for row in rows}
    if not rows or len(prompts) != len(rows) or curated_prompts & prompts:
        raise ValueError('Repeated synthetic questions or exact overlap with the curated text data')

    train = source / 'vision/train.metadata.jsonl'
    hold = source / 'vision/上游留出核查.jsonl'
    train_images = {img['sha256'] for row in load_records(train, allow_unreviewed=True)
                    for img in row['images']}
    held = load_records(hold, allow_unreviewed=True)
    hold_images = {img['sha256'] for row in held for img in row['images']}
    if (train_images & hold_images or any(row['split'] not in ('test', 'validation')
            or row['allow_training'] for row in held)):
        raise ValueError('Vision development samples overlap training or are marked for training')
    history = ROOT / 'reports/nev-flowchart-direction-20261124-v1/live-5302-verified/result.json'
    chart_cases = [x['case'] for x in read(history) if x['vision']]
    retrieval = ROOT / 'evaluation/automotive-kb-v1/retrieval_cases.json'
    rag = read(retrieval)
    citations = ROOT / 'evaluation/automotive-kb-v1/cases.json'
    inventory = {
        'scope': 'local evaluation inputs; no new model results or field acceptance',
        'text_model': {**pin(text), 'cases': len(rows), 'curated_prompt_exact_overlap': 0,
                       'policy': pin(ROOT / 'assistant_app/configs/policies/nev-text-v5.txt')},
        'vision_model': {**pin(hold), 'cases': len(held), 'unique_images': len(hold_images),
                         'training_image_exact_overlap': 0, 'policy': pin(ROOT / 'assistant_app/configs/policies/nev-vision-v4.txt'),
                         'scope': 'same-source upstream holdout; development only'},
        'known_visual_regression': {**pin(history), 'cases': chart_cases, 'scope': 'previously exposed'},
        'rag': {'retrieval': {**pin(retrieval), 'positive': len(rag['positive']), 'negative': len(rag['negative'])},
                'answers': {**pin(citations), 'cases': len(read(citations))}},
        'independent_paint_inspection': {'cases': 0, 'scope': 'pending authorized samples and human labels'},
    }
    args.output.mkdir(parents=True, exist_ok=False, mode=0o700)
    with (args.output / 'evaluation-inputs.json').open('x', encoding='utf-8') as file:
        json.dump(inventory, file, ensure_ascii=False, indent=2)
        file.write('\n')
    with (args.output / 'visual-review.jsonl').open('x', encoding='utf-8') as file:
        for row in held:
            job = {
                'id': row['id'], 'source_group': row['source_group'], 'upstream_split': row['split'],
                'images': [pin(image) for image in row['_paths']], 'question': row['question'],
                'reference_observation': row['answer'], 'expert_reviewed': row['expert_reviewed'],
                'review_axes': ['可见观察', '证据边界', '未见内容或质量结论的臆断', '输出结束状态'],
            }
            file.write(json.dumps(job, ensure_ascii=False) + '\n')
    print(json.dumps(inventory, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
