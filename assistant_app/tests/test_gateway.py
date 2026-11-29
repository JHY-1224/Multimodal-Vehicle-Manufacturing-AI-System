from fastapi.testclient import TestClient
import pytest
from assistant_app.backend.app import create_app
from assistant_app.backend.settings import Settings
from assistant_app.tests.test_assistant import FakeModels, new, session, enable_feishu, signed_event, feishu_event

KEY = 'synthetic-gateway-key-at-least-32-characters'


def test_remote_origin_or_listen_cannot_expose_anonymous_assistant():
    with pytest.raises(ValueError):
        Settings(public_origin='https://assistant.example.com', secure_cookie=True)
    with pytest.raises(ValueError):
        Settings(host='0.0.0.0')
    Settings(public_origin='https://assistant.example.com',secure_cookie=True,gateway_key=KEY)

    base = {'port': 5302, 'public_origin': 'http://127.0.0.1:5302'}
    for ip in ('127.0.0.1', '0.0.0.0', '8.8.8.8', '192.0.2.1'):
        with pytest.raises(ValueError, match='本机 IPv4'):
            Settings(**base, local_browser_ip=ip)
    with pytest.raises(ValueError, match='本机 IPv4'):
        Settings(**base, local_browser_ip='192.168.12.8', gateway_key=KEY)


def test_local_browser_ip_checks_peer_host_and_origin(tmp_path):
    ip = '192.168.12.8'
    address = f'http://{ip}:5302'
    loopback = 'http://127.0.0.1:5302'
    settings = Settings(data_dir=tmp_path, port=5302, public_origin=loopback, local_browser_ip=ip)
    app = create_app(settings, FakeModels())
    with TestClient(app, base_url=address, client=(ip, 49000)) as client:
        assert client.get('/health/live').status_code == 200
        assert client.post('/api/assistant/session', headers={'Origin': address}).status_code == 200
        assert client.post('/api/assistant/session', headers={'Origin': loopback}).status_code == 403
        assert client.get('/health/live', headers={'Host': '127.0.0.1:5302'}).status_code == 403
    with TestClient(app, base_url=address, client=('192.168.12.9', 49000)) as client:
        assert client.get('/health/live', headers={'X-Forwarded-For': ip}).status_code == 403
        assert client.get('/health/live', headers={'Host': '127.0.0.1:5302'}).status_code == 403
    with TestClient(app, base_url=loopback, client=('127.0.0.1', 49000)) as client:
        assert client.get('/health/live').status_code == 200
        assert client.post('/api/assistant/session', headers={'Origin': address}).status_code == 403
        assert client.post('/api/assistant/session', headers={'Origin': loopback}).status_code == 200


def test_gateway_requires_key_and_user_even_for_static_or_status(tmp_path):
    settings = Settings(data_dir=tmp_path,public_origin='http://testserver',gateway_key=KEY)
    with TestClient(create_app(settings,FakeModels())) as c:
        for path in ['/', '/api/assistant/status','/health/live']:
            assert c.get(path).status_code == 403
        c.headers['X-Assistant-Gateway-Key'] = KEY
        assert c.get('/health/live').status_code == 403
        c.headers['X-Assistant-User'] = 'authorized-user'
        assert c.get('/health/live').status_code == 200
        c.headers['X-Assistant-Gateway-Key'] = 'wrong'
        assert c.post('/api/assistant/session').status_code == 403


def test_cookie_cannot_cross_authenticated_gateway_accounts(tmp_path):
    settings=Settings(data_dir=tmp_path,public_origin='http://testserver',gateway_key=KEY)
    with TestClient(create_app(settings,FakeModels())) as c:
        c.headers.update({'X-Assistant-Gateway-Key':KEY,'X-Assistant-User':'account-A'})
        session(c)
        conv=new(c)
        assert c.get('/api/assistant/conversations/'+conv).status_code==200
        c.headers['X-Assistant-User']='account-B'
        assert c.get('/api/assistant/conversations/'+conv).status_code==401
        session(c)
        assert c.get('/api/assistant/conversations/'+conv).status_code==404
        assert c.get('/api/assistant/conversations').json()==[]


def test_channel_callback_still_requires_its_own_signature(tmp_path):
    settings=Settings(data_dir=tmp_path,public_origin='http://testserver',gateway_key=KEY)
    app=create_app(settings,FakeModels())
    with TestClient(app) as c:
        enable_feishu(app)
        assert signed_event(c,feishu_event(),'wrong-signature-secret').status_code==403
        assert signed_event(c,feishu_event()).json()['accepted'] is True
        assert c.get('/api/assistant/status').status_code==403
