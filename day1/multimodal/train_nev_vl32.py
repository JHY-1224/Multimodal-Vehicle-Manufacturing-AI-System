"""Train a Qwen3-VL-32B language adapter on genuine image and text tensors."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import random
import time

from audit_supervision import check_labels, native_tail
from dataset import conversation, load_records


MODEL_ID = 'Qwen/Qwen3-VL-32B-Instruct'
TARGETS = (r'model\.language_model\.layers\.\d+\.'
           r'(?:self_attn\.(?:q_proj|k_proj|v_proj|o_proj)|mlp\.(?:gate_proj|up_proj|down_proj))')


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def verified_base(path):
    config = json.loads((path / 'config.json').read_bytes())
    proof = json.loads((path / 'download-verified.json').read_bytes())
    if (config.get('model_type') != 'qwen3_vl' or config['text_config']['hidden_size'] != 5120
            or config['text_config']['num_hidden_layers'] != 64
            or proof.get('model_id') != MODEL_ID or proof.get('status') != 'verified'):
        raise ValueError('Expected the verified official Qwen3-VL-32B-Instruct snapshot')
    files = {row['path']: row for row in proof['files']}
    if not files or any((path / name).stat().st_size != row['bytes'] for name,row in files.items()):
        raise ValueError('Base snapshot file inventory no longer matches its verification')
    if hashlib.sha256((path / 'config.json').read_bytes()).hexdigest() != files['config.json']['sha256']:
        raise ValueError('Base configuration changed')


def supervised_example(processor, row, limit):
    messages = conversation(row)['messages']
    batch = processor.apply_chat_template(messages, tokenize=True, return_dict=True,
                                          return_tensors='pt', add_generation_prompt=False)
    ids = batch['input_ids'][0]
    if len(ids) > limit or 'pixel_values' not in batch or not batch['image_grid_thw'].numel():
        raise ValueError(f"{row['id']}: over context budget or missing image tensors")
    tail, header, answer, end, eos = native_tail(processor, messages, row['answer'])
    start = len(ids) - len(tail) + len(header)
    labels = ids.new_full(ids.shape, -100)
    labels[start:start+len(answer)+1] = ids[start:start+len(answer)+1]
    checked = check_labels(ids.tolist(), labels.tolist(), batch['attention_mask'][0].tolist(),
                           tail, header, answer, end, eos)
    if not checked['passed']:
        raise ValueError(f"{row['id']}: invalid answer/EOS supervision")
    batch['labels'] = labels.unsqueeze(0)
    return batch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model-dir', type=Path, required=True)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--output-root', type=Path, required=True)
    parser.add_argument('--allow-unreviewed', action='store_true', help='Use declared development-only data')
    parser.add_argument('--preflight', action='store_true', help='Check all images and exact labels without GPU training')
    parser.add_argument('--max-steps', type=int, default=None, help='Optional cap on optimizer updates')
    parser.add_argument('--gradient-accumulation', type=int, default=2)
    parser.add_argument('--learning-rate', type=float, default=0.00005)
    args = parser.parse_args()
    if (args.max_steps is not None and args.max_steps < 1 or args.gradient_accumulation < 1
            or not 0 < args.learning_rate < 1):
        parser.error('Invalid step count, accumulation or learning rate')
    os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1')
    import torch
    from transformers import AutoProcessor, set_seed

    base = args.model_dir.resolve()
    verified_base(base)
    rows = load_records(args.data, args.allow_unreviewed)
    train = [r for r in rows if r['split'] == 'train']
    if not train or any(r.get('allow_training') is not True for r in train):
        raise ValueError('Require explicitly eligible training samples')
    set_seed(3407)
    processor = AutoProcessor.from_pretrained(base, local_files_only=True, trust_remote_code=False)
    run = args.output_root.resolve() / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S-%fZ')
    run.mkdir(parents=True, exist_ok=False)
    audit = []
    for row in train:
        sample = supervised_example(processor, row, 4096)
        audit.append(dict(id=row['id'], tokens=sample['input_ids'].shape[-1],
                          supervised_tokens=int((sample['labels'] != -100).sum())))
    write_json(run / 'supervision.json', audit)
    print('Validated image, native answer and EOS in', len(audit), 'rows', flush=True)
    if args.preflight:
        return

    from bitsandbytes.nn import Linear4bit
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import BitsAndBytesConfig, Qwen3VLForConditionalGeneration
    if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
        raise RuntimeError('Requires a BF16-capable NVIDIA GPU')
    quant = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4',
                               bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=torch.bfloat16,
                               llm_int8_skip_modules=['model.visual','visual','lm_head'])
    model = Qwen3VLForConditionalGeneration.from_pretrained(
        base, local_files_only=True, trust_remote_code=False, quantization_config=quant,
        dtype=torch.bfloat16, device_map={'':0}, attn_implementation='sdpa')
    model.config.use_cache = False
    model = prepare_model_for_kbit_training(model, gradient_checkpointing_kwargs={'use_reentrant': False})
    if any(isinstance(m,Linear4bit) for m in model.model.visual.modules()):
        raise ValueError('Vision encoder unexpectedly quantized')
    model.model.visual.to(dtype=torch.bfloat16)
    model = get_peft_model(model, LoraConfig(r=16, lora_alpha=16, lora_dropout=0.0, bias='none',
                                              task_type='CAUSAL_LM', target_modules=TARGETS))
    learned = {name:p for name,p in model.named_parameters() if p.requires_grad}
    if not learned or any('language_model.layers.' not in n or '.lora_' not in n for n in learned):
        raise RuntimeError('Unexpected trainable parameters')
    order = list(range(len(train)))
    random.Random(3407).shuffle(order)
    accumulation = args.gradient_accumulation
    total = math.ceil(len(order)/accumulation)
    if args.max_steps is not None:
        total = min(total, args.max_steps)
    optimizer = torch.optim.AdamW(learned.values(),lr=args.learning_rate, weight_decay=0.0)
    manifest = dict(run_id=run.name, model_id=MODEL_ID, model_dir=str(base),
                    config={'lora_r':16,'lora_alpha':16},train_rows=len(train),
                    validation_rows=sum(r['split']=='validation' for r in rows),
                    test_rows=sum(r['split']=='test' for r in rows),rank=16,alpha=16,seed=3407,
                    optimizer='AdamW',initial_lr=args.learning_rate,schedule='linear',gradient_accumulation=accumulation,
                    trainable_parameters=sum(p.numel() for p in learned.values()), trainable_tensors=len(learned),
                    planned_steps=total,training_rows=len(train),source_sha256=hashlib.sha256(args.data.read_bytes()).hexdigest(),
                    native_image_tensor_input=True,vision_encoder='frozen BF16',quantization='NF4 double',
                    expert_reviewed=all(r.get('expert_reviewed') is True for r in train),packages={})
    from importlib.metadata import version
    manifest['packages']={n:version(n) for n in ('torch','transformers','peft','bitsandbytes')}
    write_json(run/'run-manifest.json',manifest)
    model.train()
    start_time=time.monotonic()
    with (run/'steps.jsonl').open('x',buffering=1) as logs:
        for step in range(total):
            indices=order[step*accumulation:(step+1)*accumulation]
            optimizer.zero_grad(set_to_none=True)
            loss_sum=0.0
            for idx in indices:
                batch=supervised_example(processor,train[idx],4096).to('cuda')
                with torch.autocast('cuda',dtype=torch.bfloat16):
                    loss=model(**batch,use_cache=False).loss
                if not torch.isfinite(loss):
                    raise FloatingPointError(f'Non-finite loss at optimizer step {step+1}')
                (loss/len(indices)).backward()
                loss_sum+=loss.detach().item()
                del loss,batch
            norm=torch.nn.utils.clip_grad_norm_(list(learned.values()),1.0,error_if_nonfinite=True).item()
            lr=args.learning_rate*(1-step/total)
            optimizer.param_groups[0]['lr']=lr
            optimizer.step()
            record=dict(step=step+1,loss=loss_sum/len(indices),grad_norm=norm,lr=lr,
                        sample_ids=[train[i]['id'] for i in indices])
            print(json.dumps(record),file=logs)
            print(f"step {step+1}/{total} loss {record['loss']:.4f}",flush=True)
    if not any(torch.count_nonzero(p.detach()).item() for n,p in learned.items() if '.lora_B.' in n):
        raise RuntimeError('Adapter B matrices did not update')
    adapter=run/'adapter'
    model.save_pretrained(adapter,safe_serialization=True,save_embedding_layers=False)
    processor.save_pretrained(adapter)
    with (adapter/'adapter_model.safetensors').open('rb') as f:
        sha=hashlib.file_digest(f,'sha256').hexdigest()
    write_json(run/'completed.json',dict(steps=total,examples_seen=min(len(train),total*accumulation),
               elapsed_seconds=time.monotonic()-start_time,adapter_sha256=sha))
    print('Saved verified visual-language adapter',adapter,sha,flush=True)


if __name__=='__main__':
    main()
