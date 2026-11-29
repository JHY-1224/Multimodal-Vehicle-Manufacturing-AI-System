"""Synthetic transport tests; these verify vector plumbing, not model accuracy."""
import asyncio
import json
import time

from fastapi.testclient import TestClient
import httpx
import pytest

from assistant_app.backend.app import create_app
from assistant_app.backend.knowledge_embeddings import unit_vector, reciprocal_rank_fusion
from assistant_app.backend.model_clients import ModelError
from assistant_app.backend.settings import Settings
from assistant_app.tests.test_assistant import FakeModels,session,new,wait
from assistant_app.tests.test_knowledge import login,batch,upload,ready,PREFIX


@pytest.mark.parametrize('value', [[],[1.0]*255,[0.0]*256,[True]*256,[float('nan')]*256,[float('inf')]*256])
def test_invalid_real_vector_contract_rejected(value):
    with pytest.raises(ModelError):unit_vector(value,256)


@pytest.mark.parametrize('updates',[
    {'knowledge_embedding_model':'qwen-image-3.0-pro'},
    {'knowledge_embedding_dimensions':384},
    {'knowledge_embedding_url':'http://dashscope.aliyuncs.com/api/v1/services/embeddings/multimodal-embedding/multimodal-embedding'},
    {'knowledge_embedding_url':'https://unapproved.example/api/v1/services/embeddings/multimodal-embedding/multimodal-embedding'},
    {'knowledge_embedding_url':'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions'},
])
def test_wrong_model_or_endpoint_cannot_receive_knowledge(updates):
    with pytest.raises(ValueError):Settings(**updates)


@pytest.fixture
def semantic(tmp_path):
    s=Settings(data_dir=tmp_path/'data',public_origin='http://testserver',text_mode='base_preview',allow_base_preview=True,
        knowledge_auth_required=True,knowledge_allow_cloud=True,knowledge_embedding_model='qwen3-vl-embedding',vision_api_key='synthetic-not-real-credential',
        vision_model_base_url='https://dashscope.aliyuncs.com/compatible-mode/v1',model_hosts='dashscope.aliyuncs.com')
    models=FakeModels();app=create_app(s,models);attempts=[];control={'status':200,'invalid':False,'delay':0}
    async def handler(request):
        attempts.append(json.loads(request.content))
        if control['delay']:await asyncio.sleep(control['delay'])
        if control['status']!=200:return httpx.Response(control['status'],json={'code':'SyntheticDenied'})
        vector=[1.0]+[0.0]*255
        if control['invalid']:vector=[0.0]*256
        return httpx.Response(200,json={'output':{'embeddings':[{'index':0,'embedding':vector}]},'usage':{'input_tokens':12}})
    with TestClient(app) as c:
        service=app.state.knowledge_embeddings
        c.portal.call(service.http.aclose)
        service.http=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        passwords=json.loads((s.data_dir/'knowledge/initial-access.json').read_text());login(c,passwords)
        base=c.get(PREFIX+'/bases').json()[0]['id']
        yield c,app,service,passwords,base,attempts,control


def indexed(c,ident):
    for _ in range(250):
        row=c.get(PREFIX+'/records/'+ident).json()
        if (row.get('semantic') or {}).get('state') in ('ready','partial','failed','unknown','awaiting_budget'):return row
        time.sleep(.03)
    raise AssertionError('Semantic indexing did not complete')


def test_persistent_actual_vectors_revision_withdraw_and_scope(semantic):
    c,app,service,pw,base,calls,ctl=semantic
    ident=upload(c,batch(c,base)).json()['id'];assert ready(c,ident)['state']=='ready'
    row=indexed(c,ident);assert row['semantic']['state']=='ready'
    result=c.post(PREFIX+'/search',json={'base_ids':[base],'query':'换一种问法查案例'}).json()
    assert result['retrieval']=='fts5_and_multimodal'
    assert result['items'][0]['record_id']==ident
    assert result['items'][0]['semantic_similarity']==1
    assert all(x['model']=='qwen3-vl-embedding' for x in calls)
    before=len(calls)
    assert c.post(PREFIX+'/search',json={'base_ids':[base],'query':'换一种问法查案例'}).status_code==200
    assert len(calls)==before # durable completed-call cache, no duplicate billing
    revision=c.post(PREFIX+'/records/'+ident+'/revisions',json={'version':row['version'],'text':'人工修订的新适用范围','reason':'仅合成审核依据'}).json()['revision_id']
    login(c,pw,'reviewer');row=c.get(PREFIX+'/records/'+ident).json()
    assert c.post(PREFIX+'/records/'+ident+'/review',json={'version':row['version'],'revision_id':revision,'action':'publish','reason':'独立核对合成修订'}).status_code==200
    row=indexed(c,ident);assert row['active_revision']==revision
    login(c,pw);other=c.post(PREFIX+'/bases',json={'title':'独立工厂B','scope':'隔离范围B'}).json()['id']
    login(c,pw,'reviewer');before=len(calls)
    assert c.post(PREFIX+'/search',json={'base_ids':[other],'query':'任意问题'}).status_code==403
    assert len(calls)==before
    assert c.post(PREFIX+'/records/'+ident+'/review',json={'version':row['version'],'revision_id':revision,'action':'withdraw','reason':'核对后撤回知识'}).status_code==200
    before=len(calls)
    assert c.post(PREFIX+'/search',json={'base_ids':[base],'query':'任意问题'}).json()['items']==[]
    assert len(calls)==before


