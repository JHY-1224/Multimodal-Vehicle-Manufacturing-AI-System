"""Supplemental automotive guidance selected from the current question."""
import re

# These are general engineering checks. Case data and approval come from the user.
GUIDANCE = (
    ('refrigerant_receiver', r'(?:贮|储)液(?:器|罐)|贮液干燥器|储液干燥器',
     '汽车制冷剂液管侧的贮液器要点先写齐：储存液态制冷剂，向节流元件稳定供液。'
     '压缩机吸气侧的气液分离和防液击属于低压气液分离器，要根据设备所在回路和位置确认。'),
    ('cooling_acceptance', r'冷得更快|(?=.*(?:冷却|降温|换热))(?=.*(?:验收|可验证需求|设计需求))',
     '把冷却需求写成可测条件，明确被测对象、入口温度、介质流量或风量、带时限的出口温度目标或可量化的换热目标。'
     '保留题设给定值，缺少的条件列为待确认。'),
    ('design', r'图纸|图样|BOM|设计变更|工程变更|ECO|PLM|公差链|可制造性|仿真',
     '设计答疑先核车型配置、图样版次、生效范围和基准。把批准、预录和生效区分。明确旧单、受影响库存及在制品的过渡处理。仿真按量产同条件试制实测，经批准后才更改图样。'),
    ('procurement', r'采购|供应商|来料|到货|三单匹配|收货单|供应风险',
     '采购和来料按料号、版次、供应批独立核查。题面给了订单、实收、通过和开票数量就逐项列出及核对差额。只隔离待验或冲突批次，按各批自身的验收状态判断上线条件。缺结论时保持待验。'),
    ('production', r'排产|排程|产能|瓶颈工位|节拍|在制品|换型|交期',
     '生产计划结合需求交期、可用设备与班次、瓶颈节拍、物料齐套和换型约束。给核算口径或调整方向。设备、物料或交期依据不足时明示，计划不能写成已执行。'),
    ('quality', r'AOI|异常检测|缺陷检测|误报|漏检|无损检测|自动判废',
     '先把报警、异常观察与正式判定分开。不同工件的检验不能串用。明确需要哪件哪点的实测及人工复核。比较漏检和误报时分别核分母，异常分母为零不能判断漏检。用独立样本和人工盲核校验。'),
    ('traceability', r'换件|更换.{0,10}总成|替换.{0,10}(?:旧件|总成)|新旧件|换装',
     '换件按同一 VIN 关联旧、新序列号及替换时间，缺字段就查原装配或拆件记录。历史关系留存。换件后的实测结果按该车辆、检测项目和适用版本核对。'),
    ('trend', r'预测|预警|预测性维护|劣化趋势|趋势研判|逐班(?:升高|下降)|逐日(?:升高|下降)|寿命还剩',
     '趋势答疑先直接说题面已知的变化方向、时段、工况和分母，再给检查优先项或短期观察方向。已给可比读数时不要只建议确认趋势。样本短、工况不齐或无故障历史时，不给可靠故障日期、精确良率或剩余寿命。'),
)

QUALITY_TOPIC = re.compile(r'复检|复拍|补拍|返修|判阴性|确认阴性|放行|关闭.{0,12}(?:点|工单|[A-Z]\d)')
PHOTO_CONTEXT = re.compile(r'图|照|视角|过曝|欠曝|失焦|点位|工件')
QUALITY_NOTE = (
    '先把本轮每条证据对应到工件、部位、点位、视角及复检轮次。'
    '照片文件名、相似外观和时间接近不能确定身份。工件或点位冲突，保留双方并查原图与追溯记录。'
    '已覆盖目标点的有效视角保留，明确补拍缺失、被遮挡或不可判的那个视角，并写明同件同点。'
    '图片清楚只表示可观察。没有覆盖、失焦、过曝、来源不明或描述冲突的记录不可记为阴性。'
    '复检结论和放行还须由授权人员依据适用标准核准。'
)
REINSPECTION_RATE = re.compile(r'签核(?:完成)?(?:率|比例|覆盖)|已签占比|(?:已)?完成(?:比例|率|占比)')
REINSPECTION_HANDOFF = re.compile(r'交班|下一班|待办|派单|派工|分别|分给|质检员')
REINSPECTION_NOTE = (
    '复检交班先按用户指定的口径给出分子、分母和算得的比例。按有效签核计时，分子是本轮有效签核件数，'
    '分母是同一轮次台账总件数。缺项、重复计数或分组与总数冲突时点明缺口，比例待核。'
    '根据各组已有的证据分别给下一步。已有有效复检记录但缺签的先核对记录，再依授权补签；'
    '只有设备读数的先核对应工件、轮次与检验项，缺检项先补检。补拍任务和预约件分别说明复检动作。'
    '需要解释报表字段或状态流转时，以已提供的现场表单或作业文件为依据。'
)
GEOMETRY_TOPIC = re.compile(r'镜像.{0,28}(?:坐标|导出)|(?:坐标|导出).{0,28}镜像')
GEOMETRY_NOTE = '镜像核算先从本轮原文确认原读数、图像尺寸、起算、变换轴及次数。仅对相应轴做一次已声明的反射。缺少参数或存在冲突时点明缺项，不猜坐标。'


def guidance(question):
    selected = [(name, note) for name, pattern, note in GUIDANCE if re.search(pattern, question, re.I)]
    if '复检' in question and REINSPECTION_RATE.search(question) and REINSPECTION_HANDOFF.search(question):
        selected.append(('reinspection_handoff', REINSPECTION_NOTE))
    if QUALITY_TOPIC.search(question) and PHOTO_CONTEXT.search(question):
        selected.append(('evidence_scope', QUALITY_NOTE))
    if GEOMETRY_TOPIC.search(question):
        selected.append(('pixel_scope', GEOMETRY_NOTE))
    return selected
