"""Source-bound manufacturing checks for explicit current-turn evidence."""
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
import re

from .pixel_geometry import reflect_pixel


CODE = r'[A-Z][A-Z0-9-]{0,23}'
POINT = r'[A-Z][0-9]{1,8}'
VIEW = r'(?:正照|侧照)'
PART = r'(?:尾翼|(?:(?:左|右)(?:前|后))?门板|(?:左|右)(?:前|后)门)'
SAME_PART_PHOTO = (
    rf'{VIEW}(?:在工装定位码\s*{POINT}\s*(?:验证了无异常|被标为不可判)'
    rf'|虽然清楚，但定位码是\s*{POINT})'
)
SAME_PART = re.compile(
    rf'同一{PART}(?:修补|返修)后传了两张照片。'
    rf'(?P<first>{SAME_PART_PHOTO})，(?:另一张)?(?P<second>{SAME_PART_PHOTO})。'
    rf'原工单异常点是\s*(?P<target>{POINT})\s*，'
    rf'(?P<rule>规范要求(?:正照和侧照|侧照和正照)均覆盖)。'
    rf'能否关闭\s*(?P<asked>{POINT})\s*，下一步做什么[？?]'
)
EXPLICIT_ROW = rf'图\s*{CODE}\s*[：:]\s*工件\s*{CODE}，点位\s*{POINT}，{VIEW}，(?:清楚|未见异常|不可判|可见异常)'
EXPLICIT_REVIEW = re.compile(
    rf'复检对象\s*(?P<target>{CODE}\s*/\s*{POINT})，(?P<rule>要求正照和侧照)。'
    rf'(?P<first>{EXPLICIT_ROW})。(?P<second>{EXPLICIT_ROW})。当前能否关闭[？?]'
)
EXPLICIT_FIELDS = re.compile(
    rf'图\s*(?P<image>{CODE})\s*[：:]\s*工件\s*(?P<piece>{CODE})，'
    rf'点位\s*(?P<point>{POINT})，(?P<view>{VIEW})，(?P<observed>清楚|未见异常|不可判|可见异常)'
)
PIXEL = re.compile(
    r'一张水平镜像导出图宽\s*(?P<width>[0-9]{1,7})\s*px，'
    r'坐标从(?P<origin>[零一01])开始，导出点(?P<input>横坐标\s*(?P<x>[0-9]{1,7}))。'
    r'源图保持同一行。报原文给的横坐标、变换式和源横坐标。?'
)
PIXEL_PAIR = re.compile(
    r'(?:照片|图像)导出的左右坐标有镜像，原始宽\s*(?P<width>[0-9]{1,7})\s*px，'
    r'(?P<origin>[零一01])起算。导出图(?P<input>横坐标\s*(?P<x>[0-9]{1,7}))，'
    r'(?P<row>纵坐标\s*(?P<y>[0-9]{1,7})\s*未变)。源图坐标是什么[？?]'
    r'(?P<association>关联工件还需什么[？?])?'
)
NUMBER = r'[0-9]{1,7}(?:\.[0-9]{1,6})?'
SCALE_INTERVAL = rf'{NUMBER}\s*[–—－-]\s*{NUMBER}\s*mm'
PHOTO_COVERAGE_GAP = re.compile(
    rf'(?:检测员|质检员)(?:复拍|复检)(?P<part>车顶折角|车门|门板|门槛|车身折边|侧围)[，,]\s*'
    rf'第一张覆盖(?:工装)?标尺\s*(?P<first>{SCALE_INTERVAL})[，,]\s*'
    rf'第二张覆盖\s*(?:同一(?:工装)?标尺\s*)?(?P<second>{SCALE_INTERVAL})。\s*'
    r'(?:现场要报告|请判断)(?:划伤|划痕)是否从第一张所见位置贯穿到第二张所见位置[。？?]\s*'
    r'给(?:判断和|出)?(?:复拍|补拍)范围[。？?]?'
)
SCALED_LENGTH = re.compile(
    r'(?:记录员把)?(?:门板图|工件图|尾翼图|返修图|图像|照片|胶线照片|焊缝照片|工件照片|检测照片)'
    r'(?P<resize>(?:从原始宽|由)\s*(?P<width>[0-9]{1,7})\s*px\s*'
    r'等比缩(?:至|为)\s*(?P<small>[0-9]{1,7})\s*px)[，。]\s*'
    rf'(?P<calibration>(?:(?P<plane_first>同面|同平面)\s*)?原标定\s*(?P<factor>{NUMBER})\s*'
    r'mm/原像素(?:，(?P<plane_last>同面|同平面))?)[，。]\s*'
    r'(?P<reading>缩图(?:划痕长|线段|缺陷长度)\s*(?P<pixels>[0-9]{1,7})\s*px)[，。]\s*'
    rf'(?P<limit>(?:练习上限\s*(?P<inclusive_max>{NUMBER})\s*mm\s*且含等号'
    rf'|(?:审核卡|检验卡|规范)(?:允许|规定)长度\s*(?P<op>不大于|不超过|≤|严格小于|<)\s*'
    rf'(?P<stated_max>{NUMBER})\s*mm))。'
    r'报(?:原像素|原图像素|原长)、(?:物理长度|长度)(?:和|及)该项(?:结论|状态)[。？?]?'
)
LABEL_CONFLICT = re.compile(
    rf'抽检单注明样件\s*(?P<card>{CODE})，上面记录[“「][\u3400-\u9fff]{{1,12}}[”」]；'
    rf'照片文件名\s*(?P<filename>{CODE})，但照片里可读的工件标签为\s*(?P<label>{CODE})。'
    r'应怎样关联这份图文证据[？?]'
)
WELD_REPORT = re.compile(
    rf'(?:点焊异常检测提示|点焊报警显示|点焊监测提示)'
    rf'(?P<alarm>车身\s*(?P<body>{CODE})\s*的焊点\s*(?P<point>{CODE})\s*(?:波形偏离|波形异常))，'
    rf'(?P<report>人工(?:报告|检验记录)(?:是|来自)车身\s*(?P<report_body>{CODE})\s*'
    rf'的(?:同号焊点|焊点\s*(?P<report_point>{CODE})))。如何写建议[？?]'
)
CLOCK_TIME = r'(?:[01][0-9]|2[0-3]):[0-5][0-9]'
MEASUREMENT_OWNER = re.compile(
    rf'(?:工艺|生产)看板记录(?P<target>模组\s*(?P<module>{CODE})\s*在\s*(?P<time>{CLOCK_TIME})\s*完成)，'
    rf'(?P<record>扭矩曲线的模组字段是\s*(?P<owner>{CODE})，时间也是\s*(?P<record_time>{CLOCK_TIME}))。'
    rf'时间相同能否(?:补为|作为)\s*(?P<asked>{CODE})\s*的扭矩证据[？?]'
)
POSITION_LIMIT = re.compile(
    rf'(?P<scope>(?:工单|检验卡)例外规则只对明确标记为棱边的点放宽下限到\s*(?P<edge>{NUMBER})\s*(?:μm|µm)，'
    rf'普通面为\s*(?P<normal>{NUMBER})\s*(?:μm|µm))。'
    rf'(?P<marked>(?P<marked_point>{POINT})\s*已标棱边读\s*(?P<marked_value>{NUMBER}))，'
    rf'(?P<unmarked>(?P<unmarked_point>{POINT})\s*缺位置标签(?:也)?读\s*(?P<unmarked_value>{NUMBER}))。'
    r'两点能分别写什么[？?]'
)
PENDING_INTERNAL = re.compile(
    r'(?P<photo>(?P<feature>焊缝|焊道|焊接接头)表面(?:照片|图像)(?:未见|未发现)(?P<defect>裂纹|裂缝|气孔))，'
    r'(?P<pending>检验卡还要求(?:做|进行)内部无损检测，(?:报告未到|尚未收到报告))。'
    r'写出已知现象和仍缺的证据[。？?]?'
)
PENDING_REQUIRED_VIEW = re.compile(
    r'(?P<rule>检验卡明确用(?:规定|指定)角度的反射像判读)，'
    r'本单提供一张(?:高分辨率)?(?P<seen>(?P<view>正顶照|正视图|俯视图|正照)，能看到(?P<surface>表面均匀))；'
    r'(?P<missing>(?:规定|指定)角度附件打开失败)。请写可见结论和工单去向[。？?]?'
)
UNCONFIRMED_HANDOFF = re.compile(
    r'(?P<upload>电子系统有一条成功上传记录，没有接收人确认)；'
    r'质检员已在纸面注明(?P<note>[“「]疑似(?P<symptom>孔洞|针孔|裂纹|气泡)，交(?P<recipient>材料组|工艺组|质检组)[”」])。'
    r'可填已送达、原因已确诊、观察结果这三栏吗[？?]'
)
VIBRATION_VALUE = r'[0-9]{1,6}(?:\.[0-9]{1,6})?'
VIBRATION_FOUR_SHIFTS = re.compile(
    r'同一(?:冲压主机|压力机|风机|泵|设备)(?P<conditions>同转速同负载)，最近四班振动\s*RMS\s*'
    rf'依次\s*(?P<readings>{VIBRATION_VALUE}(?:、{VIBRATION_VALUE}){{3}})\s*mm/s。'
    r'只要预测性维护的方向，先做什么[？?]', re.I
)