def test_index_embeds_visible_facts_and_retains_uncertainty_in_source(semantic):
    from io import BytesIO
    from PIL import Image
    c,app,service,pw,base,calls,ctl=semantic
    image=BytesIO();Image.new('RGB',(25,25),'white').save(image,format='PNG')
    ident=upload(c,batch(c,base),name='visible.png',raw=image.getvalue()).json()['id']
    row=indexed(c,ident);assert row['semantic']['state']=='ready'
    text_inputs=[part['text'] for payload in calls for part in payload['input']['contents'] if 'text' in part]
    assert any('可见标注' in text for text in text_inputs)
    assert all('缺少实测来源' not in text and '读数需人工核对' not in text for text in text_inputs)
    source=''.join(p['text'] for p in row['revisions'][0]['content'])
    assert '缺少实测来源' in source and '读数需人工核对' in source


def test_unknown_embedding_not_replayed_or_marked_successful(semantic):
    c,app,service,pw,base,calls,ctl=semantic;ctl['invalid']=True
    ident=upload(c,batch(c,base)).json()['id'];assert ready(c,ident)['state']=='ready'
    row=indexed(c,ident);assert row['semantic']['state']=='unknown'
    count=len(calls);time.sleep(.2);assert len(calls)==count
    assert app.state.knowledge.one('SELECT count(*) AS n FROM semantic_vectors')['n']==0
    assert app.state.knowledge.one('SELECT state FROM embedding_calls')['state']=='unknown'
    # A rejected validation has an unknown response outcome and needs explicit acknowledgement.
    retry=c.post(PREFIX+'/records/'+ident+'/retry-embedding',json={'version':row['version'],'reason':'已核对调用输出','acknowledge_unknown':False})
    assert retry.status_code==409
    ctl['invalid']=False
    assert c.post(PREFIX+'/records/'+ident+'/retry-embedding',json={'version':row['version'],'reason':'已核对并明确续接','acknowledge_unknown':True}).status_code==200
    assert indexed(c,ident)['semantic']['state']=='ready'


def test_embedding_rejection_preserves_core_and_chat_has_explicit_fallback(semantic):
    c,app,service,pw,base,calls,ctl=semantic
    ident=upload(c,batch(c,base)).json()['id'];row=indexed(c,ident);assert row['state']=='ready'
    ctl['status']=403
    session(c);conv=new(c)
    response=c.post('/api/assistant/conversations/'+conv+'/messages',json={'text':'喷涂橘皮的新提问','request_key':'semantic-fallback-01','knowledge_base_ids':[base]})
    result=wait(c,response.json()['request_id'])
    assert result['phase']=='done' and result['metadata']['knowledge_semantic_retrieval']=='unavailable'
    assert result['metadata']['knowledge_retrieval_notice']
    assert result['metadata']['knowledge_references'][0]['record_id']==ident


def test_embedding_rejection_keeps_http_status_without_upstream_body(semantic):
    c,app,service,pw,base,calls,ctl=semantic;ctl['status']=403
    async def run():
        with pytest.raises(ModelError):await service.embed('status-record',base,[{'text':'合成输入'}])
    c.portal.call(run)
    row=app.state.knowledge.one("SELECT state,result FROM embedding_calls WHERE record_id='status-record'")
    result=json.loads(row['result'])
    assert row['state']=='rejected' and result['http_status']==403 and result['response_received'] is True
    assert 'SyntheticDenied' not in row['result'] and '合成输入' not in row['result']


def test_embedding_daily_budget_does_not_claim_success(semantic):
    c,app,service,pw,base,calls,ctl=semantic;service.settings.knowledge_embedding_daily_calls=1
    bid=batch(c,base)
    one=upload(c,bid).json()['id'];assert indexed(c,one)['semantic']['state']=='ready'
    two=upload(c,bid,raw='另一张真实身份的合成说明'.encode(),key='second-original').json()['id']
    row=indexed(c,two)
    assert row['state']=='ready' and row['semantic']['state']=='awaiting_budget' and len(calls)==1


def test_rrf_counts_a_record_once_per_channel():
    a={'record_id':'a','id':'1'};b={'record_id':'b','id':'2','semantic_similarity':.8}
    rows=reciprocal_rank_fusion([a,a],[b,a])
    assert [r['record_id'] for r in rows]==['a','b']


def test_natural_descriptions_prefer_semantics_but_explicit_batch_ids_prefer_lexical():
    lexical=[{'record_id':'exact-id','id':'1'}];semantic=[{'record_id':'visual-case','id':'2','semantic_similarity':.8}]
    assert reciprocal_rank_fusion(lexical,semantic,query='蓝色翻盖的历史图片')[0]['record_id']=='visual-case'
    assert reciprocal_rank_fusion(lexical,semantic,query='批次 BATCH-1234')[0]['record_id']=='exact-id'


