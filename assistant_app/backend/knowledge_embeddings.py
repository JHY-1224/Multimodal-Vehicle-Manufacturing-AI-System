"""Optional real Qwen multimodal vectors, with durable calls and explicit failures.

All vectors belong to a source revision and model signature. SQL authorization
and active-revision checks remain authoritative; similarity is never a defect label.
"""
import asyncio
from array import array
import base64
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import time
from urllib.parse import urlsplit
from weakref import WeakValueDictionary

import httpx

from .model_clients import ModelError
from .knowledge_store import explicit_identifiers
from .sessions import fail, uid

CAPTION_VERSION='visible-facts-v3-source-labels'
AUTOMOTIVE_TEXT_SIMILARITY_FLOOR = 0.70


def unit_vector(value, dimensions):
    if (not isinstance(value,list) or len(value)!=dimensions
            or any(type(x) not in (float,int) or not math.isfinite(x) for x in value)):
        raise ModelError('embedding_vector_invalid','向量格式、维度或数值无效')
    norm=math.sqrt(sum(x*x for x in value))
    if not math.isfinite(norm) or norm<=0:
        raise ModelError('embedding_vector_invalid','向量长度无效')
    return [x/norm for x in value]


class KnowledgeEmbeddings:
    def __init__(self,store):
        self.store,self.settings=store,store.settings
        s=self.settings
        self.enabled=bool(s.knowledge_embedding_model and s.knowledge_allow_cloud)
        self.signature=hashlib.sha256(json.dumps([s.knowledge_embedding_model,s.knowledge_embedding_url,
            s.knowledge_embedding_dimensions,'independent-index-fused-query-v1']).encode()).hexdigest()
        self.http=httpx.AsyncClient(timeout=httpx.Timeout(s.model_timeout,connect=30),follow_redirects=False,trust_env=False,
            transport=httpx.AsyncHTTPTransport(retries=2,limits=httpx.Limits(max_connections=8,max_keepalive_connections=0),trust_env=False,
                proxy=s.model_cloud_proxy or None))
        self.slots=asyncio.Semaphore(s.knowledge_concurrency)
        self.key_locks=WeakValueDictionary()
        self.task=None

    @property
    def caption_version(self):
        mode=':regions' if self.settings.knowledge_embedding_include_regions else ''
        return f'{CAPTION_VERSION}:text{self.settings.knowledge_embedding_text_parts}:image{self.settings.knowledge_embedding_image_pages}{mode}'

    def start(self):
        if self.enabled:
            # An old/disabled installation can gain an index without re-reading originals or retraining.
            with self.store.tx() as db:
                for row in db.execute("SELECT id,active_revision FROM records WHERE active_revision IS NOT NULL").fetchall():
                    job=db.execute('SELECT * FROM semantic_jobs WHERE record_id=?',(row['id'],)).fetchone()
                    if not job or (job['state'] in ('ready','partial') and (job['caption_version']!=self.caption_version or not db.execute(
                            'SELECT 1 FROM semantic_vectors WHERE record_id=? AND signature=?',(row['id'],self.signature)).fetchone())):
                        db.execute('INSERT OR REPLACE INTO semantic_jobs(record_id,revision_id,state,detail) VALUES (?,?,?,?)',(row['id'],row['active_revision'],'queued',''))
            async def pool():
                await asyncio.gather(*(self.serve() for _ in range(self.settings.knowledge_concurrency)))
            self.task=asyncio.create_task(pool())

    async def close(self):
        if self.task:
            self.task.cancel();await asyncio.gather(self.task,return_exceptions=True)
        await self.http.aclose()

    async def serve(self):
        while True:
            try:work=await self.tick()
            except asyncio.CancelledError:raise
            except Exception:work=False
            await asyncio.sleep(.1 if work else 2)

    def headers(self):
        s=self.settings;key=s.knowledge_embedding_api_key.get_secret_value()
        if not key:
            if urlsplit(s.knowledge_embedding_url).hostname!=urlsplit(s.vision_model_base_url).hostname:
                raise ModelError('embedding_key_required','不同主机的向量端点需要单独凭据，未跨主机复用Key')
            key=s.vision_api_key.get_secret_value()
        if not key:raise ModelError('embedding_key_required','未配置向量服务凭据')
        return {'Authorization':'Bearer '+key}

    async def embed(self,record_id,scope,contents,fusion=False):
        s=self.settings
        if not self.enabled:raise ModelError('embedding_disabled','图文语义向量未启用')
        payload={'model':s.knowledge_embedding_model,'input':{'contents':contents},
                 'parameters':{'dimension':s.knowledge_embedding_dimensions,'enable_fusion':fusion}}
        key=hashlib.sha256(json.dumps([self.signature,scope,payload],sort_keys=True).encode()).hexdigest()
        async with self.key_locks.setdefault(key,asyncio.Lock()), self.slots:
            cached=self.store.one("SELECT result FROM embedding_calls WHERE cache_key=? AND state='completed' ORDER BY created DESC LIMIT 1",(key,))
            if cached:return unit_vector(json.loads(cached['result'])['vector'],s.knowledge_embedding_dimensions)
            if self.store.one("SELECT id FROM embedding_calls WHERE cache_key=? AND state IN ('reserved','unknown')",(key,)):
                raise ModelError('embedding_unknown','此向量调用结果未知，未自动重发')
            headers=self.headers()
            ident=uid();day='embedding:'+datetime.now(timezone.utc).date().isoformat()
            with self.store.tx() as db:
                db.execute('INSERT OR IGNORE INTO budgets VALUES (?,0)',(day,))
                if db.execute('SELECT used FROM budgets WHERE day=?',(day,)).fetchone()[0]>=s.knowledge_embedding_daily_calls:
                    raise ModelError('embedding_budget','当日向量调用额度已用完')
                db.execute('UPDATE budgets SET used=used+1 WHERE day=?',(day,))
                db.execute('INSERT INTO embedding_calls VALUES (?,?,?,?,?,?)',(ident,record_id,key,'reserved','',time.time()))
            received=False;http_status=None
            try:
                async with self.http.stream('POST',s.knowledge_embedding_url,headers=headers,json=payload) as response:
                    received=True
                    http_status=response.status_code
                    if response.status_code!=200:
                        raise ModelError('embedding_http_rejected','向量接口拒绝请求，请核对地域、模型权限和额度')
                    raw=bytearray()
                    async for block in response.aiter_bytes():
                        raw.extend(block)
                        if len(raw)>256*1024:raise ModelError('embedding_response_large','向量响应过大')
                result=json.loads(raw)
                if result.get('model',s.knowledge_embedding_model)!=s.knowledge_embedding_model:
                    raise ModelError('embedding_identity','向量模型身份不一致')
                rows=result['output']['embeddings']
                if len(rows)!=1 or rows[0].get('index',0)!=0:
                    raise ModelError('embedding_count','向量响应数量或顺序不一致')
                vector=unit_vector(rows[0]['embedding'],s.knowledge_embedding_dimensions)
                usage=result.get('usage',{})
                usage={k:v for k,v in usage.items() if type(v) is int and v>=0} if isinstance(usage,dict) else {}
                self.store.execute("UPDATE embedding_calls SET state='completed',result=? WHERE id=?",
                    (json.dumps({'vector':vector,'usage':usage,'model':s.knowledge_embedding_model}),ident))
                return vector
            except BaseException as exc:
                definite=isinstance(exc,ModelError) and exc.code=='embedding_http_rejected' and received
                self.store.execute('UPDATE embedding_calls SET state=?,result=? WHERE id=?',
                    ('rejected' if definite else 'unknown',json.dumps({'error_code':exc.code if isinstance(exc,ModelError) else type(exc).__name__,
                        'response_received':received,'http_status':http_status,'adopted':False}),ident))
                if isinstance(exc,(asyncio.CancelledError,ModelError)):raise
                raise ModelError('embedding_unknown','向量结果未知，未自动重发；请核对后续接') from None

    async def tick(self):
        if not self.enabled:return False
        kb=self.store
        if kb.processing_paused():return False
        with kb.tx() as db:
            selected=db.execute("SELECT r.*,j.revision_id,v.content FROM semantic_jobs j JOIN records r ON r.id=j.record_id "
                "JOIN revisions v ON v.id=j.revision_id WHERE j.state IN ('queued','awaiting_budget') "
                "AND r.active_revision=j.revision_id AND v.status IN ('source','published') "
                "ORDER BY CASE v.status WHEN 'published' THEN 0 ELSE 1 END,r.created,r.id LIMIT 1").fetchone()
            if not selected:return False
            row=dict(selected);ident=row['id'];revision=row['revision_id']
            db.execute("UPDATE semantic_jobs SET state='indexing',detail='' WHERE record_id=? AND revision_id=?",(ident,revision))
        try:
            user=kb.one('SELECT id,username,admin,revision FROM users WHERE id=? AND active=1',(row['author'],))
            if not user:raise ModelError('embedding_authorization','导入账户已停用')
            kb.require(user,row['base_id'])
            pages=json.loads(row['content']);parts=[];text_total=0;text_added=0
            for page in pages:
                text=page.get('semantic_text',page['text'])
                try:
                    value=json.loads(text)
                    if isinstance(value,dict) and 'visible_observations' in value:
                        # Negated/unknown properties remain in source evidence,
                        # but are not positive visual features for retrieval.
                        visible=list(value['visible_observations'])
                        visible += [f['label']+'：'+f['raw_text'] for f in value.get('extracted_fields',[])
                            if f.get('status')=='readable' and f.get('raw_text')]
                        text='\n'.join(visible)
                except ValueError:pass
                for start in range(0,len(text),1500):
                    text_total+=1
                    if text_added<self.settings.knowledge_embedding_text_parts:
                        parts.append(('text',page['location']+f' / 字符{start}',[{'text':text[start:start+1500]}]))
                        text_added+=1
            prepared=kb.one('SELECT payload FROM preparations WHERE record_id=?',(ident,))
            if prepared:
                all_previews=[kb.root/p['path'] for p in json.loads(prepared['payload'])[1]
                    if self.settings.knowledge_embedding_include_regions or Path(p['path']).stem.endswith('-overview')]
            else:
                pattern=ident+'-*.png' if self.settings.knowledge_embedding_include_regions else ident+'-*-overview.png'
                all_previews=sorted((kb.root/'previews').glob(pattern))
            previews=all_previews[:self.settings.knowledge_embedding_image_pages]
            for path in previews:
                raw=await asyncio.to_thread(path.read_bytes)
                parts.append(('image',path.name,[{'image':'data:image/png;base64,'+base64.b64encode(raw).decode()}]))
            vectors=[]
            for kind,location,contents in parts:
                if kb.processing_paused():
                    kb.execute("UPDATE semantic_jobs SET state='queued',detail='处理暂停；已完成向量调用保留' WHERE record_id=? AND revision_id=? AND state='indexing'",(ident,revision))
                    return False
                kb.require(user,row['base_id'])
                current=kb.one('SELECT active_revision FROM records WHERE id=?',(ident,))
                if current['active_revision']!=revision:return True
                vector=await self.embed(ident,row['base_id'],contents)
                vectors.append((ident,revision,self.signature,kind,location,array('f',vector).tobytes()))
            kb.require(user,row['base_id'])
            with kb.tx() as db:
                current=db.execute('SELECT active_revision FROM records WHERE id=?',(ident,)).fetchone()
                if current['active_revision']!=revision:return True
                db.execute('DELETE FROM semantic_vectors WHERE record_id=? AND revision_id=? AND signature=?',(ident,revision,self.signature))
                db.executemany('INSERT OR REPLACE INTO semantic_vectors VALUES (?,?,?,?,?,?)',vectors)
                partial=text_total>text_added or len(all_previews)>len(previews)
                image_scope='图像区域' if self.settings.knowledge_embedding_include_regions else '总览'
                detail=f'图文语义索引：文字{text_added}/{text_total}段、{image_scope}{len(previews)}/{len(all_previews)}页/帧/区域；不代表缺陷判断或模型观察已人工确认'
                db.execute('UPDATE semantic_jobs SET state=?,detail=?,caption_version=? WHERE record_id=? AND revision_id=?',
                    ('partial' if partial else 'ready',detail,self.caption_version,ident,revision))
                kb.audit(db,'system:embedding','semantic.indexed',ident,{'vectors':len(vectors),'partial':partial})
            return True
        except asyncio.CancelledError:
            kb.execute("UPDATE semantic_jobs SET state='unknown',detail='服务停止；未自动重发未知向量调用' WHERE record_id=? AND state='indexing'",(ident,));raise
        except Exception as exc:
            code=exc.code if isinstance(exc,ModelError) else 'embedding_failed'
            unknown=kb.one("SELECT id FROM embedding_calls WHERE record_id=? AND state='unknown' LIMIT 1",(ident,))
            state='awaiting_budget' if code=='embedding_budget' else 'unknown' if code=='embedding_unknown' or unknown else 'failed'
            kb.execute('UPDATE semantic_jobs SET state=?,detail=? WHERE record_id=? AND revision_id=? AND state=\'indexing\'',
                (state,code,ident,revision))
            return state!='awaiting_budget'

    async def search(self,user,base_ids,query,image_paths=(),request_id='query',limit=5):
        kb=self.store
        for base in base_ids:kb.require(user,base)
        placeholders=','.join('?' for _ in base_ids)
        if not self.enabled or not base_ids:return []
        automotive = self.settings.industry_policy == 'automotive'
        if automotive and explicit_identifiers(query):
            return []  # The lexical path verifies record identity.
        rows=kb.rows('SELECT e.vector,e.kind,e.location,e.revision_id,e.record_id,r.base_id,r.version '
            'FROM semantic_vectors e JOIN records r ON r.id=e.record_id JOIN revisions v ON v.id=e.revision_id '
            f"WHERE r.base_id IN ({placeholders}) AND r.active_revision=e.revision_id AND e.signature=? AND v.status IN ('source','published')",
            (*base_ids,self.signature))
        if not rows:return []
        contents=[]
        if query.strip():contents.append({'text':query[:2000]})
        if image_paths:
            from PIL import Image
            from io import BytesIO
            def derived():
                with Image.open(image_paths[0]) as image:
                    image=image.convert('RGB');image.thumbnail((1024,1024));out=BytesIO();image.save(out,format='PNG');return out.getvalue()
            raw=await asyncio.to_thread(derived)
            contents.append({'image':'data:image/png;base64,'+base64.b64encode(raw).decode()})
        if not contents:return []
        query_vector=await self.embed('query:'+request_id,','.join(sorted(base_ids)),contents,fusion=len(contents)>1)
        best={}
        for row in rows:
            vector=array('f');vector.frombytes(row.pop('vector'))
            if len(vector)!=len(query_vector):continue
            score=sum(a*b for a,b in zip(vector,query_vector,strict=True))
            # Text and fused text/image queries have different score
            # distributions. This floor only applies to automotive text.
            if automotive and not image_paths and score < AUTOMOTIVE_TEXT_SIMILARITY_FLOOR:
                continue
            if row['record_id'] in best and best[row['record_id']]['score']>=score:continue
            row['score']=score
            best[row['record_id']]=row
        from .knowledge_sources import focused_context
        result=[]
        for match in sorted(best.values(),key=lambda r:r['score'],reverse=True)[:limit]:
            item=kb.retrieval_record(user,match)
            pages=json.loads(item.pop('content'));prepared=item.pop('preparation')
            text,location=focused_context(pages,match['kind'],match['location'],json.loads(prepared) if prepared else None)
            item.update(id='semantic:'+match['record_id'],text=text,location=location,kind=match['kind'],
                vector_location=match['location'],semantic_similarity=round(match['score'],6),
                retrieval_kind='qwen_multimodal_semantic_cosine_not_defect_probability')
            result.append(item)
        kb.validate_context(user,result)
        return result

    def retry(self,user,ident,version,acknowledged,reason):
        kb=self.store;kb.record(user,ident,write=True)
        with kb.tx() as db:
            row=db.execute('SELECT version,active_revision FROM records WHERE id=?',(ident,)).fetchone()
            job=db.execute('SELECT * FROM semantic_jobs WHERE record_id=?',(ident,)).fetchone()
            if row['version']!=version or not job or job['state'] not in ('failed','unknown','awaiting_budget'):
                fail('knowledge_semantic_retry','仅可续接当前版本的向量异常任务',409)
            if job['state']=='unknown' and not acknowledged:fail('knowledge_semantic_unknown','须核对并接受可能重复调用',409)
            db.execute("UPDATE embedding_calls SET state='operator_retry' WHERE record_id=? AND state='unknown'",(ident,))
            db.execute("UPDATE semantic_jobs SET state='queued',detail='' WHERE record_id=?",(ident,))
            kb.audit(db,user['id'],'semantic.retry',ident,{'reason':reason,'unknown_acknowledged':acknowledged})


