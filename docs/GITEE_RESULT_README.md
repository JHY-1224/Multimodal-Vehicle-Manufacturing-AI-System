# 涂镀智溯 · 微调后可运行交付版

这是已经完成微调的化妆品包材工艺文字与读图助手。**本仓库直接包含文字/视觉LoRA参数分片、1099份预置知识资料、已构建网页和统一启动程序；不需要再训练、微调或另找参数附件。**

## 1. 获取项目并启动

适用于已有正常 NVIDIA 驱动的 Linux x86_64 云服务器。基础镜像建议选 Python 3.12；先用下面的检测命令确认环境，再安装。安装脚本不会更新整机系统或替换驱动。

```bash
mkdir -p /root/autodl-tmp/code
cd /root/autodl-tmp/code
git clone https://gitee.com/jhy1224520/Cosmetics-Spray-Manufacturing-AI-System-finetuned.git
cd Cosmetics-Spray-Manufacturing-AI-System-finetuned

# 只检测，不安装、不启动
python3 scripts/setup_finetuned.py --check

# 下载依赖与模型、校验并恢复现成产物，随后启动
sh install.sh
# 等价写法：python3 scripts/setup_finetuned.py
```

上述 `/root/autodl-tmp/code` 是 AutoDL 数据盘示例；其他服务器换成自己的数据盘目录。网页“克隆/下载 → 下载ZIP”同样包含 LoRA 分片、预学习知识包和网页成品。

脚本顺序执行以下步骤：

1. 检测操作系统、Python、GPU、驱动、显存及数据盘可用空间。
2. 创建独立工具、推理、Web和模型下载环境。默认从阿里云 HTTPS PyPI 镜像安装；版本保持项目锁定值。缺少编译工具时，root + apt 环境只安装 `build-essential` 和 `cmake`。
3. 按原锁选择当前 Python/平台对应的 wheel；大包分段续传并核对原 SHA256。保留成功缓存和部分下载，失败时给出具体错误，重复运行可以继续。
4. 从官方 ModelScope 下载冻结版本的两个基座，逐个文件验证 SHA256，总计约36.9GB。
5. 还原随仓库交付的文字/视觉 LoRA。首次启动离线恢复1099份原图、已学内容及索引；已有知识库保持原样。
6. 检查实际 CUDA 运算、两个 LoRA 的身份和真实生成，全部通过后启动网页与知识库。

客户运行使用随仓库交付的已训练 LoRA 和已构建网页。统一启动入口负责校验和恢复。网页成品已包含。`libcurl4-gnutls-dev` 不是本冻结推理栈的必需项；不要照训练教程执行整机 `apt upgrade` 或随意升级核心库。

