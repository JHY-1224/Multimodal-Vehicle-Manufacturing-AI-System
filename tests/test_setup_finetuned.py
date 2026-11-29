"""Supply-chain/resume checks for the customer installer; no GPU required."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading

from packaging.tags import Tag
import pytest

from scripts import setup_finetuned as setup


def locked(name, version, size=6 * 1024**2):
    filename = f'{name}-{version}-py3-none-any.whl'
    return {'name': name, 'version': version, 'wheels': [{
        'url': 'https://files.pythonhosted.org/packages/example/' + filename,
        'size': size, 'hash': 'sha256:' + 'a' * 64}]}


def test_exact_active_branch_and_artifact_hash(tmp_path):
    lock = {'package': [locked('numpy', '2.3.5'), locked('numpy', '2.4.6')]}
    export = ('numpy==2.3.5 ; python_version < "99" \\\n'
              '    --hash=sha256:' + 'a' * 64 + ' \\\n'
              '    --hash=sha256:' + 'b' * 64 + '\n'
              'numpy==2.4.6 ; python_version >= "99" --hash=sha256:' + 'a' * 64 + '\n')
    text, wheels, versions = setup.frozen_requirements(export, lock, tmp_path, [Tag('py3', 'none', 'any')])
    assert versions == {'numpy': '2.3.5'}
    assert len(wheels) == 1 and wheels[0]['version'] == '2.3.5'
    assert text.count('--hash=') == 1 and 'sha256:' + 'a' * 64 in text
    assert '2.4.6' not in text and 'b' * 64 not in text
    assert '@ file://' in text


def test_lock_export_disagreement_rejected(tmp_path):
    with pytest.raises(ValueError, match='hashes differ'):
        setup.frozen_requirements('sample==1.0 --hash=sha256:' + 'b' * 64,
                                  {'package': [locked('sample', '1.0')]}, tmp_path,
                                  [Tag('py3', 'none', 'any')])


@pytest.mark.parametrize('url', ['http://files.pythonhosted.org/x', 'https://unknown.example/x',
                               'https://secret@files.pythonhosted.org/x'])
def test_unexpected_source_rejected(url):
    with pytest.raises(ValueError):
        setup.mirror_url(url, 'aliyun')


def test_corrupt_existing_file_retained(tmp_path):
    filename = 'sample-1.0-py3-none-any.whl'
    original = tmp_path / filename
    original.write_bytes(b'keep')
    with pytest.raises(ValueError, match='未覆盖'):
        setup.download_wheel({'filename': filename, 'size': 4, 'hash': 'sha256:' + '0' * 64}, tmp_path, 'aliyun')
    assert original.read_bytes() == b'keep'


def test_range_resume_verifies_full_original_hash(tmp_path, monkeypatch):
    content = b'abcdef' * 10000
    observed = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            observed.append(self.headers['Range'])
            start, end = map(int, self.headers['Range'][6:].split('-'))
            self.send_response(206)
            self.send_header('Content-Range', f'bytes {start}-{end}/{len(content)}')
            self.end_headers()
            self.wfile.write(content[start:end+1])

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        spec = dict(filename='sample-1.0-py3-none-any.whl', size=len(content),
                    hash='sha256:' + hashlib.sha256(content).hexdigest(),
                    url='https://files.pythonhosted.org/packages/sample.whl')
        parts = tmp_path / (spec['filename'] + '.parts')
        parts.mkdir()
        (parts / f'0-{len(content)-1}').write_bytes(content[:1234])
        monkeypatch.setattr(setup, 'mirror_url', lambda *a: f'http://127.0.0.1:{server.server_port}/file')
        target = setup.download_wheel(spec, tmp_path, 'aliyun')
        assert observed == [f'bytes=1234-{len(content)-1}']
        assert target.read_bytes() == content
        assert setup.download_wheel(spec, tmp_path, 'aliyun') == target
        assert len(observed) == 1
    finally:
        server.shutdown()
        server.server_close()


def test_wrong_range_is_never_appended(tmp_path, monkeypatch):
    class Response:
        status = 206
        headers = {'Content-Range': 'bytes 1-9/10'}
        def __enter__(self): return self
        def __exit__(self, *a): pass

    monkeypatch.setattr(setup, 'urlopen', lambda *a, **k: Response())
    with pytest.raises(ValueError, match='exact byte range'):
        setup.download_wheel(dict(filename='sample-1.0-py3-none-any.whl', size=10,
                                  hash='sha256:' + 'a' * 64,
                                  url='https://files.pythonhosted.org/packages/sample.whl'), tmp_path, 'aliyun')
    assert not list(tmp_path.rglob('0-9'))
