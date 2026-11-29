"""Real temporary SQLite/files, synthetic images, and an explicitly fake model.

No customer originals, live services, cloud requests, training or weight loading.
"""
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import time

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from assistant_app.backend.app import create_app
from assistant_app.backend.settings import Settings
from assistant_app.backend.knowledge_store import KnowledgeStore
from assistant_app.backend.runtime_prompts import prompts
from assistant_app.scripts.backup_knowledge import backup, restore, verify
from assistant_app.tests.test_assistant import FakeModels, session, new, wait

PREFIX='/api/assistant/knowledge'


@pytest.fixture
def setup(tmp_path):
    settings=Settings(data_dir=tmp_path/'data',public_origin='http://testserver',text_mode='base_preview',allow_base_preview=True,knowledge_auth_required=True)
    models=FakeModels();app=create_app(settings,models)
    with TestClient(app) as client:
        passwords=json.loads((settings.data_dir/'knowledge/initial-access.json').read_text())
        login(client,passwords)
        base=client.get(PREFIX+'/bases').json()[0]['id']
        yield client,app,models,passwords,base,settings


def login(client,passwords,user='admin'):
    result=client.post(PREFIX+'/login',json={'username':user,'password':passwords[user]})
    assert result.status_code==200,result.text
    client.headers['X-Knowledge-CSRF']=result.json()['csrf_token']


def batch(client,base,key='batch-request-01'):
    result=client.post(PREFIX+'/batches',json={'base_id':base,'title':'合成图文资料','request_key':key})
    assert result.status_code==200,result.text
    return result.json()['id']


def upload(client,batch_id,name='record.txt',raw=None,key='file-request-01',metadata=None):
    return client.post(PREFIX+'/uploads',data={'batch_id':batch_id,'request_key':key,'metadata':json.dumps(metadata or {})},
                       files={'file':(name,raw if raw is not None else '合成工艺记录：喷涂橘皮应核对工件温度。'.encode())})


def ready(client,ident,timeout=10):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        response=client.get(PREFIX+'/records/'+ident)
        assert response.status_code==200,response.text
        row=response.json()
        if row['state'] in ('ready','failed','unknown','awaiting_model'):
            return row
        time.sleep(.03)
    raise AssertionError('Knowledge task did not reach a bounded state')


def search(client,base,query='喷涂橘皮'):
    response=client.post(PREFIX+'/search',json={'base_ids':[base],'query':query})
    assert response.status_code==200,response.text
    return response.json()['items']


def test_document_immediate_search_raw_preservation_and_distinct_events(setup):
    c,app,models,passwords,base,s=setup
    bid=batch(c,base)
    original='喷涂橘皮：保留原文\n数值20克与80克。'.encode()
    first=upload(c,bid,raw=original).json()['id']
    assert ready(c,first)['state']=='ready'
    assert search(c,base)[0]['status']=='source'
    assert c.get(PREFIX+f'/records/{first}/original').content==original
    assert upload(c,bid,raw=original).json()['deduplicated']
    assert upload(c,bid,raw=b'different').status_code==409
    other=upload(c,bid,raw=original,key='different-event').json()['id']
    assert first!=other
    assert app.state.knowledge.one('SELECT count(*) AS n FROM assets')['n']==1
    assert app.state.knowledge.one('SELECT count(*) AS n FROM records')['n']==2
    assert models.calls==[]
    app.state.store.cleanup()
    assert c.get(PREFIX+f'/records/{first}/original').content==original


def test_review_revision_withdraw_restore_no_self_approval(setup):
    c,app,models,passwords,base,s=setup
    ident=upload(c,batch(c,base)).json()['id'];row=ready(c,ident)
    payload={'version':row['version'],'revision_id':row['active_revision'],'action':'publish','reason':'已核对合成原件'}
    assert c.post(PREFIX+f'/records/{ident}/review',json=payload).status_code==409
    revision=c.post(PREFIX+f'/records/{ident}/revisions',json={'version':row['version'],'text':'确认是挂具印，仅适用于测试产品A。','reason':'合成专家核查依据'}).json()['revision_id']
    assert search(c,base,'挂具印')==[]
    login(c,passwords,'reviewer');row=c.get(PREFIX+'/records/'+ident).json()
    payload.update(version=row['version'],revision_id=revision)
    assert c.post(PREFIX+f'/records/{ident}/review',json=payload).status_code==200
    result=search(c,base,'挂具印')
    assert result[0]['status']=='published' and '仅适用于测试产品A' in result[0]['text']
    assert search(c,base,'橘皮')==[]
    row=c.get(PREFIX+'/records/'+ident).json();payload.update(version=row['version'],action='withdraw')
    assert c.post(PREFIX+f'/records/{ident}/review',json=payload).status_code==200
    assert search(c,base,'挂具印')==[]
    row=c.get(PREFIX+'/records/'+ident).json();payload.update(version=row['version'],action='restore')
    assert c.post(PREFIX+f'/records/{ident}/review',json=payload).status_code==200
    assert search(c,base,'挂具印')[0]['revision_id']==revision


