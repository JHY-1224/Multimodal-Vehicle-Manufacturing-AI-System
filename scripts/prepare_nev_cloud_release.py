"""Build an isolated NEV cloud release from a commit and compiled web assets."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tarfile


ROOT = Path(__file__).resolve().parents[1]
ROOT_FILES = {'.dockerignore', '.env.example', '.gitignore', 'DATA_LICENSE.md', 'Dockerfile',
              'LICENSE', 'TRAINING_ARCHITECTURE.md', 'alembic.ini', 'install.sh',
              'pyproject.toml', 'requirements.txt'}
DIRECTORIES = {'assistant_app', 'data', 'day1', 'day2', 'deploy', 'docs', 'evaluation',
               'frontend', 'migrations', 'quality', 'schemas', 'scripts', 'tests'}
BLOCKED_PARTS = {'__pycache__', '.data', '.runtime', '.git', 'dist', 'node_modules',
                 'outputs', 'local-only', 'configs-private', '.venv'}
BLOCKED_SUFFIXES = {'.safetensors', '.pt', '.pth', '.ckpt', '.gguf', '.onnx', '.bin', '.db',
                    '.sqlite', '.key', '.pem', '.gz', '.zip'}
CREDENTIAL_FORMATS = [
    re.compile(rb'gh[pousr]_[A-Za-z0-9]{30,}'),
    re.compile(rb'github_pat_[A-Za-z0-9_]{40,}'),
    re.compile(rb'\bsk-[A-Za-z0-9]{28,}\b'),
    re.compile(rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----\s+[A-Za-z0-9+/]{30,}'),
]


def allowed(path):
    if len(path.parts) == 1:
        return path.name in ROOT_FILES
    if path.parts[0] not in DIRECTORIES or set(path.parts) & BLOCKED_PARTS:
        return False
    if path.parts[:2] == ('docs', 'cosmetics-reference') or path.parts[:2] == ('data', 'knowledge-exclusions.json'):
        return False
    return (path.suffix.lower() not in BLOCKED_SUFFIXES
            and (path.suffix != '.env' or path.name.endswith('.example.env'))
            and (not path.name.startswith('.env') or path.name.endswith('.example')))


def copy_source(revision, output):
    with subprocess.Popen(['git', 'archive', '--format=tar', revision], cwd=ROOT,
                          stdout=subprocess.PIPE) as command:
        with tarfile.open(fileobj=command.stdout, mode='r|') as archive:
            for entry in archive:
                name = PurePosixPath(entry.name)
                if not allowed(name) or entry.isdir():
                    continue
                if (name.is_absolute() or '..' in name.parts or not entry.isfile()
                        or entry.size > 20_000_000):
                    raise ValueError(f'Invalid public source {name}')
                path = output / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(entry) as src, path.open('xb') as dst:
                    shutil.copyfileobj(src, dst)
                if entry.mode & 0o111:
                    path.chmod(path.stat().st_mode | 0o111)
        if command.wait():
            raise RuntimeError('git archive failed')


def copy_frontend(dist, output):
    target = output / 'assistant_app/frontend/dist'
    if not (dist / 'index.html').is_file():
        raise ValueError('Provide a built assistant frontend with index.html')
    for path in sorted(dist.rglob('*')):
        if path.is_symlink():
            raise ValueError('Symlink in UI assets')
        if not path.is_file():
            continue
        if path.suffix not in ('.html', '.js', '.css', '.svg', '.png', '.woff2') or path.stat().st_size > 5_000_000:
            raise ValueError(f'Unexpected UI asset {path.name}')
        out = target / path.relative_to(dist)
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--revision', default='HEAD')
    parser.add_argument('--dist', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    revision = subprocess.check_output(['git', 'rev-parse', '--verify', args.revision + '^{commit}'],
                                       cwd=ROOT, text=True).strip()
    output = args.output.resolve()
    if ROOT.is_relative_to(output) or output.is_relative_to(ROOT):
        raise ValueError('Use a new release directory outside the development repository')
    output.mkdir(parents=True, exist_ok=False)
    copy_source(revision, output)
    copy_frontend(args.dist.resolve(), output)
    guide = (output / 'docs/NEV_GITEE_CLOUD_GUIDE.md').read_text(encoding='utf-8')
    guide = (guide.replace('](NEV_PROJECT_MANUAL.md)', '](docs/NEV_PROJECT_MANUAL.md)')
             .replace('](../LICENSE)', '](LICENSE)').replace('](../DATA_LICENSE.md)', '](DATA_LICENSE.md)'))
    (output / 'README.md').write_text(guide, encoding='utf-8')
    files = []
    for path in sorted(output.rglob('*')):
        if not path.is_file():
            continue
        name = path.relative_to(output).as_posix()
        if any(pattern.search(path.read_bytes()) for pattern in CREDENTIAL_FORMATS):
            raise ValueError(f'Review potential credentials in {name}')
        with path.open('rb') as handle:
            files.append({'path': name, 'bytes': path.stat().st_size,
                          'sha256': file_digest(handle, 'sha256').hexdigest()})
    result = {'source_revision': revision, 'model': 'kimi-k3.1-pro', 'files': files}
    with (output / 'NEV_RELEASE_MANIFEST.json').open('x', encoding='utf-8') as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
        handle.write('\n')
    print(f'{len(files)} files from {revision}')


if __name__ == '__main__':
    main()
