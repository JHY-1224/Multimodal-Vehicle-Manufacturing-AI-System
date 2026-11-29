"""Prepare the published local AI service, then delegate to its verified launcher.

Python 3.12/3.13 and a working NVIDIA driver are host prerequisites. Dependencies
are isolated; base/adapter bytes, existing knowledge and project locks are never
replaced. Downloads resume into private partial files and require original SHA256.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import time
from urllib.request import Request, urlopen
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {
    'aliyun': ('https://mirrors.aliyun.com/pypi/simple', 'https://mirrors.aliyun.com/pypi'),
    'tuna': ('https://mirrors.tuna.tsinghua.edu.cn/pypi/web/simple', 'https://mirrors.tuna.tsinghua.edu.cn/pypi/web'),
    'pypi': ('https://pypi.org/simple', 'https://files.pythonhosted.org'),
}
MODELS = ('Qwen3.5-9B', 'Qwen3-VL-8B-Instruct')
CORE = {'vllm': '0.22.1', 'torch': '2.11.0', 'transformers': '4.57.6', 'bitsandbytes': '0.49.2'}


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def write_json(path, value):
    temporary = path.with_suffix('.pending')
    with temporary.open('w') as stream:
        os.chmod(temporary, 0o600)
        json.dump(value, stream, ensure_ascii=False, indent=2)
    os.replace(temporary, path)


def run(command, env=None, capture=False):
    result = subprocess.run([str(x) for x in command], cwd=ROOT, env=env,
                            text=True, stdout=subprocess.PIPE if capture else None, check=True)
    return result.stdout if capture else None


def preflight(args):
    issues, warnings = [], []
    if platform.system() != 'Linux' or platform.machine() != 'x86_64':
        issues.append('需要 Linux x86_64 NVIDIA 服务器；Mac 用于开发，不能运行此 CUDA 组合。')
    if sys.version_info[:2] not in ((3, 12), (3, 13)):
        issues.append('请选用 Python 3.12 基础镜像（允许3.13，但本轮实测3.12）。不要覆盖系统Python。')
    gpu = None
    try:
        line = run(['nvidia-smi', '-i', args.gpu, '--query-gpu=name,memory.total,driver_version',
                    '--format=csv,noheader,nounits'], capture=True).strip()
        name, memory, driver = [x.strip() for x in line.split(',')]
        gpu = {'name': name, 'memory_mib': int(memory), 'driver': driver}
        if int(driver.split('.')[0]) < 580:
            issues.append('当前冻结环境使用CUDA13运行库，需要R580或更新兼容驱动；请更换云端基础镜像/由管理员配置驱动。')
        if int(memory) < 46 * 1024:
            warnings.append('当前显存低于已验证的48GiB配置；默认双模型参数可能不足，请按客户说明调整并实测。')
    except (OSError, ValueError, subprocess.CalledProcessError):
        issues.append('nvidia-smi未返回选定GPU；请在云平台选择NVIDIA GPU镜像并确认驱动正常。')
    model_bytes = 0
    for name in MODELS:
        manifest = ROOT / 'models' / (name + '.manifest.json')
        if not manifest.is_file():
            issues.append('缺少冻结基座清单：' + str(manifest))
        else:
            model_bytes += sum(f['Size'] for f in json.loads(manifest.read_text())['files'])
    for path in ('pretrained', 'knowledge/preloaded-1100/manifest.json',
                 'assistant_app/frontend/dist/index.html', 'day2/5-service/uv.lock'):
        if not (ROOT / path).exists():
            issues.append('缺少客户交付文件：' + path + '；请使用Gitee完整交付版。')
    existing = args.state_dir
    while not existing.exists():
        existing = existing.parent
    free = shutil.disk_usage(existing).free
    warnings.append('两个基座约36.9GB；首次安装建议至少80GiB空闲。每天新增约1GB需另留长期数据和备份空间。')
    return {'platform': platform.platform(), 'python': platform.python_version(), 'gpu': gpu,
            'state_dir': str(args.state_dir), 'free_gib': round(free / 1024**3, 2),
            'model_bytes': model_bytes, 'mirror': args.mirror, 'issues': issues, 'warnings': warnings}


def mirror_url(url, mirror):
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or parsed.hostname != 'files.pythonhosted.org' or parsed.username or parsed.query:
        raise ValueError('锁文件下载地址不是预期的官方PyPI地址：' + url)
    return SOURCES[mirror][1] + parsed.path


def download_wheel(spec, directory, mirror):
    """Four bounded range workers, retained partials, original artifact SHA256."""
    name = spec['filename']
    if Path(name).name != name or not name.endswith('.whl'):
        raise ValueError('Invalid wheel filename')
    expected = spec['hash'].removeprefix('sha256:')
    if not re.fullmatch('[a-f0-9]{64}', expected):
        raise ValueError('Invalid wheel SHA256')
    target = directory / name
    if target.exists():
        if target.stat().st_size == spec['size'] and digest(target) == expected:
            print('已校验缓存：' + name, flush=True)
            return target
        raise ValueError('已有文件校验失败，保留现场，未覆盖：' + str(target))
    directory.mkdir(parents=True, exist_ok=True)
    parts = directory / (name + '.parts')
    parts.mkdir(exist_ok=True)
    identity = {'sha256': expected, 'bytes': spec['size'], 'official_url': spec['url']}
    receipt = parts / 'identity.json'
    if receipt.exists():
        if json.loads(receipt.read_text()) != identity:
            raise ValueError('Partial download belongs to a different artifact')
    else:
        write_json(receipt, identity)
    url = mirror_url(spec['url'], mirror)
    size, stride = spec['size'], 32 * 1024**2

    def fetch(bounds):
        start, end = bounds
        part = parts / f'{start}-{end}'
        expected_bytes = end - start + 1
        for attempt in range(3):
            have = part.stat().st_size if part.exists() else 0
            if have == expected_bytes:
                return part
            if have > expected_bytes:
                raise ValueError('Oversized retained range: ' + str(part))
            request = Request(url, headers={'Range': f'bytes={start + have}-{end}',
                                           'Accept-Encoding': 'identity'})
            try:
                with urlopen(request, timeout=120) as response:
                    full = start == have == 0 and end == size - 1 and response.status == 200
                    if not full and (response.status != 206 or response.headers.get('Content-Range') != f'bytes {start + have}-{end}/{size}'):
                        raise ValueError('Mirror did not honor the exact byte range; existing partial retained')
                    with part.open('ab') as output:
                        while block := response.read(min(1024**2, expected_bytes - have + 1)):
                            if have + len(block) > expected_bytes:
                                raise ValueError('Range response exceeded declared size')
                            output.write(block)
                            have += len(block)
                        output.flush()
                        os.fsync(output.fileno())
                if have != expected_bytes:
                    raise OSError('Incomplete HTTP range')
                return part
            except (OSError, TimeoutError):
                if attempt == 2:
                    raise
                time.sleep(attempt + 1)

    bounds = [(n, min(n + stride, size) - 1) for n in range(0, size, stride)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        files = list(pool.map(fetch, bounds))
    assembling = parts / 'assembled.whl'
    # Incomplete concatenation is derived from preserved ranges, never an original.
    with assembling.open('wb') as output:
        for part in files:
            with part.open('rb') as source:
                shutil.copyfileobj(source, output, 1024**2)
        output.flush()
        os.fsync(output.fileno())
    if assembling.stat().st_size != size or digest(assembling) != expected:
        raise ValueError('Downloaded wheel SHA256 mismatch; all evidence retained: ' + name)
    if target.exists():
        raise ValueError('Destination appeared during download; nothing replaced')
    os.link(assembling, target)
    print('下载并校验完成：' + name, flush=True)
    return target


def frozen_requirements(export, lock, wheel_dir, tags=None):
    """Select only active marker branches and exact compatible locked artifacts."""
    from packaging.requirements import Requirement
    from packaging.tags import sys_tags
    from packaging.utils import canonicalize_name, parse_wheel_filename
    tags = list(sys_tags()) if tags is None else list(tags)
    ranks = {tag: i for i, tag in enumerate(tags)}
    packages = {(canonicalize_name(p['name']), p['version']): p for p in lock['package']}
    output, wheels, versions = [], [], {}
    for line in export.replace('\\\n', '').splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        raw = line.split(' --hash=', 1)[0].strip()
        requirement = Requirement(raw)
        if requirement.marker and not requirement.marker.evaluate():
            continue
        pinned = list(requirement.specifier)
        if len(pinned) != 1 or pinned[0].operator != '==':
            raise ValueError('Only exact locked versions are allowed: ' + raw)
        name, version = canonicalize_name(requirement.name), pinned[0].version
        if name in versions and versions[name] != version:
            raise ValueError('Conflicting active marker branches: ' + name)
        versions[name] = version
        hashes = re.findall(r'--hash=(sha256:[a-f0-9]{64})', line)
        if not hashes:
            raise ValueError('Missing original hash: ' + name)
        candidates = []
        for wheel in packages[(name, version)].get('wheels', []):
            filename = urlsplit(wheel['url']).path.rsplit('/', 1)[-1]
            _, _, _, wheel_tags = parse_wheel_filename(filename)
            scores = [ranks[t] for t in wheel_tags if t in ranks]
            if scores:
                candidates.append((min(scores), filename, wheel))
        if not candidates:
            raise ValueError('当前Python/平台没有锁定wheel，请按MD选择匹配基础镜像：' + name)
        _, filename, wheel = min(candidates, key=lambda x: (x[0], x[1]))
        if wheel['hash'] not in hashes:
            raise ValueError('Export and lock artifact hashes differ: ' + name)
        if wheel['size'] > 5 * 1024**2:
            spec = dict(wheel, filename=filename, package=name, version=version)
            wheels.append(spec)
            extras = '[' + ','.join(sorted(requirement.extras)) + ']' if requirement.extras else ''
            # A direct file has one exact artifact hash, not alternative sdist hashes.
            output.append(name + extras + ' @ ' + (wheel_dir / filename).as_uri() + ' --hash=' + wheel['hash'])
        else:
            output.append(raw + ' ' + ' '.join('--hash=' + h for h in hashes))
    return '\n'.join(output) + '\n', wheels, versions


def install(args):
    import tomllib
    state = args.state_dir
    state.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(UV_CACHE_DIR=str(state / 'cache/uv'), TMPDIR=str(state / 'tmp'),
               HF_HOME=str(state / 'cache/huggingface'), XDG_CACHE_HOME=str(state / 'cache'),
               TRITON_CACHE_DIR=str(state / 'cache/triton'), VLLM_CACHE_ROOT=str(state / 'cache/vllm'),
               CUDA_CACHE_PATH=str(state / 'cache/cuda'), UV_HTTP_TIMEOUT='1800',
               UV_CONCURRENT_DOWNLOADS='8', MODELSCOPE_DOWNLOAD_PARALLEL_WORKERS='8',
               MODELSCOPE_DOWNLOAD_PART_SIZE_MB='160', PIP_DISABLE_PIP_VERSION_CHECK='1')
    Path(env['TMPDIR']).mkdir(exist_ok=True)
    index = SOURCES[args.mirror][0]
    bootstrap = state / 'envs/bootstrap'
    bootstrap_python = bootstrap / 'bin/python'
    if not bootstrap_python.is_file():
        run([sys.executable, '-m', 'venv', bootstrap], env)
    run([bootstrap_python, '-m', 'pip', 'install', '--index-url', index,
         'uv==0.13.6', 'packaging==25.0'], env)
    uv = bootstrap / 'bin/uv'
    # Re-enter with isolated tooling; system Python is never pip-installed into.
    if not os.environ.get('COSMETICS_SETUP_BOOTSTRAPPED'):
        env['COSMETICS_SETUP_BOOTSTRAPPED'] = '1'
        os.execve(bootstrap_python, [str(bootstrap_python), str(Path(__file__).resolve()), *sys.argv[1:]], env)
    missing = [name for name in ('gcc', 'g++', 'cmake') if not shutil.which(name)]
    if missing:
        if args.no_system_packages or os.geteuid() != 0 or not shutil.which('apt-get'):
            raise RuntimeError('缺少 ' + ', '.join(missing) + '；管理员可执行 apt-get update && apt-get install -y build-essential cmake')
        run(['apt-get', 'update'], env)
        run(['apt-get', 'install', '-y', 'build-essential', 'cmake'], env)
    gpu, web, downloader = [state / ('envs/' + n) for n in ('inference', 'web', 'download')]
    for folder in (gpu, web, downloader):
        if not (folder / 'bin/python').is_file():
            run([uv, 'venv', '--python', sys.executable, folder], env)
    lock_path = ROOT / 'day2/5-service/uv.lock'
    lock_sha = digest(lock_path)
    export = run([uv, 'export', '--project', ROOT / 'day2/5-service', '--frozen', '--no-dev',
                  '--no-emit-project', '--format', 'requirements.txt'], env, capture=True)
    (state / 'frozen-original.txt').write_text(export)
    requirements, wheels, versions = frozen_requirements(export, tomllib.loads(lock_path.read_text()), args.wheel_dir)
    args.wheel_dir.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda w: download_wheel(w, args.wheel_dir, args.mirror), wheels))
    frozen = state / 'frozen-local.txt'
    frozen.write_text(requirements)
    write_json(state / 'dependency-audit.json', {'lock_sha256': lock_sha, 'versions': versions,
               'local_wheels': wheels, 'requirements_sha256': digest(frozen)})
    # Refuse live-environment modification. All normal service restarts use the launcher directly.
    receipt = state / 'environment-ready.json'
    inputs = {'lock_sha256': lock_sha, 'web_requirements_sha256': digest(ROOT / 'assistant_app/requirements.txt')}
    if receipt.exists() and json.loads(receipt.read_text()).get('inputs') != inputs:
        raise RuntimeError('已有运行环境属于其他依赖版本；请使用新的 --state-dir，旧环境不覆盖。')
    expected = dict(versions, bitsandbytes=CORE['bitsandbytes'])
    installed = json.loads(run([uv, 'pip', 'list', '--python', gpu / 'bin/python', '--format', 'json'], env, capture=True))
    actual = {p['name'].lower().replace('_', '-'): p['version'] for p in installed}
    if actual != expected:
        if receipt.exists():
            raise RuntimeError('已完成的推理环境发生变化；保留现场，请选择新的 --state-dir 重新安装。')
        run([uv, 'pip', 'sync', '--python', gpu / 'bin/python', '--require-hashes', '--index-url', index, frozen], env)
        run([uv, 'pip', 'install', '--python', gpu / 'bin/python', '--no-deps', '--index-url', index,
             'bitsandbytes==' + CORE['bitsandbytes']], env)
    run([uv, 'pip', 'install', '--python', web / 'bin/python', '--index-url', index,
         '-r', ROOT / 'assistant_app/requirements.txt'], env)
    run([uv, 'pip', 'install', '--python', downloader / 'bin/python', '--index-url', index,
         'modelscope==1.40.2', 'modelscope-hub==0.6.1'], env)
    for folder in (gpu, web, downloader):
        run([uv, 'pip', 'check', '--python', folder / 'bin/python'], env)
    installed = json.loads(run([uv, 'pip', 'list', '--python', gpu / 'bin/python', '--format', 'json'], env, capture=True))
    actual = {p['name'].lower().replace('_', '-'): p['version'] for p in installed}
    if actual != expected:
        raise RuntimeError('完整推理环境与当前平台的冻结依赖分支不一致')
    code = ("import torch,importlib.metadata,json; assert torch.cuda.is_available();"
            "a=torch.ones((64,64),device='cuda',dtype=torch.bfloat16); b=a@a; torch.cuda.synchronize();"
            "assert float(b.mean())==64; print(json.dumps({'gpu':torch.cuda.get_device_name(0),"
            "'bf16_matmul':'passed','versions':{n:importlib.metadata.version(n) for n in " + repr(list(CORE)) + "}}))")
    gpu_env = dict(env, CUDA_VISIBLE_DEVICES=args.gpu)
    proof = json.loads(run([gpu / 'bin/python', '-c', code], gpu_env, capture=True))
    if proof['versions'] != CORE or digest(lock_path) != lock_sha:
        raise RuntimeError('GPU版本或原锁核验失败')
    write_json(receipt, dict(proof, inputs=inputs))
    for name in MODELS:
        spec = json.loads((ROOT / 'models' / (name + '.manifest.json')).read_text())
        present = all((args.model_root / name / f['Path']).is_file() and
                      (args.model_root / name / f['Path']).stat().st_size == f['Size'] for f in spec['files'])
        run([downloader / 'bin/python', ROOT / 'day1/0-download-model/1-download.py',
             '--model', name, '--model-root', args.model_root, *(['--verify-only'] if present else [])], env)
    launch = [web / 'bin/python', ROOT / 'scripts/run_finetuned_service.py',
              '--model-root', args.model_root, '--runtime-dir', args.runtime_dir,
              '--inference-python', gpu / 'bin/python', '--web-python', web / 'bin/python',
              '--gpu', args.gpu, '--text-memory', str(args.text_memory), '--vision-memory', str(args.vision_memory),
              '--context', str(args.context), '--web-port', str(args.web_port)]
    write_json(state / 'launch-command.json', {'argv': [str(x) for x in launch], 'cwd': str(ROOT)})
    if args.prepare_only:
        run(launch + ['--prepare-only'], env)
        if not (args.runtime_dir / 'jobs/knowledge').exists():
            run([web / 'bin/python', ROOT / 'assistant_app/scripts/restore_knowledge_release.py',
                 '--bundle-dir', ROOT / 'knowledge/preloaded-1100', '--output', args.runtime_dir / 'jobs/knowledge'], env)
        print('环境、基座与交付产物已准备；尚未启动服务。再次运行本命令去掉 --prepare-only。', flush=True)
        return
    print('准备完成，开始真实LoRA生成检查；通过后才启动网页。Ctrl+C停止本次服务。', flush=True)
    os.execve(web / 'bin/python', [str(x) for x in launch], env)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    data = Path('/root/autodl-tmp') if Path('/root/autodl-tmp').is_dir() else ROOT
    parser.add_argument('--state-dir', type=Path, default=data / '.cosmetics-install')
    parser.add_argument('--model-root', type=Path, default=data / 'models')
    parser.add_argument('--runtime-dir', type=Path, default=ROOT / '.runtime-finetuned')
    parser.add_argument('--wheel-dir', type=Path)
    parser.add_argument('--mirror', choices=tuple(SOURCES), default='aliyun')
    parser.add_argument('--check', action='store_true', help='只检测环境，不安装或启动')
    parser.add_argument('--prepare-only', action='store_true')
    parser.add_argument('--no-system-packages', action='store_true')
    parser.add_argument('--gpu', default='0')
    parser.add_argument('--text-memory', type=float, default=.55)
    parser.add_argument('--vision-memory', type=float, default=.35)
    parser.add_argument('--context', type=int, default=8192)
    parser.add_argument('--web-port', type=int, default=5001)
    args = parser.parse_args()
    if not (0 < args.text_memory <= .9 and 0 < args.vision_memory <= .9
            and args.text_memory + args.vision_memory <= .900001 and 256 <= args.context <= 8192):
        parser.error('显存比例须为正且合计≤0.9；上下文须256—8192')
    for name in ('state_dir', 'model_root', 'runtime_dir'):
        setattr(args, name, getattr(args, name).expanduser().resolve())
    args.wheel_dir = (args.wheel_dir or args.state_dir / 'wheels').expanduser().resolve()
    report = preflight(args)
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    if report['issues']:
        raise SystemExit('检测未通过，请按客户MD修正基础环境；未执行安装。')
    if args.check:
        return
    args.state_dir.mkdir(parents=True, exist_ok=True)
    with (args.state_dir / 'setup.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        install(args)


if __name__ == '__main__':
    main()
