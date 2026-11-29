"""Check or run the NEV form-reading suite against explicitly local model aliases."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from assistant_app.backend.runtime_prompts import prompts
from day1.multimodal import evaluate
from day1.multimodal.evaluate_http import run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--suite', type=Path, required=True)
    parser.add_argument('--training-data', type=Path, required=True)
    parser.add_argument('--split', choices=('development', 'locked'), default='development')
    parser.add_argument('--base-url', default='http://127.0.0.1:5102/v1')
    parser.add_argument('--base-model')
    parser.add_argument('--adapter-model')
    parser.add_argument('--variant', choices=('base', 'finetuned', 'both'), default='base')
    parser.add_argument('--tokenizer', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--run', action='store_true')
    args = parser.parse_args()
    target = urlsplit(args.base_url)
    if (target.scheme != 'http' or target.hostname not in ('127.0.0.1', 'localhost', '::1')
            or target.path.rstrip('/') != '/v1' or target.username or target.password or target.query or target.fragment):
        parser.error('An explicit loopback HTTP /v1 endpoint is required')
    evaluate.VISION = prompts('automotive')[1]
    inputs, card = evaluate.load_suite(args.suite, args.training_data)
    cases = [row for row in inputs if row['split'] == args.split]
    if not cases:
        parser.error('Empty selected evaluation split')
    variants = {'base': args.base_model, 'finetuned': args.adapter_model}
    if args.variant != 'both':
        variants = {args.variant: variants[args.variant]}
    state = dict(status='files_checked_no_http_inference', split=args.split, cases=len(cases),
                 possible_fields=sum(len(row['expected_fields']) for row in cases), cases_sha256=card['cases_sha256'],
                 policy_sha256=hashlib.sha256(evaluate.VISION.encode()).hexdigest(),
                 variants=variants, knowledge_used=False, production_accepted=False)
    if args.run:
        if (args.output is None or args.tokenizer is None or not args.tokenizer.is_dir()
                or not all(variants.values()) or len(set(variants.values())) != len(variants)):
            parser.error('Live evaluation needs a new output, local tokenizer, and selected model aliases')
        args.output.mkdir(parents=True, exist_ok=False)
        try:
            state['groups'] = run(args, evaluate, cases, len(cases), variants)
            state['status'] = 'completed_pending_human_review'
        except BaseException:
            state['status'] = 'failed_no_automatic_retry'
            raise
        finally:
            with (args.output / 'run.json').open('x', encoding='utf-8') as file:
                json.dump(state, file, ensure_ascii=False, indent=2)
    print(json.dumps(state, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
