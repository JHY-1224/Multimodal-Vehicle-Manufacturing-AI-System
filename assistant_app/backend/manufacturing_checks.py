"""Deterministic checks for scoped manufacturing records with explicit fields."""
from datetime import date
from decimal import Decimal
from fractions import Fraction
import re

from .quality_evidence import CODE, Decision, references


DAY = r'(?:周[一二三四五六日天]|[0-9]{4}-[0-9]{2}-[0-9]{2})'
EFFECTIVE_DAY = rf'(?:下周[一二三四五六日天]|{DAY})'
COUNT = r'[0-9]{1,9}'
COUNT_RATIO = rf'{COUNT}\s*/\s*{COUNT}'
SMALL_COUNTS = dict(zip('零一二三四五六七八九两', (*range(10), 2)))
ITEM_COUNT = rf'(?:{COUNT}|[{"".join(SMALL_COUNTS)}])'
SHIFT = rf'{CODE}\s*班'
DESIGN_CHANGE = re.compile(
    rf'(?:设计|工程)变更\s*(?P<change>{CODE})\s*已批准，(?:图样|图纸)\s*(?P<next>{CODE})\s*版'
    rf'(?P<effective>{EFFECTIVE_DAY})对车型\s*(?P<vehicle>{CODE})\s*的(?:新工单|新增工单)生效。'
    rf'(?P<work_day>{DAY})(?:还有|仍有)按\s*(?P<current>{CODE})\s*版生产的在制件，'
    rf'ERP\s*已预录\s*(?P<preview>{CODE})\s*版。'
    rf'(?:仓库和现场现在应怎么核对|仓库和产线怎么处理)，(?P<asked_day>{DAY})'
    rf'能(?:直接)?按\s*(?P<asked_revision>{CODE})\s*版判吗[？?]'
)
SIMULATION_CHANGE = re.compile(
    r'CAE\s*仿真(?:结果)?(?:显示|表明)(?P<claim>改(?:支架|托架|安装座)后(?:更耐载|承载能力提升|变形更小))，'
    r'(?P<gap>(?:样件|试件)(?:材料批|材料批次)、(?:固定方式|装夹方式)与量产(?:不相同|不同))。'
    r'(?:只给判断方向，(?:图纸|图样)变更前怎样验证并处理差异|改图样前应怎样复核)[？?]', re.I
)
ORDER_RECONCILIATION = re.compile(
    rf'(?:[\u3400-\u9fff]{{1,12}})?采购订单\s*(?P<ordered>{COUNT})\s*件[，,]'
    rf'(?:实际收货|实收)\s*(?P<received>{COUNT})\s*件[，,]'
    rf'(?:来料检验(?:仅)?通过|来料验收通过)\s*(?P<accepted>{COUNT})\s*件[，,]'
    rf'发票(?:写|开具)\s*(?P<invoiced>{COUNT})\s*件。'
    r'(?:采购、质量和财务分别该核些什么|采购、质检和财务如何对账)[？?]'
)
REPLACEMENT = re.compile(
    r'总装用(?P<component>新(?:电驱(?:总成)?|驱动电机|减速器|转向器|电池包|控制器))'
    r'(?:替换旧总成|更换旧件)，(?P<record>MES\s*(?:只有新件的扫描|仅扫描了新件))。'
    r'(?:如何把这次换件和该车下线功能结果关联起来|如何建立换件与该车下线功能测试的关联)[？?]', re.I
)
AOI_NORMAL_ONLY = re.compile(
    r'AOI\s*(?P<condition>改灯后阈值不变|调整照明后阈值未变)[，,]'
    rf'正常样件(?:送复核|进入复核)从\s*(?P<before>{COUNT}\s*/\s*{COUNT})\s*'
    rf'降到\s*(?P<after>{COUNT}\s*/\s*{COUNT})。'
    r'(?P<positive>当班没有(?:可确认的)?异常样件)，(?:能说|能否说)漏检改善(?:吗)?[？?]'
    r'(?:怎样|如何)验证[？?]', re.I
)
REWORK_MIX = re.compile(
    r'(?:良率预测只给方向|只看返修率变化方向)。'
    rf'(?P<first>{SHIFT})返修\s*(?P<before>{COUNT}\s*/\s*{COUNT})[，,]'
    rf'(?P<second>{SHIFT})\s*(?:返修\s*)?(?P<after>{COUNT}\s*/\s*{COUNT})[，,]'
    rf'(?P<changed>{SHIFT})(?:改了|更换了)产品组合。'
    r'(?:可说哪些趋势，开展下一步要补什么|可以得出什么趋势，还需补什么数据)[？?]'
)
REINSPECTION_STATES = {
    'signed': r'有有效签名|有有效签字|(?:工单)?有授权签字|已有效签核|已签核',
    'unsigned': r'已测(?:且数据有效)?但?缺签|已测待签|已测但?(?:尚)?未签(?:字|核)?|(?:只有|仅有)设备读数',
    'photo': r'(?:只有|仅有|只开了)补拍任务|待补拍',
    'appointment': r'(?:只有|仅有)(?:复检)?预约',
}
REINSPECTION_ROW = rf'{COUNT}\s*件\s*(?:{"|".join(REINSPECTION_STATES.values())})'
REINSPECTION_ROW_FIELDS = re.compile(
    rf'(?P<count>{COUNT})\s*件\s*(?:'
    + '|'.join(f'(?P<{state}>{pattern})' for state, pattern in REINSPECTION_STATES.items()) + ')'
)
REINSPECTION_HANDOFF = re.compile(
    rf'(?:下线外观组收到\s*(?P<received>{COUNT})\s*件复检台账[，,]\s*'
    rf'|交班清单称[“「"]\s*(?P<claimed>{COUNT})\s*件全部复检[”」"][，,]\s*实查是\s*'
    rf'|(?:下线(?:外观)?)?复检(?:台账|交班记录)\s*[：:]?\s*'
    rf'(?:(?:一共|共|合计)\s*(?P<total>{COUNT})\s*件|总件数(?:待核|未给))?[，,：:。]?\s*(?:其中[，,：:]?\s*)?)'
    rf'(?P<rows>{REINSPECTION_ROW}(?:(?:[，,、；;]|\r?\n)\s*{REINSPECTION_ROW}){{0,3}})(?:[。；;]|\r?\n)\s*'
    r'(?:产线主管想填已完成比例[，,]并把后续分给质检员'
    r'|给已完成比例[、，,]其余各自状态以及下一班动作'
    r'|(?:请)?(?:算(?:一下)?|给出|填)(?:有效签核比例|签核率|签核覆盖率|已完成比例)[，,]\s*'
    r'(?:并)?(?:分别写(?:一下)?(?:各组|其余各组)的?(?:交班)?待办|说明各组下一步)'
    r'|(?:(?:签核率|签核覆盖率|已签占比)多少[？?]|按有效签(?:名|字|核)(?:算|填)(?:完成率|已完成比例)[，,。？?])\s*'
    r'(?:剩下的|剩下|其余)?分别(?:怎么交班|怎么处理|做什么|怎么办))'
    r'[。？?]?'
)
REINSPECTION_ACTIONS = {
    'unsigned': '核对工件身份和已有读数，确认本轮复检记录齐全有效后由授权人员补签。',
    'photo': '补拍同件对应部位，完成复检并记录结果，再由授权人员按结果签核。',
    'appointment': '按预约执行复检，记录结果，再由授权人员按结果签核。',
}
REINSPECTION_READING_ACTION = '核对读数对应的工件、轮次和检验项，记录齐全有效再交授权人员补签，缺检项先补检。'
DISPOSITION_HANDOFF = re.compile(
    rf'(?P<total>{COUNT})\s*(?:个外观判定件中|件外观检验件中)[，,]\s*'
    rf'(?P<signed>{COUNT})\s*件(?:授权签单齐全|有有效签核记录)[。；;]\s*'
    rf'另\s*(?P<rejected>{ITEM_COUNT})\s*件判退(?:已被仪器记录|已有设备记录)[、，,]\s*未签[，,]\s*'
    rf'(?:最后|还有)\s*(?P<untested>{ITEM_COUNT})\s*件(?:没上检测台|尚未检测)。\s*'
    r'(?:报|给出)(?:已签覆盖(?:率)?|有效签核覆盖率)(?:与|和)(?:两个队列的动作|两组各自的下一步)[。？?]?'
)
LIGHTING_RECHECK = re.compile(
    rf'(?:污点|外观|缺陷)回检第一周\s*(?P<before>{COUNT_RATIO})[，,]\s*'
    rf'第二周\s*(?P<after>{COUNT_RATIO})。\s*(?P<changes>两周分别用了不同照度和不同班次)。\s*'
    r'(?:汇报|给出)改变量[，,]判断能否(?:称是|归因于)换灯(?:造成)?。\s*(?:设计|给出)最小验证[。？?]?'
)
PAIRED_FILTER = re.compile(
    r'(?:小规模|同批)对照中[，,]\s*(?P<control>同批配对[、，,]检验员盲审且只变(?:过滤器|筛选过滤器))[，,]\s*'
    rf'人工判退由\s*(?P<before>{COUNT_RATIO})\s*(?:降至|变为)\s*(?P<after>{COUNT_RATIO})。\s*'
    r'(?:问|给出)相对(?:下降|变化)[、，,](?:下降百分点|百分点变化)及可支持的结论[。？?]?'
)
REVIEW_COUNTS = re.compile(
    rf'(?:抽样)?上周(?P<before>触发复核\s*(?P<previous>{COUNT})\s*件[，,]均有人工判定)[；;。]\s*'
    rf'本周(?P<after>触发\s*(?P<current>{COUNT})\s*件但只有\s*(?P<reviewed>{COUNT})\s*件有人工结论)。\s*'
    r'(?:主管说|现场称)误报一定减少。\s*(?:请)?说明现有数字允许什么比较[、，,]还缺什么[。？?]?'
)
PART_PHOTO = r'(?:前盖|机盖|车尾|尾门|门板|车门|车顶|前保险杠|后保险杠|侧围)图'
INSPECTION_MODEL_COMPARISON = re.compile(
    r'工位(?:声称|称)换模型后合格率升高。\s*'
    rf'(?P<first>甲模型看\s*{COUNT}\s*张(?P<first_part>{PART_PHOTO}))[，,]\s*'
    rf'(?P<second>乙(?:模型)?看\s*{COUNT}\s*张(?P<second_part>{PART_PHOTO}))[，,]\s*'
    r'(?P<criteria>人工验收口径也(?:刚)?修订)。\s*'
    r'给(?:出)?一套能复核[“「"]模型本身提升[”」"]的对照[。？?]?'
)