def reciprocal_rank_fusion(lexical,semantic,limit=5,query=''):
    import re
    exact=[item for item in lexical if item.get('retrieval_kind')=='source_identifier_exact']
    if exact:return exact[:limit]
    # Image captions contain generic background/reflection words. Give actual
    # semantic retrieval priority for natural descriptions; retain lexical
    # priority for explicit batch/source identifiers and dates.
    identifier=bool(re.search(r'[A-Za-z]{1,16}[-_]?\d{2,}[A-Za-z0-9_-]*|\b[0-9a-f]{16,}\b|\d{4}-\d{2}-\d{2}',query))
    weights=(2,1) if identifier else (1,2)
    scores,items={},{}
    for group,weight in zip((lexical,semantic),weights,strict=True):
        seen=set()
        for rank,item in enumerate(group,1):
            key=item['record_id']
            if key in seen:continue
            seen.add(key);scores[key]=scores.get(key,0)+weight/(60+rank)
            if key not in items:items[key]=dict(item)
            if item.get('semantic_similarity') is not None:
                prior=items[key]
                # Keep the actual matched frame/region for natural descriptions.
                # Identifier queries retain their lexical context. A changed
                # revision stays stale so the final context check rejects it.
                if (not identifier and item.get('text')
                        and all(prior.get(k)==item.get(k) for k in ('revision_id','version'))):
                    items[key]=dict(item)
                    if prior.get('id')!=item.get('id'):
                        items[key]['lexical_match']={k:prior[k] for k in ('id','location','text') if k in prior}
                items[key].update(semantic_similarity=item['semantic_similarity'],retrieval_kind='fts5_and_qwen_multimodal_rrf')
    return [items[k] for k in sorted(scores,key=scores.get,reverse=True)[:limit]]
