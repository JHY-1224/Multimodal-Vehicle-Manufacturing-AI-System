"""Source labels and concurrent ingestion; synthetic images/transports only."""
import asyncio
import hashlib
from io import BytesIO
import json
from pathlib import Path

from PIL import Image
import pytest

from assistant_app.tests.test_knowledge import PREFIX,batch,upload,ready,search
from assistant_app.tests.test_knowledge_free_access import free_setup
from assistant_app.tests.test_knowledge_embeddings import semantic,indexed
from assistant_app.backend.knowledge_sources import KnowledgeVisionEvidence
from assistant_app.backend.knowledge_sources import parse_knowledge_evidence
from assistant_app.backend.knowledge_sources import focused_context
from assistant_app.backend.schemas import VisionEvidence


def picture(color='white',format='PNG'):
    output=BytesIO();Image.new('RGB',(48,32),color).save(output,format=format);return output.getvalue()


def test_source_labels_preserved_and_searchable_without_publishing(free_setup):
    c,app,models,s,actor,base=free_setup
    raw=picture()
    metadata={'source_caption':'来源网页声称使用特殊UV工艺','tags':['玻璃瓶','参考工艺'],
        'source_provenance':{'reference_id':'WEB20261030-000001','sha256':hashlib.sha256(raw).hexdigest(),
                             'source_page':'https://example.org/process','label_status':'source_caption_unverified'}}
    ident=upload(c,batch(c,base),'sample.png',raw,metadata=metadata).json()['id']
    row=ready(c,ident);assert row['state']=='ready'
    assert row['metadata']['source_caption']==metadata['source_caption']
    source=next(r for r in row['revisions'] if r['id']==row['active_revision'])
    assert source['status']=='source'
    assert source['content'][0]['source_kind']=='unverified_source_labels'
    assert '来源网页声称' in source['content'][0]['text']
    assert any('visible_observations' in p['text'] for p in source['content'][1:])
    assert search(c,base,'特殊UV工艺')[0]['record_id']==ident
    assert c.get(PREFIX+'/records/'+ident+'/original').content==raw
    revision=c.post(PREFIX+'/records/'+ident+'/revisions',json={'version':row['version'],
        'text':'人工更正：原网页工艺尚无证据。','reason':'核对样品后保留未知'}).json()['revision_id']
    assert search(c,base,'特殊UV工艺')[0]['status']=='source'
    assert c.get(PREFIX+'/records/'+ident).json()['active_revision']!=revision


@pytest.mark.parametrize('metadata',[
    {'source_caption':['invalid']},{'tags':'玻璃瓶'}, {'tags':['x']*33},
    {'source_provenance':{'source_page':'javascript:alert(1)'}},
    {'source_provenance':{'label_status':'human_verified'}},
    {'source_provenance':{'sha256':'0'*64}},
])
def test_invalid_source_labels_never_create_record(free_setup,metadata):
    c,app,models,s,actor,base=free_setup
    response=upload(c,batch(c,base),'sample.png',picture(),metadata=metadata)
    assert response.status_code==422
    assert app.state.knowledge.one('SELECT count(*) AS n FROM records')['n']==0
    assert models.calls==[]


@pytest.mark.parametrize('format,extension',[('GIF','gif'),('AVIF','avif')])
def test_supported_web_image_keeps_original_bytes(free_setup,format,extension):
    c,app,models,s,actor,base=free_setup
    raw=picture(format=format)
    ident=upload(c,batch(c,base),'sample.'+extension,raw).json()['id']
    row=ready(c,ident);assert row['state']=='ready'
    assert c.get(PREFIX+'/records/'+ident+'/original').content==raw


