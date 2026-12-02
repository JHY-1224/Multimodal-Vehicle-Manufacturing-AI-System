import pytest

from fastapi.testclient import TestClient

from assistant_app.backend.app import create_app
from assistant_app.backend.runtime_prompts import prompts
from assistant_app.backend.settings import Settings
from assistant_app.tests.test_assistant import FakeModels, new, session, submit, upload, wait


REINSPECTION = (
    '同一尾翼修补后传了两张照片。正照在工装定位码 O6 验证了无异常，'
    '另一张侧照虽然清楚，但定位码是 O9。原工单异常点是 O9，'
    '规范要求正照和侧照均覆盖。能否关闭 O9，下一步做什么？'
)
MIRROR = (
    '一张水平镜像导出图宽 321 px，坐标从零开始，导出点横坐标 37。'
    '源图保持同一行。报原文给的横坐标、变换式和源横坐标。'
)
COORDINATE_PAIR = (
    '图像导出的左右坐标有镜像，原始宽 417 px，零起算。'
    '导出图横坐标 45，纵坐标 102 未变。源图坐标是什么？关联工件还需什么？'
)
SCALED_MEASUREMENT = (
    '工件图从原始宽 1500 px 等比缩至 750 px，原标定 0.06 mm/原像素，同平面。'
    '缩图缺陷长度 30 px，检验卡规定长度不大于 3.60 mm。报原像素、长度和该项结论。'
)
CROSS_PART = (
    '复检对象 P-17 / O9，要求正照和侧照。'
    '图 F-06：工件 P-18，点位 O9，正照，未见异常。'
    '图 S-09：工件 P-17，点位 O9，侧照，清楚。当前能否关闭？'
)
TRIAGE = '抽查记录：图 B148 对焦失败。图 B654 的标记边缘有可辨颗粒团。分别登记两张。'
WELD = '点焊异常检测提示车身 M2 的焊点 W7 波形偏离，人工报告是车身 M1 的同号焊点。如何写建议？'
VIBRATION = '同一冲压主机同转速同负载，最近四班振动 RMS 依次 2.4、2.6、2.9、3.2 mm/s。只要预测性维护的方向，先做什么？'
TORQUE_TRACE = (
    '生产看板记录模组 M28 在 16:38 完成，扭矩曲线的模组字段是 M97，时间也是 16:38。'
    '时间相同能否作为 M28 的扭矩证据？'
)
LOCATION_RULE = (
    '检验卡例外规则只对明确标记为棱边的点放宽下限到 47 µm，普通面为 66 µm。'
    'S9 已标棱边读 47，S13 缺位置标签读 62。两点能分别写什么？'
)
INTERNAL_REPORT = '焊接接头表面图像未发现气孔，检验卡还要求进行内部无损检测，尚未收到报告。写出已知现象和仍缺的证据。'
REQUIRED_VIEW = (
    '检验卡明确用指定角度的反射像判读，本单提供一张俯视图，能看到表面均匀；'
    '指定角度附件打开失败。请写可见结论和工单去向。'
)
HANDOFF = (
    '电子系统有一条成功上传记录，没有接收人确认；质检员已在纸面注明“疑似气泡，交工艺组”。'
    '可填已送达、原因已确诊、观察结果这三栏吗？'
)
COVERAGE_GAP = (
    '检测员复拍车顶折角，第一张覆盖工装标尺 0–68 mm，第二张覆盖 75–133 mm。'
    '现场要报告划伤是否从第一张所见位置贯穿到第二张所见位置。给判断和复拍范围。'
)
CLOCK_REFERENCE = '相机本地时钟比 PLC 快 90 秒。相机记录 10:01:20，对应 PLC 时间应是多少？'
DUPLICATE_EXPORT = (
    '抽样表有 12 行；其中 2 行是同一工件同次复查的重复导出，'
    '另 10 行各自独立。对应独立记录一共有多少？'
)


@pytest.fixture
def quality_app(tmp_path):
    models = FakeModels()
    settings = Settings(data_dir=tmp_path, public_origin='http://testserver',
                        text_mode='base_preview', allow_base_preview=True, plain_text_first_turn=True)
    with TestClient(create_app(settings, models)) as client:
        session(client)
        yield client, models


