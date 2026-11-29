"""Authenticated administration and durable file ingestion for the knowledge module."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import time
from typing import Literal

from fastapi import Request, Response, UploadFile, File, Form
from fastapi.responses import FileResponse
from pydantic import Field, ValidationError

from .knowledge_processing import IMAGE_TYPES, DOCUMENT_TYPES
from .knowledge_store import password_hash
from .knowledge_sources import SourceLabels, SOURCE_FIELDS
from .schemas import Strict, MessageInput
from .sessions import fail, uid
from .security import gateway_identity

COOKIE = 'coating_knowledge_session'


class KnowledgeMessageInput(MessageInput):
    # Keep the historical vision/training schema file byte-identical.
    knowledge_base_ids: list[str] = Field(default_factory=list, max_length=5)


class Login(Strict):
    username: str = Field(min_length=1, max_length=160)
    password: str = Field(min_length=1, max_length=200)


class BaseInput(Strict):
    title: str = Field(min_length=1, max_length=100)
    scope: str = Field(min_length=1, max_length=500)


class BatchInput(Strict):
    base_id: str
    title: str = Field(min_length=1, max_length=160)
    request_key: str = Field(min_length=8, max_length=120)


class ReviewObservations(Strict):
    correct: str = Field('', max_length=4000)
    incorrect: str = Field('', max_length=4000)


class RevisionInput(Strict):
    version: int = Field(ge=1)
    text: str = Field(min_length=1, max_length=50000)
    reason: str = Field(min_length=3, max_length=2000)
    observations: ReviewObservations | None = None


class ReviewInput(Strict):
    version: int = Field(ge=1)
    revision_id: str
    action: str = Field(pattern='^(publish|reject|withdraw|restore)$')
    reason: str = Field(min_length=3, max_length=2000)


class RetryInput(Strict):
    version: int = Field(ge=1)
    acknowledge_unknown: bool = False
    reason: str = Field(min_length=3, max_length=2000)


class UserInput(Strict):
    username: str = Field(min_length=1, max_length=160, pattern=r'^[a-zA-Z0-9@._:+-]+$')
    password: str = Field('', max_length=200)
    base_id: str
    role: str = Field(pattern='^(viewer|editor|reviewer|none)$')
    active: bool = True


class SearchInput(Strict):
    base_ids: list[str] = Field(min_length=1, max_length=5)
    query: str = Field(min_length=1, max_length=2000)
    limit: int = Field(5, ge=1, le=20)


def register_knowledge(app, settings):
    prefix = '/api/assistant/knowledge'
    cookie = 'nev_knowledge_session' if settings.industry_policy == 'automotive' else COOKIE

    def store():
        if not settings.knowledge_enabled:
            fail('knowledge_disabled', '知识库未启用', 503)
        return app.state.knowledge

    def actor(request, write=False):
        kb = store()
        raw = request.cookies.get(cookie, '') if settings.knowledge_auth_required else 'local-open'
        subject = gateway_identity(request.headers, settings) or ''
        user = (kb.principal(raw, app.state.security.digest('kb-gateway:'+subject) if subject else '')
                if settings.knowledge_auth_required else kb.local_principal())
        if write:
            app.state.security.origin(request)
            if not hmac.compare_digest(request.headers.get('x-knowledge-csrf', ''),
                                       app.state.security.digest('knowledge-csrf:'+raw)):
                fail('knowledge_csrf', '知识库提交校验失效，请刷新页面', 403)
        return user

    def accounts_enabled():
        if not settings.knowledge_auth_required:
            fail('knowledge_accounts_disabled', '免费开源版免登录使用，无需管理账户', 404)

    # Also used by the chat endpoint; no client-supplied role or factory grant is trusted.
    app.state.knowledge_actor = actor

    @app.post(prefix+'/login')
    def login(data: Login, request: Request, response: Response):
        accounts_enabled()
        app.state.security.origin(request)
        app.state.security.rate('kb-login:'+str(request.client.host if request.client else ''), 10, 600)
        subject = gateway_identity(request.headers, settings) or ''
        raw = store().login(data.username, data.password, app.state.security.digest('kb-gateway:'+subject) if subject else '')
        response.set_cookie(cookie, raw, httponly=True, secure=settings.secure_cookie, samesite='strict', max_age=28800)
        return {'csrf_token': app.state.security.digest('knowledge-csrf:'+raw)}

    @app.get(prefix+'/me')
    def me(request: Request):
        user = actor(request)
        raw = request.cookies[cookie] if settings.knowledge_auth_required else 'local-open'
        return {**{k: user[k] for k in ('id','username','admin','revision')},
                'auth_required': settings.knowledge_auth_required,
                'csrf_token': app.state.security.digest('knowledge-csrf:'+raw)}

    @app.post(prefix+'/logout')
    def logout(request: Request, response: Response):
        accounts_enabled()
        actor(request, True)
        store().execute('DELETE FROM sessions WHERE token=?', (hashlib.sha256(request.cookies[cookie].encode()).hexdigest(),))
        response.delete_cookie(cookie)
        return {'logged_out': True}

    @app.get(prefix+'/status')
    def status(request: Request):
        user = actor(request)
        kb = store()
        allowed = [b['id'] for b in kb.bases(user)]
        placeholders = ','.join('?' for _ in allowed) or "''"
        return {'enabled': True, 'database': 'persistent_sqlite_wal', 'retrieval': 'real_fts5_bm25_chinese_bigrams',
                'semantic_embedding': settings.knowledge_embedding_model if app.state.knowledge_embeddings.enabled else 'not_configured',
                'semantic_dimension': settings.knowledge_embedding_dimensions if app.state.knowledge_embeddings.enabled else None,
                'ingestion_profile': settings.knowledge_vision_profile,
                'ingestion_max_output_tokens':app.state.knowledge_worker.inference_settings.vision_max_output_tokens,
                'ingestion_streaming':app.state.knowledge_worker.inference_settings.vision_stream_responses,
                'image_retrieval': 'vision_observation_text_plus_optional_semantic_vectors_and_local_appearance; not_defect_judgement',
                'weights_updated': False, 'cloud_ingestion_enabled': settings.knowledge_allow_cloud,
                'original_bytes': kb.one(f'SELECT coalesce(sum(bytes),0) AS n FROM assets WHERE base_id IN ({placeholders})', allowed)['n'],
                'storage_limit': settings.knowledge_storage_bytes, 'file_limit': settings.knowledge_file_bytes,
                'formats': sorted(IMAGE_TYPES.keys() | DOCUMENT_TYPES),
                'daily_call_limit': settings.knowledge_daily_calls,
                'processing_concurrency':settings.knowledge_concurrency,'max_image_parts':settings.knowledge_max_parts,
                'processing_paused':kb.processing_paused(),
                'semantic_limits':{'text_parts':settings.knowledge_embedding_text_parts,
                                   'image_pages':settings.knowledge_embedding_image_pages,
                                   'include_regions':settings.knowledge_embedding_include_regions}}

    @app.get(prefix+'/bases')
    def bases(request: Request):
        return store().bases(actor(request))

    @app.post(prefix+'/bases')
    def create_base(data: BaseInput, request: Request):
        user = actor(request, True)
        if not user['admin']:
            fail('knowledge_admin', '仅管理员可创建知识库', 403)
        ident = uid()
        with store().tx() as db:
            db.execute('INSERT INTO bases VALUES (?,?,?,?)', (ident, data.title, data.scope, time.time()))
            store().audit(db, user['id'], 'base.created', ident)
        return {'id': ident}

    @app.get(prefix+'/users')
    def users(request: Request):
        accounts_enabled()
        if not actor(request)['admin']:
            fail('knowledge_admin', '仅管理员可管理成员', 403)
        return {'users': store().rows("SELECT id,username,admin,active,revision FROM users WHERE username NOT LIKE 'system/%'"),
                'members': store().rows('SELECT * FROM members')}

    @app.post(prefix+'/users')
    def user_update(data: UserInput, request: Request):
        accounts_enabled()
        user, kb = actor(request, True), store()
        if not user['admin']:
            fail('knowledge_admin', '仅管理员可管理成员', 403)
        kb.require(user, data.base_id)
        old = kb.one('SELECT * FROM users WHERE username=?', (data.username,))
        if old and old['id'] == user['id'] and not data.active:
            fail('knowledge_last_admin', '不能停用当前管理账户', 409)
        if data.password and (len(data.password) < 14 or len(set(data.password)) < 7):
            fail('knowledge_password', '密码至少14字符且至少7种不同字符', 422)
        if not old and not data.password:
            fail('knowledge_password', '新账户必须设置密码', 422)
        ident = old['id'] if old else uid()
        with kb.tx() as db:
            if old:
                db.execute('UPDATE users SET active=?,password=?,revision=revision+1 WHERE id=?',
                           (data.active, password_hash(data.password) if data.password else old['password'], ident))
            else:
                db.execute('INSERT INTO users(id,username,password) VALUES (?,?,?)', (ident, data.username, password_hash(data.password)))
            db.execute('DELETE FROM members WHERE base_id=? AND user_id=?', (data.base_id, ident))
            if data.role != 'none':
                db.execute('INSERT INTO members VALUES (?,?,?)', (data.base_id, ident, data.role))
            kb.audit(db, user['id'], 'user.updated', ident, {'base': data.base_id, 'role': data.role})
        return {'id': ident, 'reauthentication_required': True}

    @app.post(prefix+'/batches')
    def batch(data: BatchInput, request: Request):
        user, kb = actor(request, True), store()
        kb.require(user, data.base_id, write=True)
        with kb.tx() as db:
            old = db.execute('SELECT * FROM batches WHERE owner=? AND key=?', (user['id'], data.request_key)).fetchone()
            if old:
                if old['base_id'] != data.base_id or old['title'] != data.title:
                    fail('knowledge_key_conflict', '批次请求键已用于其他内容', 409)
                return dict(old)
            ident = uid()
            db.execute('INSERT INTO batches VALUES (?,?,?,?,?,?)',
                       (ident, data.base_id, user['id'], data.title, data.request_key, time.time()))
        return {'id': ident, 'base_id': data.base_id}

    @app.get(prefix+'/batches')
    def batches(base_id: str, request: Request):
        kb = store(); kb.require(actor(request), base_id)
        return kb.rows('SELECT b.*,count(r.id) AS total,sum(r.state="ready") AS ready,'
                       'sum(r.state="failed" OR r.state="unknown") AS attention FROM batches b '
                       'LEFT JOIN records r ON r.batch_id=b.id WHERE b.base_id=? GROUP BY b.id ORDER BY b.created DESC LIMIT 200', (base_id,))

    @app.post(prefix+'/uploads')
    async def upload(request: Request, batch_id: str = Form(...), request_key: str = Form(...),
                     metadata: str = Form('{}'), file: UploadFile = File(...)):
        user, kb = actor(request, True), store()
        batch_row = kb.one('SELECT * FROM batches WHERE id=?', (batch_id,))
        if not batch_row:
            fail('knowledge_batch', '导入批次不存在', 404)
        kb.require(user, batch_row['base_id'], write=True)
        if not re.fullmatch(r'[a-zA-Z0-9_-]{8,120}', request_key):
            fail('knowledge_request_key', '请保留有效的单文件请求标识', 422)
        try:
            info = json.loads(metadata)
            json.dumps(info,allow_nan=False)
        except (ValueError,RecursionError):
            fail('knowledge_metadata', '元数据必须是有限值JSON；未采集数值请用null，不接受NaN或Infinity', 422)
        allowed = {'product', 'batch', 'line', 'station', 'occurred_at', 'source_system', 'source_session',
                   'source_record', 'view', 'detector_version', 'detection_result', 'notes', 'parent_image', 'crop_bounds'} | SOURCE_FIELDS
        if not isinstance(info, dict) or set(info)-allowed or len(metadata.encode()) > 200000:
            fail('knowledge_metadata', '元数据字段或大小超限', 422)
        try:
            labels=SourceLabels.model_validate({k:v for k,v in info.items() if k in SOURCE_FIELDS})
            info.update(labels.model_dump(mode='json',exclude_unset=True))
        except (ValidationError,ValueError):
            fail('knowledge_source_labels','来源介绍、分类或来源链接格式无效；来源标签不能冒充人工确认',422)
        filename = Path((file.filename or 'unnamed').replace('\\', '/')).name[:200]
        ext = Path(filename).suffix.lower()
        if ext not in IMAGE_TYPES and ext not in DOCUMENT_TYPES:
            fail('knowledge_format', '不支持此格式；RAW需明确解码合同，不能按普通图片猜测读取', 422)
        ident, total, digest = uid(), 0, hashlib.sha256()
        temporary = kb.root/'incoming'/ident
        try:
            with temporary.open('xb') as target:
                os.chmod(target.name, 0o600)
                while chunk := await file.read(1024*1024):
                    total += len(chunk)
                    if total > settings.knowledge_file_bytes:
                        fail('knowledge_file_large', '单个原件超过知识库上传上限', 413)
                    digest.update(chunk); target.write(chunk)
                target.flush(); os.fsync(target.fileno())
            if not total:
                fail('knowledge_empty', '文件为空', 422)
            sha = digest.hexdigest()
            if (info.get('source_provenance') or {}).get('sha256') not in (None,'',sha):
                fail('knowledge_source_hash','来源清单的SHA256与上传原件不一致；未采用此记录',422)
            source_key = 'event:'+json.dumps([info.get(k, '') for k in ('source_system','source_session','source_record','view')]) if all(info.get(k) for k in ('source_system','source_session','source_record')) else 'request:'+user['id']+':'+request_key
            fingerprint = hashlib.sha256(json.dumps([sha, filename, info], sort_keys=True).encode()).hexdigest()
            with kb.tx() as db:
                old = db.execute('SELECT * FROM records WHERE base_id=? AND source_key=?', (batch_row['base_id'], source_key)).fetchone()
                if old:
                    if old['fingerprint'] != fingerprint:
                        fail('knowledge_source_conflict', '同一来源事件内容不同；原件未覆盖，请用新更正事件并说明关联', 409)
                    return {'id': old['id'], 'deduplicated': True}
                asset = db.execute('SELECT * FROM assets WHERE base_id=? AND sha=?', (batch_row['base_id'], sha)).fetchone()
                if not asset:
                    used = db.execute('SELECT coalesce(sum(bytes),0) FROM assets').fetchone()[0]
                    if used+total > settings.knowledge_storage_bytes:
                        fail('knowledge_storage_full', '原件库容量已满；未自动删除任何资料', 507)
                    relative = 'originals/'+ident
                    os.replace(temporary, kb.root/relative)
                    db.execute('INSERT INTO assets VALUES (?,?,?,?,?)', (ident, batch_row['base_id'], sha, relative, total))
                    asset_id = ident
                else:
                    asset_id = asset['id']
                    relative = asset['path']
                receipt = {'id':ident,'asset_id':asset_id,'base_id':batch_row['base_id'],'batch_id':batch_id,
                           'path':relative,'sha':sha,'bytes':total,'filename':filename,
                           'metadata':json.dumps(info,ensure_ascii=False),'source_key':source_key,
                           'fingerprint':fingerprint,'author':user['id'],'created':time.time()}
                with (kb.root/'originals'/(ident+'.receipt.json')).open('x') as journal:
                    os.chmod(journal.name,0o600)
                    json.dump(receipt,journal,ensure_ascii=False);journal.flush();os.fsync(journal.fileno())
                descriptor=os.open(kb.root/'originals',os.O_RDONLY)
                try:os.fsync(descriptor)
                finally:os.close(descriptor)
                db.execute('INSERT INTO records(id,base_id,batch_id,asset_id,filename,metadata,source_key,fingerprint,state,author,created) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                           (ident, batch_row['base_id'], batch_id, asset_id, filename, json.dumps(info, ensure_ascii=False), source_key, fingerprint, 'queued', user['id'], time.time()))
                kb.audit(db, user['id'], 'original.received', ident, {'sha256': sha, 'bytes': total})
            return {'id': ident, 'deduplicated': False, 'state': 'queued', 'original_sha256': sha}
        finally:
            await file.close()
            # Only an uncommitted, exclusively created incoming spool is removed.
            temporary.unlink(missing_ok=True)

    @app.get(prefix+'/records')
    def records(base_id: str, request: Request, page: int = 1, page_size: int = 25, state: str = '',
                batch_id: str = '', review_state: Literal['', 'needs_review'] = ''):
        kb = store(); kb.require(actor(request), base_id)
        if not 1 <= page <= 100000 or not 1 <= page_size <= 100:
            fail('knowledge_page', '分页范围无效', 422)
        where, args = 'r.base_id=?', [base_id]
        for key, value in [('state', state), ('batch_id', batch_id)]:
            if value:
                where += ' AND r.'+key+'=?'; args.append(value)
        pending = "(SELECT count(*) FROM revisions p WHERE p.record_id=r.id AND p.status='pending')"
        active = "(SELECT v.status FROM revisions v WHERE v.id=r.active_revision)"
        if review_state == 'needs_review':
            where += f" AND ({pending}>0 OR {active}='source')"
        count = kb.one('SELECT count(*) AS n FROM records r WHERE '+where, args)['n']
        rows = kb.rows('SELECT r.id,r.filename,r.state,r.detail,r.version,r.active_revision,r.created,r.metadata,j.state AS semantic_state '
            f', {pending} AS pending_revisions, {active} AS active_status '
            'FROM records r LEFT JOIN semantic_jobs j ON j.record_id=r.id WHERE '+where+' ORDER BY r.created DESC,r.id LIMIT ? OFFSET ?', (*args, page_size, (page-1)*page_size))
        if not app.state.knowledge_embeddings.enabled:
            for row in rows:row['semantic_state']='disabled'
        return {'items': rows, 'total': count, 'page': page, 'page_size': page_size}

    @app.get(prefix+'/records/{ident}')
    def detail(ident: str, request: Request):
        return store().detail(actor(request), ident)

    @app.get(prefix+'/records/{ident}/original')
    def original(ident: str, request: Request):
        kb = store(); row = kb.record(actor(request), ident)
        asset = kb.one('SELECT * FROM assets WHERE id=?', (row['asset_id'],))
        path = kb.root/asset['path']
        sha = hashlib.sha256()
        with path.open('rb') as source:
            for block in iter(lambda: source.read(1024*1024), b''):
                sha.update(block)
        if sha.hexdigest() != asset['sha']:
            fail('knowledge_integrity', '原件完整性核验失败', 409)
        return FileResponse(path, media_type='application/octet-stream', filename=row['filename'])

    @app.get(prefix+'/records/{ident}/previews/{name}')
    def preview(ident: str, name: str, request: Request):
        kb = store(); kb.record(actor(request), ident)
        if not name.startswith(ident+'-') or not re.fullmatch(r'[a-zA-Z0-9-]+\.png', name):
            fail('knowledge_preview', '预览标识无效', 404)
        path = kb.root/'previews'/name
        if not path.is_file():
            fail('knowledge_preview', '预览尚未生成', 404)
        return FileResponse(path, media_type='image/png')

    @app.post(prefix+'/records/{ident}/revisions')
    def revision(ident: str, data: RevisionInput, request: Request):
        observations = data.observations.model_dump(exclude_defaults=True) if data.observations else None
        return {'revision_id': store().revise(actor(request, True), ident, data.version, data.text, data.reason,
                                               observations=observations)}

    @app.post(prefix+'/records/{ident}/review')
    def review(ident: str, data: ReviewInput, request: Request):
        store().review(actor(request, True), ident, data.revision_id, data.version, data.action, data.reason)
        return {'saved': True, 'indexed': data.action in ('publish', 'restore'), 'weights_updated': False}

    @app.post(prefix+'/records/{ident}/retry')
    def retry(ident: str, data: RetryInput, request: Request):
        kb, user = store(), actor(request, True)
        row = kb.record(user, ident, write=True)
        if row['version'] != data.version or row['state'] not in ('failed','unknown','awaiting_model','awaiting_budget'):
            fail('knowledge_retry', '只能按当前版本续接失败或等待任务', 409)
        if row['state'] == 'unknown' and not data.acknowledge_unknown:
            fail('knowledge_unknown', '原调用结果未知；须明确接受可能重复调用后才可重新推理', 409)
        with kb.tx() as db:
            db.execute("UPDATE calls SET state='operator_retry' WHERE record_id=? AND state='unknown'", (ident,))
            db.execute("UPDATE records SET state='queued',detail='',version=version+1 WHERE id=? AND version=?", (ident, data.version))
            kb.audit(db, user['id'], 'extraction.retry', ident, {'reason': data.reason, 'unknown_acknowledged': data.acknowledge_unknown})
        return {'queued': True}

    @app.post(prefix+'/records/{ident}/retry-embedding')
    def retry_embedding(ident: str, data: RetryInput, request: Request):
        app.state.knowledge_embeddings.retry(actor(request,True),ident,data.version,data.acknowledge_unknown,data.reason)
        return {'queued': True, 'weights_updated': False}

    @app.post(prefix+'/search')
    async def search(data: SearchInput, request: Request):
        user = actor(request, True)
        items=store().search(user,data.base_ids,data.query,data.limit)
        from .model_clients import ModelError
        from .knowledge_embeddings import reciprocal_rank_fusion
        semantic=[];warning=None
        exact=any(item.get('retrieval_kind')=='source_identifier_exact' for item in items)
        if not exact:
            try:
                semantic=await app.state.knowledge_embeddings.search(user,data.base_ids,data.query,request_id='admin:'+user['id'],limit=data.limit)
            except ModelError as exc:warning=exc.message
        fused=reciprocal_rank_fusion(items,semantic,data.limit,data.query)
        store().validate_context(user,fused)
        return {'items':fused,'retrieval':'source_identifier_exact' if exact else 'fts5_and_multimodal' if semantic else 'fts5_bm25',
                'warning':warning,'weights_updated':False}

    @app.get(prefix+'/audit')
    def audit(base_id: str, request: Request):
        kb = store(); kb.require(actor(request), base_id)
        return kb.rows('SELECT a.* FROM audit a WHERE a.target=? OR a.target IN '
                       '(SELECT id FROM records WHERE base_id=?) ORDER BY a.created DESC LIMIT 200', (base_id, base_id))
