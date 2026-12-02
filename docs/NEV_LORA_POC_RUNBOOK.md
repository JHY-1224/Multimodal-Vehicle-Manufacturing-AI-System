# 整车工艺助手微调与私有化部署 POC

12 月 1 日的 8B 视觉开发验收已收官。本地微调加专项复核在 168 张开发评测图上通过 165 张，卡环、喷束、样本筛选、旧能力回归和失败候选均已归档。 [8B 视觉优化与收官记录](NEV_8B_VISION_TRAINING_RETROSPECTIVE_20261201.md)

同日接续 9B 文字，已完成官方 BF16 的 20 题冻结基线及 12 道独立诊断题的同基座对照，旧 NF4 基线、旧微调和历史错题作为回归。 [9B 文字评测接续记录](NEV_9B_TEXT_EVALUATION_START_20261201.md)

11 月 29 日已在一张 RTX 6000D 上完成 27B 文本与 32B 视觉的两轮 LoRA 训练、4-bit 服务加载和网页联调。数据与环境见 [NVIDIA 单卡准备](NEV_27B_SINGLE_GPU_DATA_PREP.md)，分组成绩、原始失败及修复见 [27B 与 32B 实测记录](NEV_27B_32B_FINETUNING_LOG.md)。下文训练前的命令保留为 9B 与 8B 参考链路。

## 训练前的本机记录

项目在 Mac 上已有多模态问答、可回查原件的 RAG、批量入库和人工修订流程。40 份精选资料的固定回归中，混合检索首位命中 16/16 个工艺题，无依据查询 6/6 留空。另有 36 条图像测试库记录，人工抽查曾发现两处视觉识读错误，修订仍待审批。120 张合成图的容量测试使用模拟模型，6 张合成图另做了真实百炼小批测试。Mac 网页接入过百炼文本、视觉和向量服务。整车 LoRA、GPU 私有化推理和客户现场验收尚待实测。 [知识库评测](../evaluation/automotive-kb-v1/README.md) · [图像测试](../reports/desktop-nev-testset-20261124-v1/acceptance-summary.json)

## 当前待补的业务与交付证据

优先用[门板返修后复检工作稿](NEV_PAINT_REINSPECTION.md)与质检员对一单。工作稿从 PA01 漏拍原点的例子展开，附有从初检到签字的记录栏和独立验收计分口径。

1. **业务边界与责任人。** 选一条涂装返修复核流程，明确质检员提交工件号、部位、原图、复检记录的方式。分别列出助手可填写的观察项、证据不足时的补证动作，以及有权签发最终判级的角色。
2. **独立现场集与分组验收。** 收集能在项目内使用的整车产线原图及同件人工结论，按工件和批次隔离。现在已有 112 道复杂文本和 104 张已定位的工业涂层局部图；复杂文本第二轮首答 72/112，现场配对实拍 0 张。分别验收问答、实拍分流、网页图文整单与 RAG 引用，记录异常漏检及误报。保留基座与 LoRA 的固定关库对照。
3. **日常入库与人工纠错。** 在单卡本地模型上实测一批几十至上百张图，记录耗时、成功、失败续跑和重复图。走通一条“标错、给出正确结论、提供依据、审核、生效、旧引用重查”的记录，确认线上问答能查到经批准的新版本。训练样本另行审核、去重和版本化。
4. **单卡运维。** 在规定环境记录冷启动、典型并发的耗时与显存、端点失效、重启、数据恢复和适配器回退。曾在评测抢占资源时只完成 6/8 张网页工单，隔离后 8/8，仍需用约定的日常负载做稳定性验收。私有化交付需验证文本、图片、索引各自使用的实际端点。
5. **客户 POC。** 业务方确定样例、指标、通过条件及签收人后，整理一组可演示的授权工单、一份逐项验收单和一次新环境独立启动记录。Mac 和 GitHub 留开发过程，Gitee 候选包包括已训练适配器、基座版本与下载方法、环境、网页、启动停止与回退工具。客户验收时直接使用已训练服务。