def test_roles_scope_csrf_and_membership_revocation(setup):
    c,app,models,passwords,base,s=setup
    other=c.post(PREFIX+'/bases',json={'title':'另一工厂','scope':'工厂B独立范围'}).json()['id']
    c.post(PREFIX+'/users',json={'username':'viewer','password':'Unique-viewer-password-9384','base_id':base,'role':'viewer'})
    passwords['viewer']='Unique-viewer-password-9384';login(c,passwords,'viewer')
    assert len(c.get(PREFIX+'/bases').json())==1
    assert c.post(PREFIX+'/search',json={'base_ids':[other],'query':'工艺'}).status_code==403
    assert c.post(PREFIX+'/batches',json={'base_id':base,'title':'不允许','request_key':'blocked-batch'}).status_code==403
    c.headers.pop('X-Knowledge-CSRF')
    assert c.post(PREFIX+'/search',json={'base_ids':[base],'query':'工艺'}).status_code==403


def test_pure_tiff_original_bit_depth_tiles_and_model_observations(setup):
    c,app,models,passwords,base,s=setup
    image=Image.new('I;16',(1300,400));image.putpixel((20,20),50000)
    output=BytesIO();image.save(output,format='TIFF');raw=output.getvalue()
    ident=upload(c,batch(c,base),'工业原图.tiff',raw).json()['id']
    row=ready(c,ident)
    assert row['state']=='ready',row['detail']
    assert len(row['previews'])>=3
    assert '8位' in row['detail']
    assert c.get(PREFIX+f'/records/{ident}/original').content==raw
    assert models.calls and all(kind == 'vision' and messages[0] == {'role': 'system', 'content': prompts('automotive')[1]}
                                for kind, messages in models.calls)
    assert search(c,base,'可见标注')[0]['status']=='source'
    preview=c.get(PREFIX+f'/records/{ident}/previews/'+row['previews'][0])
    assert preview.status_code==200 and preview.content.startswith(b'\x89PNG')
    assert c.get(PREFIX+f'/records/{ident}/previews/not-owned.png').status_code==404


def test_real_raster_magic_with_mislabeled_extension_is_traced(setup):
    c,app,models,passwords,base,s=setup
    image=BytesIO();Image.new('RGB',(30,30),'blue').save(image,format='JPEG');raw=image.getvalue()
    ident=upload(c,batch(c,base),name='camera-export.png',raw=raw).json()['id']
    row=ready(c,ident)
    assert row['state']=='ready' and '真实JPEG' in row['detail'] and '不符' in row['detail']
    assert c.get(PREFIX+'/records/'+ident+'/original').content==raw


def test_exif_rotation_tiles_keep_original_pixel_coordinates(setup):
    c,app,models,passwords,base,s=setup
    image=Image.new('RGB',(1300,700),'white');exif=Image.Exif();exif[274]=6
    out=BytesIO();image.save(out,format='JPEG',exif=exif);raw=out.getvalue()
    ident=upload(c,batch(c,base),name='rotated-camera.jpg',raw=raw).json()['id'];row=ready(c,ident)
    assert row['state']=='ready' and len(row['previews'])==3
    prepared=json.loads(app.state.knowledge.one('SELECT payload FROM preparations WHERE record_id=?',(ident,))['payload'])
    last=prepared[1][-1]
    assert last['display_size']==[700,1300] and last['original_size']==[1300,700]
    assert last['display_bounds']==[0,960,700,1300] and last['raw_bounds']==[960,0,1300,700]
    assert '原坐标[960, 0, 1300, 700]' in last['location']
    assert c.get(PREFIX+'/records/'+ident+'/original').content==raw


