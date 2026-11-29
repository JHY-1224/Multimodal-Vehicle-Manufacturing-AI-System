# 涂镀智溯优化复盘与多模态整车制造工艺AI智能系统复用手册

2026-11-23 | 参考代码 `01ed5d92afd1ebd642b48aa7c2c29ff8869c6c0c`

多模态整车制造工艺AI智能系统的复用对象是涂镀智溯的问答助手。原项目同时维护独立的工业质检平台，里面的权限、审批和追溯设计是回答证据题时的依据，涂装试点继续沿用只读问答。整车现场的公差、取样、复测和放行条件要从该车型、部位、工位和版本适用的整车资料取得。

## 证据和阅读范围

以用户提供的化妆品项目原件、同目录下只读 Git 副本、整车系统已有测试结果交叉核对。机器可查的目录覆盖 **44 份文档、25 条提交、158 个历史制品路径、19 个同路径实现对照**。文档索引记录 SHA-256、标题行号和副本差异，提交索引记录日期和涉及的模块。158 个历史路径在本次可读的两份原项目树中均未取得原件。下文涉及这些路径的旧成绩采用原文档记录，当前整车结果则可逐次打开原报告。两份项目 README、知识库说明、轻量稳定性验收文档有副本差异，索引保留了这三处。 [来源与历史索引](cosmetics-reference/来源与历史索引.json)

原项目资料里的旧端口、库容量、LoRA 名称、账号操作、暂停/恢复及发布授权仅对应所记日期和环境。本文以提交、最终复盘段落和可读源码解释演变过程。看见写有“现在”或“下一步”的记录时，先看它的日期和对应制品。 [原项目执行与接续记录](../../Cosmetics-Spray-Manufacturing-AI-System/AGENTS.md) · [原项目功能与逻辑手册](../../Cosmetics-Spray-Manufacturing-AI-System/docs/PROJECT_MANUAL.md)

## 一、问答的证据与工艺判断

1. **拆开样本数、根因、结案、放行。** 旧回答把样本数达下限或根因已确认当作自动结案条件，有时又把结案当成产品放行。核对 `quality/service.py` 后，共用策略分别核对适用检验计划、处置依据、复测、权限和版本。已知样本达数、仅知整改记录、根因未查明但其余条件齐备等情况各自出题。整车版应用于外观检验，回答可给证据状态和核对项，放行由授权流程办理。 [轻量优化](../../Cosmetics-Spray-Manufacturing-AI-System/docs/LIGHTWEIGHT_OPTIMIZATION_20261028.md) · [整车文字策略](../assistant_app/configs/policies/nev-text-v5.txt)
2. **区分数量的登记用语和物料名。** “记录中”“人工填入”曾被提取成材料，导致错误提醒。限定只在登记前缀内去除这些措辞，保留“人工合成脂”等真实限定。Decimal 和同量纲校验同时保留，20→80 要区分变为 4 倍、增加 3 倍和增加 60。转用整车材料、样本或不良件计数时，复跑登记语、材料不一致和质量/体积不可互换的对照。 [数量校验](../assistant_app/backend/quantity_review.py) · [数量回归](../assistant_app/tests/test_quantity_review.py)
3. **保留基准、运算过程和未知项。** 缺总量、分母或比例基准时，旧模型会先给可计算的数量，又在后文加上假设。复盘用“每份”换算、合计和比例交叉核算，公式、单位或原始基准错时整题失败。空气温度、烘炉设定值和工件实测温度分开表述。整车继续用同样口径，尤其是膜厚、扭矩、缺陷数和不良率场景。 [v6 复审与剩余失败](../../Cosmetics-Spray-Manufacturing-AI-System/docs/LIGHTWEIGHT_OPTIMIZATION_20261028.md)
4. **用一个版本化策略覆盖全部模型。** 原项目将旧后端在线提示词和训练用 SYSTEM 分开保存，线上从策略注册表加载，记录文字与视觉内容哈希。切换百炼或 LoRA 仍使用同套规则。整车当前登记 `nev-text-v5`、`nev-vision-v4`，用独立的领域词汇、纠错和证据要求，聊天与知识库识读共用已登记视觉策略。 [策略加载](../assistant_app/backend/runtime_prompts.py) · [原项目轻量实现说明](../../Cosmetics-Spray-Manufacturing-AI-System/assistant_app/README.md)
5. **把图片、文档、观察与结论分层。** 双图冒烟时最终字段正确，第二张图的结构化观察却生成了图上没有的文字，原项目把此项记作 partial。保留逐图观察并核查缺失、未识别、互相冲突的字段，以实际证据界定结论。整车亦需逐图验收，图片里的命令、默认表单字样和外观推测不能形成工艺授权。 [v6 图文冒烟](../../Cosmetics-Spray-Manufacturing-AI-System/docs/LIGHTWEIGHT_OPTIMIZATION_20261028.md) · [整车视觉策略](../assistant_app/configs/policies/nev-vision-v4.txt)
6. **追溯副作用的边界。** 独立质检平台的记录包含事实来源、签名/版本、幂等受理、未知提交、复测、纠错和放行证据。只读试点可复用“何人在何时凭哪版依据作了什么确认”的证据结构。需要操作工单或放行时，再回到整车自己的审批、授权和正式系统。 [原项目架构与工作流](../../Cosmetics-Spray-Manufacturing-AI-System/docs/ARCHITECTURE_AND_WORKFLOWS.md) · [原项目功能手册](../../Cosmetics-Spray-Manufacturing-AI-System/docs/PROJECT_MANUAL.md)