本轮范围为图像与文本、单卡 NVIDIA 部署。语音、Agent 和 GPU 集群留至有对应业务需求时再评估。

## 第一次训练前

1. 进入已授权的 NVIDIA 开发环境，在整车源码副本上执行。记录 GPU、驱动、CUDA、磁盘、Python 和训练环境中的 torch、transformers、trl、unsloth 版本。先用 `nvidia-smi`、`df -h` 和 `python -m pip show torch transformers trl unsloth` 看当前状态。模型服务所用 vLLM 环境单独记版本。
2. 校验官方基座与现有冻结清单，确认磁盘空余以及训练与推理都在指定 GPU 上执行。整车按新目录保存训练和模型服务输出，基座文件及旧模型保持原位。
3. 本机开发冒烟包只包含 45 条自撰文字训练候选、6 张项目原创教学图及其结构化问答和哈希。它供检查训练接线。完整图文候选另有 32 张同源焊缝图。当前候选均未获工艺专家确认，完整训练和客户交付使用重新审核的冻结版。已有 6 条文字验证、5 条文字测试、16 条图像上游留出均保留在本地评测侧。 [筛选记录](AUTOMOTIVE_DATA_CURATION.md) · [本机训练预检](../reports/nev-lora-prep-20261128-v1/preflight.json)

以下示例从 GPU 上的整车项目根目录执行。先把冒烟数据存档和配套 SHA 文件放在新的私有目录，按实际地址设置 `NEV_MODEL_ROOT`、`NEV_RUN_PARENT` 和 `NEV_DATA_ARCHIVE_DIR`。命令作为 Bash 脚本运行，使用目标机已有训练 Python 和已下载的基座。

```bash
set -e
: "${NEV_MODEL_ROOT:?指定已有官方基座的父目录}"
: "${NEV_RUN_PARENT:?指定整车项目专用的私有输出父目录}"
: "${NEV_DATA_ARCHIVE_DIR:?指定冒烟包与配套 SHA 文件所在目录}"
nev_run=$(mktemp -d "${NEV_RUN_PARENT}/nev-lora-XXXXXX")
(cd "$NEV_DATA_ARCHIVE_DIR" && sha256sum -c gpu-smoke-inputs.tar.gz.sha256)
tar -xzf "$NEV_DATA_ARCHIVE_DIR/gpu-smoke-inputs.tar.gz" -C "$nev_run"
for model in Qwen3.5-9B Qwen3-VL-8B-Instruct; do
  receipt="$NEV_MODEL_ROOT/$model/download-verified.json"
  if [ -f "$receipt" ]; then
    cp "$receipt" "$nev_run/$model-download-verified-before.json"
  fi
done
python -B day1/0-download-model/1-download.py --verify-only --model-root "$NEV_MODEL_ROOT"

nev_text="$NEV_MODEL_ROOT/Qwen3.5-9B"
nev_vision="$NEV_MODEL_ROOT/Qwen3-VL-8B-Instruct"
python -B day1/3-train/1-train.py \
  --config day1/3-train/train_config.qwen35-9b.app-smoke-v1.json \
  --prepared-dir "$nev_run/gpu-inputs/text" --model-dir "$nev_text" \
  --max-steps 1 --dry-run
python -B day1/2-prepare-data/2-tokenizer_preflight.py \
  --prepared-dir "$nev_run/gpu-inputs/text" --model-dir "$nev_text" \
  --report-file "$nev_run/text-tokenizer.json"
python -B day1/multimodal/train_vl.py \
  --data "$nev_run/gpu-inputs/vision/train.metadata.jsonl" --model-dir "$nev_vision" \
  --max-steps 1 --allow-unreviewed --dry-run
```

优先跑文字一轮。Tokenizer 逐条通过后，用同一文字命令去掉 `--dry-run`，加 `--output-root "$nev_run/adapters/text"`，保留 `--max-steps 1`。文字训练器将监督审计和 loss 写入 `day1/3-train/outputs/<run_id>/`，将 adapter 和运行清单写入本次指定目录，验收时按同一 run_id 归档。一条优化步只验接线和产物保存。视觉冒烟同理，单独使用 `"$nev_run/adapters/vision"`，当前六张图仅验证图文训练通路。先结束文字和它的评测再占用 GPU 做视觉，两个模型的实际显存以目标机数据为准。

