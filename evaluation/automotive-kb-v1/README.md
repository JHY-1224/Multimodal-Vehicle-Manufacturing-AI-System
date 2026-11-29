# 多模态整车制造工艺AI智能系统知识库接入验收

使用 5302 运行中的整车助手，基于原有百炼文字、读图及向量连接。问答用例只包含公开整车材料和自拟问题。续跑创建独立的测试会话；纠错、状态切换和图像入库使用另起的合成样例库。

## 测试范围

- [问答测试集](cases.json)覆盖资料编号精确查找、自然语言混合检索、涂装缺证、冲压、焊装、总装、Pack、VIN 追溯、PDF 原件和焊缝图读图。还核对关闭知识库后无检索引用、无受控文件时不猜膜厚、当前附件不被误报过期。
- 检查引用编号与返回的证据对应、预期来源被实际引用且下载哈希与精选清单一致。有明确来源正文要求的题，进一步验证引用片段包含技术正文。
- 隔离测试库使用自行生成的两条样例，验证重复入库、原件留存、文档修订待确认、发布后检索、撤回、恢复、云端识图、图片向量、同图匹配和带图问答引用。实际整车证据的修订状态不受测试影响。
- 正式 40 份资料当前是文字卡及带文字层的配图 PDF，PDF 图片可以打开原件核对，入库按文字层建向量。独立 PNG 的视觉解析、图像向量和以图找图通过隔离库复核，保持参考实现的同一份处理流程。

## 复跑

先用正常启动器启动整车项目。以下测试会请求原有百炼模型。结果目录是本地项目的忽略路径。

```bash
.venv/bin/python -B assistant_app/scripts/run_assistant.py

# 另开终端。输出名按实际轮次替换以保留历史。
.venv/bin/python -B evaluation/automotive-kb-v1/run_live.py reports/automotive-kb-live-new.json
.venv/bin/python -B evaluation/automotive-kb-v1/run_lifecycle.py reports/automotive-kb-isolated-new
```

`run_live.py` 可重复传入 `--case ID` 选择部分用例。隔离测试要求新输出目录，并保留其中的样例、运行库及结果 JSON。不依赖微调模型或 GPU。

## 检索回归与图片批次验收

以 40 份精选资料的已核验备份恢复至新目录。只在该隔离库创建 `processing.pause`。固定用例包含 40 个资料编号、16 个工艺问题和 6 个应该留空的问题，报告逐题保留前五结果、名次和检索降级。默认只跑全文检索。追加 `--hybrid` 可复跑百炼语义检索。追加 `--baseline` 可用同口径报告比较，分数下降或服务降级时以失败退出并保留逐题结果。

```bash
.venv/bin/python -B assistant_app/scripts/backup_knowledge.py restore /absolute/path/to/verified-backup \
  --output reports/retrieval-rerun/knowledge
touch reports/retrieval-rerun/knowledge/processing.pause
.venv/bin/python -B evaluation/automotive-kb-v1/run_retrieval.py \
  reports/retrieval-rerun reports/retrieval-rerun/result.json --hybrid
.venv/bin/python -B evaluation/automotive-kb-v1/run_image_batch.py reports/image-batch-rerun
```

图片批次用自行生成的 120 张图，模拟视觉和向量响应，走正常上传、存储、队列、原件回查及重复入库路径。加 `--live --count 6` 使用真实百炼读图及向量服务执行小批验证。导入容量、实际模型效果和检索准确性各自记录。

### 2026-11-24 本机基线与复验

- 在首轮隔离检索中，全文检索有 3/6 个无依据问题返回资料，真实混合检索有 6/6 个返回资料。主要证据是通用双字词、序列号未匹配时的同工序结果，以及低相似度向量候选。整改要求全文候选有实际词项支持，显式编号有身份依据，整车纯文本向量候选使用 0.70 相似度门槛。该门槛依据当前固定题集选取，图文向量另行验证。
- 复验结果为精确编号 40/40 首位、工艺题混合检索 16/16 首位、无依据题 6/6 留空。全文检索 15/16 首位、16/16 前五。首轮代码回归曾发现按编号查原标题时遗漏来源介绍，调整为正文优先排序并保留来源介绍后复验通过。
- 120 张合成图在模拟模型环境全部完成识读、语义索引和原件哈希复核，重放 120 条均返回原记录。百炼实测 6 张合成图全部完成，耗时 52.82 秒。该结果覆盖小批真实调用，现场批次长时间吞吐待实测。
- 人工修正确认前后、过期版本冲突、错误标签退出检索和原件完整性均通过针对性回归。助手全套 263 项通过，真实问答冒烟 3/3。运行库的 40 个原件、40 条记录、40 个修订和 80 个语义向量与备份逐项一致。
- 本机 `reports/automotive-kb-20261124-v1/` 保存基线 `hybrid-before.json`、复验 `retrieval-verified.json`、图片批次结果和问答原件。该目录内的 `before/` 保存核验后的知识库备份，`previous-index.html` 保存上一版网页入口。