默认依赖镜像为[阿里云 PyPI](https://developer.aliyun.com/mirror/pypi)；可用 `--mirror tuna` 选择清华，或 `--mirror pypi` 使用官方 PyPI，均保留冻结版本与哈希。PyPI镜像与模型源各自独立。模型使用官方[Qwen3.5-9B](https://modelscope.cn/models/Qwen/Qwen3.5-9B)和[Qwen3-VL-8B-Instruct](https://modelscope.cn/models/Qwen/Qwen3-VL-8B-Instruct)。

AutoDL 默认把基座放到 `/root/autodl-tmp/models`，把环境、下载缓存与安装记录放到 `/root/autodl-tmp/.cosmetics-install`。其他服务器默认放到项目下的 `models/` 与 `.cosmetics-install/`。可显式指定数据盘：

```bash
python3 scripts/setup_finetuned.py \
  --state-dir /data/cosmetics-install \
  --model-root /data/qwen-models \
  --runtime-dir /data/cosmetics-runtime
```

三个目录分别保存安装环境/缓存、官方基座、业务知识和聊天数据。原始 LoRA 分片仍位于项目 `pretrained/`。仅准备而暂不启动可加 `--prepare-only`。非root或不允许安装系统包时加 `--no-system-packages`，缺工具会给出明确安装提示。

## 2. 根据检测结果选择环境

先执行这些只读命令；不需要凭显卡型号猜测应该装哪版库：

```bash
uname -m
python3 --version
nvidia-smi
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv
free -h
df -h . /root/autodl-tmp  # 非AutoDL改成实际数据盘路径
python3 scripts/setup_finetuned.py --check
```

| 检测项 | 本交付的配置与处理方式 |
|---|---|
| 系统与架构 | Linux x86_64；Mac用于开发，不运行这套CUDA服务。 |
| Python | 推荐3.12；脚本允许3.12/3.13，本轮实测3.12.3。版本不符时选择对应云平台基础镜像或另装独立Python，不覆盖系统Python。 |
| NVIDIA驱动 | 冻结依赖使用CUDA13运行库，需要R580或更新的兼容驱动。过旧时更换基础镜像或由服务器管理员配置驱动，不能只靠pip修复。 |
| 显存 | 默认配置以单卡约48GiB为实测依据。显卡名称只是参考，以实际显存为准；更小显存需要调整上下文/份额并实测，不自动改模型或降低为未微调基座。 |
| 主机内存与磁盘 | 建议至少64GB内存、首次安装至少80GiB空闲数据盘；基座约37GB，另需运行库、缓存、LoRA运行副本。每天新增1GB及备份须另留空间。 |
| 必要系统工具 | 工作正常的驱动、Python venv/SSL/lzma、gcc/g++、cmake。脚本可在root+apt环境安装缺失的编译工具；不执行整机升级。 |

推理组合固定为 **vLLM0.22.1 / PyTorch2.11.0 / Transformers4.57.6 / bitsandbytes0.49.2**；完整依赖以 `day2/5-service/uv.lock` 为准。Web使用 `assistant_app/requirements.txt`，与GPU环境隔离。用户示例中的 huggingface-hub、ModelScope、Unsloth 旧版本不能替代这份推理锁。安装工具固定uv0.13.6、ModelScope1.40.2；它们放在独立工具环境，不改变训练产物。

`nvidia-smi` 显示的 CUDA Version 表示驱动兼容能力，不等于已经安装该版开发工具包。PyTorch锁定wheel自带所需CUDA运行库，通常不必另装完整Toolkit；最终以脚本的真实CUDA运算和模型启动为准。参考[NVIDIA兼容说明](https://docs.nvidia.com/deploy/cuda-compatibility/minor-version-compatibility.html)。本轮环境：RTX4090、49140MiB、驱动580.105.08、CUDA runtime13.0；不能将此写成所有GPU的现场验证。

下载或安装失败时保存报错，修正原因后重跑同一命令。不要删除已下载模型或清空缓存。已存在但哈希不符的文件会保留并报错；包版本变更时使用新的安装目录，不覆盖旧环境。安装记录在 `state-dir` 下的 `dependency-audit.json`、`environment-ready.json`、`launch-command.json`，服务日志在运行目录的 `runs/`。

## 3. 打开、停止与再次启动

看到“服务已启动”后访问 **http://127.0.0.1:5001**，知识库在 **http://127.0.0.1:5001/knowledge**。Cursor Remote SSH 可在 Ports 中转发远端5001到本机5001；也可从自己电脑执行：

```bash
ssh -p SSH端口 -L 5001:127.0.0.1:5001 用户名@服务器
```

默认模型端口5101/5102和网页5001仅监听服务器回环地址。正式网络入口按已有认证网关/HTTPS方案接入。免费知识库免登录，不应直接公开到互联网。

前台运行时 Ctrl+C 正常停止本次启动的服务。后台长期运行可使用云平台已有的终端会话管理工具。脚本遇端口占用会停止本次启动，不结束其他进程。

再次运行相同安装命令会复用已校验下载和环境。只想启动、不进行安装检测时，可读取 `state-dir/launch-command.json` 中的 `argv`；例如AutoDL默认目录：

```bash
/root/autodl-tmp/.cosmetics-install/envs/web/bin/python scripts/run_finetuned_service.py \
  --model-root /root/autodl-tmp/models \
  --inference-python /root/autodl-tmp/.cosmetics-install/envs/inference/bin/python \
  --web-python /root/autodl-tmp/.cosmetics-install/envs/web/bin/python
```

若首次使用了自定义运行目录，重启也必须带同一个 `--runtime-dir`，才能继续使用每日新增知识与修订。无需 `npm run dev` 或另开数据库。运行数据与日志不得加入公开仓库。

默认9B BF16 + 8B4bit，上下文8192，显存比例文字0.55、视觉0.35。可通过 `--text-memory`、`--vision-memory`、`--context` 调整，比例合计不超过0.9；调整需要保留启动和实际问答验证结果。

本交付运行轻量AI助手和图文知识库。阿里云备用、飞书、工业业务平台属于可选集成，企业数据库与凭据不随公开项目分发；这些不会因安装助手而自动接通。代码MIT、模型/参数Apache-2.0，第三方图片权利另行保留。

## 4. 每日新增图片与人工纠错

打开 `/knowledge`，选择多个图片或文件夹，点击“一键导入”。后台保存原件并使用本地已微调视觉模型增量识读，完成后在助手中选择对应知识库即可检索引用。支持JPG、PNG、WebP、BMP、TIFF、GIF、AVIF；文档支持有文字层的PDF、DOCX和UTF-8文字。扫描PDF须先导出图片。无需阿里云Key，也不会每天重新训练LoRA。

对错误内容，从回答引用点击“查看原件／提交纠错”，或在知识库打开“查看与审核”：

1. 填写正确内容和修改原因，提交新修订。
2. 人工核对后点击“确认内容并发布”。待审修订不会进入回答依据。
3. 发布后数据库的生效知识与检索索引切换到新版本，旧修订留作审计，原始图片保持原样；后续问答采用当前版本。

在聊天中只说“你错了”不会自动改库，必须完成上述确认。系统保证修订版本的生效与引用规则；不能承诺模型在任意问法下永不犯错，应结合来源引用核对。免登录版记录操作过程，不把它当成已核验人员身份或双人独立审核。

默认单文件64MiB、原件配额100GiB、每天2000次图片区域推理；一张大图可能拆成多个区域，100张不等于100次调用。处理失败或超时的条目会明确保留待核对状态，不会自动反复重试，也不会被标成学习成功。可在确认原因后明确续接，或不采用该资料。

每天约1GB，仅30天原图就约30GB，还需预览、数据库、模型缓存及独立备份空间。磁盘与原件配额分别计算；达到配额不会自动删除旧图。上线前按实际图片大小、区域数、同时聊天量测量吞吐并安排容量。此次云端验证包含真实增量识读及纠错生效测试，未将小样本写成“每日100张／1GB完整长期压力测试”。容量与备份配置见 [知识库说明](KNOWLEDGE_BASE.md)。

## 5. 随仓库提供的预学习知识

预学习包位于 `knowledge/preloaded-1100/`，目录名为兼容既有启动器保留。**当前包实际包含1099份原图、来源介绍/标签，1098份已学资料、5457个已有向量、2237个预览及6490个全文片段。** 2026-11-02按维护要求排除一份资料并同步清理关联索引。保留的另1张GIF此前受到云端内容检查拒绝，保持未完成、未发布状态，不自动重发。

一键启动会在新数据目录校验并离线恢复上述内容，重建预览和全文索引，不重新识读、不训练、不调用云端模型。已有知识库不会被预置包覆盖。1100份旧包的历史验收记录不等于当前1099份包的数量；以随包manifest和当前版本验收为准。

来源介绍和模型观察未经人工确认，不能作为直接质量放行依据。第三方图片的原始来源和权利记录保留，项目所有者已确认公开分发授权；图片不自动改授为代码的MIT许可证。包内不包含真实账号、会话、预算、审计或用户查询缓存。

全文、编号、图片观察和外观检索可直接使用。已有向量保存在库中，但新的图文语义查询还需私下配置与索引一致的阿里云 `qwen3-vl-embedding`：256维、256文字段、128图像区域、`include_regions=true`。此项为可选功能，不会自动启用或外发。详见 [知识库说明](KNOWLEDGE_BASE.md)。

需要手动恢复到另一个新目录时，可使用已安装的Web环境Python：

```bash
/root/autodl-tmp/.cosmetics-install/envs/web/bin/python assistant_app/scripts/restore_knowledge_release.py \
  --bundle-dir knowledge/preloaded-1100 \
  --output /absolute/new-data/knowledge
```

目标必须是新目录；恢复失败时保留证据并停止，不清空旧库。需Python3.12标准库lzma和固定Pillow12.3.0；预览像素不一致会明确拒绝，不能跳过校验。