@pytest.mark.parametrize(('question', 'rule', 'anchors'), [
    (CLOCK_REFERENCE, 'clock_reference_offset', ('减去 90 秒', '09:59:50')),
    (CLOCK_REFERENCE.replace('10:01:20', '00:00:03'), 'clock_reference_offset', ('前一日 23:58:33',)),
    (CLOCK_REFERENCE.replace('快', '慢').replace('90', '30').replace('10:01:20', '23:59:50'),
     'clock_reference_offset', ('加上 30 秒', '次日 00:00:20')),
    (DUPLICATE_EXPORT, 'repeated_export_count', ('去重统计时计 1 条', '1＋10＝11 条')),
    (DUPLICATE_EXPORT.replace('12 行', '18 行').replace('2 行', '4 行').replace('10 行', '14 行'),
     'repeated_export_count', ('4 行保留', '1＋14＝15 条')),
    (REINSPECTION, 'reinspection_views', ('O6 的正照未见异常', 'O9 的侧照已清楚', 'O9 的正照', '授权人员签核')),
    (CROSS_PART, 'reinspection_views', ('工件 P-18、点位 O9', '工件 P-17 的 O9 缺有效正照', '不能关闭')),
    (MIRROR, 'horizontal_reflection', ('横坐标 37', '321−1−37 = 283', '纵坐标不变')),
    (MIRROR.replace('横坐标 37', '横坐标 321'), 'invalid_export_coordinate', ('超出声明', '核对')),
    (COORDINATE_PAIR, 'horizontal_reflection', ('417−1−45 = 371', '纵坐标仍为 102', '工件定位基准')),
    (COORDINATE_PAIR.replace('零起算', '一起算'), 'horizontal_reflection', ('417+1−45 = 373',)),
    (COORDINATE_PAIR.replace('纵坐标 102', '纵坐标 0').replace('零起算', '一起算'),
     'invalid_export_coordinate', ('超出声明',)),
    (SCALED_MEASUREMENT, 'scaled_length_upper_bound', ('60 原像素', '3.60 mm', '≤ 3.60 mm，判定符合')),
    (SCALED_MEASUREMENT.replace('不大于', '严格小于'),
     'scaled_length_upper_bound', ('60 原像素', '3.60 mm', '< 3.60 mm，判定不符合')),
    ('记录员把工件照片由 1800 px 等比缩为 900 px。同面原标定 0.05 mm/原像素，'
     '缩图线段 40 px。审核卡允许长度不大于 4 mm。报原长、物理长度及该项状态。',
     'scaled_length_upper_bound', ('80 原像素', '4 mm', '≤ 4 mm，判定符合')),
    (SCALED_MEASUREMENT.replace('750 px', '700 px').replace('0.06', '0.07'),
     'scaled_length_upper_bound', ('450/7 原像素', '4.5 mm', '判定不符合')),
    (TRIAGE, 'image_observation_scope', ('B148 对焦失败', '不计确认阴性', 'B654', '交质检员复核')),
    (WELD, 'weld_report_scope', ('车身 M1', '不能用于判定车身 M2', '强度是否合格待查')),
    (WELD.replace('车身 M1 的同号焊点', '车身 M2 的焊点 W8'),
     'weld_report_scope', ('焊点 W8', '不能用于判定车身 M2 的焊点 W7')),
    (TORQUE_TRACE, 'measurement_owner', ('模组字段为 M97', '不能作为模组 M28', '过站追溯记录')),
    (LOCATION_RULE, 'position_limit',
     ('S9 已标棱边', '判该项符合', 'S13 保留读数 62', '适用性均未核定', '该点待判')),
    (LOCATION_RULE.replace('棱边读 47', '棱边读 46'), 'position_limit', ('判该项不符合', '该点待判')),
    (INTERNAL_REPORT, 'pending_internal_inspection',
     ('照片可见范围内', '表面未见气孔', '内部状态仍待判', '有效内部无损检测')),
    (REQUIRED_VIEW, 'pending_required_view',
     ('俯视图的可见范围', '规定角度附件打开失败', '检验项待复检', '交质检员')),
    (HANDOFF, 'unconfirmed_handoff', ('送达状态待核', '原因栏。尚未确诊', '交工艺组', '疑似气泡')),
    (COVERAGE_GAP, 'photo_coverage_gap', ('68–75 mm 之间未覆盖', '无法确认划伤是否贯穿', '同一标尺坐标', '分别与两张原图的已覆盖区有重叠')),
    (COVERAGE_GAP.replace('车顶折角', '门板').replace('0–68', '95–130').replace('75–133', '44–85.5'),
     'photo_coverage_gap', ('85.5–95 mm 之间未覆盖', '同一工件的门板')),
    (VIBRATION, 'observed_vibration_direction', ('逐班升高', '历史基线', '故障日期或剩余寿命')),
    (VIBRATION.replace('2.4、2.6、2.9、3.2', '3.2、2.9、2.6、2.4'),
     'observed_vibration_direction', ('逐班下降',)),
])
def test_authenticated_jobs_use_source_checks_and_need_no_text_call(quality_app, question, rule, anchors):
    client, models = quality_app
    conversation = new(client)
    models.text_failure = True
    reply = submit(client, conversation, question).json()
    result = wait(client, reply['request_id'])
    assert result['phase'] == 'done'
    assert not models.calls and result['metadata']['calls'] == []
    assert result['metadata']['processing_ms'] >= 0 and result['metadata']['queue_ms'] >= 0
    evidence = result['metadata']['quality_evidence']
    assert evidence['rule'] == rule
    assert all(question[row['start']:row['end']] == row['text'] for row in evidence['sources'])
    assert all(fragment in result['answer'] for fragment in anchors)
    duplicate = submit(client, conversation, question).json()
    assert duplicate['deduplicated'] and duplicate['request_id'] == reply['request_id']


