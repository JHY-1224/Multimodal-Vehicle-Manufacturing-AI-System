# 整车训练数据与 NVIDIA 单卡准备

2026-11-28。当前准备范围为文字 QLoRA、视觉基座对照和单机运维。先把涂装外观观察、工艺资料查询、人工复核和结果追溯跑清楚。

本页计数是第一版冒烟基线。本次上机用 V3 开发训练包，含 85 组文字和 92 条图文，见 [工位复核数据与上机验收](NEV_PAINT_DATASET_V3.md)。中间版本保留在 [第二版记录](NEV_PAINT_DATASET_V2.md)。

## 训练数据与留出

- **文字训练候选 45 条。** 自撰整车工艺问答，覆盖涂装、冲压、焊装、总装、Pack 和制造追溯。逐条保留证据页或引用、来源族、答案哈希。现有版本另有 6 条验证、5 条测试，按来源族隔离。另有 12 道合成业务对照题，要求与失败判定已固定。 [选样说明](AUTOMOTIVE_DATA_CURATION.md) · [文字对照题](../evaluation/automotive-lora-v1/text-cases.json)
- **图文训练候选 38 条。** 32 张来自同一上游电池焊缝数据源，标签用于记录来源。另有 6 张原创工序示意图，能测试读图、箭头和证据边界。16 张焊缝图在上游验证、测试各留出 8 张，与训练图无完全相同字节。来源、工件和场地的独立性未获证实。
- **已见图文回归。** 4 项流程图回归与 36 张图的知识库测试保留原始证据。其中涂装目录 4 项为工位照片与流程图，当前缺原始来源页、实际车身缺陷标签和人工复检记录。独立且有人工结论的涂装实拍目前为 0。正式候选目前均待工艺专家审阅。 [评测清单](../reports/nev-eval-20261128-v1/evaluation-inputs.json) · [本机数据审核清单](../reports/nev-lora-prep-20261128-v1/human-review-queue.jsonl)
- **明早冒烟数据已齐。** 包内仅含 45 条开发文字和 6 张原创图。校验包和样本后，文字可做一个优化步，视觉可先跑图像输入和结构化输出的基座对照。正式涂装试用优先补授权实拍，记录部位、工序、照明、视角、工件或批次、可见现象和人工判定。原因和复检结论按现有证据填写。相同工件的不同拍摄角度保持同组。 [数据预检结果](../reports/nev-lora-prep-20261128-v1/dataset-readiness.json)

## 单卡环境与模型

2026-11-28 可核实的 27B 开放权重方案为 `Qwen/Qwen3.8-27B`，原生支持图像和文字。本轮以它作为文字微调基座，同时可跑原生视觉基线。备选专用视觉基座为 `Qwen/Qwen3-VL-32B-Instruct`，用相同图、相同视觉提示词和字段任务对照，按结果决定是否需要引入第二套权重。Qwen4-Max 已通过服务发布，本次未核实到 Qwen 官方 Qwen4-27B 的可下载权重。选机后核对并记录两个权重仓库的固定提交、文件清单和哈希。 [Qwen4 发布公告](https://www.alibabagroup.com/en-US/document-2060139246777270272) · [27B 官方权重](https://huggingface.co/Qwen/Qwen3.8-27B/tree/main) · [32B 视觉官方权重](https://huggingface.co/Qwen/Qwen3-VL-32B-Instruct/tree/main)

截图中的 RTX PRO 6000 96 GB 可优先考虑，84 GB 档也可作为分时验证候选。官方两套模型目录约 55.6 GB、66.7 GB。截图中的 50 GB 数据盘需要扩容。两套 BF16 权重的原始体量超过单卡显存，初始流程分时加载。若两套都下载，建议准备约 200 GB 或以上的持久数据盘，给缓存、适配器、训练与评测日志留空间。GPU 实际空闲显存、Blackwell 兼容环境和数据盘可用量以登录后结果为准。 [NVIDIA 产品规格](https://www.nvidia.com/en-us/products/workstations/professional-desktop-gpus/rtx-pro-6000/)

## 上机顺序

1. 在选定主机查 `nvidia-smi`、`df -h`、CUDA/torch 和推理环境版本，实际跑 CUDA 小张量。使用各自独立的训练和推理环境，下载并核验目标基座后测试一条纯文本和一条图文请求。
2. 使用这批 45 条文字跑官方 tokenizer 和 assistant-only 监督检查，然后执行一次 27B 文字 QLoRA 单步检查。优先验证 adapter 保存、重载和读到真实模型别名。当前新配置只过了文件与训练入口预检，GPU 内核、量化、LoRA 加载和 27B 推理待实测。9B 专用入口、8B 视觉训练入口及原双小模型发布流程分别有模型限制，大模型按独立开发运行验证。
3. 固定关闭知识库，用同一基座和同一输入获取 base/LoRA 首答。视觉先评基座和已知错误。基础运维记录冷启动、图文问答、重启恢复和失败提示，保存实际显存和耗时。

文字预检从整车项目根目录运行。将已解压的文本目录路径传入 `NEV_PREPARED_TEXT`，将已核验基座目录传入 `NEV_TEXT_MODEL`。

```bash
set -e
: "${NEV_PREPARED_TEXT:?指定冒烟包解压后的 gpu-inputs/text}"
: "${NEV_TEXT_MODEL:?指定 Qwen3.8-27B 已核验基座目录}"
python -B day1/3-train/1-train.py \
  --config day1/3-train/train_config.qwen38-27b.nev-smoke-v1.json \
  --prepared-dir "$NEV_PREPARED_TEXT" --model-dir "$NEV_TEXT_MODEL" \
  --max-steps 1 --dry-run
```

现阶段用图片和文字覆盖车身外观、工位资料、记录追溯和人工复核。语音留待免手录入、口述交接等具体场景明确后考虑。