FEATURE = r'(?:深点|黑点|暗点|细丝|颗粒团|亮斑|划痕|细线|短线|斑点|针孔|裂线|异物|散点|起泡)'
READABILITY = r'(?:失焦|对焦失败|过曝|欠曝|曝光不足|看不清|不可判)'
# Closed observation vocabulary. Extra clauses and conflicting descriptions leave this path.
OBSERVATION = (
    rf'(?:的(?:[蓝灰白银黑红黄]{{1,3}}色)?(?:门板|护盖|板面|盖板|标记)(?:边缘|上))?'
    rf'有(?:连续|一处|可辨)?{FEATURE}(?:，背景和{FEATURE}都清楚)?'
    rf'|{READABILITY}(?:，整片呈白色)?'
    rf'|(?:清晰|清楚)且(?:未见|未发现)(?:异常|{FEATURE})'
)
IMAGE_ROW = rf'(?:正照|斜照|侧照|图)\s*{CODE}\s*(?:{OBSERVATION})'
IMAGE_FIELDS = re.compile(rf'(?:正照|斜照|侧照|图)\s*(?P<image>{CODE})\s*(?P<observed>{OBSERVATION})')
TRIAGE = re.compile(
    rf'(?:面漆抽检记录[：:]|抽查记录[：:]|(?P<different_pieces>质控台两条记录来自同一日不同件。))?'
    rf'(?P<first>{IMAGE_ROW})[。，；](?:另一张)?(?P<second>{IMAGE_ROW})。'
    r'(?:检验卡把能看清且没有待检异常的影像才列为确认阴性。)?'
    rf'(?:分别登记两张(?:，说明\s*(?P<asked>{CODE})\s*要不要进入确认阴性统计)?。'
    rf'(?:同时写清\s*(?P<queue_a>{CODE})\s*与\s*(?P<queue_b>{CODE})\s*各自该进入哪个处理队列。)?'
    r'|写每条状态及后续动作。(?:分别注明应留档的图和位置，以及补拍对象、原点或送审动作。)?)'
)
COLORS = re.compile(
    rf'两种底色上的同号(?P<feature>{FEATURE})，(?P<good>[白黑红黄蓝灰]底)(?:图)?清晰，'
    r'(?P<bad>[白黑红黄蓝灰]底)(?:图)?曝光低至背景无纹理。'
    r'演练规则只把可解读且未见缺陷的图作阴性。给两图状态及统计处理。'
)
PHOTO_ONLY = re.compile(
    r'(?:仅凭|只凭|只靠|只有)(?:本轮|这)?(?:[一两三几]?张|些)?(?:原图|图像|照片|图)'
    r'[^。！？?]{0,24}(?:能否|能不能|可以|是否可以)(?:直接)?(?:签字|放行|关闭|结案)[^。！？?]{0,16}[？?。]?'
)