CLOCK_OFFSET = re.compile(
    rf'(?P<clock>相机|采集器|控制器|终端)(?:本地)?时钟比\s*(?P<reference>PLC|工位|厂区)\s*'
    rf'(?P<direction>快|慢)\s*(?P<offset>{COUNT})\s*秒。\s*'
    r'(?P=clock)(?:本地)?记录(?:为)?\s*(?P<clock_time>[0-9]{1,2}:[0-9]{2}:[0-9]{2})\s*[，,]\s*'
    r'对应\s*(?P=reference)\s*(?:的)?时间(?:应是|是)(?:多少|什么)[？?。]?'
)
REPEATED_EXPORTS = re.compile(
    rf'(?:抽样|复核|抽检)表有\s*(?P<total>{COUNT})\s*行[；;，,。]\s*'
    rf'其中\s*(?P<repeated>{COUNT})\s*行是同一工件同次(?:复查|复检)的重复导出[，,]\s*'
    rf'另\s*(?P<independent>{COUNT})\s*行各自独立。\s*'
    r'(?:对应)?独立记录(?:一共)?有多少(?:条|行)?[？?。]?'
)


def before_effective_day(work_day, effective):
    if effective.startswith('下周'):
        return work_day.startswith('周')
    if work_day.startswith('周') or effective.startswith('周'):
        return False
    try:
        return date.fromisoformat(work_day) < date.fromisoformat(effective)
    except ValueError:
        return False