def test_attachment_only_disposition_retains_vision_evidence_without_text_call(quality_app):
    client, models = quality_app
    conversation = new(client)
    images = upload(client, conversation)
    result = wait(client, submit(client, conversation, '仅凭这张照片能否放行？', images).json()['request_id'])
    assert result['phase'] == 'done'
    assert [kind for kind, _ in models.calls] == ['vision']
    assert result['metadata']['quality_evidence']['rule'] == 'photo_only_review'
    assert [r['image_id'] for r in result['vision']] == images
    assert not result['vision'][0]['human_verified']
    assert '由授权质检人员' in result['answer']


@pytest.mark.parametrize(('question', 'selected'), [
    ('两个供应商的来料料号一致，但图纸版次不同，怎么验收？', ['design', 'procurement']),
    ('设备振动连续升高怎么做预测性维护？', ['trend']),
    ('生产排程要交期，发现换型挤压瓶颈怎么处理？', ['production']),
    ('AOI 报警都应算成不合格吗？', ['quality']),
])
def test_manufacturing_guidance_runs_through_normal_entry(quality_app, question, selected):
    client, models = quality_app
    result = wait(client, submit(client, new(client), question).json()['request_id'])
    assert result['phase'] == 'done'
    assert result['metadata']['automotive_guidance'] == selected
    assert [kind for kind, _ in models.calls] == ['text']
    assert models.calls[0][1][0]['content'].startswith(prompts('automotive')[0])
    assert models.calls[0][1][-1]['content'] == question
    assert 'quality_evidence' not in result['metadata']


def test_unmatched_or_historical_inputs_preserve_model_route(quality_app):
    client, models = quality_app
    conversation = new(client)
    wait(client, submit(client, conversation, '查看门板的历史资料').json()['request_id'])
    history = wait(client, submit(client, conversation, REINSPECTION, key='after-history').json()['request_id'])
    assert history['phase'] == 'done'
    assert 'quality_evidence' not in history['metadata']
    assert 'evidence_scope' in history['metadata']['automotive_guidance']
    assert len(models.calls[-1][1]) == 4
    mismatch = REINSPECTION.replace('关闭 O9', '关闭 O42')
    result = wait(client, submit(client, new(client), mismatch, key='mismatch-request').json()['request_id'])
    assert 'quality_evidence' not in result['metadata']


