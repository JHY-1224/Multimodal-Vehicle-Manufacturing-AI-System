"""Score one first-response run on a frozen set of prelocalized coating crops."""
import argparse
from collections import Counter
import json
from pathlib import Path


def index(rows):
    mapped = {}
    for row in rows:
        if row['id'] in mapped:
            raise ValueError(f"Duplicate case {row['id']}")
        mapped[row['id']] = row
    return mapped


def score(reference, responses, alias):
    expected, actual = index(reference), index(responses)
    if not expected or actual.keys() - expected.keys():
        raise ValueError('Empty reference or response outside the frozen set')
    counts = Counter()
    cases = []
    prompts = set()
    methods = set()
    for case_id, item in expected.items():
        target = item['label']
        if target not in ('复核', '未见'):
            raise ValueError(f'Unsupported reference label for {case_id}')
        row = actual.get(case_id)
        outcome = '缺答'
        if row is not None:
            if row['alias'] != alias or row['input_sha256'] != item['sha256']:
                raise ValueError(f'Model or input mismatch for {case_id}')
            prompts.add(row['policy_sha256'])
            methods.add(row['method'])
            answer = (row.get('answer') or '').strip()
            if row.get('error') or row.get('finish') != 'stop':
                outcome = '运行失败'
            elif answer in ('复核', '未见', '无法判读'):
                outcome = answer
            else:
                outcome = '格式错误'
        counts[target, outcome] += 1
        cases.append(dict(id=case_id, expected=target, observed=outcome, correct=outcome == target))
    if len(prompts) > 1 or len(methods) > 1:
        raise ValueError('A single run must use the same policy and view method')
    correct = sum(row['correct'] for row in cases)
    positives = sum(n for (target, _), n in counts.items() if target == '复核')
    return dict(
        alias=alias, total=len(expected), correct=correct, accuracy=correct / len(expected),
        actual_responses=len(actual), positive_count=positives,
        positive_recall=counts['复核', '复核'] / positives if positives else None,
        defects_called_clear=counts['复核', '未见'], clear_called_defect=counts['未见', '复核'],
        positive_abstentions=counts['复核', '无法判读'], negative_abstentions=counts['未见', '无法判读'],
        confusion={label: {out: n for (target, out), n in counts.items() if target == label}
                   for label in ('复核', '未见')},
        policy_sha256=next(iter(prompts), None), method=next(iter(methods), None), cases=cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reference', type=Path, help='Private JSON reference array with id, label and sha256')
    parser.add_argument('responses', type=Path, help='One JSONL row per first request')
    parser.add_argument('--alias', required=True)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    reference = json.loads(args.reference.read_text(encoding='utf-8'))
    with args.responses.open(encoding='utf-8') as f:
        result = score(reference, (json.loads(line) for line in f), args.alias)
    with args.out.open('x', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write('\n')


if __name__ == '__main__':
    main()