def test_animated_gif_can_process_more_than_twenty_frames(free_setup):
    c,app,models,s,actor,base=free_setup
    s.knowledge_max_parts=128
    frames=[Image.new('RGB',(20,20),(i*10,10,10)) for i in range(22)]
    output=BytesIO();frames[0].save(output,format='GIF',save_all=True,append_images=frames[1:],duration=100,loop=0)
    ident=upload(c,batch(c,base),'animated.gif',output.getvalue()).json()['id']
    row=ready(c,ident);assert row['state']=='ready'
    assert len(row['previews'])==22
    assert len(row['calls'])==22 and all(call['state']=='completed' for call in row['calls'])
    assert '22页/帧' in row['detail']


@pytest.mark.parametrize('workers',[4,8])
def test_parallel_identical_embedding_has_one_durable_call(semantic,workers):
    c,app,service,pw,base,attempts,control=semantic
    control['delay']=.04
    async def run():
        service.slots=asyncio.Semaphore(workers)
        return await asyncio.gather(*(service.embed('record-'+str(i),base,[{'text':'相同来源介绍'}]) for i in range(workers)))
    results=c.portal.call(run)
    assert len(attempts)==1 and len(results)==workers
    assert all(value==results[0] for value in results)
    assert app.state.knowledge.one('SELECT count(*) AS n FROM embedding_calls')['n']==1


def test_source_caption_enters_real_embedding_contract_separately(semantic):
    c,app,service,pw,base,attempts,control=semantic
    ident=upload(c,batch(c,base),'source.png',picture(),metadata={
        'source_caption':'来源网页提供的透明玻璃瓶工艺介绍','tags':['玻璃瓶']}).json()['id']
    row=indexed(c,ident);assert row['semantic']['state']=='ready'
    texts=[p['text'] for a in attempts for p in a['input']['contents'] if 'text' in p]
    assert any('来源网页提供的透明玻璃瓶工艺介绍' in text for text in texts)
    assert any('可见标注' in text for text in texts)
    assert row['revisions'][0]['status']=='source'


def test_concurrent_workers_do_not_duplicate_record_calls(free_setup):
    c,app,models,s,actor,base=free_setup
    c.portal.call(app.state.knowledge_worker.close)
    bid=batch(c,base)
    ids=[upload(c,bid,f'image-{i}.png',picture(color),key='parallel-image-'+str(i)).json()['id']
         for i,color in enumerate(['red','green','blue','white'])]
    async def run():return await asyncio.gather(*(app.state.knowledge_worker.tick() for _ in range(4)))
    assert all(c.portal.call(run))
    for ident in ids:
        row=c.get(PREFIX+'/records/'+ident).json()
        assert row['state']=='ready' and len(row['calls'])==1
    assert len(models.calls)==4


def test_source_reading_retains_more_facts_without_changing_chat_contract():
    value={'image_id':'source','image_kind':'长工艺图','visible_observations':[f'原始事实{i}' for i in range(31)],
        'extracted_fields':[],'uncertain_items':['待核对'],'missing_context':[],'warnings':[]}
    with pytest.raises(ValueError):VisionEvidence.model_validate(value)
    assert KnowledgeVisionEvidence.model_validate(value).visible_observations==value['visible_observations']
    value['visible_observations']=['x']*101
    with pytest.raises(ValueError):KnowledgeVisionEvidence.model_validate(value)
    value['visible_observations']=['x'*1001]
    with pytest.raises(ValueError):KnowledgeVisionEvidence.model_validate(value)


