"""Free edition: real temporary storage and workers, no login or external model calls."""
from io import BytesIO
import json

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from assistant_app.backend.app import create_app
from assistant_app.backend.settings import Settings
from assistant_app.scripts.backup_knowledge import backup, restore
from assistant_app.tests.test_assistant import FakeModels, session, new, wait
from assistant_app.tests.test_knowledge import PREFIX, batch, upload, ready, search, login


def free_client(client):
    response = client.get(PREFIX+'/me')
    assert response.status_code == 200, response.text
    assert response.json()['auth_required'] is False
    client.headers['X-Knowledge-CSRF'] = response.json()['csrf_token']
    return response.json()


@pytest.fixture
def free_setup(tmp_path):
    settings = Settings(data_dir=tmp_path/'data', public_origin='http://testserver',
                        text_mode='base_preview', allow_base_preview=True)
    models = FakeModels()
    app = create_app(settings, models)
    with TestClient(app) as client:
        actor = free_client(client)
        base = client.get(PREFIX+'/bases').json()[0]['id']
        yield client, app, models, settings, actor, base


def test_default_access_needs_no_password_and_still_checks_write_origin(free_setup):
    client, app, models, settings, actor, base = free_setup
    assert 'nev_knowledge_session' not in client.cookies
    assert not (settings.data_dir/'knowledge/initial-access.json').exists()
    assert client.get(PREFIX+'/users').status_code == 404
    assert client.post(PREFIX+'/login', json={'username':'admin','password':'not-needed'}).status_code == 404
    assert client.post(PREFIX+'/logout').status_code == 404
    payload = {'base_id':base,'title':'免登录测试','request_key':'free-write-check-01'}
    token = client.headers.pop('X-Knowledge-CSRF')
    assert client.post(PREFIX+'/batches',json=payload).status_code == 403
    client.headers['X-Knowledge-CSRF'] = token
    assert client.post(PREFIX+'/batches',json=payload,headers={'Origin':'https://outside.invalid'}).status_code == 403
    assert client.post(PREFIX+'/batches',json=payload).status_code == 200
    other = client.post(PREFIX+'/bases',json={'title':'第二个知识库','scope':'产线B'}).json()['id']
    # A second browser has the same shared free library, without a KB cookie.
    client.cookies.clear()
    assert free_client(client)['id'] == actor['id']
    assert {b['id'] for b in client.get(PREFIX+'/bases').json()} == {base,other}
    assert models.calls == []


def test_own_correction_requires_explicit_confirmation_then_replaces_index(free_setup):
    client, app, models, settings, actor, base = free_setup
    raw = '喷涂橘皮：原始待核对记录。'.encode()
    ident = upload(client,batch(client,base),raw=raw).json()['id']
    row = ready(client,ident)
    source = row['active_revision']
    assert search(client,base)[0]['status'] == 'source'
    response = client.post(PREFIX+f'/records/{ident}/revisions',json={
        'version':row['version'],'text':'核对后是挂具印，仅适用于样品A。','reason':'人工查看原图与样品记录'})
    assert response.status_code == 200, response.text
    revision = response.json()['revision_id']
    assert search(client,base,'挂具印') == []
    row = client.get(PREFIX+'/records/'+ident).json()
    pending = next(r for r in row['revisions'] if r['id'] == revision)
    assert pending['status'] == 'pending' and pending['author'] == actor['id']
    payload = {'version':row['version'],'revision_id':revision,'action':'publish','reason':'已核对适用范围并确认内容'}
    assert client.post(PREFIX+f'/records/{ident}/review',json=payload).status_code == 200
    assert client.post(PREFIX+f'/records/{ident}/review',json=payload).status_code == 409
    hit = search(client,base,'挂具印')[0]
    assert hit['status'] == 'published' and hit['revision_id'] == revision
    assert search(client,base,'橘皮') == []
    row = client.get(PREFIX+'/records/'+ident).json()
    assert '独立审核' not in row['detail'] and '人工已确认' in row['detail']
    assert next(r for r in row['revisions'] if r['id'] == source)['status'] == 'retired'
    audit = app.state.knowledge.one("SELECT detail FROM audit WHERE action='revision.publish' AND target=?",(ident,))
    assert json.loads(audit['detail'])['review_mode'] == 'local_confirmation'
    assert json.loads(audit['detail'])['identity_verified'] is False
    payload.update(version=row['version'],action='withdraw')
    assert client.post(PREFIX+f'/records/{ident}/review',json=payload).status_code == 200
    assert search(client,base,'挂具印') == []
    row = client.get(PREFIX+'/records/'+ident).json()
    payload.update(version=row['version'],action='restore')
    assert client.post(PREFIX+f'/records/{ident}/review',json=payload).status_code == 200
    assert search(client,base,'挂具印')[0]['revision_id'] == revision
    assert client.get(PREFIX+f'/records/{ident}/original').content == raw


