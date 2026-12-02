# 工途智答 · 整车制造工艺 AI 助手

工途智答支持整车制造和热管理问答、图片观察、对话记录以及图文知识库。公开版的文字和图片由用户配置的阿里云百炼 `kimi-k3.1-pro` 处理。在 Python 环境中完成配置即可运行，使用所需的网页文件随发布仓库提供。

## 下载并启动

在 Gitee 下载 ZIP 或克隆本仓库，在项目根目录操作。准备 Python 3.12、一个已开通相应模型的百炼工作空间，以及自己的 API Key。下列路径适用于 macOS 和 Linux。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r assistant_app/requirements.txt
mkdir -p .runtime
chmod 700 .runtime
cp -n assistant_app/configs/nev-kimi-cloud.example.env .runtime/kimi-cloud.env
chmod 600 .runtime/kimi-cloud.env
```

编辑 `.runtime/kimi-cloud.env`，把自己的 API Key 填到 `ASSISTANT_TEXT_API_KEY`。示例会将同一 Key 用于文字和图文。若工作空间要求专属地址，替换两个 `*_MODEL_BASE_URL`，并在 `ASSISTANT_MODEL_HOSTS` 中填写对应主机名。模型别名使用 `kimi-k3.1-pro`。不同地域的接入地址以工作空间与官方文档为准。 [阿里云百炼 Kimi 接口](https://help.aliyun.com/zh/model-studio/kimi-api)

```bash
.venv/bin/python -B assistant_app/scripts/run_assistant.py --env-file .runtime/kimi-cloud.env
```

打开 [工途智答](http://127.0.0.1:5302/) 或 [知识库](http://127.0.0.1:5302/knowledge)。在启动终端按 `Ctrl+C` 停止。再次运行同一命令会复用该实例的数据目录。若已用其他入口占用 5302，关闭自己启动的旧入口，或同时调整配置中的端口和浏览器 Origin。

## 日常使用

- 新建对话后可直接提问，也可上传 JPEG、PNG 或 WebP，再说明需要核对的部件、位置、文字或读数。图文回答先提取图片证据，再用文字生成结论。
- 知识库支持导入有权使用的资料，保留来源、人工核对和修订。检索默认使用本机已有的全文和外观索引。本实例中的图片与用户提问会由配置的 Kimi 端点处理，导入和上传前按所在组织的要求确认资料使用权限。
- 示例启动创建独立本机目录。只有这台电脑可以直接访问回环地址。需要多人或公网接入时，按项目部署文档配置身份网关、HTTPS 和独立数据存储。

## 排查启动和推理

- 用 `/health/live` 检查网页进程，用 `/health/ready` 和 `/api/assistant/status` 检查模型及通道状态。两路模型名称都应是 `kimi-k3.1-pro`。
- 健康检查使用简短合成提示验证实际 Kimi 接线，成功结果缓存 15 分钟。用户提问与上传的资料按正常应用调用处理。
- 若健康检查失败，检查工作空间的地域、API Key、模型权限和额度，以及 `ASSISTANT_MODEL_HOSTS` 与配置端点是否一致。图片或文字请求报错时，保留状态码和请求 ID，处理后重新提交。
- 仓库中的冻结开发评测成绩对应内部已训练 Qwen 版本。公开版使用所在工作空间的 Kimi，效果以该环境的业务验证为准。

[功能与项目组成](NEV_PROJECT_MANUAL.md) · [许可证](../LICENSE) · [数据许可](../DATA_LICENSE.md)