def test_schema_retry_gets_fixed_key_guidance_and_keeps_completed_regions(free_setup):
    c,app,models,s,actor,base=free_setup
    c.portal.call(app.state.knowledge_worker.close)
    original=models.call
    async def invalid_second_region(kind,messages,json_mode=False):
        answer,info=await original(kind,messages,json_mode)
        if len(models.calls)==2:
            data=json.loads(answer);field=data['extracted_fields'][0]
            field.pop('value_text');field['OCR TEXT IS NOT A KEY']='raw value'
            answer=json.dumps(data)
        return answer,info
    models.call=invalid_second_region
    output=BytesIO();Image.new('RGB',(1300,700),'silver').save(output,format='PNG')
    raw=output.getvalue()
    ident=upload(c,batch(c,base),'schema-regions.png',raw).json()['id']
    c.portal.call(app.state.knowledge_worker.tick)
    row=c.get(PREFIX+'/records/'+ident).json()
    assert row['state']=='unknown' and len(models.calls)==2
    completed=next(call for call in row['calls'] if call['state']=='completed')
    kept=s.data_dir/'knowledge/model-responses'/(completed['id']+'.json');before=kept.read_bytes()
    c.portal.call(app.state.knowledge_worker.tick)
    assert len(models.calls)==2  # No background schema retry.
    assert c.post(PREFIX+'/records/'+ident+'/retry',json={'version':row['version'],
        'acknowledge_unknown':True,'reason':'已核对非法OCR键，明确只续接未成功区域'}).status_code==200
    c.portal.call(app.state.knowledge_worker.tick)
    row=c.get(PREFIX+'/records/'+ident).json()
    assert row['state']=='ready' and len(models.calls)==4
    guided=json.loads(models.calls[2][1][-1]['content'][0]['text'])['question']
    following=json.loads(models.calls[3][1][-1]['content'][0]['text'])['question']
    assert '这6个固定键' in guided and '格式复核' not in following
    assert kept.read_bytes()==before and c.get(PREFIX+'/records/'+ident+'/original').content==raw
    response_paths=list((s.data_dir/'knowledge/model-responses').glob('*.json'))
    assert sum(json.loads(p.read_text()).get('format_guidance_version')=='fixed-ocr-keys-v1' for p in response_paths)==1


def test_detail_is_one_snapshot_during_background_commit(free_setup,monkeypatch):
    c,app,models,s,actor,base=free_setup
    c.portal.call(app.state.knowledge_worker.close)
    ident=upload(c,batch(c,base)).json()['id']
    kb=app.state.knowledge;original=kb.record
    def crossing_commit(user,record_id,*args,**kwargs):
        stale=original(user,record_id,*args,**kwargs)
        c.portal.call(app.state.knowledge_worker.tick)
        return stale
    monkeypatch.setattr(kb,'record',crossing_commit)
    row=kb.detail(kb.local_principal(),ident)
    assert row['state']=='ready' and row['active_revision']
    assert row['revisions'][0]['id']==row['active_revision']
    assert row['semantic']['state']=='queued'


def test_model_source_response_is_kept_and_included_in_backup(free_setup,tmp_path):
    from assistant_app.scripts.backup_knowledge import backup,verify
    c,app,models,s,actor,base=free_setup
    ident=upload(c,batch(c,base),'raw-response.png',picture()).json()['id']
    row=ready(c,ident);assert row['state']=='ready'
    call=row['calls'][0]['id'];response=s.data_dir/'knowledge/model-responses'/(call+'.json')
    raw=json.loads(response.read_text())
    assert raw['record_id']==ident and '可见标注' in raw['answer']
    target=tmp_path/'source-backup';backup(s.data_dir/'knowledge',target)
    assert (target/'model-responses'/response.name).read_bytes()==response.read_bytes()
    verify(target)


def test_source_http_failure_status_is_retained_and_not_automatically_retried(free_setup):
    from assistant_app.backend.model_clients import ModelError
    c,app,models,s,actor,base=free_setup
    c.portal.call(app.state.knowledge_worker.close);attempts=[]
    async def reject(*args,**kwargs):
        attempts.append(True);error=ModelError('model_http_error','controlled rejection');error.http_status=429;raise error
    models.call=reject
    ident=upload(c,batch(c,base),'rejected.png',picture()).json()['id']
    c.portal.call(app.state.knowledge_worker.tick);row=c.get(PREFIX+'/records/'+ident).json()
    assert row['state']=='unknown'
    call=app.state.knowledge.one('SELECT result FROM calls WHERE record_id=?',(ident,))
    assert json.loads(call['result'])['http_status']==429
    c.portal.call(app.state.knowledge_worker.tick)
    assert len(attempts)==1 and c.get(PREFIX+'/records/'+ident+'/original').content==picture()