def design_change(source):
    match = DESIGN_CHANGE.fullmatch(source)
    if (not match or match['work_day'] != match['asked_day']
            or match['current'] == match['next'] or match['next'] != match['preview']
            or match['next'] != match['asked_revision']
            or not before_effective_day(match['work_day'], match['effective'])):
        return None
    text = (
        f'变更 {match["change"]} 已批准，ERP 预录 {match["next"]} 版属于登记。'
        f'就本案而言，车型 {match["vehicle"]} 的新工单从 {match["effective"]} 起使用 {match["next"]} 版。'
        f'{match["work_day"]} 的在制件按原工单 {match["current"]} 版核对，当日不能直接按 {match["next"]} 版判。\n'
        f'仓库核对车型 {match["vehicle"]}、受影响料号、批次、版次及库存，分开标识新旧物料。'
        '现场追到对应工单，列明受影响的在制件。库存、在制件的处理或切换经授权确认过渡方案后执行。'
    )
    return Decision('design_effectivity_scope', text,
                    references(source, match, 'change', 'next', 'effective', 'vehicle', 'work_day', 'current', 'preview'))


def simulation_change(source):
    match = SIMULATION_CHANGE.fullmatch(source)
    if not match:
        return None
    return Decision(
        'simulation_validation_before_change',
        f'“{match["claim"]}”是仿真给出的验证方向。样件材料批和固定方式与量产不一致，'
        '承载或变形表现仍需在目标工况复核。\n'
        '先把试制和仿真的材料、固定方式、加载条件与量产目标对齐，'
        '用对应样件实测关键指标，记录各项差异并复核能否达到设计要求。'
        '以验证结果提交本项目的工程变更审批，获批准后按生效版本更新图样。',
        references(source, match, 'claim', 'gap'),
    )