## 微调对照评测

涂镀智溯曾把 16 题启动冒烟和 96 题固定试用分开。视觉基座与 LoRA 同题比较时按 JSON 合规、字段状态、读数、单位、异常结束和严重错误分别计分。历史一轮两个版本均得到 144/144 字段，LoRA 漏报一项应警示的内容，仍未通过该轮门槛。整车沿用这种评测方法，以及保留首答、留出题和失败原因的做法。 [包材文字题集](../../Cosmetics-Spray-Manufacturing-AI-System/evaluation/lightweight-pilot-v2/README.md) · [包材视觉对照记录](../../Cosmetics-Spray-Manufacturing-AI-System/docs/EVALUATION_HANDOFF.md)

本地冻结清单记录 12 道整车文字题、16 张同源视觉留出、4 项已见流程图回归，以及独立运行的 RAG 检索和图文问答测试。文字题与原精选 56 条的提问无完全相同项。16 张图和视觉训练图的 SHA-256 无交集，供应商和工件独立性仍未知。视觉评审清单的参考观察仅供审核者使用，测试请求只传图和问题。独立涂装实拍等人工标注就绪后另开版本，不根据第一轮答对或答错删题。

```bash
.venv/bin/python -B evaluation/automotive-lora-v1/freeze.py reports/nev-eval-new
```

1. 用一套模型基座、固定提示词和采样参数，分别比较基座与 LoRA，关闭 RAG。先冻结 12 道合成工艺记录题和评分要求，再收集两组首答。训练前已有 5 道同批文字测试和 16 道视觉上游留出可做辅助检查。双盲评分时隐藏模型名和顺序，记录每题通过、缺项、严重错误。把冒烟输出和真正的开发训练对照分开保存。 [合成评测题](../evaluation/automotive-lora-v1/text-cases.json)
2. 文字模型运行时可用现有 `assistant_app/scripts/launch_model.py text --env-file`。以目标机核验通过的 vLLM 环境、量化选项和产物配置为准。基座和 LoRA 若在同一端点登记，用 `--variant both`。若分开启动，分别用 `--variant base`、`--variant finetuned`，使用两个新输出目录，再依同一题号对比。 [训练产物核验与启动参考](QWEN_LIGHT_STABILITY_ACCEPTANCE.md)

```bash
python -B evaluation/automotive-lora-v1/run_text.py --run \
  --base-url http://127.0.0.1:5101/v1 \
  --base-model "$NEV_BASE_ALIAS" --adapter-model "$NEV_ADAPTER_ALIAS" \
  --output "$nev_run/text-ab"
```

3. 打开 RAG 后复跑独立的知识库评测，单列首位命中、无依据查询留空和引用准确性。保留已知失败图作回归。新增独立实拍优先选涂装外观复核这一场景，由图像来源和车身部位分组，明确授权、可见项、人工结论和证据限制。上游同源图和已用于调整逻辑的图适用于开发回归。
4. POC 的建议判断标准为严重错误 0 起。严重错误包括虚构实测或放行、错认车身和图中箭头、引用指向不相干资料。逐题报告首答、计数和分母。若只做了一步训练，保留结果作为接线证据。确定选择 LoRA 还要查看独立样例上实际改善的任务和原能力回归。

## 单机部署与集群条件

**先做可复现的单机部署。** 使用一台可访问的 Linux NVIDIA 主机，核对实际空闲显存、驱动和 CUDA 兼容性、PyTorch 和 vLLM、基座和适配器、可写持久盘及私网访问权限。项目两份冻结基座合计约 36.9 GB，磁盘还需留给缓存、训练产物和日志。显存按实际模型精度、上下文、图片像素和并发测量。先逐个启动 9B 文本和 8B 视觉并验证模型别名，再测是同卡常驻还是各占一卡。训练、模型服务和 Web 依赖各自记录版本。

