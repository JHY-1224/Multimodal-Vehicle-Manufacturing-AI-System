import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from assistant_app.backend.settings import Settings
from assistant_app.backend.nev_connection import ALIYUN_SOURCE, PORT, RUN_DIR, IsolatedSettings
import psutil


def owned_process(settings):
    receipt = settings.data_dir / 'process.json'
    if not receipt.exists():
        return None
    state = json.loads(receipt.read_text())
    try:
        process = psutil.Process(state['pid'])
        command_paths = [str((Path(process.cwd()) / arg).resolve()) for arg in process.cmdline() if not arg.startswith('-')]
        if (abs(process.create_time() - state['create_time']) > .01
                or state['script'] not in command_paths
                or Path(state['script']).resolve() != Path(__file__).with_name('run_assistant.py').resolve()):
            return None
        return process
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return None


def settings_from_args():
    p = argparse.ArgumentParser()
    config = p.add_mutually_exclusive_group()
    config.add_argument('--env-file', type=Path)
    config.add_argument('--nev-local', action='store_true')
    args = p.parse_args()
    if args.nev_local or (args.env_file is None and ALIYUN_SOURCE.is_file()):
        return IsolatedSettings(data_dir=RUN_DIR, port=PORT)
    return Settings(_env_file=args.env_file or Path(__file__).resolve().parents[1] / '.env')


if __name__ == '__main__':
    settings = settings_from_args()
    process = owned_process(settings)
    print(json.dumps({'running': process is not None, 'pid': process.pid if process else None,
                      'port': settings.port}, ensure_ascii=False))