def test_uncertain_ocr_keeps_raw_text_and_never_adopts_a_certain_value():
    raw={'image_id':'source','image_kind':'品牌照片','visible_observations':['瓶上有字'],
        'extracted_fields':[{'label':'企业名','raw_text':'某公司（部分遮挡）','value_text':'某公司','unit_text':'未知',
            'location':'瓶身','status':'uncertain'}],'uncertain_items':['遮挡'],'missing_context':[],'warnings':[]}
    evidence,changes=parse_knowledge_evidence(json.dumps(raw,ensure_ascii=False))
    assert evidence.extracted_fields[0].raw_text==raw['extracted_fields'][0]['raw_text']
    assert evidence.extracted_fields[0].value_text is None and evidence.extracted_fields[0].unit_text is None
    assert changes[0]['original_value_text']=='某公司' and changes[0]['original_unit_text']=='未知'
    with pytest.raises(ValueError):VisionEvidence.model_validate(raw)


def test_explicit_continuation_can_reparse_saved_response_without_new_inference(free_setup,monkeypatch):
    import assistant_app.backend.knowledge_processing as processing
    c,app,models,s,actor,base=free_setup
    original=processing.parse_knowledge_evidence
    def old_rejection(answer):raise ValueError('Synthetic previous parser rejection')
    monkeypatch.setattr(processing,'parse_knowledge_evidence',old_rejection)
    ident=upload(c,batch(c,base),'response-replay.png',picture()).json()['id']
    row=ready(c,ident);assert row['state']=='unknown' and len(models.calls)==1
    response=s.data_dir/'knowledge/model-responses'/(row['calls'][0]['id']+'.json')
    raw=response.read_bytes()
    monkeypatch.setattr(processing,'parse_knowledge_evidence',original)
    assert c.get(PREFIX+'/records/'+ident).json()['state']=='unknown'
    result=c.post(PREFIX+'/records/'+ident+'/retry',json={'version':row['version'],
        'acknowledge_unknown':True,'reason':'已核对已保存响应，仅重解析，不重新调用模型'})
    assert result.status_code==200
    row=ready(c,ident);assert row['state']=='ready' and len(models.calls)==1
    assert response.read_bytes()==raw
    audit=app.state.knowledge.one("SELECT detail FROM audit WHERE action='model.response_reparsed' AND target=?",(ident,))
    assert json.loads(audit['detail'])['new_http_request'] is False


def test_structured_uncertain_ocr_stays_uncertain_and_preserves_original_shape():
    from assistant_app.backend.knowledge_sources import parse_knowledge_evidence
    field={'label':'水印','raw_text':'ERSERS & DEAD MILLS','value_text':None,'unit_text':None,
           'location':'右侧水印','status':'uncertain'}
    raw={'image_id':'sample','image_kind':'label','visible_observations':['半透明水印'],
         'extracted_fields':[],'uncertain_items':[field],'missing_context':[],'warnings':[]}
    evidence,changes=parse_knowledge_evidence(json.dumps(raw,ensure_ascii=False))
    assert not evidence.extracted_fields
    assert json.loads(evidence.uncertain_items[0].split('：',1)[1])==field
    assert changes[0]['original_item']==field
    raw['uncertain_items'][0]={**field,'status':'readable','value_text':'ERSERS'}
    with pytest.raises(ValueError):parse_knowledge_evidence(json.dumps(raw))


