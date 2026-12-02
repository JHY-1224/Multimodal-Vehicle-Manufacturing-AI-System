"""Loopback inference using the same Unsloth loaders as the frozen NEV tests."""

import argparse
import base64
from hashlib import file_digest
from http.server import BaseHTTPRequestHandler, HTTPServer
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
MAX_BODY = 10 * 1024 * 1024
CONTEXT = 4096


def sha256(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def frozen_module(name, path, expected):
    if sha256(path) != expected:
        raise ValueError('Frozen inference source changed: ' + name)
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def boot(args):
    # Read the exact input and prompt logic retained with the frozen results.
    freeze = json.loads(args.freeze.read_text())
    if sha256(args.policy) != freeze['policy_sha256']:
        raise ValueError('Frozen engineering cards changed')
    cards = frozen_module('nev_frozen_cards', args.cards, freeze['rules_sha256'])
    vision_rules = frozen_module('nev_frozen_vision_rules', args.vision_rules, freeze['vision_benchmark_sha256'])
    policy = cards.context_policy(args.policy.read_text())
    from day1.generation import stop_token_ids
    from day1.pipeline import native_tokenizer
    from unsloth import FastModel, FastVisionModel
    import torch
    from transformers import AutoProcessor, LogitsProcessor

    engines, evidence = {}, {}
    for kind, base, adapter, loader in (
        ('text', args.text_base, args.text_adapter, FastModel),
        ('vision', args.vision_base, args.vision_adapter, FastVisionModel),
    ):
        spec = freeze[kind]
        weight_sha = sha256(adapter / 'adapter_model.safetensors')
        if (weight_sha != spec['weights_sha256'] or
                Path(json.loads((adapter / 'adapter_config.json').read_text())['base_model_name_or_path']).resolve()
                != base.resolve() or not (base / 'download-verified.json').is_file()):
            raise ValueError('Unverified base/adapter pair: ' + kind)
        vision = kind == 'vision'
        options = {} if vision else {'load_in_8bit': False, 'dtype': torch.bfloat16}
        model, proc = loader.from_pretrained(
            model_name=str(adapter.resolve()), load_in_4bit=vision,
            max_seq_length=CONTEXT, local_files_only=True, trust_remote_code=False, **options)
        proc = AutoProcessor.from_pretrained(base, local_files_only=True, trust_remote_code=False) if vision else proc
        tokenizer = proc.tokenizer if vision else native_tokenizer(base, getattr(proc, 'tokenizer', proc))
        stop = stop_token_ids(model.generation_config.eos_token_id, tokenizer.eos_token_id)
        active = list(getattr(model, 'active_adapters', []) or [])
        if not getattr(model, 'peft_config', None) or active != ['default'] or stop != spec['stop_ids']:
            raise ValueError('Unexpected active adapter or EOS configuration: ' + kind)
        loader.for_inference(model)
        model.eval()
        engines[spec['served_model']] = (kind, model, proc, tokenizer, stop)
        evidence[kind] = {
            'adapter_sha256': weight_sha, 'active_adapters': active, 'stop_ids': stop,
            'gpu': torch.cuda.get_device_name(0), 'torch': torch.__version__,
            'precision': 'nf4' if vision else 'bf16', 'served_model': spec['served_model'],
        }
        print(json.dumps(evidence[kind]), flush=True)

    class GeneratedPresencePenalty(LogitsProcessor):
        def __init__(self, width, excluded):
            self.width, self.excluded = width, excluded

        def __call__(self, ids, scores):
            generated = ids[:, self.width:]
            if generated.numel():
                locations = torch.zeros_like(scores, dtype=torch.bool)
                locations.scatter_(1, generated, True)
                locations[:, self.excluded] = False
                scores = scores - 1.25 * locations
            return scores

    def generate(model, tokenizer, stop, inputs, limit, text=False):
        width = inputs['input_ids'].shape[1]
        limit = min(limit, CONTEXT - width)
        if limit <= 0:
            raise ValueError('Input exceeds model context')
        pad = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else tokenizer.eos_token_id
        options = {}
        if text:
            excluded = [pad, *stop, *tokenizer.encode('</think>', add_special_tokens=False)]
            options['logits_processor'] = [GeneratedPresencePenalty(width, list(set(excluded)))]
        with torch.inference_mode():
            result = model.generate(**inputs, max_new_tokens=limit, do_sample=False, pad_token_id=pad,
                                    eos_token_id=stop, **options)
        ids = result[0, width:].tolist()
        end = next((i for i, token in enumerate(ids) if token in stop), None)
        return tokenizer.decode(ids[:end], skip_special_tokens=True).strip(), end is not None, width, len(ids)

    def complete(name, messages, limit, json_mode):
        kind, model, processor, tokenizer, stop = engines[name]
        if kind == 'text':
            if any(not isinstance(message['content'], str) for message in messages):
                raise ValueError('Text endpoint requires text')
            question = messages[-1]['content']
            prefix = messages[0]['content'] if messages[0]['role'] == 'system' else ''
            body = messages[1:] if prefix else messages
            if question.startswith('{'):
                try:
                    question = json.loads(question).get('user_original_question', question)
                except (AttributeError, ValueError):
                    pass
            system = cards.for_question(policy, question)
            if len(body) > 1 or body[-1]['content'].startswith('{'):
                system = '\n\n'.join(filter(None, (prefix, system)))
            prompt = tokenizer.apply_chat_template([{'role': 'system', 'content': system}, *body],
                tokenize=False, add_generation_prompt=True, enable_thinking=False, preserve_thinking=True)
            inputs = tokenizer([prompt], add_special_tokens=False, return_tensors='pt').to(model.device)
            return generate(model, tokenizer, stop, inputs, min(limit, 384), text=True)

        content = messages[-1]['content']
        if not isinstance(content, list) or len(content) != 2:
            raise ValueError('Vision requires exactly one inline image and one question')
        parts = {part['type']: part for part in content}
        pixels = decode_image(parts['image_url']['image_url']['url'])
        question = parts['text']['text']
        if not isinstance(question, str):
            raise ValueError('Vision question must be text')

        def observe(prompt, system, budget):
            turn = {'role': 'user', 'content': [{'type': 'image', 'image': pixels},
                                               {'type': 'text', 'text': prompt}]}
            turns = ([{'role': 'system', 'content': system}] if system else []) + [turn]
            inputs = processor.apply_chat_template(turns, tokenize=True, add_generation_prompt=True,
                return_dict=True, return_tensors='pt').to(model.device)
            if 'pixel_values' not in inputs:
                raise ValueError('Missing processed image')
            return generate(model, tokenizer, stop, inputs, budget)

        system = messages[0]['content'] if messages[0]['role'] == 'system' else None
        if not json_mode and vision_rules.wheel_position_review(question):
            detail, stopped, _, _ = observe(question.split('\nA. ', 1)[0], vision_rules.OBSERVATION_POLICY, 80)
            if stopped and detail:
                system = vision_rules.EVIDENCE_POLICY + '请用图片复核以下无选项看图记录：' + detail
        return observe(question, system, limit)

    return engines, evidence, complete


def decode_image(uri):
    from PIL import Image

    header, sep, encoded = uri.partition(',')
    if not sep or not re.fullmatch(r'data:image/(png|jpeg|webp);base64', header):
        raise ValueError('Expected an inline PNG, JPEG or WebP')
    with Image.open(BytesIO(base64.b64decode(encoded, validate=True))) as image:
        if image.format not in ('PNG', 'JPEG', 'WEBP') or image.width * image.height > 12_000_000:
            raise ValueError('Unsupported image size or type')
        if getattr(image, 'n_frames', 1) != 1:
            raise ValueError('Only still images are supported')
        return image.convert('RGB')


def handler(models, complete):
    class API(BaseHTTPRequestHandler):
        def reply(self, status, payload):
            body = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == '/v1/models':
                self.reply(200, {'object': 'list', 'data': [{'id': name, 'object': 'model'} for name in models]})
            else:
                self.reply(404, {'error': 'not_found'})

        def do_POST(self):
            if self.path != '/v1/chat/completions':
                return self.reply(404, {'error': 'not_found'})
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= MAX_BODY:
                    return self.reply(413, {'error': 'request_size'})
                body = json.loads(self.rfile.read(size))
                name, messages = body['model'], body['messages']
                limit = body.get('max_tokens', 384)
                if (name not in models or not isinstance(messages, list) or not messages or len(messages) > 32
                        or messages[-1]['role'] != 'user' or type(limit) is not int or not 1 <= limit <= 4096
                        or body.get('stream') or body.get('temperature', 0) != 0
                        or any(m['role'] not in ('system', 'user', 'assistant') for m in messages)):
                    raise ValueError('Unsupported request')
                json_mode = body.get('response_format', {}).get('type') == 'json_object'
                text, stopped, prompt_count, tokens = complete(name, messages, limit, json_mode)
            except (ValueError, TypeError, KeyError, OSError, AttributeError, IndexError):
                return self.reply(400, {'error': 'invalid_inference_input'})
            except RuntimeError as exc:
                self.log_error('Generation failed: %s', type(exc).__name__)
                return self.reply(503, {'error': 'inference_failed'})
            return self.reply(200, {'id': 'chatcmpl-' + uuid4().hex, 'model': name,
                'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': text},
                             'finish_reason': 'stop' if stopped else 'length'}],
                'usage': {'prompt_tokens': prompt_count, 'completion_tokens': tokens,
                          'total_tokens': prompt_count + tokens}})

        def setup(self):
            self.request.settimeout(15)
            super().setup()

    return API


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for flag in ('freeze', 'policy', 'cards', 'vision-rules', 'text-base', 'text-adapter',
                 'vision-base', 'vision-adapter', 'evidence'):
        p.add_argument('--' + flag, type=Path, required=True)
    p.add_argument('--port', type=int, default=5101)
    args = p.parse_args()
    if args.evidence.exists() or not os.environ.get('CUDA_VISIBLE_DEVICES'):
        p.error('Use a new evidence path and explicitly set CUDA_VISIBLE_DEVICES')
    os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1',
                      TOKENIZERS_PARALLELISM='false', WANDB_DISABLED='true')
    with HTTPServer(('127.0.0.1', args.port), BaseHTTPRequestHandler, bind_and_activate=False) as server:
        server.allow_reuse_address = True
        server.server_bind()
        models, evidence, complete = boot(args)
        server.RequestHandlerClass = handler(models, complete)
        server.server_activate()
        with args.evidence.open('x') as fp:
            json.dump(evidence, fp, indent=2)
        print(f'Ready on 127.0.0.1:{args.port}', flush=True)
        server.serve_forever()


if __name__ == '__main__':
    main()
