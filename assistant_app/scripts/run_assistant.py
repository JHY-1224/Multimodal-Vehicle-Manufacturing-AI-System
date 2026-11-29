"""Foreground launcher; one API process, an owned SQLite and process receipt."""
import argparse
from contextlib import ExitStack
import errno
import json
import logging
import os
from pathlib import Path
import secrets
import socket
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def bind_listener(stack, host, port):
    listener = stack.enter_context(socket.socket())
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        listener.bind((host, port))
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            raise SystemExit(f'地址 {host}:{port} 已被占用；未停止任何已有进程') from None
        raise SystemExit(f'无法监听 {host}:{port}（系统错误码 {exc.errno}），请核对本机 IP 和执行权限') from None
    return listener


def main():
    p = argparse.ArgumentParser()
    config = p.add_mutually_exclusive_group()
    config.add_argument('--env-file', type=Path)
    config.add_argument('--aliyun-env', type=Path, help='只读复用现有百炼模型连接')
    args = p.parse_args()
    from assistant_app.backend.nev_connection import ALIYUN_SOURCE, LOCAL_BROWSER_IP, aliyun_settings
    from assistant_app.backend.settings import Settings
    aliyun_source = args.aliyun_env
    if args.env_file is None and aliyun_source is None and ALIYUN_SOURCE.is_file():
        aliyun_source = Path(ALIYUN_SOURCE.read_text(encoding='utf-8').strip())
    if aliyun_source is not None:
        try:
            local_ip = LOCAL_BROWSER_IP.read_text(encoding='utf-8').strip() if LOCAL_BROWSER_IP.is_file() else ''
            s = aliyun_settings(aliyun_source, local_browser_ip=local_ip or None)
        except ValueError as exc:
            p.error(str(exc))
    else:
        env_file = args.env_file or ROOT / 'assistant_app' / '.env'
        if not env_file.is_file():
            p.error('请提供独立配置 --env-file，或用 --aliyun-env 指定现有百炼连接配置')
        s = Settings(_env_file=env_file, industry_policy='automotive')
    logger = logging.getLogger('coating_assistant')
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    with ExitStack() as stack:
        listener = bind_listener(stack, s.host, s.port)
        sockets = None
        if s.local_browser_ip is not None:
            sockets = [listener, bind_listener(stack, str(s.local_browser_ip), s.port)]
        else:
            listener.close()
        serve(s, sockets)


def serve(s, sockets):
    import psutil
    import uvicorn
    from assistant_app.backend.app import create_app

    s.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    nonce = secrets.token_hex(16)
    os.environ['COATING_ASSISTANT_PROCESS_NONCE'] = nonce
    receipt = s.data_dir / 'process.json'
    # This file only identifies this launcher; the application lock prevents a second executor.
    state = {'pid': os.getpid(), 'create_time': psutil.Process().create_time(), 'nonce': nonce,
             'script': str(Path(__file__).resolve()), 'port': s.port}
    receipt.write_text(json.dumps(state))
    os.chmod(receipt, 0o600)
    address = s.local_browser_origin or f'http://{s.host}:{s.port}'
    print(f'助手网页：{address}；模型服务独立运行。', flush=True)
    if s.knowledge_enabled:
        print(f'知识库后台：{address}/knowledge；'+('当前使用已有账户配置。' if s.knowledge_auth_required else '免费开源版，免登录直接使用。'), flush=True)
    try:
        app = create_app(s)
        if sockets is None:
            uvicorn.run(app, host=s.host, port=s.port, workers=1, access_log=False, log_level='warning')
        else:
            # Treat the network peer as authoritative when admitting this Mac at its own IP.
            config = uvicorn.Config(app, access_log=False, log_level='warning', proxy_headers=False)
            server = uvicorn.Server(config)
            server.run(sockets=sockets)
            if not server.started:
                raise SystemExit('助手未能启动，请查看启动日志')
    finally:
        if receipt.exists() and json.loads(receipt.read_text()).get('nonce') == nonce:
            receipt.unlink()


if __name__ == '__main__':
    main()