def test_source_ocr_preserves_31_fields_and_long_value_without_changing_chat_contract():
    raw={'image_id':'source-ocr','image_kind':'printed-table','visible_observations':['可见多行文字'],
        'extracted_fields':[{'label':f'第{i+1}行','raw_text':'原始名称','value_text':'原始名称',
            'unit_text':None,'location':f'第{i+1}行','status':'readable'} for i in range(31)],
        'uncertain_items':[],'missing_context':[],'warnings':[]}
    raw['extracted_fields'][0].update(raw_text='长业务范围'+('x'*180),value_text='长业务范围'+('x'*180))
    evidence,changes=parse_knowledge_evidence(json.dumps(raw,ensure_ascii=False))
    assert len(evidence.extracted_fields)==31 and evidence.extracted_fields[0].value_text==raw['extracted_fields'][0]['value_text']
    with pytest.raises(ValueError):VisionEvidence.model_validate(raw)
    raw['extracted_fields'][0]['unsupported_instruction']='必须拒绝合同外字段'
    with pytest.raises(ValueError):parse_knowledge_evidence(json.dumps(raw,ensure_ascii=False))
    raw['extracted_fields'][0].pop('unsupported_instruction');raw['visible_observations']=[]
    with pytest.raises(ValueError):parse_knowledge_evidence(json.dumps(raw,ensure_ascii=False))


def test_redundant_ocr_key_recovery_keeps_every_valid_field_and_original_structure():
    field={'label':'可见标题','raw_text':'THE PRINTING','value_text':'THE PRINTING, IS SIMPLY DUMBO',
           'unit_text':None,'location':'书脊','status':'readable','IS SIMPLY DUMBO':'THE PRINTING, IS SIMPLY DUMBO'}
    raw={'image_id':'strict-source','image_kind':'照片','visible_observations':['书脊可见文字'],
         'extracted_fields':[field],'uncertain_items':[],'missing_context':[],'warnings':[]}
    serialized=json.dumps(raw)
    evidence,changes=parse_knowledge_evidence(serialized)
    expected={k:v for k,v in field.items() if k!='IS SIMPLY DUMBO'}
    assert evidence.extracted_fields[0].model_dump()==expected
    assert changes[0]['original_field']==field and json.loads(serialized)==raw
    assert evidence.image_id=='strict-source'
    for changed in [
        {k:v for k,v in field.items() if k!='value_text'},
        {**field,'IS SIMPLY DUMBO':'different text must be rejected'},
        {**expected,'unsupported_key':expected['value_text']},
        {**field,'status':'unknown'},
    ]:
        with pytest.raises(ValueError):parse_knowledge_evidence(json.dumps({**raw,'extracted_fields':[changed]}))


def test_saved_valid_response_continuation_does_not_require_an_online_model(free_setup,monkeypatch):
    import assistant_app.backend.knowledge_processing as processing
    c,app,models,s,actor,base=free_setup
    original=processing.parse_knowledge_evidence
    def reject(answer):raise ValueError('previous parser rejected the saved response')
    monkeypatch.setattr(processing,'parse_knowledge_evidence',reject)
    ident=upload(c,batch(c,base),'offline-replay.png',picture()).json()['id']
    row=ready(c,ident);assert row['state']=='unknown' and len(models.calls)==1
    monkeypatch.setattr(processing,'parse_knowledge_evidence',original)
    async def offline(kind):raise AssertionError('Cached response replay must not need a model directory request')
    models.available=offline
    app.state.knowledge_worker.model_ready_until=0
    response=c.post(PREFIX+'/records/'+ident+'/retry',json={'version':row['version'],
        'acknowledge_unknown':True,'reason':'只重解析已保存响应，视觉端点当前离线'})
    assert response.status_code==200
    assert ready(c,ident)['state']=='ready' and len(models.calls)==1


def test_real_inference_success_supersedes_an_older_probe_cooldown(free_setup):
    import time
    c,app,models,s,actor,base=free_setup
    worker=app.state.knowledge_worker;c.portal.call(worker.close)
    original=models.call
    async def success_after_concurrent_failure(*args,**kwargs):
        worker.model_ready_until=0;worker.next_model_probe=time.monotonic()+120
        return await original(*args,**kwargs)
    models.call=success_after_concurrent_failure
    ident=upload(c,batch(c,base),'fresh-success.png',picture()).json()['id']
    assert c.portal.call(worker.tick)
    assert c.get(PREFIX+'/records/'+ident).json()['state']=='ready'
    assert worker.next_model_probe==0 and worker.model_ready_until>time.monotonic()
    async def unavailable_directory(kind):raise AssertionError('A recent actual inference already established readiness')
    models.available=unavailable_directory;models.call=original
    another=upload(c,batch(c,base),'next-source.png',picture('blue'),key='after-fresh-success').json()['id']
    assert c.portal.call(worker.tick)
    assert c.get(PREFIX+'/records/'+another).json()['state']=='ready'


