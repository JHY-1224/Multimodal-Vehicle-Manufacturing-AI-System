"""Run the same frozen NEV prompts against local base and adapter model aliases."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'day1/4-validation'))
from probe_text_http import generation_parameters, run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', default='http://127.0.0.1:5101/v1')
    parser.add_argument('--base-model')
    parser.add_argument('--adapter-model')
    parser.add_argument('--variant', choices=('base', 'finetuned', 'both'), default='both')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--case-file', type=Path, default=HERE / 'text-cases.json')
    parser.add_argument('--run', action='store_true', help='Explicitly request live loopback inference')
    args = parser.parse_args()
    url = urlsplit(args.base_url)
    if (url.scheme != 'http' or url.hostname not in ('127.0.0.1', 'localhost', '::1')
            or url.path.rstrip('/') != '/v1' or url.username or url.password or url.query or url.fragment):
        parser.error('A loopback HTTP /v1 endpoint is required')
    cases_raw = args.case_file.read_bytes()
    suite = json.loads(cases_raw)
    policy = (ROOT / 'assistant_app/configs/policies/nev-text-v5.txt').read_text(encoding='utf-8')
    rows, seen = [], set()
    for case in suite['cases']:
        ident = case['id']
        if (ident in seen or not re.fullmatch(r'NEV-(?:L|PE|PB)\d{2}', ident)
                or not case['prompt'].strip() or not case['required'] or not case['critical_failures']):
            raise ValueError(f'Invalid evaluation case {ident}')
        seen.add(ident)
        rows.append({'id': ident, 'messages': [{'role': 'system', 'content': policy},
                                              {'role': 'user', 'content': case['prompt']}]})
    if not rows:
        raise ValueError('Evaluation cases are empty')
    args.sampler_profile = 'greedy'
    args.seeds = [3407]
    available = {'base': args.base_model, 'finetuned': args.adapter_model}
    variants = available if args.variant == 'both' else {args.variant: available[args.variant]}
    state = {
        'status': 'files_checked_no_http_inference', 'suite': suite['version'],
        'suite_sha256': hashlib.sha256(cases_raw).hexdigest(), 'knowledge_used': False,
        'policy_sha256': hashlib.sha256(policy.encode()).hexdigest(), 'cases': len(rows),
        'variants': variants, 'generation': generation_parameters(args.sampler_profile, args.seeds[0]),
        'max_tokens': 1024, 'runner_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }
    if args.run:
        if args.output is None or not all(variants.values()) or len(set(variants.values())) != len(variants):
            parser.error('Supply a new output directory and distinct aliases for selected variants')
        args.output.mkdir(parents=True, exist_ok=False)
        try:
            state.update(run(args, rows, variants), status='completed_pending_content_review')
        except BaseException:
            state['status'] = 'failed_no_automatic_retry'
            raise
        finally:
            with (args.output / 'run.json').open('x', encoding='utf-8') as file:
                json.dump(state, file, ensure_ascii=False, indent=2)
    print(json.dumps(state, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
