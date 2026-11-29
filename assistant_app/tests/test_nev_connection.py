import pytest

from assistant_app.backend.nev_connection import DASHSCOPE, DASHSCOPE_EMBEDDINGS, PORT, RUN_DIR, aliyun_settings


def source_file(folder, options=()):
    path = folder / 'reference.env'
    values = [
        f'ASSISTANT_{role}_{name}={value}'
        for role, model in (('TEXT', 'qwen4-max'), ('VISION', 'qwen3-vl-plus'))
        for name, value in (
            ('MODEL_BASE_URL', DASHSCOPE), ('SERVED_MODEL', model), ('API_KEY', 'unit-test-credential')
        )
    ]
    path.write_text('\n'.join([*values, *options]), encoding='utf-8')
    return path


def test_reuse_only_dashscope_knowledge_settings_in_automotive_runtime(tmp_path):
    path = source_file(tmp_path, (
        'ASSISTANT_KNOWLEDGE_ALLOW_CLOUD=true',
        'ASSISTANT_KNOWLEDGE_EMBEDDING_MODEL=qwen3-vl-embedding',
        'ASSISTANT_KNOWLEDGE_EMBEDDING_API_KEY=embedding-test-credential',
        'ASSISTANT_KNOWLEDGE_EMBEDDING_TEXT_PARTS=256',
        'ASSISTANT_KNOWLEDGE_EMBEDDING_IMAGE_PAGES=128',
        'ASSISTANT_KNOWLEDGE_EMBEDDING_INCLUDE_REGIONS=true',
        'ASSISTANT_KNOWLEDGE_MAX_PARTS=128',
        'ASSISTANT_KNOWLEDGE_VISION_MAX_OUTPUT_TOKENS=8192',
        'ASSISTANT_KNOWLEDGE_VISION_STREAM_RESPONSES=true',
        'ASSISTANT_KNOWLEDGE_AUTH_REQUIRED=true',
        'ASSISTANT_DATA_DIR=/other/project',
        'ASSISTANT_PORT=5002',
    ))
    settings = aliyun_settings(path)
    assert settings.knowledge_allow_cloud
    assert settings.knowledge_embedding_model == 'qwen3-vl-embedding'
    assert settings.knowledge_embedding_url == DASHSCOPE_EMBEDDINGS
    assert settings.knowledge_embedding_api_key.get_secret_value() == 'embedding-test-credential'
    assert (settings.knowledge_embedding_text_parts, settings.knowledge_embedding_image_pages) == (256, 128)
    assert settings.knowledge_embedding_include_regions
    assert settings.knowledge_max_parts == 128
    assert settings.knowledge_vision_max_output_tokens == 8192
    assert settings.knowledge_vision_stream_responses
    assert not settings.knowledge_auth_required
    assert (settings.industry_policy, settings.port, settings.data_dir) == ('automotive', PORT, RUN_DIR)


def test_cloud_permission_still_defaults_off_and_respects_explicit_false(tmp_path):
    assert not aliyun_settings(source_file(tmp_path)).knowledge_allow_cloud
    configured = aliyun_settings(source_file(tmp_path, (
        'ASSISTANT_KNOWLEDGE_ALLOW_CLOUD=false',
        'ASSISTANT_KNOWLEDGE_EMBEDDING_MODEL=qwen3-vl-embedding',
    )))
    assert not configured.knowledge_allow_cloud


def test_foreign_embedding_endpoint_is_rejected_without_printing_credentials(tmp_path):
    path = source_file(tmp_path, (
        'ASSISTANT_KNOWLEDGE_ALLOW_CLOUD=true',
        'ASSISTANT_KNOWLEDGE_EMBEDDING_MODEL=qwen3-vl-embedding',
        'ASSISTANT_KNOWLEDGE_EMBEDDING_API_KEY=embedding-test-credential',
        f'ASSISTANT_KNOWLEDGE_EMBEDDING_URL={DASHSCOPE_EMBEDDINGS.replace("dashscope.aliyuncs.com", "example.org")}',
    ))
    with pytest.raises(ValueError, match='百炼固定端点') as exc:
        aliyun_settings(path)
    assert 'test-credential' not in str(exc.value)