def test_fusion_preserves_actual_semantic_frame_instead_of_source_title():
    from assistant_app.backend.knowledge_embeddings import reciprocal_rank_fusion
    common={'record_id':'same-record','revision_id':'same-revision','version':2}
    lexical={**common,'id':'keyword-chunk','location':'来源介绍与分类标签；未经人工确认','text':'原始网页标题'}
    semantic={**common,'id':'semantic:same-record','location':'图片第8页/overview；原坐标[0, 0, 20, 20]',
        'text':'粉红瓶盖；无法据此判断涂层性能','semantic_similarity':.88,'kind':'image'}
    fused=reciprocal_rank_fusion([lexical],[semantic],query='粉红色瓶盖')
    assert fused[0]['text']==semantic['text'] and fused[0]['location']==semantic['location']
    assert fused[0]['lexical_match']['text']==lexical['text']
    assert reciprocal_rank_fusion([lexical],[semantic],query='batch-20261031')[0]['text']==lexical['text']
    changed={**semantic,'revision_id':'new-revision','version':3}
    assert reciprocal_rank_fusion([lexical],[changed],query='粉红瓶盖')[0]['version']==2
    assert lexical['text']=='原始网页标题'


def test_admin_search_rechecks_context_after_an_awaited_semantic_query(semantic,monkeypatch):
    c,app,service,pw,base,attempts,control=semantic
    ident=upload(c,batch(c,base),'search-context.png',picture()).json()['id']
    assert indexed(c,ident)['semantic']['state']=='ready'
    original=service.search
    async def changed_during_query(*args,**kwargs):
        matches=await original(*args,**kwargs)
        row=app.state.knowledge.one('SELECT version,author FROM records WHERE id=?',(ident,))
        actor=app.state.knowledge.one('SELECT id,username,admin,revision FROM users WHERE id=?',(row['author'],))
        app.state.knowledge.revise(actor,ident,row['version'],'人工修改已发生，旧检索不得提交','检索期间版本变化的隔离测试')
        return matches
    monkeypatch.setattr(service,'search',changed_during_query)
    response=c.post(PREFIX+'/search',json={'base_ids':[base],'query':'检索期间同步纠错','limit':5})
    assert response.status_code==409 and response.json()['detail']['code']=='knowledge_context_changed'


def test_configured_full_index_covers_all_animation_frames_and_source_text(semantic):
    c,app,service,pw,base,attempts,control=semantic
    service.settings.knowledge_embedding_text_parts=128
    service.settings.knowledge_embedding_image_pages=128
    frames=[Image.new('RGB',(20,20),(i*10,20,20)) for i in range(10)]
    output=BytesIO();frames[0].save(output,format='GIF',save_all=True,append_images=frames[1:],duration=100)
    ident=upload(c,batch(c,base),'all-frames.gif',output.getvalue(),metadata={'source_caption':'完整动画来源介绍'}).json()['id']
    row=indexed(c,ident);assert row['semantic']['state']=='ready'
    vectors=app.state.knowledge.rows('SELECT kind,count(*) AS n FROM semantic_vectors WHERE record_id=? GROUP BY kind',(ident,))
    assert {r['kind']:r['n'] for r in vectors}=={'image':10,'text':11}
    assert '文字11/11' in row['semantic']['detail'] and '总览10/10' in row['semantic']['detail']