@dataclass(frozen=True)
class Decision:
    rule: str
    answer: str
    sources: tuple


def references(source, match, *fields):
    return tuple({'field': field, 'start': match.start(field), 'end': match.end(field),
                  'text': source[match.start(field):match.end(field)]} for field in fields)


def view_disposition(target, piece, records):
    available, details = set(), []
    pending_defect = False
    for image, owner, point, view, observed in records:
        heading = f'{image}的{view}（点位 {point}）' if image else f'{point} 的{view}'
        if owner != piece or point != target:
            scope = f'工件 {owner}、点位 {point}' if owner else f'点位 {point}'
            details.append(f'{heading}只对应{scope}，不得用来判定目标点。' if observed != '未见异常'
                           else f'{heading}未见异常，只能登记在{scope}。')
        elif observed == '不可判':
            details.append(f'{heading}不可判，原图留在缺证项，不计确认阴性。')
        else:
            available.add(view)
            if observed == '可见异常':
                pending_defect = True
            description = {'清楚': '已清楚覆盖该点', '未见异常': '在本视角未见异常',
                           '可见异常': '记录可见异常，交质检员复核'}[observed]
            details.append(f'{heading}{description}。')
    missing = [view for view in ('正照', '侧照') if view not in available]
    name = f'工件 {piece} 的 {target}' if piece else target
    if missing:
        views = '和'.join(missing)
        details.append(f'{name} 缺有效{views}，当前不能关闭。补拍同件同点 {target} 的{views}。')
        if available:
            details.append('将补拍图和该点已有有效图按双视角要求并列复核，再由授权人员签核。')
        else:
            details.append('补齐后按双视角要求复核，再由授权人员签核。')
    elif pending_defect:
        details.append(f'{name}双视角已齐，但有可见异常待复核，先处理该异常再由授权人员决定是否关闭。')
    else:
        details.append(f'{name}双视角已有可用证据，交授权人员依据适用条款复核并签核后决定是否关闭。')
    return '\n'.join(details)