@pytest.mark.parametrize('invalid',['NaN','Infinity','1e999'])
def test_nonfinite_opencv_result_does_not_poison_record_details(setup,invalid):
    c,app,models,passwords,base,s=setup
    response=c.post(PREFIX+'/uploads',data={'batch_id':batch(c,base),'request_key':'nonfinite-source-01',
        'metadata':'{"detection_result":{"score":'+invalid+'}}'},files={'file':('camera.txt',b'original')})
    assert response.status_code==422 and 'null' in response.json()['detail']['message']
    assert app.state.knowledge.one('SELECT count(*) AS n FROM records')['n']==0


def test_new_chat_uses_citations_and_logout_blocks_private_history(setup):
    c,app,models,passwords,base,s=setup
    ident=upload(c,batch(c,base)).json()['id'];assert ready(c,ident)['state']=='ready'
    session(c);conv=new(c)
    response=c.post('/api/assistant/conversations/'+conv+'/messages',json={'text':'喷涂橘皮如何核对？','request_key':'knowledge-chat-01','knowledge_base_ids':[base]})
    result=wait(c,response.json()['request_id'])
    assert result['phase']=='done'
    assert result['metadata']['knowledge_references'][0]['record_id']==ident
    assert 'knowledge_actor' not in result['metadata']
    envelope=json.loads(models.calls[-1][1][-1]['content'])
    assert envelope['knowledge_evidence'][0]['citation']=='[K1]'
    assert '文字提取完成' in envelope['knowledge_evidence'][0]['processing_notice']
    assert c.post(PREFIX+'/logout',json={}).status_code==200
    assert c.get('/api/assistant/requests/'+result['id']).status_code==401
    assert c.get('/api/assistant/conversations/'+conv).status_code==401
    # Turning off knowledge must not smuggle old private context through conversation history.
    response=c.post('/api/assistant/conversations/'+conv+'/messages',json={'text':'普通新问题','request_key':'knowledge-chat-02'})
    assert wait(c,response.json()['request_id'])['phase']=='done'
    assert len(models.calls[-1][1])==2


def test_missing_evidence_cannot_invent_knowledge_citation(setup):
    c,app,models,passwords,base,s=setup
    original=models.call
    async def fabricated(kind,messages,json_mode=False):
        if kind=='text':
            return '根据[K1]可以直接确认。', {'model':'test-fabricated'}
        return await original(kind,messages,json_mode)
    models.call=fabricated
    session(c);conv=new(c)
    response=c.post('/api/assistant/conversations/'+conv+'/messages',json={
        'text':'未入库的新缺陷','request_key':'no-evidence-chat-01','knowledge_base_ids':[base]})
    result=wait(c,response.json()['request_id'])
    assert result['phase']=='failed'
    assert not result['answer']
    assert '未提供' in result['error']


def test_invalid_visual_schema_keeps_diagnostic_fields_without_private_input(setup):
    c,app,models,passwords,base,s=setup
    models.vision_bad=json.dumps({'image_id':'untrusted','extracted_fields':'private-source-value-must-not-be-logged'})
    image=BytesIO();Image.new('RGB',(25,25),'white').save(image,format='PNG')
    ident=upload(c,batch(c,base),name='camera.png',raw=image.getvalue()).json()['id']
    assert ready(c,ident)['state']=='unknown'
    call=app.state.knowledge.one('SELECT result,state FROM calls WHERE record_id=?',(ident,))
    diagnostic=json.loads(call['result'])
    assert call['state']=='unknown' and diagnostic['error_code']=='ValidationError' and diagnostic['validation_fields']
    assert 'private-source-value' not in call['result'] and not diagnostic['adopted']


def test_unknown_model_outcome_not_automatically_resent(setup):
    c,app,models,passwords,base,s=setup
    models.vision_bad='invalid JSON'
    image=Image.new('RGB',(80,60),'white');out=BytesIO();image.save(out,format='PNG')
    ident=upload(c,batch(c,base),'image.png',out.getvalue()).json()['id'];row=ready(c,ident)
    assert row['state']=='unknown'
    before=len(models.calls);time.sleep(.3);assert len(models.calls)==before
    retry={'version':row['version'],'reason':'已核对原调用未知'}
    assert c.post(PREFIX+f'/records/{ident}/retry',json=retry).status_code==409
    retry['acknowledge_unknown']=True;models.vision_bad=None
    assert c.post(PREFIX+f'/records/{ident}/retry',json=retry).status_code==200
    assert ready(c,ident)['state']=='ready'