def test_image_import_and_chat_citations_work_without_knowledge_login(free_setup):
    client, app, models, settings, actor, base = free_setup
    image = BytesIO()
    Image.new('RGB',(120,90),'silver').save(image,format='PNG')
    ident = upload(client,batch(client,base),name='synthetic-cap.png',raw=image.getvalue()).json()['id']
    row = ready(client,ident)
    assert row['state'] == 'ready' and row['previews']
    assert models.calls[0][0] == 'vision'
    assert search(client,base,'可见标注')[0]['record_id'] == ident
    session(client)
    conversation = new(client)
    response = client.post('/api/assistant/conversations/'+conversation+'/messages',json={
        'text':'可见标注有什么需要核对？','request_key':'free-chat-with-images-01','knowledge_base_ids':[base]})
    assert response.status_code == 200,response.text
    result = wait(client,response.json()['request_id'])
    assert result['phase'] == 'done'
    assert result['metadata']['knowledge_references'][0]['record_id'] == ident
    assert 'knowledge_actor' not in result['metadata']
    assert 'nev_knowledge_session' not in client.cookies
    assert client.get('/api/assistant/conversations/'+conversation).status_code == 200
    # The shared library does not make another visitor's conversation public.
    client.cookies.clear()
    session(client)
    assert client.get('/api/assistant/conversations/'+conversation).status_code == 404


def test_restart_and_backup_restore_preserve_free_actor_and_originals(tmp_path):
    settings = Settings(data_dir=tmp_path/'data',public_origin='http://testserver',
                        text_mode='base_preview',allow_base_preview=True)
    with TestClient(create_app(settings,FakeModels())) as client:
        actor = free_client(client)
        base = client.get(PREFIX+'/bases').json()[0]['id']
        ident = upload(client,batch(client,base)).json()['id']
        assert ready(client,ident)['state'] == 'ready'
        original = client.get(PREFIX+f'/records/{ident}/original').content
    backup(settings.data_dir/'knowledge',tmp_path/'backup')
    restore(tmp_path/'backup',tmp_path/'restored/knowledge')
    for directory in (settings.data_dir,tmp_path/'restored'):
        restored = settings.model_copy(update={'data_dir':directory})
        with TestClient(create_app(restored,FakeModels())) as client:
            assert free_client(client)['id'] == actor['id']
            assert client.get(PREFIX+'/bases').json()[0]['id'] == base
            assert search(client,base)[0]['record_id'] == ident
            assert client.get(PREFIX+f'/records/{ident}/original').content == original
            assert not (directory/'knowledge/initial-access.json').exists()


