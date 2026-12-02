"""Verify one NEV base on one CUDA GPU and optionally save its NF4 checkpoint."""
import argparse
import gc
import json
import os
from pathlib import Path
import shutil
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model_dir", type=Path)
    parser.add_argument("--save-dir", type=Path)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    base = args.model_dir.resolve()
    name = base.name
    vision_models = {"Qwen3.5-9B", "Qwen3-VL-32B-Instruct"}
    if name != "Qwen3.8-27B" and name not in vision_models:
        parser.error("Specify a supported, verified official model directory")
    receipt = json.loads((base / "download-verified.json").read_text())
    if receipt.get("status") != "verified" or receipt.get("model_id") != "Qwen/" + name:
        parser.error("Official model verification receipt does not match")
    if args.report.exists() or (args.save_dir and args.save_dir.exists()):
        parser.error("Choose fresh output paths")

    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    import bitsandbytes as bnb
    import torch
    from PIL import Image
    from transformers import AutoModelForImageTextToText, AutoProcessor, BitsAndBytesConfig

    if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
        raise RuntimeError("A BF16-capable CUDA GPU is required")
    quantization = BitsAndBytesConfig(
        load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
        # Transformers uses model.visual and vLLM serves the same tower as visual.
        bnb_4bit_compute_dtype=torch.bfloat16, llm_int8_skip_modules=["lm_head", "model.visual", "visual"],
    )
    model = AutoModelForImageTextToText.from_pretrained(
        base, dtype=torch.bfloat16, device_map={"": 0}, quantization_config=quantization,
        local_files_only=True, trust_remote_code=False,
    ).eval()
    layers = [m for m in model.modules() if isinstance(m, bnb.nn.Linear4bit)]
    if not layers or any(m.weight.quant_state.quant_type != "nf4" for m in layers):
        raise RuntimeError("Model does not contain the expected NF4 layers")
    if any(isinstance(m, bnb.nn.Linear4bit) for m in model.model.visual.modules()):
        raise RuntimeError("The vision encoder must retain its original precision for serving")
    proc = AutoProcessor.from_pretrained(base, local_files_only=True, trust_remote_code=False)
    visual = name in vision_models
    if visual:
        content = [{"type": "image", "image": Image.new("RGB", (224, 224), "red")},
                   {"type": "text", "text": "这张纯色图是什么颜色？只说颜色名称。"}]
    else:
        content = [{"type": "text", "text": "一加一等于几？请只写一个阿拉伯数字。"}]
    inputs = proc.apply_chat_template(
        [{"role": "user", "content": content}], tokenize=True, add_generation_prompt=True,
        enable_thinking=False, return_dict=True, return_tensors="pt",
    ).to(model.device)
    if visual and "pixel_values" not in inputs:
        raise RuntimeError("Missing image tensor")
    with torch.inference_mode():
        out = model.generate(**inputs, do_sample=False, max_new_tokens=32)
    answer = proc.batch_decode(out[:, inputs["input_ids"].shape[1]:], skip_special_tokens=True)[0].strip()
    expected = ("红" in answer or "red" in answer.lower()) if visual else ("2" in answer or "二" in answer)
    if not expected:
        raise RuntimeError(f"Unexpected smoke-test answer: {answer!r}")
    report = dict(model=name, nf4_layers=len(layers), answer=answer, image_tensor=visual,
                  official_bytes=receipt["total_bytes"], gpu=torch.cuda.get_device_name(0),
                  max_gpu_allocated_bytes=torch.cuda.max_memory_allocated(),
                  checkpoint=str(args.save_dir) if args.save_dir else None)
    if args.save_dir:
        args.save_dir.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=args.save_dir.parent, prefix=name+"-") as temp:
            checkpoint = Path(temp) / "checkpoint"
            model.save_pretrained(checkpoint, max_shard_size="4GB")
            proc.save_pretrained(checkpoint)
            # Quantization changes weights only. Keep the official tokenizer and processor
            # files so the Transformers 4 serving runtime sees the formats it expects.
            for filename in ("preprocessor_config.json", "video_preprocessor_config.json",
                             "tokenizer_config.json", "tokenizer.json", "vocab.json", "merges.txt",
                             "chat_template.json", "chat_template.jinja"):
                source = base / filename
                if source.is_file():
                    shutil.copyfile(source, checkpoint / filename)
            saved_config = json.loads((checkpoint / "config.json").read_text())["quantization_config"]
            if not saved_config["load_in_4bit"] or saved_config["bnb_4bit_quant_type"] != "nf4":
                raise RuntimeError("Saved checkpoint lacks the verified NF4 configuration")
            if not list(checkpoint.glob("*.safetensors")):
                raise RuntimeError("Saved checkpoint has no weights")
            checkpoint.rename(args.save_dir)
    del model, layers, inputs, out
    gc.collect()
    torch.cuda.empty_cache()
    with args.report.open("x") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
