# 多模态整车制造工艺AI智能系统

「工途智答」是本项目的前端简称。本项目是涂镀智溯多模态工艺助手的独立整车制造版。沿用原聊天页面、对话历史、图片上传、模型选择、回答引用和图文知识库管理。工艺问答覆盖冲压、焊装、涂装、电池包集成、电驱、总装及下线检查。涂装外观检验作为首个问答示例。

## 当前封板版本

`nev-sealed-20261202` 配对官方 Qwen3.5-9B、文字 LoRA 和 13 张工程知识卡，以及官方 Qwen3-VL-8B-Instruct 和图文 LoRA。冻结开发评测为 **文字 139/140**、**图文 165/168**。启动、停机、逐题证据、失败边界、训练复盘和归档位置见 [双模型封板与工程复盘](docs/NEV_SEALED_ACCEPTANCE_20261202.md)。

[整车开发手册](docs/NEV_PROJECT_MANUAL.md) · [源码与接口索引](docs/NEV_SOURCE_INDEX.md) · [Mac、GitHub、AutoDL 和 Gitee 的分工](docs/SOURCE_AND_RELEASE_WORKFLOW.md) · [公开云端版使用手册](docs/NEV_GITEE_CLOUD_GUIDE.md)

## 开发数据与历史大模型配置

整车知识库的 40 个条目提供公开来源索引。生产使用者在自己的实例中导入获授权的资料。卡片正文、PDF、业务数据库和运行凭据保存在私有环境。[40 条来源链接](data/automotive/source-links.json) · [入库工具](scripts/automotive_curation/import_knowledge.py)

视觉训练开发集包含 76 张 CoatingDet 风电塔筒涂层实拍裁剪和 16 张原创工位单据图。图像级标签、裁剪坐标、中文观察与署名随样本提供。整车现场复检准确率仍待独立实拍验收。[92 条图文样本](data/automotive/curation-20261128-v3/gpu-inputs/vision) · [数据许可](DATA_LICENSE.md)

历史大模型实验使用 Qwen3.8-27B 和 Qwen3-VL-32B-Instruct。下载器按文件锁定官方版本并校验 SHA-256。GPU 加载时使用 bitsandbytes NF4，保留磁盘上的官方权重。两套模型可在单卡上分时验证。[历史模型实验](docs/NEV_27B_32B_FINETUNING_LOG.md)

```bash
python day1/0-download-model/1-download.py --model Qwen3.8-27B Qwen3-VL-32B-Instruct --model-root /srv/nev/models/base
```

在已准备好的 NVIDIA 量化环境中运行以下命令。每次只加载一个模型。工具用算术题验证 27B，用本地生成的纯色图片验证 32B 的视觉输入，并为通过验证的基座保存 NF4 权重和结果记录。

```bash
mkdir -p /srv/nev/checks
for model in Qwen3.8-27B Qwen3-VL-32B-Instruct; do
  python scripts/check_nev_4bit.py "/srv/nev/models/base/$model" \
    --save-dir "/srv/nev/models/nf4/$model" --report "/srv/nev/checks/$model.json" || break
done
```

新环境使用本地模型时，从大模型配置示例复制一份私有配置，填写实际模型路径。项目的文字和视觉服务分别使用回环端口 5101、5102，网页使用 5302。模型服务与网页各自在对应的 Python 环境中启动。[27B 与 32B 配置示例](assistant_app/configs/nev-27b-32b.example.env) · [模型服务启动入口](assistant_app/scripts/launch_model.py) · [网页启动入口](assistant_app/scripts/run_assistant.py)

## 后续产品方向

- **多模态是项目的长期定位。** 助手以文字和图片开展整车工艺问答，后续接入产线现有的工业视觉检测系统，例如使用 OpenCV 的检测程序，由检测系统直接把每天数十到上百张图片送入助手，并可关联已有的检测结果。
- **助手能力按阶段扩充。** 逐步加入检测结果解读与决策提示、带引用的知识问答、检验与工艺追溯、历史记忆管理、图片和记录筛选，以及工艺与质量改进建议。
- **继续扩展输入和业务接口。** 音频、ERP 等后续按实际需求逐步接入，也可结合微调阶段安排相关能力和评测。

## 历史 Mac 云端接线入口

在已准备好的 Mac 上双击 [启动工艺助手.command](assistant_app/启动工艺助手.command)，或在项目根目录运行：

```bash
.venv/bin/python -B assistant_app/scripts/run_assistant.py
```

在浏览器打开 [整车制造问答](http://127.0.0.1:5302/)，用 `Ctrl+C` 或 [停止工艺助手.command](assistant_app/停止工艺助手.command) 停止。两套应用的浏览器 Cookie、运行目录、会话和知识文件彼此独立。

本机也可使用自己的局域网 IPv4 和 5302 访问。在 `.runtime/local-browser-ip.txt` 写入本机当前私有 IPv4 后重启助手。启动日志会显示对应的网址。这一入口只接受运行助手的这台 Mac 发出的连接。网络变更后更新文件并重启，清空文件可恢复默认回环监听。

该入口复用原有百炼配置，和封板 SSH 转发共用本机端口 5302，启用时任选一个入口。原整车制造图文知识库保存在 Mac 本机运行目录，已有 40 份整车工艺资料，保留全文和外观检索。封板版本的判分云模型使用 `kimi-k3.1-pro`，封板网页的问答使用两套已训练权重。

## 新环境准备

使用 Python 3.12 和支持本项目锁文件的 Node.js、pnpm：

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r assistant_app/requirements.txt
pnpm --dir assistant_app/frontend install --frozen-lockfile
pnpm --dir assistant_app/frontend build
.venv/bin/python -B assistant_app/scripts/run_assistant.py --aliyun-env /absolute/path/to/assistant.env
```

`--aliyun-env` 读取文字、视觉和知识库所需的百炼配置。连接地址固定为百炼 HTTPS 接口。源配置明确开启知识库云端处理时，检索命中的片段和需处理的资料会经已配置的百炼连接处理。本机运行目录为 `.runtime/assistant/`。本机使用的 `.runtime/aliyun-source.txt` 只记录原配置文件的位置。

## 开发参考

- [原项目优化复盘与整车复用手册](docs/COSMETICS_OPTIMIZATION_PLAYBOOK.md)记录历次问题、修复、验收结果和整车复跑方式。
- [整车 LoRA 与私有化部署 POC](docs/NEV_LORA_POC_RUNBOOK.md)提供训练冒烟、基座与 LoRA 对照评测和部署验收步骤。
- 继承自参考项目 Git 提交 `01ed5d92afd1ebd642b48aa7c2c29ff8869c6c0c`。原 CSS、模型选择组件和前端依赖锁保留原字节。
- 当前整车提示词为 `assistant_app/configs/policies/nev-text-v5.txt` 和 `nev-vision-v4.txt`。已登记的百炼选项共用这套提示词，聊天读图和知识库识读使用同一份视觉提示词。直接询问单张流程图的连线时，后端对可核验的蓝框与成组绿色箭头识别节点和箭头方向，视觉模型读取节点名称。其他图式沿用常规视觉问答。
- `assistant_app/scripts/import_labeled_images.py` 使用资料清单原有的分类编号和名称。后续批量导入可沿用 `总清单.jsonl` 格式，同来源包续传时使用相同的 `--dataset-id`。
- [知识库测试集与复跑方式](evaluation/automotive-kb-v1/README.md)覆盖引用、图文检索、缺证提示和修订审核。`quality/` 和根目录 `frontend/` 是原项目另行启动的工业质检平台。根目录 `install.sh`、原训练脚本和历史知识包用于复现原包材交付。