def count_difference(later, earlier, reference):
    delta = later - earlier
    label = '多' if delta > 0 else '少'
    return f'较{reference}{label} {abs(delta)} 件' if delta else f'与{reference}数量一致'


def order_reconciliation(source):
    match = ORDER_RECONCILIATION.fullmatch(source)
    if not match:
        return None
    fields = ('ordered', 'received', 'accepted', 'invoiced')
    ordered, received, accepted, invoiced = (int(match[key]) for key in fields)
    if accepted > received:
        quality = (f'验收通过记录 {accepted} 件多于实收 {received} 件，两条记录口径冲突。'
                   '先隔离待核并按同一批次查实收和来料检验原件。')
    elif received > accepted:
        quality = (f'实收 {received} 件中只有 {accepted} 件有通过记录。'
                   f'其余 {received - accepted} 件隔离待处置，依据同批检验结果再定状态。')
    else:
        quality = f'实收与通过数量均为 {received} 件，质量核对同批检验明细与放行授权。'
    text = (
        f'采购核对订单 {ordered} 件和实收 {received} 件，{count_difference(received, ordered, "订单")}。'
        '查收货明细及订单变更。\n'
        f'质量核对验收记录。{quality}\n'
        f'财务核对发票 {invoiced} 件，{count_difference(invoiced, received, "实收")}。'
        '按授权逐行核对订单、收货及发票，保留检验通过状态和差异，交对应岗位处理后再决定结算。'
    )
    return Decision('order_receipt_invoice_reconciliation', text, references(source, match, *fields))


def replacement_trace(source):
    match = REPLACEMENT.fullmatch(source)
    if not match:
        return None
    return Decision(
        'component_replacement_trace',
        '以同一 VIN 关联车辆、旧件序列号、新件序列号、换件时点和工位。'
        'MES 现有扫描只留作新件记录。查原装配、拆件或返修记录补旧件序列号和换件时点，缺项挂待核。\n'
        '归档换件事件并保留原装关系。再取同一 VIN 在换件之后的下线功能检测结果，'
        '核对检测项目、测试记录时点及适用检验方案和版本。补齐这些关联后才能确认本次换件的验证记录。',
        references(source, match, 'component', 'record'),
    )


