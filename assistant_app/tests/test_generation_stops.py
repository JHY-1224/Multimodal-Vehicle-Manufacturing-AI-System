import importlib.util
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

path = Path(__file__).resolve().parents[1] / 'scripts/launch_model.py'
spec = importlib.util.spec_from_file_location('model_launch_stops', path)
launch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launch)


def fixture_model(tmp_path, configured=248044, chat=248046):
    (tmp_path/'config.json').write_text(json.dumps({'text_config': {'eos_token_id': configured}}))
    (tmp_path/'tokenizer_config.json').write_text(json.dumps({'eos_token': '<|im_end|>'}))
    (tmp_path/'tokenizer.json').write_text(json.dumps({'added_tokens': [{'id': chat, 'content': '<|im_end|>'}]}))


def test_training_chat_eos_is_not_lost_when_base_stops_only_at_endoftext(tmp_path):
    fixture_model(tmp_path)
    assert launch.generation_stop_ids(tmp_path) == [248044, 248046]
    (tmp_path/'generation_config.json').write_text(json.dumps({'eos_token_id': [248046, 248044]}))
    assert launch.generation_stop_ids(tmp_path) == [248044, 248046]


def test_unresolved_or_invalid_stop_id_refuses_launch(tmp_path):
    fixture_model(tmp_path, configured=True)
    with pytest.raises(ValueError, match='Invalid'):
        launch.generation_stop_ids(tmp_path)
    fixture_model(tmp_path)
    (tmp_path/'tokenizer.json').write_text('{"added_tokens":[]}')
    with pytest.raises(ValueError, match='Cannot establish'):
        launch.generation_stop_ids(tmp_path)


def test_text_and_vision_keep_distinct_tested_runtime_budgets():
    text = launch.runtime_options('text', '', {})
    assert '--enforce-eager' in text and text[text.index('--gdn-prefill-backend')+1]=='triton'
    assert '--mm-processor-kwargs' not in text and '--load-format' not in text
    vision = launch.runtime_options('vision', 'bitsandbytes', {})
    assert vision[vision.index('--load-format')+1]=='bitsandbytes'
    assert json.loads(vision[vision.index('--mm-processor-kwargs')+1])=={
        'min_pixels':262144,'max_pixels':1572864}
    assert '--gdn-prefill-backend' not in vision


def test_unified_qwen35_launcher_keeps_image_inputs_and_uses_one_text_port(tmp_path, monkeypatch):
    fixture_model(tmp_path)
    settings = launch.Settings(text_mode='base_preview', allow_base_preview=True,
                               text_model_path=tmp_path, text_served_model='nev-qwen35-9b')
    connection = MagicMock()
    execute = MagicMock()
    check_inventory = MagicMock()
    monkeypatch.setattr(launch, 'Settings', lambda: settings)
    monkeypatch.setattr(launch.sys, 'argv', ['launch_model.py', 'unified'])
    monkeypatch.setattr(launch.shutil, 'which', lambda _: '/usr/bin/nvidia-smi')
    monkeypatch.setattr(launch.subprocess, 'run', MagicMock())
    monkeypatch.setattr(launch.importlib.metadata, 'version', lambda _: 'test')
    monkeypatch.setattr(launch.socket, 'socket', MagicMock(return_value=connection))
    monkeypatch.setattr(launch, 'inventory', check_inventory)
    monkeypatch.setattr(launch.os, 'execv', execute)
    monkeypatch.setattr(launch.os, 'environ', launch.os.environ.copy())
    monkeypatch.setenv('CUDA_VISIBLE_DEVICES', '0')
    monkeypatch.setenv('ASSISTANT_TEXT_GPU_MEMORY_UTILIZATION', '0.65')
    monkeypatch.setenv('ASSISTANT_TEXT_PORT', '5107')
    monkeypatch.setenv('ASSISTANT_TEXT_QUANTIZATION', 'bitsandbytes')

    launch.main()

    assert check_inventory.call_count == 2
    assert all(args == (tmp_path, 'qwen3_5') for args, _ in check_inventory.call_args_list)
    connection.__enter__.return_value.bind.assert_called_once_with(('127.0.0.1', 5107))
    argv = execute.call_args.args[1]
    assert '--language-model-only' not in argv
    assert '--gdn-prefill-backend' in argv and '--mm-processor-kwargs' in argv
    assert json.loads(argv[argv.index('--limit-mm-per-prompt')+1]) == {'image': 1, 'video': 0}
    assert argv[argv.index('--served-model-name')+1] == 'nev-qwen35-9b'


@pytest.mark.parametrize('env', [
    {'ASSISTANT_VISION_MIN_PIXELS':'1572864','ASSISTANT_VISION_MAX_PIXELS':'262144'},
    {'ASSISTANT_VISION_MAX_PIXELS':'-1'},
    {'ASSISTANT_VISION_MAX_PIXELS':'16778240'},
    {'ASSISTANT_VISION_MIN_PIXELS':'1025'},
])
def test_invalid_pixel_budget_fails_before_launch(env):
    with pytest.raises(ValueError):launch.runtime_options('vision','',env)