def test_disabled_embedding_never_transmits(tmp_path):
    from assistant_app.backend.knowledge_store import KnowledgeStore
    from assistant_app.backend.knowledge_embeddings import KnowledgeEmbeddings
    service=KnowledgeEmbeddings(KnowledgeStore(Settings(data_dir=tmp_path,knowledge_allow_cloud=False,knowledge_embedding_model='qwen3-vl-embedding')))
    assert not service.enabled
    async def check():
        with pytest.raises(ModelError):await service.embed('id','scope',[{'text':'私有资料'}])
        await service.close()
    asyncio.run(check())


@pytest.mark.parametrize('semantic_unavailable',[False,True])
def test_many_semantic_hits_fit_context_and_keep_only_actual_citations(semantic,semantic_unavailable,monkeypatch):
    c,app,service,pw,base,calls,ctl=semantic
    bid=batch(c,base)
    ids=[]
    for i in range(5):
        text=('喷涂工艺人工核查资料和适用条件。'*250)+str(i)
        ident=upload(c,bid,raw=text.encode(),name=f'factory-{i}.txt',key=f'context-record-{i}').json()['id'];ids.append(ident)
    for ident in ids:assert indexed(c,ident)['semantic']['state'] in ('ready','partial')
    if semantic_unavailable:
        # Reproduce the real combined condition with actual long current-source
        # references. The ordinary short FTS snippets alone fit the budget.
        refs=c.post(PREFIX+'/search',json={'base_ids':[base],'query':'find relevant visual history','limit':5}).json()['items']
        assert len(refs)==5
        monkeypatch.setattr(app.state.knowledge,'search',lambda *args,**kwargs:refs.copy())
        ctl['status']=403
    session(c);conversation=new(c)
    response=c.post('/api/assistant/conversations/'+conversation+'/messages',json={
        'text':'喷涂工艺核查资料' if semantic_unavailable else 'find relevant visual history',
        'request_key':'semantic-context-limit-01','knowledge_base_ids':[base]})
    result=wait(c,response.json()['request_id'])
    assert result['phase']=='done' and result['metadata']['context_trimmed']
    refs=result['metadata']['knowledge_references'];assert 0<len(refs)<5
    messages=app.state.models.calls[-1][1]
    assert len(json.dumps(messages,ensure_ascii=False).encode())<=24000
    assert len(json.loads(messages[-1]['content'])['knowledge_evidence'])==len(refs)
    if semantic_unavailable:
        assert result['metadata']['knowledge_semantic_retrieval']=='unavailable'
        notice=result['metadata']['knowledge_retrieval_notice']
        assert '向量' in notice and '全文及外观检索' in notice and notice.count('资料较多')==1


@pytest.mark.parametrize('cloud_allowed',[False,True])
def test_background_vision_profile_is_separate_from_chat_and_needs_cloud_consent(tmp_path,cloud_allowed):
    from io import BytesIO
    from PIL import Image
    profiles=tmp_path/'profiles';profiles.mkdir()
    (profiles/'knowledge.json').write_text(json.dumps({'id':'kb-vision','name':'后台读图测试','category':'cloud',
        'text_model_base_url':'https://dashscope.aliyuncs.com/compatible-mode/v1','text_served_model':'test-cloud-text',
        'vision_model_base_url':'https://dashscope.aliyuncs.com/compatible-mode/v1','vision_served_model':'qwen3-vl-plus'}))
    s=Settings(data_dir=tmp_path/'data',public_origin='http://testserver',text_mode='base_preview',allow_base_preview=True,
        knowledge_auth_required=True,model_profiles_dir=profiles,model_hosts='dashscope.aliyuncs.com',knowledge_vision_profile='kb-vision',knowledge_allow_cloud=cloud_allowed)
    normal=FakeModels();cloud=FakeModels();app=create_app(s,normal,model_client_factory=lambda _:cloud)
    with TestClient(app) as c:
        pw=json.loads((s.data_dir/'knowledge/initial-access.json').read_text());login(c,pw)
        base=c.get(PREFIX+'/bases').json()[0]['id'];image=BytesIO();Image.new('RGB',(25,25),'white').save(image,format='PNG')
        ident=upload(c,batch(c,base),name='camera.png',raw=image.getvalue()).json()['id'];row=ready(c,ident)
        assert row['state']==('ready' if cloud_allowed else 'awaiting_model')
        assert bool(cloud.calls)==cloud_allowed and normal.calls==[]
        session(c);conversation=new(c)
        response=c.post('/api/assistant/conversations/'+conversation+'/messages',json={'text':'普通工艺问题','request_key':'normal-route-preserved-01'})
        assert wait(c,response.json()['request_id'])['phase']=='done'
        assert normal.calls[-1][0]=='text' and all(kind=='vision' for kind,_ in cloud.calls)