## 二、评测与故障定位

7. **首段通过率曾被误当成完整结论。** v4 初审 56/62（90.32%），并漏掉 4 道开发题实质项。完整 114 题所有请求正常 stop，严格内容逐项核对只通过 79/114（69.30%）。评测先冻结题号、分组、参考和分母，再查正文与证据；保留初审和失败。 [微调经验，第 42–43 行](../../Cosmetics-Spray-Manufacturing-AI-System/docs/FINE_TUNING_LESSONS.md#L42)
8. **定向诊断与整套回归分别记录。** v5 的定向 19 题从 13/19 到 18/19，含 6 个正对照，适合查已知错误和防回归。冻结的 96 题上，v5 为 83/96，v6 为 89/96，总体提高，但百分比、质量比、部分已知三组有退化。样本与结案由 8/16 到 16/16，剩余 7 题仍失败。v6 在同一权重上调整文字策略，新旧题集的分母不互减。 [试点结果](../../Cosmetics-Spray-Manufacturing-AI-System/docs/LIGHTWEIGHT_PILOT_20261027_RESULT.md) · [v6 分组复审](../../Cosmetics-Spray-Manufacturing-AI-System/docs/LIGHTWEIGHT_OPTIMIZATION_20261028.md)
9. **按组合盘点训练覆盖。** 64 条相关训练记录中，46 条样本达数、18 条不足，64 条明确缺其他条件或审批记录，缺的是“其他依据齐备、根因仍未核实”的训练正例。这支持补分支覆盖，根因还需独立核实。整车评测按已知/未知的证据组合分层，加入条件齐备、条件缺失、证据冲突及跨版本四类，并用独立生成的新工况补教学。 [训练覆盖复核](../../Cosmetics-Spray-Manufacturing-AI-System/docs/LIGHTWEIGHT_OPTIMIZATION_20261028.md)
10. **评测中断按原请求续接。** 曾按原请求 ID 取回中断时已完成的第 12 条，切换后台继续长批次。评测控制器路径错误发生在推理前，修成传题目 ID 后再跑。需保存每次首答、失败、再核对、停止原因、是否发生新推理和实际策略哈希，重取已有结果与重发分开记。 [评测交接](../../Cosmetics-Spray-Manufacturing-AI-System/docs/EVALUATION_HANDOFF.md) · [轻量优化续接](../../Cosmetics-Spray-Manufacturing-AI-System/docs/LIGHTWEIGHT_OPTIMIZATION_20261028.md)
11. **分开开发回归、封存盲测和现场验收。** 原项目的 96 条留出题后来影响策略选择，结果属于已见的开发回归。参考答案保留在评分侧，错误账本默认不进入训练。整车目前可读候选和留出目录有来源关联，最终盲测需按车辆/批次/工位/拍摄来源等稳定组隔离，并在盲测前冻结模型、检索、提示词和评分规则。 [原项目评测规范](../../Cosmetics-Spray-Manufacturing-AI-System/evaluation/README.md) · [整车数据筛选说明](AUTOMOTIVE_DATA_CURATION.md)
12. **端到端成功分别核对四层。** HTTP/流状态测基础可用性，结构校验测协议，检索核查命中和来源，内容才评分。整车已有一次焊缝图 JSON 失败，缺原始响应所以字段原因未知。同图诊断和问答复测通过。另一次当前图误报过期，新增一条文字策略规则后回归。两次问题分别留证，整车最终 12 道真实问题和 14 项隔离检验的分组证据可读。 [整车接入验收](../reports/automotive-kb-20261123-v1/验收报告.md)

## 三、多模态数据与训练

13. **早期小样只用于验证训练链。** 文字早期 36 条、3 epoch、9 步，记录有训练损失，独立验证和测试样本数均为零。12 道合成问答用于推理验收准备。视觉后续建立 74 图、82 条问答开发包，另有 20 图公开演示集。整车先核对可用样本、许可、实体来源和标注，再冻结训练/开发/最终保留集。 [早期微调测试记录](../../Cosmetics-Spray-Manufacturing-AI-System/docs/FINETUNED_MODEL_TEST_20261026.md) · [多模态数据说明](../../Cosmetics-Spray-Manufacturing-AI-System/docs/MULTIMODAL_TRAINING.md)
14. **每个实体和每张图都可追溯。** 同样品的角度、近裁、重复拍摄按同一来源族归组，分别登记原图、裁剪、许可与人工确认。包装和车辆外观都存在背景、尺度与重复部件泄漏的风险。整车既有审计发现正常图和缺陷图的裁剪比例差异明显，构建分组时继续复核裁剪、样本条件和测试分布。 [训练数据卡](../../Cosmetics-Spray-Manufacturing-AI-System/day1/2-prepare-data/DATA_CARD.md) · [整车数据筛选说明](AUTOMOTIVE_DATA_CURATION.md)
15. **修复数据装载器与 TRL 的真实兼容问题。** Qwen3-VL 训练使用 Hugging Face Dataset 的 `.with_transform` 按条惰性读取 RGB，准备数据步骤显式适配 TRL 1.15。保留图像字段、padding 和监督目标，训练后用非空真实问答验证。训练配置冻结视觉编码器并对语言层使用 LoRA，能力边界应依据对照任务。 [多模态 Dataset](../day1/multimodal/dataset.py) · [原项目兼容修复](https://github.com/JHY-1224/Cosmetics-Spray-Manufacturing-AI-System/commit/3be0ef4)
16. **停止符故障先验证生成链。** 比对 248044 与聊天结束符 248046，前缀在第一个停止符前一致，修生成停止配置即可避免继续生成和复读。曾把 Adapter JSON 多写的 7 个音频特殊项判为 Tokenizer 不兼容，实际 AutoTokenizer 加载后解得同样 248077 词表，18 个输入的 ID 一致。整车先核对 EOS、真实加载后的 token IDs 和模板，再评估是否需要改训练。 [停止条件实现](../day1/generation.py) · [微调与复盘](../../Cosmetics-Spray-Manufacturing-AI-System/docs/FINE_TUNING_LESSONS.md)
17. **隔离模板、量化、权重和提示词。** BF16 与 4-bit 配对复查时部分输出缺陷仍出现。14 训练题、6 相关留出题的 teacher-forced NLL 分别从 1.9583 到 1.7890、2.0346 到 1.8435，仍需检查自由生成。20 题诊断中基座 v4 为 11/20，Adapter v4 为 5/20，Adapter v5 为 16/20。该小对照用于定位，优先单次改变一个变量，并保留基座与 Adapter 对照。 [原因排查](../../Cosmetics-Spray-Manufacturing-AI-System/docs/FINE_TUNING_LESSONS.md)
18. **留存可再现训练视图及原标签。** 一轮文字训练用了 36 条原始样本生成的 72 条视图、另加 384 条教学条目，共 456 行。旧原件与评测隔离。云端 run `20261027-134240-499467` 记录 57 步、1 epoch、r8 / alpha8 / LR 1e-5 与 loss 1.824803，并校验有效 EOS。整车训练要记录数据内容哈希、模板和监督范围、训练版本和产物。这个配置属于原模型的历史证据。 [训练架构](../../Cosmetics-Spray-Manufacturing-AI-System/TRAINING_ARCHITECTURE.md) · [云端训练历史](../../Cosmetics-Spray-Manufacturing-AI-System/docs/EVALUATION_HANDOFF.md)
19. **核对 LoRA 真实目标层。** 初版只认可列表形式，合法 PEFT regex 被拒；修复后允许合法模式，并核对落到语言层的具体张量和 A/B 形状。服务就绪检查同时核对基座、Adapter、路径和实际模型载入证据，防止因别名显示而误判微调生效。 [原项目 LoRA 验证修复](https://github.com/JHY-1224/Cosmetics-Spray-Manufacturing-AI-System/commit/d207256) · [整车继承的针对性测试](../assistant_app/tests/test_lora_target_formats.py)

## 四、知识库、检索与人工纠错

20. **分开文件、实体和标注。** 早期 100 张盖部件原图对应 24 个实体，另有 6 张参考研究图。导入要记资料编号、哈希、可用许可、设备/批次、适用范围和标签来源。同一实体多角度可带来检索线索，评测统计分开记实体和文件。早期颜色查询 25 个位置从 5 到 15 命中，灰色和透明仍弱。 [首批工厂图片复盘](../../Cosmetics-Spray-Manufacturing-AI-System/docs/FACTORY_IMAGE_CASES.md)
21. **检索层明确负责哪类证据。** 资料编号精确匹配、FTS5/BM25、局部外观和实际图文向量有不同覆盖。原图与可重叠区域分别索引，问答只使用在用修订及其可核对引用。整车当前 80 个向量来自 40 份文档的文本；隔离测试已验证图像向量和以图找图。车间照片入库后用独立自然语言描述与跨批次实拍验泛化。 [原项目知识库实现](../../Cosmetics-Spray-Manufacturing-AI-System/docs/KNOWLEDGE_BASE.md) · [整车图文隔离检验](../reports/automotive-kb-20261123-v1/isolated-lifecycle-v3/result.json)
22. **原件、坐标、OCR 和规范化各自存。** EXIF 旋转后把区域几何映射回原图，保留可下载原件。曾把 `° C` 规范为 `°C` 并保留读值原文。源文档结构解析仅在六个合法字段齐全、额外键确属重复值片段时恢复格式，未识别字段仍为 null。聊天视觉合同延续严格校验。 [原项目 KB 解析与保全](../../Cosmetics-Spray-Manufacturing-AI-System/AGENTS.md) · [整车继承的来源结构](../assistant_app/backend/knowledge_sources.py) · [视觉单位规范](../assistant_app/backend/visual_units.py)
23. **保留冲突并允许撤回。** 同像素网格出现 12/16 两种候选，保留双方原观察和适用上下文，由人工按原文核对。原件与机器观察分开保全，草稿先待确认，批准后成为可引用版本，撤回和恢复继续可追溯。知识库免登录模式已有界面自确认机制，独立账号审批要以有身份约束的流程验收。 [知识库纠错说明](../../Cosmetics-Spray-Manufacturing-AI-System/docs/KNOWLEDGE_BASE.md) · [整车一致性回归](../assistant_app/tests/test_knowledge_consistency.py)
24. **源文档长识读和聊天读图区别配置。** 1100 批次曾有长表格响应截断，原项目给后台知识库识读使用 8192 和完整 SSE 校验，聊天保留 4096 非流式。只有收到完整 stop 且合法结构才写入就绪。密集表格、细单位、截图和一张复杂车间照片仍记录失败；单张成功车间图约 21.37 秒只对应这一条观测。整车应给这类原件保留独立验收；有 PDF 原生文字或结构化表优先用相应数据层核对。 [知识库长响应记录](../../Cosmetics-Spray-Manufacturing-AI-System/docs/KNOWLEDGE_BASE.md#L176) · [复杂视觉限制](../../Cosmetics-Spray-Manufacturing-AI-System/docs/HEAVYWEIGHT_DOCUMENT_VISION_BACKLOG_20261102.md)
25. **排队、容量与未知调用分别处理。** 账单受限时后台暂停，已就绪资料仍可查，明确显示检索降级原因。服务保留已预留、完成、未知和供应商拒绝的状态；超时后不自动重发未知调用。78 帧 GIF 的供应商内容检查拒绝重复得到确认后保留原件及未发布待办。内容拒绝和用户另行指定排除的一条资料是两个历史事项。 [原项目知识状态与最后验收](../../Cosmetics-Spray-Manufacturing-AI-System/AGENTS.md) · [模型调用账本](../assistant_app/backend/knowledge_embeddings.py)
26. **扩大规模时逐项核实分母。** 旧 1100 批次有 1099 条 ready 和 5460 个向量，来源 QA 首轮 1061/1099，后逐个核对至 1099/1099。同图区域语义第一 2156/2160、前五 2160/2160，自然描述 33 问第一 15、前五 26。后续交付为 1099 原图、1098 ready、5457 向量和 6490 全文片段，Mac 开发精选包 549 图。原图完整率、同图找回率、自然描述命中和缺陷识别精度分别测。 [原项目规模验收](../../Cosmetics-Spray-Manufacturing-AI-System/AGENTS.md) · [包与版本分工](../../Cosmetics-Spray-Manufacturing-AI-System/docs/SOURCE_AND_RELEASE_WORKFLOW.md)
27. **备份恢复验证到数据和行为。** 旧批次记载 6639 个备份文件，新目录 22 表逐行一致，恢复预览和全文索引，重启没有重复识读/向量调用。整车同套备份与恢复代码保留字节级一致，真实整车知识库、恢复副本和公开发行包应分别检查原件、哈希、标签、引用、修订、数量和背景调用次数。 [备份实现](../assistant_app/scripts/backup_knowledge.py) · [脱敏库恢复实现](../assistant_app/scripts/restore_knowledge_release.py)

## 五、服务、界面、部署和交付

28. **单实例、任务回执与停启行为。** 服务进程只认自己登记的运行目录、PID 与创建时间，数据目录锁避免并发执行。流式回答使用序号可续读，请求幂等键结合内容、附件顺序和路由。整车保留这套处理，切换版本前检查在途任务和恢复信息。 [助手快启与进程管理](../../Cosmetics-Spray-Manufacturing-AI-System/assistant_app/README.md) · [整车任务实现](../assistant_app/backend/orchestration.py)
29. **服务目录按模型能力和证据显示。** 旧默认菜单挤满 base 路由，隐藏未配置或试验路由后保留权重和检查。单独验证可用性和实际加载，明确纯文本、读图、翻译、生图及视频模型接口的差异。8B 负责视觉取证，单位规范化后让 9B 做综合问答；云端备援要显式选择。整车当前暂用已登记百炼文本及视觉模型，后续仅把已验真的整车微调模型注册进去。 [模型组选择记录](../../Cosmetics-Spray-Manufacturing-AI-System/docs/MODEL_OPTIONS_20261027.md) · [百炼备援接入](../../Cosmetics-Spray-Manufacturing-AI-System/docs/ALIYUN_BACKUP_20261027.md)
30. **界面保留证据入口及状态提示。** 原仓库 11-02 把知识引用区默认收起，用户可展开查看。整车继承聊天主视图、模型菜单、知识库开关、文档原件、进度、修订与纠错入口；领域文案及默认数据隔离。当前已有原接口 37 项契约对照和前端引用验收图。 [原项目引用界面修改](https://github.com/JHY-1224/Cosmetics-Spray-Manufacturing-AI-System/commit/20e94cc) · [整车接口对照](../reports/automotive-kb-20261123-v1/parity-api.json)
31. **依赖、启停和显存三项分别验。** 历史交付分离 Web、模型和训练环境，记录运行依赖锁、下载来源、源代码/锁文件哈希及端口就绪证据。一次约 49140 MiB 显存环境双模型占用约 43999 MiB，是特定启动观测。Docker/本机依赖测试和 NVIDIA 实机加载分别记录，11-02 的实际双模型启动证据只覆盖该已验证环境。 [云端启动说明](../../Cosmetics-Spray-Manufacturing-AI-System/docs/CLOUD_QUICKSTART.md) · [原项目可部署产物记录](../../Cosmetics-Spray-Manufacturing-AI-System/docs/FINETUNED_RELEASE_20261028.md)
32. **按发布受众保留可重复交付。** 旧客户包把 LoRA 拆成 8 片，冻结逐片及复原文件哈希，在新目录匿名克隆并复原两份权重，同时核对知识包、前端产物和首次启动。Mac 保留完整失败和私有证据，GitHub 保留可公开的详细开发档案，NVIDIA 环境保留训练和上线原始证据，Gitee 客户包附已验证产物与使用说明。数据、模型和代码授权分别核对。 [分工与同步流程](../../Cosmetics-Spray-Manufacturing-AI-System/docs/SOURCE_AND_RELEASE_WORKFLOW.md) · [客户包制作](../scripts/prepare_customer_result.py) · [数据许可](../../Cosmetics-Spray-Manufacturing-AI-System/DATA_LICENSE.md)

## 六、整车版目前的复用情况

- 在检查的 19 个同路径实现中，13 个 SHA-256 与原项目相同。另 6 个覆盖知识声明和导入、引用文案、问答编排、领域策略等调整。要查某处差异时，从索引找同路径，依次对照行为、代码和回归。37 个助手 API 的请求与响应合同已对照。 [实现索引](cosmetics-reference/来源与历史索引.json) · [接口对照](../reports/automotive-kb-20261123-v1/parity-api.json)
- 已验收 40 份整车文档、80 个文本向量、12 道真实问答和 14 项隔离图文/纠错检查。两张合成测试图可用于走通图像检索和修订生命周期；实际车辆缺陷识别、跨批次检索和密集表格评测待整车独立数据补齐。 [整车验收原件](../reports/automotive-kb-20261123-v1/验收报告.md)
- 现有整车筛选保留 45 条文字开发候选、38 条多模态开发候选与单列的留出材料，专家审核有待落实。后续微调把已见的开发问答、最终封存题、知识库原件和可训练监督分别登记。先用已有百炼跑冻结基线，才能做与整车 LoRA 同题、同策略、同证据的对照。 [整车数据与许可说明](AUTOMOTIVE_DATA_CURATION.md)

## 七、下一次优化如何留档

1. 固定优化前的模型及路由、策略内容哈希、题集版本、参考、资料修订和适用工位。记录症状发生时间、原件路径、请求 ID、首答和预期。
2. 找可复现的最小样本，补一个应该通过的相邻场景。分别检查输入、预处理、检索和引用、模型原始输出、解析、业务计算、权限与状态。每次对照只改一个变量。无法重现的错误保存原件并标明缺失证据。
3. 仅改造成错误的环节，保留旧版本及重跑路径。策略、材料词、规则、索引、数据和权重分别登记，方便识别回归来源。
4. 先跑定向用例，再跑原固定整套并人工逐项核对。报告列清首轮及补测、全量分母、失败家族和局限。传输成功、格式通过、检索命中、事实与工艺正确性分别计数。
5. 新旧报告同时保存。修订或补训需要检查数据许可和泄漏组，评测原文及错误账本先保持锁定。服务实测留运行版本、回退位置、适用环境和未验证范围。
6. 证据目录至少包含 `变更前`、`变更后`、`失败与复测`、`版本和数据清单`、`验收结论`。包含凭据、真实生产资料和业务数据库的证据留在授权本机位置。 [原项目评测交接](../../Cosmetics-Spray-Manufacturing-AI-System/docs/EVALUATION_HANDOFF.md) · [整车复跑入口](../evaluation/automotive-kb-v1/README.md)