def observed_rate(value):
    numerator, denominator = (int(part) for part in value.split('/'))
    if not 0 <= numerator <= denominator:
        raise ValueError('Sample count is inconsistent')
    return Fraction(100 * numerator, denominator) if denominator else None


def metric(value, unit):
    if value is None:
        return '无样本，无法计算'
    rounded = f'{Decimal(value.numerator) / value.denominator:.2f}'.rstrip('0').rstrip('.')
    prefix = '' if Fraction(rounded) == value else '约 '
    return f'{prefix}{rounded}{unit}'


def reinspection_handoff(source):
    match = REINSPECTION_HANDOFF.fullmatch(source)
    if not match:
        return None
    total_field = next((field for field in ('received', 'claimed', 'total') if match[field] is not None), None)
    total = int(match[total_field]) if total_field else None
    proof = references(source, match, *([total_field] if total_field else []), 'rows')
    rows = list(REINSPECTION_ROW_FIELDS.finditer(match['rows']))
    counts = {row.lastgroup: int(row['count']) for row in rows}
    if len(counts) != len(rows):
        return Decision('reinspection_handoff', '同一状态重复列出，需先按本轮工件去重并核对各组的件数，再填有效签核覆盖率和待办。', proof)
    subtotal = sum(counts.values())
    if total is not None and subtotal != total:
        return Decision('reinspection_handoff',
                        f'台账总数为 {total} 件，所列分组共 {subtotal} 件。'
                        '请先核对同一轮次的总件数、重复或未登记状态，签核覆盖率和交班分组待核。', proof)

    signed = counts.get('signed')
    if total == 0:
        return Decision('reinspection_handoff', '本轮台账为 0 件，签核覆盖率无分母，本轮无交班待办。', proof)
    if signed is None or total is None:
        missing = '、'.join(label for value, label in ((signed, '有效签核件数'), (total, '本轮台账总件数'))
                           if value is None)
        coverage = f'有效签核覆盖率待核，缺{missing}。'
    else:
        ratio = f'{signed}/{total}'
        coverage = f'有效签核覆盖率为 {ratio}，{metric(observed_rate(ratio), "%")}。'
    tasks = []
    for row in rows:
        state, count = row.lastgroup, int(row['count'])
        if state == 'signed' or count == 0:
            continue
        label = row[state]
        action = REINSPECTION_READING_ACTION if label.endswith('设备读数') else REINSPECTION_ACTIONS[state]
        tasks.append(f'{count} 件{label}。{action}')
    if total is not None and signed == total:
        tasks.append('本轮台账无交班待办。')
    elif match['claimed']:
        tasks.append('现有记录不足以支持交班清单的“全部复检”，请核对该表述。')
    return Decision('reinspection_handoff', '\n'.join([coverage, *tasks]), proof)


def disposition_handoff(source):
    match = DISPOSITION_HANDOFF.fullmatch(source)
    if not match:
        return None
    total, signed = int(match['total']), int(match['signed'])
    rejected, untested = (int(SMALL_COUNTS.get(match[key], match[key])) for key in ('rejected', 'untested'))
    proof = references(source, match, 'total', 'signed', 'rejected', 'untested')
    if signed + rejected + untested != total:
        return Decision('inspection_disposition_handoff', '分组件数与总件数不符，请先核同批工件及重复计数，签核覆盖率待核。', proof)
    if total == 0:
        return Decision('inspection_disposition_handoff', '本批外观判定共 0 件，有效签核覆盖率无分母。', proof)
    ratio = f'{signed}/{total}'
    lines = [f'有效签核覆盖率为 {ratio}，{metric(observed_rate(ratio), "%")}。']
    if rejected:
        lines.append(f'{rejected} 件已有仪器判退记录、尚未签核。核对本件的判退记录，由授权人员签核并按判退结论处置。')
    if untested:
        lines.append(f'{untested} 件尚未检测。安排实际检测，保留结果，再由授权人员按结果签核。')
    return Decision('inspection_disposition_handoff', '\n'.join(lines), proof)