@pytest.mark.parametrize('question', [
    CLOCK_REFERENCE.replace('10:01:20', '10:61:20'),
    CLOCK_REFERENCE.replace('对应 PLC', '对应工位'),
    CLOCK_REFERENCE.replace('90 秒', '约 90 秒'),
    DUPLICATE_EXPORT.replace('12 行', '13 行'),
    DUPLICATE_EXPORT.replace('同一工件同次复查', '不同工件同次复查'),
    COORDINATE_PAIR.replace('原始宽 417 px，零起算', '原始宽 417 px'),
    COORDINATE_PAIR.replace('纵坐标 102 未变', '纵坐标 102 也被翻转'),
    SCALED_MEASUREMENT.replace('，同平面', ''),
    SCALED_MEASUREMENT.replace('同平面', '平面待核'),
    SCALED_MEASUREMENT.replace('0.06 mm/原像素', '0 mm/原像素'),
    SCALED_MEASUREMENT.replace('长度不大于 3.60 mm', '长度不大于 3.60 mm，但另有现行限值 3.50 mm'),
    SCALED_MEASUREMENT.replace('报原像素、长度和该项结论', '能否直接放行'),
    TORQUE_TRACE.replace('M97', 'M28'),
    TORQUE_TRACE.replace('作为 M28', '作为 M39'),
    TORQUE_TRACE.replace('也是 16:38', '也是 16:39'),
    LOCATION_RULE.replace('S13 缺', 'S9 缺'),
    LOCATION_RULE.replace('普通面为 66', '普通面为 42'),
    INTERNAL_REPORT.replace('尚未收到报告', '已收到有效报告'),
    REQUIRED_VIEW.replace('附件打开失败', '附件已核验'),
    HANDOFF.replace('没有接收人确认', '有接收人确认'),
    COVERAGE_GAP.replace('75–133', '60–133'),
    COVERAGE_GAP.replace('第二张覆盖', '另一件的第二张覆盖'),
])
def test_unmatched_evidence_preserves_original_model_route(quality_app, question):
    client, models = quality_app
    result = wait(client, submit(client, new(client), question).json()['request_id'])
    assert result['phase'] == 'done'
    assert 'quality_evidence' not in result['metadata']
    assert [kind for kind, _ in models.calls] == ['text']


def test_conflicting_observations_never_enter_confirmed_negative(quality_app):
    client, models = quality_app
    question = (
        '复检对象 P-17 / O9，要求正照和侧照。'
        '图 F-06：工件 P-17，点位 O9，正照，未见异常。'
        '图 F-07：工件 P-17，点位 O9，正照，可见异常。当前能否关闭？'
    )
    result = wait(client, submit(client, new(client), question).json()['request_id'])
    assert result['metadata']['quality_evidence']['rule'] == 'reinspection_conflict'
    assert '不计确认阴性' in result['answer'] and '不能关闭' in result['answer']
    assert not models.calls


def test_unavailable_text_is_visible_but_local_rule_remains_available(quality_app):
    client, models = quality_app
    models.text_failure = True
    job = wait(client, submit(client, new(client), '采购怎样核对来料批次？').json()['request_id'])
    assert job['phase'] == 'failed' and '文本端点离线' in job['error']
    assert job['metadata']['failure'] == {'code': 'test_offline'}
    assert job['metadata']['processing_ms'] >= 0 and job['metadata']['queue_ms'] >= 0
    fixed = wait(client, submit(client, new(client), MIRROR, key='safe-local-rule').json()['request_id'])
    assert fixed['phase'] == 'done' and '283' in fixed['answer']
    assert [kind for kind, _ in models.calls] == ['text']