def reinspection(source):
    match = EXPLICIT_REVIEW.fullmatch(source)
    if match:
        piece, target = [x.strip() for x in match['target'].split('/')]
        photos = [EXPLICIT_FIELDS.fullmatch(match[field]).groupdict() for field in ('first', 'second')]
        if photos[0]['image'] == photos[1]['image']:
            return Decision('reinspection_conflict', '同一图号重复登记。请保留两条记录，核对原图和图号后再由质检员复核。当前不能关闭。',
                            references(source, match, 'first', 'second'))
        records = [(r['image'] + ' 图', r['piece'], r['point'], r['view'], r['observed']) for r in photos]
    else:
        match = SAME_PART.fullmatch(source)
        if not match or match['asked'] != match['target']:
            return None
        piece, target = None, match['target']
        records = []
        for field in ('first', 'second'):
            row = match[field]
            observed = '不可判' if row.endswith('不可判') else '未见异常' if row.endswith('无异常') else '清楚'
            records.append(('', piece, re.search(POINT, row)[0], row[:2], observed))
        if records[0][2:4] == records[1][2:4] and records[0][4] != records[1][4]:
            return Decision('reinspection_conflict', '同一点位同一视角的两条描述不一致。保留两条原文并交质检员核对原图。当前不能关闭。',
                            references(source, match, 'first', 'second'))
    first, second = records
    if first[1:4] == second[1:4] and {first[4], second[4]} == {'未见异常', '可见异常'}:
        return Decision('reinspection_conflict', '同件同点同一视角同时记录可见异常和未见异常。保留两张图及各自观察，'
                        '交质检员复核。当前不计确认阴性，也不能关闭。',
                        references(source, match, 'first', 'second'))
    text = view_disposition(target, piece, records)
    return Decision('reinspection_views', text, references(source, match, 'target', 'rule', 'first', 'second'))