def test_optional_region_vectors_cover_every_prepared_high_resolution_tile(semantic):
    c,app,service,pw,base,attempts,control=semantic
    service.settings.knowledge_embedding_include_regions=True
    service.settings.knowledge_embedding_image_pages=128
    output=BytesIO();Image.new('RGB',(1300,700),'silver').save(output,format='PNG')
    ident=upload(c,batch(c,base),'tile-coverage.png',output.getvalue(),metadata={'source_caption':'大图区域来源'}).json()['id']
    row=indexed(c,ident);assert row['semantic']['state']=='ready'
    vectors=app.state.knowledge.rows("SELECT location FROM semantic_vectors WHERE record_id=? AND kind='image'",(ident,))
    prepared=json.loads(app.state.knowledge.one('SELECT payload FROM preparations WHERE record_id=?',(ident,))['payload'])[1]
    assert len(prepared)==3 and {r['location'] for r in vectors}=={Path(p['path']).name for p in prepared}
    assert '图像区域3/3' in row['semantic']['detail'] and service.caption_version.endswith(':regions')


def test_region_coverage_upgrade_reuses_text_and_overview_without_rereading_source(semantic):
    c,app,service,pw,base,attempts,control=semantic
    output=BytesIO();Image.new('RGB',(1300,700),'silver').save(output,format='PNG')
    ident=upload(c,batch(c,base),'region-upgrade.png',output.getvalue()).json()['id']
    assert indexed(c,ident)['semantic']['state']=='ready'
    before=len(attempts);source_calls=len(app.state.models.calls)
    async def pause_pool():
        service.task.cancel();await asyncio.gather(service.task,return_exceptions=True)
    c.portal.call(pause_pool)
    service.settings.knowledge_embedding_include_regions=True;service.settings.knowledge_embedding_image_pages=128
    c.portal.call(service.start)
    assert indexed(c,ident)['semantic']['state']=='ready'
    assert len(app.state.models.calls)==source_calls and len(attempts)==before+2
    assert app.state.knowledge.one("SELECT count(*) AS n FROM semantic_vectors WHERE record_id=? AND kind='image'",(ident,))['n']==3


def test_region_limit_reports_partial_instead_of_claiming_complete(semantic):
    c,app,service,pw,base,attempts,control=semantic
    service.settings.knowledge_embedding_include_regions=True;service.settings.knowledge_embedding_image_pages=2
    output=BytesIO();Image.new('RGB',(1300,700),'gray').save(output,format='PNG')
    ident=upload(c,batch(c,base),'region-limit.png',output.getvalue()).json()['id']
    row=indexed(c,ident)
    assert row['semantic']['state']=='partial' and '图像区域2/3' in row['semantic']['detail']


def test_operator_pause_finishes_current_call_and_resumes_from_cache(free_setup):
    c,app,models,s,actor,base=free_setup
    c.portal.call(app.state.knowledge_worker.close)
    output=BytesIO();Image.new('RGB',(1300,700),'silver').save(output,format='PNG')
    ident=upload(c,batch(c,base),'large.png',output.getvalue()).json()['id']
    flag=s.data_dir/'knowledge/processing.pause';original=models.call
    async def pause_after_call(*args,**kwargs):
        value=await original(*args,**kwargs);flag.write_text('synthetic maintenance');return value
    models.call=pause_after_call
    c.portal.call(app.state.knowledge_worker.tick)
    row=c.get(PREFIX+'/records/'+ident).json()
    assert row['state']=='queued' and len(row['calls'])==1 and row['calls'][0]['state']=='completed'
    assert c.portal.call(app.state.knowledge_worker.tick) is False and len(models.calls)==1
    flag.unlink();models.call=original
    c.portal.call(app.state.knowledge_worker.tick)
    row=c.get(PREFIX+'/records/'+ident).json()
    assert row['state']=='ready' and len(models.calls)==3 and len(row['calls'])==3