EFFECTIVITY = (
    '工程变更 EC-18 已批准，图纸 C 版2026-12-08对车型 M3 的新增工单生效。'
    '2026-12-03仍有按 B 版生产的在制件，ERP 已预录 C 版。'
    '仓库和产线怎么处理，2026-12-03能按 C 版判吗？'
)
RECONCILIATION = (
    '密封圈采购订单 80 件，实收 85 件，来料验收通过 70 件，发票开具 82 件。采购、质检和财务如何对账？'
)
REPLACEMENT_RECORD = (
    '总装用新驱动电机更换旧件，MES 仅扫描了新件。如何建立换件与该车下线功能测试的关联？'
)
AOI_COUNTS = (
    'AOI 调整照明后阈值未变，正常样件进入复核从 6/120 降到 3/150。'
    '当班没有异常样件，能否说漏检改善？如何验证？'
)
REWORK_COUNTS = (
    '只看返修率变化方向。D 班返修 5/100，E 班返修 8/80，D 班更换了产品组合。'
    '可以得出什么趋势，还需补什么数据？'
)
SIGNOFF_REGISTER = (
    '下线外观组收到 14 件复检台账，9 件有有效签名，3 件已测且数据有效但缺签，2 件只有补拍任务。'
    '产线主管想填已完成比例，并把后续分给质检员。'
)
SIGNOFF_HANDOVER = (
    '交班清单称“10件全部复检”，实查是8件工单有授权签字，1件只有设备读数，1件只有预约。'
    '给已完成比例、其余各自状态以及下一班动作。'
)
SIGNOFF_REORDERED = (
    '下线复检交班记录共 25 件：4 件待补拍、20 件已签核、1 件已测待签。'
    '签核率多少？剩下的分别怎么办？'
)
DISPOSITION_QUEUE = (
    '20 个外观判定件中，16 件授权签单齐全。另两件判退已被仪器记录、未签，最后两件没上检测台。'
    '报已签覆盖与两个队列的动作。'
)
LIGHTING_TRIAL = (
    '污点回检第一周 18/120，第二周 12/120。两周分别用了不同照度和不同班次。'
    '汇报改变量，判断能否称是换灯造成。设计最小验证。'
)
FILTER_TRIAL = (
    '小规模对照中，同批配对、检验员盲审且只变过滤器，人工判退由 12/80 降至 6/80。'
    '问相对下降、下降百分点及可支持的结论。'
)
REVIEW_TALLY = (
    '抽样上周触发复核 20 件，均有人工判定；本周触发 16 件但只有 11 件有人工结论。'
    '主管说误报一定减少。请说明现有数字允许什么比较、还缺什么。'
)
MODEL_TRIAL = (
    '工位声称换模型后合格率升高。甲模型看 50 张前盖图，乙看 50 张车尾图，人工验收口径也刚修订。'
    '给一套能复核“模型本身提升”的对照。'
)