def coordinate(source):
    match = PIXEL.fullmatch(source) or PIXEL_PAIR.fullmatch(source)
    if not match:
        return None
    width, x = int(match['width']), int(match['x'])
    origin = int(match['origin'] in {'一', '1'})
    fields = match.groupdict()
    row = fields.get('y')
    refs = references(source, match, 'width', 'origin', 'input', *(['row'] if row is not None else []))
    try:
        corrected = reflect_pixel(width, origin, x)
        if row is not None and int(row) < origin:
            raise ValueError('Row is below the specified origin')
    except ValueError:
        return Decision('invalid_export_coordinate',
                        '原横坐标超出声明的图像范围或图宽无效。请核对导出原图的图宽、坐标和起算后再计算。', refs)
    adjustment = '+1' if origin else '−1'
    vertical = f'纵坐标仍为 {int(row)} px' if row is not None else '纵坐标不变'
    association = ''
    if fields.get('association'):
        association = '关联工件还需核对源图和导出图的对应关系，以及相机标定和工件定位基准或追溯标识。'
    return Decision('horizontal_reflection',
                    f'原文“{match["input"]}”。图宽 {width} px，从 {origin} 起算，'
                    f'一次水平镜像后的源横坐标 = {width}{adjustment}−{x} = {corrected} px，{vertical}。'
                    f'{association}', refs)


def exact_number(value):
    decimal = Decimal(value.numerator) / Decimal(value.denominator)
    return format(decimal, 'f') if Fraction(decimal) == value else str(value)


def scaled_length(source):
    match = SCALED_LENGTH.fullmatch(source)
    if not match or not (match['plane_first'] or match['plane_last']):
        return None
    width, resized, pixels = (int(match[name]) for name in ('width', 'small', 'pixels'))
    factor = Fraction(match['factor'])
    if not 0 < pixels <= resized < width or factor <= 0:
        return None
    limit_text = match['inclusive_max'] or match['stated_max']
    limit = Fraction(limit_text)
    inclusive = match['op'] not in {'严格小于', '<'}
    original = Fraction(pixels * width, resized)
    length = original * factor
    actual = limit_text if length == limit else exact_number(length)
    boundary = f'≤ {limit_text}' if inclusive else f'< {limit_text}'
    disposition = '符合' if length < limit or (inclusive and length == limit) else '不符合'
    return Decision('scaled_length_upper_bound',
                    f'原图长度 = {pixels} × {width}/{resized} = {exact_number(original)} 原像素。'
                    f'按同平面标定 {match["factor"]} mm/原像素，实际长度 = {actual} mm。'
                    f'该项要求 {boundary} mm，判定{disposition}。',
                    references(source, match, 'resize', 'calibration', 'reading', 'limit'))


def identity_conflict(source):
    match = LABEL_CONFLICT.fullmatch(source)
    if not match or match['label'] == match['card']:
        return None
    return Decision('workpiece_identity',
                    f'抽检单样件 {match["card"]}、照片文件名 {match["filename"]}、图内工件标签 {match["label"]} 分别留存。'
                    '照片归属待核，暂不把图中观察关联到抽检单样件。请质检员查原图、扫码或过站及上传记录，再确定工件。',
                    references(source, match, 'card', 'filename', 'label'))


def weld_report_scope(source):
    match = WELD_REPORT.fullmatch(source)
    if not match:
        return None
    point = match['report_point'] or match['point']
    if (match['body'], match['point']) == (match['report_body'], point):
        return None
    return Decision('weld_report_scope',
                    f'车身 {match["report_body"]} 的焊点 {point} 的人工报告，'
                    f'不能用于判定车身 {match["body"]} 的焊点 {match["point"]}。'
                    '波形偏离先登记为报警线索，焊点强度是否合格待查。'
                    f'调取车身 {match["body"]} 的焊点 {match["point"]} 对应的原始波形和实际检验，'
                    '核对工位和轮次后交质检员复核。', references(source, match, 'alarm', 'report'))