def test_parallel_records_share_one_recent_successful_health_probe(free_setup):
    c,app,models,s,actor,base=free_setup
    c.portal.call(app.state.knowledge_worker.close)
    probes=[]
    async def available(kind):
        probes.append(kind);await asyncio.sleep(.02);return True
    models.available=available
    bid=batch(c,base)
    for i,color in enumerate(['red','green','blue','white']):
        upload(c,bid,f'probe-{i}.png',picture(color),key='probe-image-'+str(i))
    async def run():return await asyncio.gather(*(app.state.knowledge_worker.tick() for _ in range(4)))
    assert all(c.portal.call(run)) and probes==['vision'] and len(models.calls)==4


@pytest.mark.parametrize('proxy',['http://outside.example:8080','http://user:password@127.0.0.1:8080',
    'http://127.0.0.1:0','socks5://127.0.0.1:7890','http://127.0.0.1:8080/path'])
def test_cloud_proxy_cannot_forward_keys_to_an_arbitrary_proxy(proxy):
    from assistant_app.backend.settings import Settings
    with pytest.raises(ValueError):Settings(model_cloud_proxy=proxy)


def test_explicit_source_id_uses_current_scoped_record_without_cloud_query(semantic):
    c,app,service,pw,base,attempts,control=semantic
    bid=batch(c,base)
    one=upload(c,bid,'one.png',picture('red'),key='reference-first',metadata={
        'source_record':'WEB20261030-000001','source_caption':'透明瓶的原始网页标题','tags':['玻璃瓶']}).json()['id']
    assert indexed(c,one)['semantic']['state']=='ready'
    two=upload(c,bid,'two.png',picture('blue'),key='reference-second',metadata={
        'source_record':'WEB20261030-000002','source_caption':'大量重复的玻璃瓶图片与工艺介绍','tags':['玻璃瓶','包装']}).json()['id']
    assert indexed(c,two)['semantic']['state']=='ready'
    before=len(attempts)
    result=c.post(PREFIX+'/search',json={'base_ids':[base],
        'query':'资料WEB20261030-000001的原标题和分类是什么？玻璃瓶包装工艺介绍'}).json()
    assert result['retrieval']=='source_identifier_exact' and len(attempts)==before
    assert len(result['items'])==1 and result['items'][0]['record_id']==one
    assert '透明瓶的原始网页标题' in result['items'][0]['text']
    row=c.get(PREFIX+'/records/'+one).json()
    assert c.post(PREFIX+'/records/'+one+'/review',json={'version':row['version'],'revision_id':row['active_revision'],
        'action':'withdraw','reason':'合成编号撤回测试'}).status_code==200
    result=c.post(PREFIX+'/search',json={'base_ids':[base],'query':'WEB20261030-000001'}).json()
    assert all(item['record_id']!=one for item in result['items'])


def test_retrieval_returns_the_matched_later_frame_and_its_uncertainty():
    def page(frame,color):
        return {'location':f'图片第{frame}页/overview；原坐标[0, 0, 50, 50]',
            'text':json.dumps({'visible_observations':[color+'瓶'],
                'extracted_fields':[{'label':'模糊文字','raw_text':'A?','status':'uncertain'}],
                'uncertain_items':['读数未知'],'missing_context':['产线未知'],'warnings':[]},ensure_ascii=False)}
    pages=[{'location':'来源标签','text':'来源标签'},page(1,'红色'),page(2,'蓝色')]
    prepared=[[],[{'path':'previews/source-p2-overview.png','location':pages[2]['location']}]]
    text,location=focused_context(pages,'image','source-p2-overview.png',prepared)
    assert '蓝色瓶' in text and '红色瓶' not in text and '第2页' in location
    assert '读数未知' in text and '产线未知' in text and 'A?' in text
    text,_=focused_context(pages,'text',pages[2]['location']+' / 字符0')
    assert '蓝色瓶' in text and '红色瓶' not in text


def test_image_retrieval_uses_current_human_revision_when_source_pages_retire():
    pages=[{'location':'人工修订；适用范围以本记录元数据为限','text':'确认后是蓝色盖，仅用于测试副本。'}]
    text,location=focused_context(pages,'image','source-p2-overview.png')
    assert '确认后是蓝色盖' in text and location.startswith('人工修订')