def test_restart_persistence_backup_and_safe_restore(setup,tmp_path):
    c,app,models,passwords,base,s=setup
    ident=upload(c,batch(c,base)).json()['id'];ready(c,ident)
    target=tmp_path/'backup';result=backup(app.state.knowledge.root,target)
    assert result['verified_files']>=2 and not result['source_deleted']
    verify(target)
    restored=tmp_path/'restored';assert restore(target,restored)['sessions_invalidated']
    with sqlite3.connect(restored/'knowledge.sqlite3') as db:
        assert db.execute('SELECT count(*) FROM sessions').fetchone()[0]==0
    with pytest.raises(ValueError):restore(target,restored)
    reopened=KnowledgeStore(s)
    actor=reopened.principal(c.cookies.get('nev_knowledge_session'))
    assert reopened.search(actor,[base],'喷涂橘皮')[0]['record_id']==ident
    (target/'knowledge.sqlite3').write_bytes(b'corrupt')
    with pytest.raises(ValueError):verify(target)


def test_backup_is_stable_after_the_creating_process_exits(setup,tmp_path):
    import subprocess,sys
    c,app,models,passwords,base,s=setup
    ident=upload(c,batch(c,base)).json()['id'];assert ready(c,ident)['state']=='ready'
    script=Path(__file__).resolve().parents[1]/'scripts/backup_knowledge.py'
    target=tmp_path/'separate-process-backup';restored=tmp_path/'separate-process-restore'
    result=subprocess.run([sys.executable,str(script),'backup',str(app.state.knowledge.root),'--output',str(target)],capture_output=True,text=True)
    assert result.returncode==0,result.stderr
    assert verify(target)['contract']=='knowledge-backup-v1'
    result=subprocess.run([sys.executable,str(script),'restore',str(target),'--output',str(restored)],capture_output=True,text=True)
    assert result.returncode==0,result.stderr
    assert verify(target)['contract']=='knowledge-backup-v1'
    with sqlite3.connect(restored/'knowledge.sqlite3') as db:
        assert db.execute('SELECT count(*) FROM sessions').fetchone()[0]==0
        assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    assert not (target/'knowledge.sqlite3-wal').exists()
    assert c.get(PREFIX+'/records/'+ident+'/original').status_code==200


def test_bad_formats_original_quarantine_and_100_file_batch(setup):
    c,app,models,passwords,base,s=setup
    bid=batch(c,base)
    assert upload(c,bid,'camera.raw',b'unknown raw').status_code==422
    ident=upload(c,bid,'bad.png',b'not image',key='invalid-image-01').json()['id']
    assert ready(c,ident)['state']=='failed'
    assert c.get(PREFIX+f'/records/{ident}/original').content==b'not image'
    for i in range(100):
        response=upload(c,bid,key=f'batch-file-{i:04d}',metadata={'source_system':'synthetic','source_session':'session1','source_record':str(i)})
        assert response.status_code==200,response.text
    rows=c.get(PREFIX+'/records',params={'base_id':base,'page_size':100}).json()
    assert rows['total']==101 and len(rows['items'])==100
    assert len(c.get(PREFIX+'/records',params={'base_id':base,'page':2,'page_size':100}).json()['items'])==1


def test_source_identity_conflict_and_cross_base_asset_access(setup):
    c,app,models,passwords,base,s=setup
    bid=batch(c,base)
    meta={'source_system':'vision','source_session':'one','source_record':'event1','view':'left'}
    ident=upload(c,bid,metadata=meta).json()['id']
    assert upload(c,bid,key='another-request-key',metadata=meta).json()['id']==ident
    assert upload(c,bid,raw=b'conflicting',metadata=meta,key='conflicting-event').status_code==409
    login(c,passwords,'reviewer')
    assert c.post(PREFIX+'/records/'+ident+'/revisions',json={'version':1,'text':'unauthorized edit','reason':'no permission'}).status_code==403