def test_existing_account_library_and_owned_chat_survive_free_mode(tmp_path):
    settings = Settings(data_dir=tmp_path/'data',public_origin='http://testserver',
                        text_mode='base_preview',allow_base_preview=True,knowledge_auth_required=True)
    app = create_app(settings,FakeModels())
    with TestClient(app) as client:
        access = settings.data_dir/'knowledge/initial-access.json'
        original_access = access.read_bytes()
        login(client,json.loads(original_access))
        base = client.get(PREFIX+'/bases').json()[0]['id']
        ident = upload(client,batch(client,base)).json()['id']
        ready(client,ident)
        session(client)
        conversation = new(client)
        response = client.post('/api/assistant/conversations/'+conversation+'/messages',json={
            'text':'喷涂橘皮如何核对','request_key':'legacy-to-free-chat-01','knowledge_base_ids':[base]})
        assert wait(client,response.json()['request_id'])['phase'] == 'done'
        cookies = dict(client.cookies)
        users = app.state.knowledge.rows('SELECT * FROM users ORDER BY id')
    settings = settings.model_copy(update={'knowledge_auth_required':False})
    app = create_app(settings,FakeModels())
    with TestClient(app) as client:
        client.cookies.update(cookies)
        free_client(client)
        assert client.get('/api/assistant/conversations/'+conversation).status_code == 200
        assert search(client,base)[0]['record_id'] == ident
        assert client.get(PREFIX+f'/records/{ident}/original').status_code == 200
        assert access.read_bytes() == original_access
        for user in users:
            assert app.state.knowledge.one('SELECT * FROM users WHERE id=?',(user['id'],)) == user


def test_review_notes_preserve_the_correction_and_exclude_replaced_labels(free_setup):
    client, app, models, settings, actor, base = free_setup
    original = '喷涂照片记录了一处鱼眼状小坑。'.encode()
    metadata = {'source_record':'QA-PART-4844','source_caption':'鱼眼状小坑',
                'tags':['鱼眼状小坑']}
    ident = upload(client, batch(client,base), '鱼眼状小坑.txt', original, metadata=metadata).json()['id']
    row = ready(client,ident)
    assert search(client,base,'鱼眼状小坑')[0]['record_id'] == ident
    assert search(client,base,'设备序列 QA-MISSING-4845 喷涂照片') == []
    assert search(client,base,'工件编号 QA-PART-4844')[0]['record_id'] == ident
    filter_params = {'base_id':base,'review_state':'needs_review'}
    assert client.get(PREFIX+'/records',params=filter_params).json()['total'] == 1
    observations = {'correct':'漆面附近可见环状轮廓。','incorrect':'鱼眼状小坑是误标。'}
    response = client.post(PREFIX+f'/records/{ident}/revisions',json={
        'version':row['version'],'text':'靠近边缘的水痕，仅适用于该试片照片。',
        'reason':'人工对照原图与采集记录','observations':observations})
    assert response.status_code == 200
    revision = response.json()['revision_id']
    assert not search(client,base,'靠近边缘的水痕')
    listed = client.get(PREFIX+'/records',params=filter_params).json()['items'][0]
    assert listed['pending_revisions'] == 1 and listed['active_status'] == 'source'
    review = {'version':row['version'],'revision_id':revision,'action':'publish','reason':'人工确认更正'}
    assert client.post(PREFIX+f'/records/{ident}/review',json=review).status_code == 409
    review['version'] = listed['version']
    assert client.post(PREFIX+f'/records/{ident}/review',json=review).status_code == 200
    assert client.get(PREFIX+'/records',params=filter_params).json()['total'] == 0
    hit = search(client,base,'靠近边缘的水痕')[0]
    assert hit['revision_id'] == revision and hit['status'] == 'published'
    assert not search(client,base,'鱼眼状小坑')
    assert not search(client,base,'环状轮廓')
    row = client.get(PREFIX+f'/records/{ident}').json()
    content = next(item for item in row['revisions'] if item['id']==revision)['content'][0]
    assert content['review_observations'] == observations
    assert client.get(PREFIX+f'/records/{ident}/original').content == original
    assert row['metadata']['source_caption'] == metadata['source_caption']

    session(client)
    conv = new(client)
    pending = client.post('/api/assistant/conversations/'+conv+'/messages',json={
        'text':'工件编号 QA-PART-4844', 'request_key':'reviewed-evidence-scope-001', 'knowledge_base_ids':[base]})
    assert pending.status_code == 200
    done = wait(client,pending.json()['request_id'])
    assert done['phase'] == 'done'
    supplied = json.loads(models.calls[-1][1][-1]['content'])['knowledge_evidence'][0]
    assert '水痕' in supplied['content'] and '鱼眼' not in json.dumps(supplied,ensure_ascii=False)