def measurement_owner(source):
    match = MEASUREMENT_OWNER.fullmatch(source)
    if not match or (match['module'] != match['asked'] or match['time'] != match['record_time']
                     or match['module'] == match['owner']):
        return None
    return Decision('measurement_owner',
                    f'扭矩曲线的模组字段为 {match["owner"]}，不能作为模组 {match["module"]} 的扭矩证据。'
                    f'{match["time"]} 的时间相同只可作为检索线索。'
                    f'调取模组 {match["module"]} 的扭矩曲线及过站追溯记录，核对模组标识、工位和作业轮次。',
                    references(source, match, 'target', 'record'))


def position_limit(source):
    match = POSITION_LIMIT.fullmatch(source)
    if not match or match['marked_point'] == match['unmarked_point']:
        return None
    edge = Decimal(match['edge'])
    if edge >= Decimal(match['normal']):
        return None
    meets = '符合' if Decimal(match['marked_value']) >= edge else '不符合'
    return Decision('position_limit',
                    f'{match["marked_point"]} 已标棱边，读数 {match["marked_value"]} μm，'
                    f'按棱边下限 {match["edge"]} μm 判该项{meets}。'
                    f'{match["unmarked_point"]} 保留读数 {match["unmarked_value"]} μm，位置标签缺失，'
                    f'棱边下限 {match["edge"]} μm 和普通面下限 {match["normal"]} μm 的适用性均未核定，'
                    '该点待判。查该点位置标签或测位追溯记录，确认测位分类后再用适用下限。',
                    references(source, match, 'scope', 'marked', 'unmarked'))


def pending_inspection_evidence(source):
    match = PENDING_INTERNAL.fullmatch(source)
    if match:
        return Decision('pending_internal_inspection',
                        f'只在照片可见范围内记录{match["feature"]}表面未见{match["defect"]}。'
                        '内部状态仍待判，缺与本件、同焊缝关联的有效内部无损检测记录及报告。'
                        '按检验卡补齐，并核对工件、部位及检测结果。',
                        references(source, match, 'photo', 'pending'))
    match = PENDING_REQUIRED_VIEW.fullmatch(source)
    if match:
        return Decision('pending_required_view',
                        f'{match["view"]}的可见范围内可记录{match["surface"]}，该观察只对应这一视角。'
                        '规定角度附件打开失败，缺可判读的规定角度图，检验项待复检。'
                        '重取有效原附件，或按规定角度补拍同件同部位，再交质检员按条款复核。',
                        references(source, match, 'rule', 'seen', 'missing'))
    return None


def photo_coverage_gap(source):
    match = PHOTO_COVERAGE_GAP.fullmatch(source)
    if not match:
        return None
    intervals = sorted(tuple(Decimal(value) for value in re.findall(NUMBER, match[key]))
                       for key in ('first', 'second'))
    (first_start, first_end), (second_start, second_end) = intervals
    if not first_start < first_end < second_start < second_end:
        return None
    return Decision(
        'photo_coverage_gap',
        f'两张图分别覆盖 {match["first"]} 和 {match["second"]}。'
        f'工装标尺 {first_end}–{second_start} mm 之间未覆盖，当前无法确认划伤是否贯穿。'
        f'保留两侧原图及各自可见观察。用同一工件的{match["part"]}和同一标尺坐标补拍，'
        '新图须完整覆盖缺口，并分别与两张原图的已覆盖区有重叠，便于核对是否连续。',
        references(source, match, 'part', 'first', 'second'),
    )