@pytest.mark.parametrize(('question', 'rule', 'anchors'), [
    (EFFECTIVITY, 'design_effectivity_scope', ('已批准', '预录 C 版', 'M3', '原工单 B 版', '库存', '授权确认过渡方案')),
    ('CAE 仿真结果表明改托架后变形更小，试件材料批次、装夹方式与量产不同。改图样前应怎样复核？',
     'simulation_validation_before_change', ('变形更小', '样件实测关键指标', '工程变更审批')),
    (RECONCILIATION, 'order_receipt_invoice_reconciliation',
     ('较订单多 5 件', '70 件有通过记录', '15 件隔离待处置', '较实收少 3 件', '按授权逐行核对')),
    (RECONCILIATION.replace('通过 70 件', '通过 87 件'), 'order_receipt_invoice_reconciliation',
     ('87 件多于实收 85 件', '口径冲突', '查实收和来料检验原件')),
    (REPLACEMENT_RECORD, 'component_replacement_trace',
     ('同一 VIN', '旧件序列号', '新件序列号', '保留原装关系', '换件之后', '适用检验方案和版本')),
    (AOI_COUNTS, 'aoi_denominator_review', ('6/120，即 5%', '3/150，即 2%', '漏检率无分母', '盲核')),
    (AOI_COUNTS.replace('3/150', '3/30'), 'aoi_denominator_review', ('即 10%', '复核率并未下降')),
    (REWORK_COUNTS, 'rework_mix_trend', ('即 5%', '即 10%', '高 5 个百分点', 'D 班改变了产品组合')),
    (REWORK_COUNTS.replace('返修 5/100', '返修 0/0'), 'rework_mix_trend', ('无样本，无法计算', '统一返修定义和分母')),
    (DISPOSITION_QUEUE, 'inspection_disposition_handoff',
     ('16/20，80%', '2 件已有仪器判退记录、尚未签核', '按判退结论处置', '2 件尚未检测。安排实际检测', '保留结果')),
    (DISPOSITION_QUEUE.replace('20 个', '12 个').replace('16 件', '9 件').replace('另两件', '另1件'),
     'inspection_disposition_handoff', ('9/12，75%', '1 件已有仪器判退记录', '2 件尚未检测')),
    (DISPOSITION_QUEUE.replace('20 个', '21 个'), 'inspection_disposition_handoff', ('分组件数与总件数不符', '签核覆盖率待核')),
    (LIGHTING_TRIAL, 'lighting_recheck_comparison',
     ('18/120（15%）', '12/120（10%）', '下降 5 个百分点', '照度与班次同时变化', '固定采集条件、检验人员和人工判据', '仅改变照度')),
    (LIGHTING_TRIAL.replace('污点', '外观').replace('18/120', '6/30').replace('12/120', '12/40'),
     'lighting_recheck_comparison', ('6/30（20%）', '12/40（30%）', '上升 10 个百分点', '不足以把变化归因于换灯')),
    (FILTER_TRIAL, 'paired_filter_comparison',
     ('12/80（15%）', '6/80（7.5%）', '下降 7.5 个百分点', '相对下降 50%', '支持本批对照', '独立批次验证')),
    (FILTER_TRIAL.replace('6/80', '6/40'), 'paired_filter_comparison', ('两侧分母不同', '核实配对记录')),
    (FILTER_TRIAL.replace('12/80', '0/80').replace('降至', '变为').replace('相对下降、下降百分点', '相对变化、百分点变化'),
     'paired_filter_comparison', ('上升 7.5 个百分点', '原判退率为 0', '相对变化率无分母')),
    (REVIEW_TALLY, 'review_count_comparison',
     ('上周 20 件到本周 16 件', '5 件缺人工结论', '正常受检件总数', '误报数和误报率均无法确认')),
    (REVIEW_TALLY.replace('20 件', '30 件').replace('16 件', '22 件').replace('11 件', '19 件'),
     'review_count_comparison', ('30 件到本周 22 件', '较上周少 8 件', '3 件缺人工结论')),
    (REVIEW_TALLY.replace('11 件', '17 件'), 'review_count_comparison', ('人工结论 17 件多于触发复核 16 件', '核对是否同一批记录')),
    (MODEL_TRIAL, 'inspection_model_comparison',
     ('前盖图与车尾图', '人工验收口径也变了', '同一批独立', '同一版人工判定', '固定提示词、解码设置与判定阈值', '逐件', '漏报、误报')),
    (MODEL_TRIAL.replace('前盖图', '门板图').replace('车尾图', '车顶图').replace('50 张', '60 张'),
     'inspection_model_comparison', ('门板图与车顶图', '完全相同的图像输入和裁剪', '只换模型')),
])
def test_business_controls_in_application(quality_app, question, rule, anchors):
    client, models = quality_app
    models.text_failure = True
    result = wait(client, submit(client, new(client), question).json()['request_id'])
    assert result['phase'] == 'done' and not models.calls and result['metadata']['calls'] == []
    proof = result['metadata']['quality_evidence']
    assert proof['rule'] == rule
    assert all(question[r['start']:r['end']] == r['text'] for r in proof['sources'])
    assert all(fragment in result['answer'] for fragment in anchors)


@pytest.mark.parametrize('question', [
    EFFECTIVITY.replace('2026-12-08', '2026-12-02'),
    EFFECTIVITY.replace('预录 C 版', '预录 D 版'),
    REWORK_COUNTS.replace('D 班更换了', 'G 班更换了'),
    AOI_COUNTS.replace('3/150', '151/150'),
    FILTER_TRIAL.replace('且只变过滤器', '且变更过滤器与照明'),
    LIGHTING_TRIAL.replace('18/120', '121/120'),
    MODEL_TRIAL.replace('车尾图', '前盖图'),
    ('返修工单状态是“本轮完成，待复检”。附件有一张同件同点的签合格单，日期为本轮返修前一日；'
     '系统又有当日的检验预约。交班该怎样写？还要说明预约之后的动作，以及什么条件下才能关闭本轮复检点。'),
])
def test_unresolved_scope_or_impossible_counts_fall_back(quality_app, question):
    client, models = quality_app
    result = wait(client, submit(client, new(client), question).json()['request_id'])
    assert result['phase'] == 'done' and [kind for kind, _ in models.calls] == ['text']
    assert 'quality_evidence' not in result['metadata']