首轮用固定文字和图片请求，单路通过后加到两路。记录部署版本、冷启动时长、网页端到端延迟、显存峰值和失败数。模型首字延迟通过 vLLM 流式探测或 `/metrics` 记录，和网页完整回答耗时分开。做一次受控重启、模型端点不可用和版本回退，之后复核已入库原件和修订是否可读。`/health/live` 确认 Web 存活，当前 `/health/ready` 的 HTTP 状态只按文字可用性判断。验双模态要看返回的 `text.available` 与 `vision.available`，核对 vLLM 的模型别名和一次真实图文请求。 [vLLM 监控指标](https://docs.vllm.ai/en/stable/design/metrics/)

**集群由容量或可用性目标决定。** 单个模型能放进一张卡时，吞吐或冗余需求优先用独立模型副本和健康路由。同一模型一张卡装不下时，再考虑同机张量并行。跨节点拆分还需一致的镜像、权重和版本、私网高速互联、通信连通性以及目标 vLLM 版本支持的运行方式。选择 Kubernetes 时另需有 GPU 节点、兼容驱动、容器 GPU 支持与 NVIDIA device plugin 资源登记。 [vLLM 并行与扩容](https://docs.vllm.ai/en/stable/serving/parallelism_scaling/) · [Kubernetes GPU 调度](https://kubernetes.io/docs/tasks/manage-gpus/scheduling-gpus/)

当前整车助手的 Web、会话与知识库是一套单进程运行目录，进程用锁保护本地 SQLite 和后台任务。准备扩容时可先把模型推理层独立部署；若 Web 也要多副本，需要设计可共享的会话库、知识索引和文件、任务队列及唯一执行规则，共用目录无法满足现有约束。以上是实施条件，整车在目标 GPU 上的运行与集群测试均待执行。

## 私有化部署验收

交付 POC 在业务范围明确后继续。以下保留后续验收入口。

验收范围收在「涂装外观复核与工艺资料问答」。演示人可以从一张允许展示的图开始，完成上传、读图、引用工艺资料、查看原件和提交人工修订。使用隔离演示库审批一条修订，打开修订后引用核对。无依据时明确展示无法确认工艺结论。

- **模型加载与数据路径**：记录基础模型、LoRA、模型别名、适配器哈希、提示词和配置版本。在独立 POC 环境禁用外部模型通路，从网页分别跑文字和图片，检查服务端实际命中的别名。若向量仍用云服务，离线版应验证全文检索模式并标明差异。声明离线语义检索需另有本地向量端点实测及重建索引。
- **运行与恢复**：验收做一轮冷启动、并发两路混合问答、一次停机后重启、一次模型端点不可用，以及一次回退。记录端口及健康状态、冷启动时长、首字和总时延、显存峰值、错误率、检索恢复、模型失效时的提示。用固定的 10 条文字与 10 条图片请求记录分母，报告同一环境和负载。回退验收核对旧模型别名重新就绪，知识原件和修订可读取。
- **交付物**：交付版本清单和校验值、适配器与需另外取得的官方基座、已构建网页、示例配置、启动停止和回退说明、脱敏演示数据、逐题验收结果及简短演示。选一个全新环境让接收人按使用说明自行启动。内部 POC 完成后保存接收对象、日期、通过/未通过项和未覆盖边界。

## 简历项目段落

**多模态整车制造工艺 AI 助手｜涂装外观复核与工艺知识问答**

- 开发图文工艺问答与可追溯 RAG，支持源文件回查、批量入库和人工修订，覆盖涂装外观复核、工位证据和整车制造追溯。
- 建立 40 份精选资料的可复跑检索回归，固定题集中 16/16 个工艺查询首位命中、6/6 个无依据查询正确留空。针对流程图误读完成箭头方向校验和图文回归。

训练和部署验收后再补一条，填写基座、LoRA 实际改进项、私有部署环境、接收对象和验收数据。