def inspection_rate_change(source):
    match = LIGHTING_RECHECK.fullmatch(source) or PAIRED_FILTER.fullmatch(source)
    if not match:
        return None
    try:
        before, after = (observed_rate(match[key]) for key in ('before', 'after'))
    except ValueError:
        return None
    if before is None or after is None:
        return None
    diff = after - before
    direction = '上升' if diff > 0 else '下降' if diff < 0 else '变化'
    rates = f'{match["before"]}（{metric(before, "%")}）到 {match["after"]}（{metric(after, "%")}），{direction} {metric(abs(diff), " 个百分点")}。'
    if match.re is LIGHTING_RECHECK:
        return Decision(
            'lighting_recheck_comparison',
            f'按题面回检记录，比例从 {rates}照度与班次同时变化，现有对照不足以把变化归因于换灯。\n'
            '用同批可比件配对，或在各班次内交叉分配两档照度。固定采集条件、检验人员和人工判据，'
            '仅改变照度，由同一版人工判据复检并比较。',
            references(source, match, 'before', 'after', 'changes'),
        )
    if int(match['before'].split('/')[1]) != int(match['after'].split('/')[1]):
        return Decision('paired_filter_comparison', f'按所给计数，判退率从 {rates}两侧分母不同，需核实配对记录及缺项后再判断过滤器效果。',
                        references(source, match, 'before', 'after', 'control'))
    relative = (f'相对{direction} {metric(100 * abs(diff) / before, "%")}。' if before
                else '原判退率为 0，相对变化率无分母。')
    effect = f'支持本批对照中，过滤器变更使人工判退率{direction}。' if diff else '本批对照未观察到判退率变化。'
    return Decision(
        'paired_filter_comparison', f'人工判退率从 {rates}{relative}同批配对、盲审且只变过滤器，{effect}跨批效果需在独立批次验证。',
        references(source, match, 'before', 'after', 'control'),
    )


def review_count_comparison(source):
    match = REVIEW_COUNTS.fullmatch(source)
    if not match:
        return None
    previous, current, reviewed = (int(match[key]) for key in ('previous', 'current', 'reviewed'))
    proof = references(source, match, 'before', 'after')
    if reviewed > current:
        return Decision('review_count_comparison',
                        f'本周人工结论 {reviewed} 件多于触发复核 {current} 件。先核对是否同一批记录，再比较复核或误报。', proof)
    return Decision(
        'review_count_comparison',
        f'触发复核件数从上周 {previous} 件到本周 {current} 件，本周{count_difference(current, previous, "上周")}。'
        f'上周触发件均有人工判定，本周已有 {reviewed} 件有结论，还有 {current - reviewed} 件缺人工结论。'
        '现有数字只能比较触发件数，误报数和误报率均无法确认。'
        '补齐本周未完成的人工判定，核对两周同一工位和统计口径下的正常受检件总数，再以误报件数除以正常受检件数。',
        proof,
    )


def inspection_model_comparison(source):
    match = INSPECTION_MODEL_COMPARISON.fullmatch(source)
    if not match or match['first_part'] == match['second_part']:
        return None
    return Decision(
        'inspection_model_comparison',
        f'原对照分别使用{match["first_part"]}与{match["second_part"]}，人工验收口径也变了，合格率差不能归因于模型。\n'
        '先留出同一批独立、未用于调参的工件图，覆盖目标工位和部位，固定同一版人工判定作为对照。'
        '甲乙模型使用完全相同的图像输入和裁剪，固定提示词、解码设置与判定阈值，只换模型。'
        '对照人工结论逐件核对两版输出，按工件和部位分别统计漏报、误报及分母。',
        references(source, match, 'first', 'second', 'criteria'),
    )


def normal_aoi_rechecks(source):
    match = AOI_NORMAL_ONLY.fullmatch(source)
    if not match:
        return None
    try:
        before, after = (observed_rate(match[key]) for key in ('before', 'after'))
    except ValueError:
        return None
    discrepancy = ('按所给分母计算，复核率并未下降，需核对“降到”的记录口径。'
                   if before is not None and after is not None and before <= after else '')
    return Decision(
        'aoi_denominator_review',
        f'正常样件改灯前送复核 {match["before"]}，即 {metric(before, "%")}。'
        f'改灯后为 {match["after"]}，即 {metric(after, "%")}。{discrepancy}'
        '当班可确认的异常样件数为 0，漏检率无分母，无法判断漏检是否改善。\n'
        '按同件或可比的独立样本留出异常和正常件。除待比较的照明外，固定阈值、采集条件及分流规则。'
        '让质检员在不看模型结果的情况下盲核，再按各自分母分别统计漏检和正常样件额外复核。',
        references(source, match, 'condition', 'before', 'after', 'positive'),
    )


