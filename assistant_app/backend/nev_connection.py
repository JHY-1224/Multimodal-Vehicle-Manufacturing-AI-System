"""Use the owner's existing DashScope connection in a separate local assistant."""
from pathlib import Path

from dotenv import dotenv_values
from pydantic import ValidationError

from .settings import APP_ROOT, ROOT, Settings


RUN_DIR = ROOT / '.runtime' / 'assistant'
ALIYUN_SOURCE = ROOT / '.runtime' / 'aliyun-source.txt'
LOCAL_BROWSER_IP = ROOT / '.runtime' / 'local-browser-ip.txt'
PORT = 5302
DASHSCOPE = 'https://dashscope.aliyuncs.com/compatible-mode/v1'
DASHSCOPE_EMBEDDINGS = 'https://dashscope.aliyuncs.com/api/v1/services/embeddings/multimodal-embedding/multimodal-embedding'
KNOWLEDGE_OPTIONS = (
    'allow_cloud', 'daily_calls', 'max_parts', 'concurrency', 'vision_profile',
    'vision_max_output_tokens', 'vision_stream_responses', 'embedding_model',
    'embedding_dimensions', 'embedding_daily_calls', 'embedding_text_parts',
    'embedding_image_pages', 'embedding_include_regions',
)


class IsolatedSettings(Settings):
    @classmethod
    def settings_customise_sources(cls, settings_cls, init_settings, env_settings, dotenv_settings, file_secret_settings):
        return (init_settings,)


def aliyun_settings(source: Path, *, local_browser_ip: str | None = None):
    if not source.is_file():
        raise ValueError('未找到原有百炼连接配置文件')
    if RUN_DIR.resolve() != RUN_DIR:
        raise ValueError('整车助手的运行目录必须位于当前项目，且不得是符号链接')
    original = dotenv_values(source, interpolate=False)
    model_values = {}
    for role in ('text', 'vision'):
        prefix = f'ASSISTANT_{role.upper()}_'
        endpoint = original.get(prefix + 'MODEL_BASE_URL', '') or ''
        alias = original.get(prefix + 'SERVED_MODEL')
        key = original.get(prefix + 'API_KEY')
        if endpoint.rstrip('/') != DASHSCOPE or not alias or not key:
            raise ValueError(f'百炼 {role} 配置需包含获准的固定端点、模型名和访问凭据')
        model_values.update({f'{role}_model_base_url': DASHSCOPE, f'{role}_served_model': alias,
                             f'{role}_api_key': key, f'{role}_mode': 'approved_cloud'})
    knowledge = {}
    for option in KNOWLEDGE_OPTIONS:
        name = 'knowledge_' + option
        if value := original.get('ASSISTANT_' + name.upper()):
            knowledge[name] = value
    embedding_url = original.get('ASSISTANT_KNOWLEDGE_EMBEDDING_URL') or DASHSCOPE_EMBEDDINGS
    if knowledge.get('knowledge_embedding_model'):
        if embedding_url.rstrip('/') != DASHSCOPE_EMBEDDINGS:
            raise ValueError('复用百炼知识库时，向量服务必须使用百炼固定端点')
        knowledge['knowledge_embedding_url'] = DASHSCOPE_EMBEDDINGS
        knowledge['knowledge_embedding_api_key'] = original.get('ASSISTANT_KNOWLEDGE_EMBEDDING_API_KEY') or ''
    try:
        return IsolatedSettings(
            industry_policy='automotive', data_dir=RUN_DIR, host='127.0.0.1', port=PORT,
            local_browser_ip=local_browser_ip,
            public_origin=f'http://127.0.0.1:{PORT}', model_hosts='127.0.0.1,localhost,::1,dashscope.aliyuncs.com',
            model_profiles_dir=APP_ROOT / 'configs' / 'nev-model-profiles', **model_values, **knowledge,
        )
    except ValidationError as exc:
        fields = ', '.join('.'.join(map(str, item['loc'])) or '整体配置' for item in exc.errors(include_input=False))
        raise ValueError(f'复用的百炼连接或知识库配置无效（{fields}）') from None
