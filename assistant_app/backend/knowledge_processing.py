"""Bounded background extraction. Every image is a source asset, not a PDF figure.

The overview and high-resolution tiles retain coordinates. Model observations are
never automatically promoted to approved process knowledge. Inference intents
are durable before HTTP; unknown calls require an explicit operator decision.
"""
import asyncio
import base64
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import os
import warnings
import zipfile
import xml.etree.ElementTree as ET

from PIL import Image, ImageOps
from pydantic import ValidationError

from .model_clients import ModelError, vision_artifact_state
from .runtime_prompts import policy_metadata, prompts
from .schemas import VisionEvidence
from .sessions import uid
from .visual_units import canonical_units
from .knowledge_sources import label_pages, parse_knowledge_evidence, SOURCE_PARSER_VERSION

IMAGE_TYPES = {'.png': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG', '.webp': 'WEBP', '.bmp': 'BMP', '.tif': 'TIFF', '.tiff': 'TIFF', '.gif':'GIF', '.avif':'AVIF'}
DOCUMENT_TYPES = {'.txt', '.md', '.csv', '.json', '.jsonl', '.pdf', '.docx'}


def original_bounds(bounds,size,orientation):
    """Map half-open display rectangles back to immutable source pixel edges."""
    w,h=size
    transforms={1:lambda x,y:(x,y),2:lambda x,y:(w-x,y),3:lambda x,y:(w-x,h-y),
        4:lambda x,y:(x,h-y),5:lambda x,y:(y,x),6:lambda x,y:(y,h-x),
        7:lambda x,y:(w-y,h-x),8:lambda x,y:(w-y,x)}
    a,b,c,d=bounds;points=[transforms[orientation](x,y) for x,y in [(a,b),(a,d),(c,b),(c,d)]]
    return [min(x for x,y in points),min(y for x,y in points),max(x for x,y in points),max(y for x,y in points)]


def appearance_features(image):
    import math
    pixels = image.convert('RGB').resize((32, 32))
    histogram = pixels.histogram()
    color = [sum(histogram[c*256+i:c*256+i+16])/1024 for c in range(3) for i in range(0,256,16)]
    gray = list(pixels.convert('L').resize((8,8)).get_flattened_data())
    mean = sum(gray)/64
    structure = [(p-mean)/255 for p in gray]
    vector = color+structure
    norm = math.sqrt(sum(v*v for v in vector)) or 1
    return [v/norm for v in vector]


def prepare(store, row, path):
    ext = Path(row['filename']).suffix.lower()
    if ext in IMAGE_TYPES:
        return image_parts(store, row, path)
    pages = []
    if ext == '.pdf':
        from pypdf import PdfReader
        reader = PdfReader(path)
        if reader.is_encrypted or len(reader.pages) > 200:
            raise ValueError('PDF加密或超过200页，需另行核对')
        total = 0
        for index, page in enumerate(reader.pages):
            text = page.extract_text() or ''
            total += len(text)
            if total > 200000:
                raise ValueError('PDF文本超过20万字符，请拆分资料；未静默截断')
            pages.append({'text': text, 'location': f'PDF第{index+1}页'})
        if not any(p['text'].strip() for p in pages):
            raise ValueError('扫描PDF没有文字层；请导出各页图片后导入，未冒充OCR完成')
    elif ext == '.docx':
        with zipfile.ZipFile(path) as archive:
            if (len(archive.infolist()) > 2000 or sum(i.file_size for i in archive.infolist()) > 50*1024**2
                    or any('..' in Path(i.filename).parts or i.filename.startswith('/') for i in archive.infolist())):
                raise ValueError('DOCX解压大小或路径不安全')
            raw = archive.read('word/document.xml')
            if b'<!DOCTYPE' in raw or b'<!ENTITY' in raw:
                raise ValueError('DOCX不接受外部实体')
            root = ET.fromstring(raw)
        ns = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
        body = root.find(ns+'body')
        for index, child in enumerate(body if body is not None else []):
            if child.tag == ns+'tbl':
                text = '\n'.join(' | '.join(''.join(cell.itertext()) for cell in tr.findall(ns+'tc'))
                                 for tr in child.findall(ns+'tr'))
                location = f'DOCX表格块{index+1}；单元格以竖线分隔'
            else:
                text = ''.join(t.text or '' for t in child.iter(ns+'t'))
                location = f'DOCX段落块{index+1}'
            pages.append({'text': text, 'location': location})
    else:
        if path.stat().st_size > 2*1024**2:
            raise ValueError('文本资料超过2MiB，请拆分；原件已保留')
        text = path.read_text(encoding='utf-8-sig')
        if ext == '.json':
            text = json.dumps(json.loads(text), ensure_ascii=False, indent=2)
        pages = [{'text': text, 'location': '原文件文本；CSV按原行列保存'}]
    if sum(len(p['text']) for p in pages) > 200000:
        raise ValueError('解析文本超过20万字符，请拆分资料')
    if not any(p['text'].strip() for p in pages):
        raise ValueError('没有可检索文字；原件仍保留')
    return pages, [], '文字提取完成；原文未作事实真实性或工艺批准认证'


def image_parts(store, row, path):
    parts, notes, frames = [], [], 0
    with warnings.catch_warnings():
        warnings.simplefilter('error', Image.DecompressionBombWarning)
        with Image.open(path) as image:
            if image.format not in set(IMAGE_TYPES.values()):
                raise ValueError('原件不是已支持的安全光栅图片编码')
            if image.format != IMAGE_TYPES[Path(row['filename']).suffix.lower()]:
                notes.append(f'扩展名{Path(row["filename"]).suffix}与真实{image.format}编码不符；按真实编码读取，原始字节不变')
            frames = getattr(image, 'n_frames', 1)
            if frames > (200 if image.format=='GIF' else 20):
                raise ValueError('图片页数/动画帧数超过当前处理上限，请拆分；原件已保留')
            if frames>1:notes.append(f'{frames}页/帧，按原顺序逐页/帧处理；区域覆盖以各位置记录为准')
            for frame in range(frames):
                image.seek(frame)
                width, height = image.size
                if width*height > store.settings.knowledge_pixels:
                    raise ValueError('图片像素超出当前处理上限；原件已保留，需明确裁剪方案')
                # Conversion is only for model/display derivatives. Original bytes are immutable.
                mode = image.mode
                raw_size=image.size;orientation=image.getexif().get(274,1)
                if orientation not in range(1,9):raise ValueError('EXIF方向未识别，需核对原图坐标')
                source = ImageOps.exif_transpose(image.copy())
                width,height=source.size
                if source.mode in ('I;16', 'I;16L', 'I;16B', 'I', 'F'):
                    low, high = source.getextrema()
                    if high > low:
                        import math
                        if not math.isfinite(low) or not math.isfinite(high):
                            raise ValueError('灰度原图包含非有限值，需人工核对显示映射')
                        source = source.convert('F').point(lambda p: (p-low)*255/(high-low)).convert('L')
                    else:
                        source = source.convert('L')
                    notes.append(f'第{frame+1}页仅显示副本按灰度范围{low}—{high}映射到8位，原件不变')
                source = source.convert('RGB')
                views = [('overview', source.copy(), [0, 0, width, height])]
                if width > 1200 or height > 1200:
                    # Overlapping tiles avoid discarding tiny defects/text through overview downsampling.
                    for y in range(0, height, 960):
                        for x in range(0, width, 960):
                            bounds = [x, y, min(x+1024, width), min(y+1024, height)]
                            views.append((f'x{x}-y{y}', source.crop(bounds), bounds))
                            if len(views) > store.settings.knowledge_max_parts:
                                break
                        if len(views) > store.settings.knowledge_max_parts:
                            break
                for name, pixels, bounds in views:
                    if len(parts) >= store.settings.knowledge_max_parts:
                        notes.append('区域数量达到当前上限；未覆盖全部细节，需补充明确区域或拆分图片')
                        break
                    pixels.thumbnail((1024, 1024))
                    orient=f'-o{orientation}' if orientation!=1 else ''
                    filename = f'{row["id"]}{orient}-p{frame+1}-{name}.png'
                    output = store.root/'previews'/filename
                    if not output.exists():
                        with output.open('xb') as target:
                            __import__('os').chmod(target.name, 0o600)
                            pixels.save(target, format='PNG')
                    raw=original_bounds(bounds,raw_size,orientation)
                    location=f'图片第{frame+1}页/{name}；原坐标{raw}'
                    if orientation!=1:location+=f'；EXIF方向{orientation}校正坐标{bounds}'
                    parts.append({'path': str(output), 'location':location,'raw_bounds':raw,'display_bounds':bounds,
                                  'original_size': list(raw_size),'display_size':[width,height], 'source_mode': mode,'exif_orientation':orientation})
                    store.execute('INSERT OR REPLACE INTO image_features VALUES (?,?,?)',
                                  (row['id'], filename, json.dumps(appearance_features(pixels))))
    return [], parts, '；'.join(dict.fromkeys(notes)) or f'{frames}页原图；包含总览及所需局部，观察未经人工确认'


class KnowledgeWorker:
    def __init__(self, store, models, chat_slots, inference_settings=None):
        self.store, self.models, self.chat_slots = store, models, chat_slots
        self.inference_settings = inference_settings or store.settings
        self.task = None
        self.next_model_probe = 0
        self.model_ready_until = 0
        self.probe_lock = asyncio.Lock()

    def start(self):
        async def pool():
            await asyncio.gather(*(self.serve() for _ in range(self.store.settings.knowledge_concurrency)))
        self.task = asyncio.create_task(pool())

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def serve(self):
        while True:
            try:
                did_work = await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                did_work = False  # One rejected source never kills future batches.
            await asyncio.sleep(.1 if did_work else 2)

    def replay_response(self,cache_key):
        # Only an explicit operator continuation can make a failed response
        # eligible. Unknown calls are never adopted or resent in the background.
        for call in self.store.rows("SELECT * FROM calls WHERE cache_key=? AND state='operator_retry' ORDER BY created DESC",(cache_key,)):
            path=self.store.root/'model-responses'/(call['id']+'.json')
            if not path.is_file():continue
            raw=json.loads(path.read_text())
            if raw['call_id']!=call['id'] or raw['cache_key']!=cache_key or raw['record_id']!=call['record_id']:
                raise ValueError('已保存的模型响应身份与调用账本不一致')
            try:
                evidence,adjustments=parse_knowledge_evidence(raw['answer'])
                if evidence.image_id!=call['id']:raise ValueError('response_image_id_mismatch')
            except (ValidationError,ValueError,TypeError) as exc:
                with self.store.tx() as db:
                    self.store.audit(db,'system:response-reparser','model.response_reparse_rejected',call['record_id'],
                        {'call_id':call['id'],'error_type':type(exc).__name__,'adopted':False})
                continue
            observation,changes=canonical_units(evidence.model_dump())
            observation.update(inference=raw['inference'],unit_changes=changes,human_verified=False,
                               source_field_adjustments=adjustments,source_parser_version=SOURCE_PARSER_VERSION)
            with self.store.tx() as db:
                self.store.audit(db,'system:response-reparser','model.response_reparsed',call['record_id'],
                    {'call_id':call['id'],'previous_result':call['result'],'new_http_request':False,
                     'human_content_confirmation':False})
                db.execute("UPDATE calls SET state='completed',result=? WHERE id=? AND state='operator_retry'",
                    (json.dumps(observation,ensure_ascii=False),call['id']))
            return observation
        return None

    async def model_ready(self):
        clock=__import__('time').monotonic
        if clock()<self.next_model_probe:return False
        if clock()<self.model_ready_until:return True
        async with self.probe_lock:
            if clock()<self.next_model_probe:return False
            if clock()<self.model_ready_until:return True
            if await self.models.available('vision'):
                self.model_ready_until=clock()+30
                return True
            self.next_model_probe=clock()+10
            return False

    async def tick(self):
        store = self.store
        if store.processing_paused():return False
        with store.tx() as db:
            selected=db.execute("SELECT r.*,a.path,a.sha FROM records r JOIN assets a ON a.id=r.asset_id "
                "WHERE r.state IN ('queued','awaiting_model','awaiting_budget') "
                "ORDER BY CASE r.state WHEN 'queued' THEN 0 ELSE 1 END,r.created LIMIT 1").fetchone()
            if not selected:return False
            row=dict(selected);ident=row['id']
            db.execute("UPDATE records SET state='parsing' WHERE id=?",(ident,))
        try:
            importer = store.one('SELECT id,username,admin,revision FROM users WHERE id=? AND active=1', (row['author'],))
            if not importer:
                raise ValueError('导入账户已停用，后台任务暂停采用该授权')
            store.require(importer, row['base_id'], write=True)
            path = store.root/row['path']
            if hashlib.sha256(await asyncio.to_thread(path.read_bytes)).hexdigest() != row['sha']:
                raise ValueError('原件哈希校验失败')
            signature = json.dumps([row['sha'],store.settings.knowledge_max_parts,store.settings.knowledge_pixels,'industrial-image-v2-original-coordinates'])
            prepared = store.one('SELECT payload FROM preparations WHERE record_id=? AND signature=?', (ident,signature))
            if prepared:
                pages,parts,note = json.loads(prepared['payload'])
                for part in parts:part['path']=str(store.root/part['path'])
            else:
                pages, parts, note = await asyncio.to_thread(prepare, store, row, path)
                saved_parts = [{**p,'path':str(Path(p['path']).relative_to(store.root))} for p in parts]
                store.execute('INSERT OR REPLACE INTO preparations VALUES (?,?,?)', (ident,signature,json.dumps([pages,saved_parts,note],ensure_ascii=False)))
            pages=label_pages(json.loads(row['metadata']))+pages
            if parts:
                settings = self.inference_settings
                if settings.vision_mode == 'approved_cloud' and not store.settings.knowledge_allow_cloud:
                    store.execute("UPDATE records SET state='awaiting_model',detail=? WHERE id=?",
                                  ('批量资料未获云端外发授权；请配置本地视觉或明确启用知识库云端处理', ident))
                    return False
                if vision_artifact_state(settings) not in ('vision_base', 'approved_cloud', 'finetuned_lora', 'finetuned_merged'):
                    raise ModelError('artifact_unverified', '视觉产物未通过身份核验')
                _, vision_prompt = prompts(settings.industry_policy)
                policy = policy_metadata(settings.industry_policy)
                store.execute("UPDATE records SET state='analyzing' WHERE id=?", (ident,))
                for part in parts:
                    if store.processing_paused():
                        store.execute("UPDATE records SET state='queued',detail='处理暂停；已完成区域调用保留' WHERE id=? AND version=? AND state='analyzing'",(ident,row['version']))
                        return False
                    store.require(importer, row['base_id'], write=True)
                    proof = settings.vision_verification_file
                    artifact_hash = hashlib.sha256(proof.read_bytes()).hexdigest() if proof and proof.is_file() else str(settings.vision_model_path)
                    cache_key = hashlib.sha256(json.dumps([row['base_id'], row['sha'], part['location'],
                        settings.vision_served_model, settings.vision_model_base_url, artifact_hash, str(settings.vision_adapter_path), policy,
                        settings.vision_max_output_tokens], sort_keys=True).encode()).hexdigest()
                    cached = store.one("SELECT result FROM calls WHERE cache_key=? AND state='completed' ORDER BY created DESC LIMIT 1", (cache_key,))
                    if not cached:
                        replayed=self.replay_response(cache_key)
                        if replayed is not None:cached={'result':json.dumps(replayed,ensure_ascii=False)}
                    if cached:
                        observation = json.loads(cached['result'])
                    else:
                        if store.one("SELECT id FROM calls WHERE cache_key=? AND state IN ('reserved','unknown')", (cache_key,)):
                            store.execute("UPDATE records SET state='unknown',detail='此区域已有未知调用；请核对后明确重试' WHERE id=?", (ident,))
                            return False
                        if not await self.model_ready():
                            store.execute("UPDATE records SET state='awaiting_model',detail='视觉端点尚未就绪；已完成区域保留' WHERE id=?", (ident,))
                            return False
                        call = uid()
                        day = datetime.now(timezone.utc).date().isoformat()
                        with store.tx() as db:
                            db.execute('INSERT OR IGNORE INTO budgets VALUES (?,0)', (day,))
                            if db.execute('SELECT used FROM budgets WHERE day=?', (day,)).fetchone()[0] >= settings.knowledge_daily_calls:
                                db.execute("UPDATE records SET state='awaiting_budget',detail='今日知识库推理额度已用完；已完成区域保留' WHERE id=?", (ident,))
                                return False
                            db.execute('UPDATE budgets SET used=used+1 WHERE day=?', (day,))
                            db.execute('INSERT INTO calls VALUES (?,?,?,?,?,?)', (call, ident, cache_key, 'reserved', '', __import__('time').time()))
                        try:
                            raw = await asyncio.to_thread(Path(part['path']).read_bytes)
                            # Formatting guidance is only for an explicitly
                            # continued, schema-invalid call. It changes no
                            # evidence rules and cannot authorize a retry.
                            previous=store.one("SELECT result FROM calls WHERE cache_key=? AND state='operator_retry' ORDER BY created DESC LIMIT 1",(cache_key,))
                            format_retry=bool(previous and json.loads(previous['result']).get('error_code') in ('ValidationError','JSONDecodeError'))
                            question='读取此工业原图或局部的可见内容、文字与外观线索；不得推断唯一根因、性能或批准状态。'+part['location']
                            if format_retry:
                                question+=' 格式复核：extracted_fields每项只允许label、raw_text、value_text、unit_text、location、status这6个固定键，图中文字只能放在值中，不能作为JSON键。无确定值或单位仍须保留对应键并填null。visible_observations不得为空；空白或纯色图只描述实际空白/颜色，不编造对象。'
                            async with self.chat_slots:
                                answer, info = await self.models.call('vision', [
                                    {'role': 'system', 'content': vision_prompt},
                                    {'role': 'user', 'content': [
                                        {'type': 'text', 'text': json.dumps({'image_id': call, 'order': 1,
                                            'question': question}, ensure_ascii=False)},
                                        {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,'+base64.b64encode(raw).decode()}}]}], json_mode=True)
                            # A newly completed, identity-checked inference is
                            # fresh readiness evidence. A transient directory
                            # probe failure must not outlive a later success.
                            self.model_ready_until=__import__('time').monotonic()+30
                            self.next_model_probe=0
                            response_file=store.root/'model-responses'/(call+'.json')
                            temporary=response_file.with_suffix('.pending')
                            with temporary.open('x') as response_out:
                                os.chmod(temporary,0o600)
                                json.dump({'call_id':call,'record_id':ident,'cache_key':cache_key,
                                    'answer':answer,'inference':info,
                                    'format_guidance_version':'fixed-ocr-keys-v1' if format_retry else None},response_out,ensure_ascii=False)
                                response_out.flush();os.fsync(response_out.fileno())
                            os.replace(temporary,response_file)
                            evidence,adjustments = parse_knowledge_evidence(answer)
                            if evidence.image_id != call:
                                raise ValueError('图像身份不匹配')
                            observation, changes = canonical_units(evidence.model_dump())
                            observation.update(inference=info, unit_changes=changes, human_verified=False,
                                               source_field_adjustments=adjustments,source_parser_version=SOURCE_PARSER_VERSION)
                            store.execute("UPDATE calls SET state='completed',result=? WHERE id=?",
                                          (json.dumps(observation, ensure_ascii=False), call))
                        except BaseException as exc:
                            if isinstance(exc,ModelError) and exc.code in ('model_unavailable','model_http_error'):
                                self.model_ready_until=0;self.next_model_probe=__import__('time').monotonic()+10
                            failure={'error_code':exc.code if isinstance(exc,ModelError) else type(exc).__name__,'adopted':False}
                            if getattr(exc,'transport_type',None):failure['transport_type']=exc.transport_type
                            if getattr(exc,'http_status',None) is not None:failure['http_status']=exc.http_status
                            if getattr(exc,'finish_reason',None) is not None:
                                failure['finish_reason']=exc.finish_reason
                                failure['has_unsupported_tool_calls']=getattr(exc,'has_unsupported_tool_calls',None)
                            if isinstance(exc,ValidationError):
                                failure['validation_fields']=[{'location':list(e['loc']),'type':e['type']} for e in exc.errors(include_input=False,include_url=False)[:20]]
                            store.execute("UPDATE calls SET state='unknown',result=? WHERE id=?",
                                (json.dumps(failure),call))
                            raise
                    pages.append({'text': json.dumps(observation, ensure_ascii=False), 'location': part['location']})
            store.require(importer, row['base_id'], write=True)
            if not store.extracted(ident, pages, note, row['version']):
                store.execute("UPDATE records SET state='failed',detail='解析期间记录版本变化；原有知识未被覆盖' WHERE id=? AND state IN ('parsing','analyzing')", (ident,))
        except asyncio.CancelledError:
            store.execute("UPDATE records SET state='unknown',detail='服务停止；原模型调用未自动重发' WHERE id=? AND state='analyzing'", (ident,))
            raise
        except Exception as exc:
            # Never persist raw upstream exception text: it may contain private endpoints or inputs.
            message = str(exc) if isinstance(exc, ValueError) and len(str(exc)) < 200 else '解析或模型调用失败；请核对格式、模型和区域调用状态'
            store.execute("UPDATE records SET state=CASE WHEN state='analyzing' THEN 'unknown' ELSE 'failed' END,detail=? WHERE id=?", (message, ident))
        return True