def rework_trend(source):
    match = REWORK_MIX.fullmatch(source)
    if not match:
        return None
    first, second, changed = (' '.join(match[key].split()) for key in ('first', 'second', 'changed'))
    if first.replace(' ', '') == second.replace(' ', '') or changed.replace(' ', '') not in {
        first.replace(' ', ''), second.replace(' ', '')
    }:
        return None
    try:
        before, after = (observed_rate(match[key]) for key in ('before', 'after'))
    except ValueError:
        return None
    text = (f'{first}返修 {match["before"]}，即 {metric(before, "%")}。'
            f'{second}返修 {match["after"]}，即 {metric(after, "%")}。')
    if before is not None and after is not None:
        delta = after - before
        if delta == 0:
            text += '两组本次观察率相同。'
        else:
            direction = '高' if delta > 0 else '低'
            text += f'{second}本次观察值较{first}{direction} {metric(abs(delta), " 个百分点")}。'
    text += (f'{changed}改变了产品组合，只能描述这两组样本，不能据此预测未来总体良率或确定原因。'
             '后续按车型或同工况分层，留存组合占比与连续时段，统一返修定义和分母，再做同口径比较。')
    return Decision('rework_mix_trend', text,
                    references(source, match, 'first', 'before', 'second', 'after', 'changed'))


def clock_offset(source):
    match = CLOCK_OFFSET.fullmatch(source)
    if not match:
        return None
    hours, minutes, seconds = map(int, match['clock_time'].split(':'))
    offset = int(match['offset'])
    if hours >= 24 or minutes >= 60 or seconds >= 60 or offset >= 86_400:
        return None
    seconds_of_day = hours * 3600 + minutes * 60 + seconds
    fast = match['direction'] == '快'
    day, seconds_of_day = divmod(seconds_of_day + (-offset if fast else offset), 86_400)
    hours, remainder = divmod(seconds_of_day, 3600)
    minutes, seconds = divmod(remainder, 60)
    day_label = {-1: '前一日 ', 0: '', 1: '次日 '}[day]
    operation = '减去' if fast else '加上'
    text = (f'{match["clock"]}时钟比 {match["reference"]} {match["direction"]} {offset} 秒，'
            f'从记录 {match["clock_time"]} {operation} {offset} 秒，'
            f'对应 {match["reference"]} 时间为 {day_label}{hours:02d}:{minutes:02d}:{seconds:02d}。')
    return Decision('clock_reference_offset', text,
                    references(source, match, 'clock', 'reference', 'direction', 'offset', 'clock_time'))


def repeated_exports(source):
    match = REPEATED_EXPORTS.fullmatch(source)
    if not match:
        return None
    total, repeated, independent = (int(match[key]) for key in ('total', 'repeated', 'independent'))
    if repeated < 2 or total != repeated + independent:
        return None
    text = (f'同一工件同次复查的 {repeated} 行保留为原始导出记录，去重统计时计 1 条。'
            f'另 {independent} 行各计 1 条，独立记录为 1＋{independent}＝{independent + 1} 条。')
    return Decision('repeated_export_count', text,
                    references(source, match, 'total', 'repeated', 'independent'))


def check_business_evidence(question):
    return (design_change(question) or simulation_change(question)
            or order_reconciliation(question) or replacement_trace(question)
            or reinspection_handoff(question) or disposition_handoff(question)
            or normal_aoi_rechecks(question) or rework_trend(question)
            or inspection_rate_change(question) or review_count_comparison(question)
            or inspection_model_comparison(question) or clock_offset(question) or repeated_exports(question))
