"""One server-owned policy bundle for every current and future model route.

The legacy constants reproduce the frozen cosmetics evaluation. Live
application calls select the bundle through the shared industry setting.
"""
import hashlib
from pathlib import Path

from .prompts import injection_signals

PROMPT_VERSION = 'industrial-assistant-v6'
_DIRECTORY = Path(__file__).resolve().parents[1] / 'configs/policies'


def _read(name, expected):
    value = (_DIRECTORY / name).read_text(encoding='utf-8')
    if hashlib.sha256(value.encode()).hexdigest() != expected:
        raise ValueError('Shared policy content differs from its registered version: ' + name)
    return value


SYSTEM = _read('shared-text-v6.txt', '564ea9c74eb89b93989eb3514eb76aab8d948a5f7f7d7eb8bed8a1c53f81c553')
VISION = _read('shared-vision-v3.txt', 'b08b40ceb10ad470381b5589b5f54f91e3eaf646930decd6e6585eadc9f7c9d5')
NEV_SYSTEM = _read('nev-text-v5.txt', 'aee285bd7799cfb1bd7bc4f54f46a473aed831ceb807797207a4809a4f0d898b')
NEV_VISION = _read('nev-vision-v4.txt', 'e2f6095fa26c18a19338bea57a59ab641b5f9a77fccb7be8fa6aa2a33cc67c2a')


def prompts(industry='legacy'):
    return (NEV_SYSTEM, NEV_VISION) if industry == 'automotive' else (SYSTEM, VISION)


def policy_metadata(industry='legacy'):
    system, vision = prompts(industry)
    return {'version': 'nev-assistant-v5' if industry == 'automotive' else PROMPT_VERSION,
            'text_sha256': hashlib.sha256(system.encode()).hexdigest(),
            'vision_sha256': hashlib.sha256(vision.encode()).hexdigest(),
            'shared_across_model_routes': True,
            'signals_are_security_guarantee': False}