@pytest.mark.parametrize(('question', 'expected_lines'), [
    (SIGNOFF_REGISTER, [('有效签核覆盖率', '9/14', '约 64.29%'),
                        ('3 件', '已有读数', '补签'), ('2 件', '补拍同件', '复检', '记录结果')]),
    (SIGNOFF_HANDOVER, [('有效签核覆盖率', '8/10', '80%'),
                        ('只有设备读数', '工件、轮次和检验项', '补签', '缺检项先补检'),
                        ('只有预约', '执行复检', '记录结果'), ('全部复检', '请核对该表述')]),
    (SIGNOFF_REORDERED, [('20/25', '80%'), ('4 件待补拍', '完成复检'), ('1 件已测待签', '补签')]),
    ('下线复检台账一共14件，其中9件有有效签字，3件已测未签，2件只开了补拍任务。'
     '按有效签核算完成率，剩下的分别怎么交班？',
     [('9/14', '约 64.29%'), ('3 件已测未签', '补签'), ('2 件只开了补拍任务', '补拍同件')]),
    ('下线复检台账共14件。\n9件已签核\n3件已测待签\n2件待补拍\n签核率多少？剩下的分别怎么办？',
     [('9/14', '约 64.29%'), ('3 件已测待签', '补签'), ('2 件待补拍', '复检', '记录结果')]),
    (SIGNOFF_REORDERED.replace('共 25 件', '总件数待核'),
     [('覆盖率待核', '缺本轮台账总件数'), ('4 件待补拍', '复检'), ('1 件已测待签', '补签')]),
    (SIGNOFF_REORDERED.replace('20 件已签核、', ''), [('台账总数为 25 件', '分组共 5 件', '覆盖率和交班分组待核')]),
    (SIGNOFF_REORDERED.replace('25 件', '5 件').replace('20 件已签核、', ''),
     [('缺有效签核件数',), ('4 件待补拍', '复检'), ('1 件已测待签', '补签')]),
    (SIGNOFF_REGISTER.replace('2 件只有', '4 件只有'), [('台账总数为 14 件', '分组共 16 件', '待核')]),
    (SIGNOFF_REGISTER.replace('2 件只有补拍任务', '2 件已测待签'), [('同一状态重复列出', '去重')]),
    ('复检台账共 0 件，0 件已签核。签核率多少？剩下分别怎么办？', [('0 件', '无分母', '无交班待办')]),
    ('复检台账共 6 件，6 件已签核。签核率多少？剩下分别怎么办？', [('6/6', '100%'), ('无交班待办',)]),
    ('复检台账共 6 件，0 件已签核，6 件只有复检预约。请算签核率，并说明各组下一步。',
     [('0/6', '0%'), ('6 件只有复检预约', '执行复检')]),
])
def test_reinspection_handoff_completes_each_requested_line(quality_app, question, expected_lines):
    client, models = quality_app
    models.text_failure = True
    result = wait(client, submit(client, new(client), question).json()['request_id'])
    assert result['phase'] == 'done' and not models.calls and result['metadata']['calls'] == []
    proof = result['metadata']['quality_evidence']
    assert proof['rule'] == 'reinspection_handoff'
    assert all(question[row['start']:row['end']] == row['text'] for row in proof['sources'])
    assert '登记待' not in result['answer'] and '计入完成' not in result['answer']
    for line, fragments in zip(result['answer'].splitlines(), expected_lines, strict=True):
        assert all(fragment in line for fragment in fragments)
        if '待核' in line or '无分母' in line:
            assert '%' not in line


@pytest.mark.parametrize(('question', 'handoff_guidance'), [
    (SIGNOFF_REGISTER.replace('已完成比例', '已测完成比例'), True),
    (SIGNOFF_REGISTER.replace('2 件只有补拍任务', '2 件待补拍，与缺签件可能重叠'), True),
    (SIGNOFF_REORDERED.replace('20 件已签核', '20 件是上一轮签核'), True),
    ('满意度调查有 14 份，9 份已签名，统计完成比例，把后续分给运营。', False),
    ('复检台账有 14 件，9 件已签核。请算签核率。', False),
])
def test_reinspection_handoff_keeps_other_requests_on_the_model_route(quality_app, question, handoff_guidance):
    client, models = quality_app
    result = wait(client, submit(client, new(client), question).json()['request_id'])
    assert result['phase'] == 'done' and [kind for kind, _ in models.calls] == ['text']
    assert 'quality_evidence' not in result['metadata']
    system = models.calls[0][1][0]['content']
    assert ('reinspection_handoff' in result['metadata'].get('automotive_guidance', [])) == handoff_guidance
    assert ('按用户指定的口径给出分子' in system) == handoff_guidance
    assert ('以已提供的现场表单或作业文件为依据' in system) == handoff_guidance
