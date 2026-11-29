# 涂装工位复核数据 V3

2026-11-28 冻结本轮开发微调输入。业务从一张工位抓拍开始，视觉模型描述局部形态与位置，文字模型结合件号、工单、复拍和人工回执给出当前结论。公开整车工厂的实践提供了业务依据，例如把缺陷位置和局部图发给返修工位，再由人员处理或终检。本版中的工卡、阈值、计数和签署均为独立编写的演练案例。 [保时捷莱比锡工厂](https://newsroom.porsche.com/en/2025/company/porsche-paint-shop-automatic-defect-detection-leipzig-38411.html) · [宝马雷根斯堡工厂](https://www.bmwgroup.com/en/news/general/2024/automated-surface-processing.html)

## 明天使用的文件

- [开发训练包](../data/automotive/curation-20261128-v3/gpu-training-inputs-v3.tar.gz) 包内有 85 组训练对话、92 条带图监督、来源清单和逐文件哈希。训练器读取 `gpu-inputs/text` 和 `gpu-inputs/vision/train.metadata.jsonl`。 [归档校验值](../data/automotive/curation-20261128-v3/gpu-training-inputs-v3.tar.gz.sha256) · [训练范围与计数](../data/automotive/curation-20261128-v3/dataset-readiness.json)
- [文字开发与测试目录](../data/automotive/curation-20261128-v3/text) 保存 14 组验证、25 组测试和出处。25 组中有 20 题已整理成可直接做基座/LoRA 对照的整车涂装题，另 5 题保留首版业务与来源回归。历史另外 12 道固定对照题继续单独保存。 [20 题参考与判分要求](../data/automotive/curation-20261128-v3/text/paint-holdout-ab.json) · [历史对照](../evaluation/automotive-lora-v1/text-cases.json)
- [单据图评测](../data/automotive/curation-20261128-v3/evaluation/forms) 有 4 张开发、8 张封存测试，每张要求 4 个指定字段。实拍对照优先使用经发布方训练目录去重的 8 个场景。原 40 个场景继续用于广覆盖回归，48 张原照均可追溯。[8 个严格筛选场景](../data/automotive/curation-20261128-v3/evaluation/metal-photo/upstream-screened-v1/inputs.jsonl) · [40 个回归场景](../data/automotive/curation-20261128-v3/evaluation/metal-photo/primary-inputs.jsonl) · [逐图参考与作者原标签](../data/automotive/curation-20261128-v3/evaluation/metal-photo/cases.jsonl)

## 训练监督学什么

**文字。** 保留前版 69 组问答，增加 16 组双轮案例。V3 统一使用当前整车应用的系统提示词。历史问题与参考答案保留原文，来源记录保留原系统提示词的哈希。第二轮引入具体新证据，例如确认预览缩小一半、发现相机时钟未同步、补到另一个件号的复拍、收到正式的修订签署。参考答案同时给出更正后的数值或状态以及依据。题内提供检查条款时才用其判断。标签保留新增案例每轮答案的哈希。 [新增案例全集](../scripts/automotive_curation/paint_shift_cases.json)

**图片。** 16 张原创工单图训练读取件号、单位与缺失字段。另有 76 张风塔涂层实拍，各对应一张不同的发布方训练区原照，覆盖 7 个采集批次。每张留有原图、作者框文件、裁剪坐标和来源哈希。模型看到无框的局部像素，输出该局部的中文外观和位置描述。作者的细分类保留在图像级元数据中，原始框仅分缺陷与轻微颗粒两类。画面出现亮暗斑不足以单独确定工艺原因。76 条描述均经过本轮 AI 逐图核对，项目工艺专家签署待补。 [源图与作者标签](../data/automotive/coatingdet-development-20261128) · [裁剪与标注映射](../data/automotive/curation-20261128-v3/gpu-inputs/vision/photo-provenance.jsonl) · [发布方数据及许可](https://zenodo.org/records/21600391)

训练照片的 `no_defect` 标签都来自同一采集批次，其中可能带轻微颗粒框。换照明、颜色或相机后的表现应按批次另验。另有 32 张保存于 V2 的本地人工复核队列，与本次 76 张原图互斥。 [32 张待复核记录](../data/automotive/curation-20261128-v2/vision/coatingdet-review/review-queue.jsonl)

## 95% 至 98% 的判分口径

1. 固定基座、推理和提示词版本，关闭知识库，分别保留基座与 LoRA 首答。文字逐题核对必要事实、计算、证据和处置状态，记录失败原因。独立运行 RAG 检索与引用回归。
2. 单据图按 32 个封存字段报告命中数，并单列 8 张整题通过数。工件、值、单位和可读状态按题目评分，要求为空的字段必须正确留空。
3. 对实拍使用另一发布方的通用喷涂金属件测试区。48 张中发布方两类各 24 张，逐图保存形态、位置及原标签。终检重新解码原包，将 48 张逐张比对发布方全部 1,779 张训练图。24 张有字节相同的训练副本，另有 13 张的 128 位梯度哈希距离不超过 6，保守排除。剩余 11 张按相似场景归组得到 8 个代表，原标签正常 3、异常 5。相似度筛选仍无法确认实物身份和厂线批次。[原始发布](https://data.mendeley.com/datasets/446vz2thw3/1) · [逐图最近邻与排除依据](../data/automotive/curation-20261128-v3/evaluation/metal-photo/upstream-screened-v1/source-overlap.jsonl)
4. 首答遮住模型身份，再依据同一张图与参考描述核对形态、区域、证据不足时的保留和严重错误。把无依据的缺陷定性、伪造实测、错工件、虚构放行单列。形态和区域都对、证据边界正确且无严重错误才计整题正确。外部作者的合规二分类与描述任务分别评分。这 8 个场景每错 1 个影响 12.5 个百分点，报告实际命中数、不可判数和错误实例。历史 40 场景单列回归结果。[8 个场景的人工判分与更正表](../data/automotive/curation-20261128-v3/evaluation/metal-photo/upstream-screened-v1/review.jsonl)
5. 当前有授权、可关联到目标车身件号且有现场人工复检结论的涂装实拍为 0。现场验收优先从同一部位采集全景、原图和侧光复拍，绑定脱敏工件、工位、检验标准版本、人工初判与复检。以工件为单位按批次或日期封存。正式声明 95% 或 98% 前，应按目标工件分布报告区间、异常召回及反光误报。开发题与外部迁移题的成绩分别报告。 [现场资料登记细项](NEV_PAINT_DATASET_V2.md)

## 本地文件预检

终检从训练压缩包独立解包，核对全部 99 个文件、76 处实拍裁剪和 28 张单据的 112 个字段，并复建训练和评测目录。文字材料中 T15、T16 和 V06 的出处在本机登记为链接，本次已核对发布方对字段和标签的说明。[终检结果](../reports/nev-paint-v3-final-check-20261128/audit.json) · [UAQ 点焊数据说明](https://data.mendeley.com/datasets/rwh8kjzdch/3) · [都灵理工发布说明](https://github.com/smartdatapolito/resistance_spot_welding_dataset)

在项目根目录运行。下面的命令读取文件，不调用模型。

```bash
DATA=data/automotive/curation-20261128-v3
(cd "$DATA" && shasum -a 256 -c gpu-training-inputs-v3.tar.gz.sha256)
.venv/bin/python -B day1/3-train/1-train.py \
  --config day1/3-train/train_config.qwen38-27b.nev-smoke-v1.json \
  --prepared-dir "$DATA/gpu-inputs/text" --max-steps 1 --dry-run
.venv/bin/python -B evaluation/automotive-lora-v1/run_text.py \
  --case-file "$DATA/text/paint-holdout-ab.json"
.venv/bin/python -B evaluation/automotive-lora-v1/run_forms.py \
  --suite "$DATA/evaluation/forms" --training-data "$DATA/gpu-inputs/vision/train.metadata.jsonl" --split locked
```

数据构建会逐张验证图像可读性、图文格式、训练归档文件内容及训练/测试图像哈希。当前 27B 文本入口经过本地文件预检。视觉数据通过项目加载器和输出结构检验。现有专用视觉训练脚本绑定 8B，32B 的处理器、图像 token、回答监督与 CUDA 单步仍需在选定 NVIDIA 环境适配并实测。 [构建脚本](../scripts/automotive_curation/build_paint_shift.py) · [单卡环境记录](NEV_27B_SINGLE_GPU_DATA_PREP.md)