def test_same_image_appearance_retrieval_and_context_revalidation(setup,tmp_path):
    c,app,models,passwords,base,s=setup
    bid=batch(c,base)
    for color,key in [('red','appearance-red'),('blue','appearance-blue')]:
        out=BytesIO();Image.new('RGB',(80,60),color).save(out,format='PNG')
        ident=upload(c,bid,color+'.png',out.getvalue(),key=key).json()['id']
        assert ready(c,ident)['state']=='ready'
    path=tmp_path/'query.png';Image.new('RGB',(80,60),'red').save(path)
    actor=app.state.knowledge.principal(c.cookies.get('nev_knowledge_session'))
    results=app.state.knowledge.search_image(actor,[base],path)
    assert results[0]['filename']=='red.png'
    assert results[0]['retrieval_kind']=='local_appearance_not_defect_or_causal_probability'
    row=c.get(PREFIX+'/records/'+results[0]['record_id']).json()
    login(c,passwords,'reviewer')
    assert c.post(PREFIX+f'/records/{row["id"]}/review',json={'version':row['version'],'revision_id':row['active_revision'],'action':'withdraw','reason':'合成撤回核验'}).status_code==200
    with pytest.raises(Exception,match='409'):
        app.state.knowledge.validate_context(actor,results[:1])


def test_received_original_recovers_after_database_rollback(setup):
    c,app,models,passwords,base,s=setup
    c.portal.call(app.state.knowledge_worker.close)
    ident=upload(c,batch(c,base)).json()['id']
    kb=app.state.knowledge
    # Simulate the exact crash window after fsync but before DB commit.
    with kb.tx() as db:
        db.execute('DELETE FROM records WHERE id=?',(ident,))
        db.execute('DELETE FROM assets')
    reopened=KnowledgeStore(s)
    assert reopened.one('SELECT state FROM records WHERE id=?',(ident,))['state']=='queued'
    assert reopened.one('SELECT count(*) AS n FROM audit WHERE action="original.recovered"')['n']==1


def test_docx_table_preserves_cells_and_scanned_pdf_not_fake_ocr(setup):
    from docx import Document
    from pypdf import PdfWriter
    c,app,models,passwords,base,s=setup
    bid=batch(c,base)
    doc=Document();table=doc.add_table(rows=2,cols=2)
    table.cell(0,0).text='材料';table.cell(0,1).text='质量';table.cell(1,0).text='测试主剂';table.cell(1,1).text='20克'
    output=BytesIO();doc.save(output)
    ident=upload(c,bid,'table.docx',output.getvalue()).json()['id']
    assert ready(c,ident)['state']=='ready'
    assert '测试主剂 | 20克' in search(c,base,'测试主剂')[0]['text']
    writer=PdfWriter();writer.add_blank_page(width=100,height=100);pdf=BytesIO();writer.write(pdf)
    ident=upload(c,bid,'scan.pdf',pdf.getvalue(),key='scanned-pdf-01').json()['id']
    row=ready(c,ident);assert row['state']=='failed' and '没有文字层' in row['detail']
    assert c.get(PREFIX+f'/records/{ident}/original').content==pdf.getvalue()


def test_model_outage_can_recover_without_repeated_decode(setup):
    c,app,models,passwords,base,s=setup
    c.portal.call(app.state.knowledge_worker.close)
    async def offline(kind):return False
    models.available=offline
    out=BytesIO();Image.new('RGB',(80,60),'white').save(out,format='PNG')
    ident=upload(c,batch(c,base),'offline.png',out.getvalue()).json()['id']
    c.portal.call(app.state.knowledge_worker.tick)
    assert c.get(PREFIX+'/records/'+ident).json()['state']=='awaiting_model'
    first=app.state.knowledge_worker.next_model_probe
    c.portal.call(app.state.knowledge_worker.tick)
    assert app.state.knowledge_worker.next_model_probe==first
    async def online(kind):return True
    models.available=online;app.state.knowledge_worker.next_model_probe=0
    c.portal.call(app.state.knowledge_worker.tick)
    assert c.get(PREFIX+'/records/'+ident).json()['state']=='ready'


def test_account_bound_to_gateway_identity_and_session_revocation(setup):
    c,app,models,passwords,base,s=setup
    kb=app.state.knowledge
    raw=kb.login('admin',passwords['admin'],'gateway-A')
    with pytest.raises(Exception,match='401'):kb.principal(raw,'gateway-B')
    actor=kb.principal(raw,'gateway-A')
    kb.execute('DELETE FROM sessions WHERE token=?',(actor['session_id'],))
    with pytest.raises(Exception,match='401'):kb.require(actor,base)