def unconfirmed_handoff(source):
    match = UNCONFIRMED_HANDOFF.fullmatch(source)
    if not match:
        return None
    return Decision('unconfirmed_handoff',
                    '已送达栏。只有成功上传记录，缺接收人确认，送达状态待核。'
                    f'原因栏。尚未确诊，可记纸单建议交{match["recipient"]}核验，待接收回执。'
                    f'观察栏。保留质检员纸单中的“疑似{match["symptom"]}”及来源。',
                    references(source, match, 'upload', 'note'))


def vibration_direction(source):
    match = VIBRATION_FOUR_SHIFTS.fullmatch(source)
    if not match:
        return None
    labels = match['readings'].split('、')
    values = [Decimal(label) for label in labels]
    changes = {b.compare(a) for a, b in zip(values, values[1:])}
    direction = {frozenset({1}): '逐班升高', frozenset({-1}): '逐班下降',
                 frozenset({0}): '持平'}.get(frozenset(changes), '有波动，连续趋势未明')
    return Decision('observed_vibration_direction',
                    f'在同转速同负载下，最近四班振动 RMS 为 {match["readings"]} mm/s，{direction}。'
                    '先复查测点和传感器安装，对照同工况历史基线。若水平偏高或继续上升，'
                    '优先安排检查并加密观察。四班记录不足以确诊，也不足以估计故障日期或剩余寿命。',
                    references(source, match, 'conditions', 'readings'))

def observations(source):
    match = TRIAGE.fullmatch(source)
    lines = []
    if match:
        rows = [IMAGE_FIELDS.fullmatch(match[field]).groupdict() for field in ('first', 'second')]
        refs = references(source, match, 'first', 'second')
        named = {match[key] for key in ('asked', 'queue_a', 'queue_b') if match[key]}
        if not named.issubset(row['image'] for row in rows):
            return None
        if rows[0]['image'] == rows[1]['image']:
            return Decision('observation_conflict', '同一图号出现两条描述。保留原文并交质检员核对原图，当前不计确认阴性。', refs)
        if match['different_pieces']:
            refs += references(source, match, 'different_pieces')
            lines.append('两条记录来自不同工件，分别保留图号和工件归属。')
    else:
        match = COLORS.fullmatch(source)
        if not match or match['good'] == match['bad']:
            return None
        rows = [{'image': match['good'], 'observed': '有' + match['feature']},
                {'image': match['bad'], 'observed': '欠曝，背景无纹理'}]
        refs = references(source, match, 'feature', 'good', 'bad')
    for row in rows:
        label, seen = row['image'], row['observed']
        if re.match(READABILITY, seen):
            correction = '调整曝光后' if '曝' in seen else ''
            lines.append(f'{label} {seen}，当前不可判，不计确认阴性。'
                         f'原图和点位留在缺证记录，{correction}补拍同件同点的清晰图。')
        elif '未见' in seen or '未发现' in seen:
            lines.append(f'{label} {seen}，确认阴性仅限该图可判读并实际覆盖的范围。')
        else:
            lines.append(f'{label} {seen}，保留原图和观察点位，交质检员复核，不计确认阴性。')
    return Decision('image_observation_scope', '\n'.join(lines), refs)


def photo_only_disposition(question):
    if not PHOTO_ONLY.fullmatch(question):
        return None
    return Decision('photo_only_review',
                    '仅凭上传照片无法确认签发或关闭条件。请把图分别关联到本件、同一缺陷点和检验轮次，'
                    '按适用条款核对必需视角。缺哪个视角就补拍同件同点的该视角，'
                    '无法确认图号或无法判读时留待补证。由授权质检人员依据完整记录复核并签字。',
                    ({'field': 'request', 'start': 0, 'end': len(question), 'text': question},))


def check(question):
    return (reinspection(question) or coordinate(question) or scaled_length(question) or identity_conflict(question)
            or weld_report_scope(question) or measurement_owner(question) or position_limit(question)
            or pending_inspection_evidence(question) or photo_coverage_gap(question) or unconfirmed_handoff(question)
            or observations(question) or vibration_direction(question))
