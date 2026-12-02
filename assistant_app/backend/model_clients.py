import asyncio
import json
import time

import httpx


class ModelError(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message
        super().__init__(message)


class ModelClients:
    def __init__(self, settings):
        self.settings = settings
        cloud=settings.text_mode=='approved_cloud' or settings.vision_mode=='approved_cloud'
        limits=httpx.Limits(max_connections=8,max_keepalive_connections=0 if cloud else 8)
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(settings.model_timeout, connect=30 if cloud else 5),
                                      follow_redirects=False, trust_env=False,
                                      transport=httpx.AsyncHTTPTransport(retries=2 if cloud else 0,limits=limits,trust_env=False,
                                          proxy=settings.model_cloud_proxy if cloud and settings.model_cloud_proxy else None))
        self._kimi_ready = {}
        self._kimi_ready_lock = asyncio.Lock()

    def config(self, kind):
        s = self.settings
        return ((s.text_model_base_url, s.text_served_model, s.text_api_key) if kind == 'text'
                else (s.vision_model_base_url, s.vision_served_model, s.vision_api_key))

    async def close(self):
        await self.http.aclose()

    async def stream_result(self, response, model):
        # Assemble complete SSE events before using the existing strict output
        # validation. A partial stream is never a successful model response.
        if response.headers.get('content-type','').split(';')[0].strip()!='text/event-stream':
            raise ModelError('model_response_invalid','模型流式响应格式无效')
        buffer=bytearray();event=[];parts=[];size=0;wire=0;done=False
        finish=None;usage=None;tools=False
        def consume(data):
            nonlocal done,finish,usage,tools,size
            if not data:return
            if done:raise ValueError('event after stream terminator')
            if data==b'[DONE]':done=True;return
            chunk=json.loads(data)
            if chunk.get('model')!=model:
                raise ModelError('model_identity_mismatch','模型响应身份与配置不一致')
            choices=chunk['choices']
            if not isinstance(choices,list) or len(choices)>1:raise ValueError('invalid choices')
            if chunk.get('usage') is not None:usage=chunk['usage']
            if not choices:return
            choice=choices[0]
            if type(choice.get('index')) is not int or choice['index']!=0 or finish is not None:
                raise ValueError('invalid choice order')
            delta=choice['delta']
            if not isinstance(delta,dict):raise ValueError('invalid delta')
            if delta.get('reasoning_content'):
                raise ModelError('model_reasoning_exposed','模型返回了不适合展示的内部推理，请检查模板配置')
            tools=tools or bool(delta.get('tool_calls') or delta.get('function_call'))
            value=delta.get('content')
            if value is not None:
                if not isinstance(value,str):raise ValueError('invalid content')
                size+=len(value.encode('utf-8'))
                if size>256*1024:raise ModelError('model_response_large','模型响应超过安全上限')
                parts.append(value)
            if choice.get('finish_reason') is not None:finish=choice['finish_reason']
        async for block in response.aiter_bytes():
            wire+=len(block)
            if wire>8*1024*1024:raise ModelError('model_response_large','模型响应超过安全上限')
            buffer.extend(block)
            while b'\n' in buffer:
                line,_,rest=buffer.partition(b'\n');buffer=bytearray(rest);line=line.rstrip(b'\r')
                if not line:
                    consume(b'\n'.join(event));event=[]
                elif line.startswith(b'data:'):event.append(line[5:].lstrip(b' '))
                elif not line.startswith(b':'):raise ValueError('invalid SSE line')
            if len(buffer)+sum(map(len,event))>256*1024:
                raise ModelError('model_response_large','模型响应超过安全上限')
        if buffer:
            line=bytes(buffer).rstrip(b'\r')
            if line.startswith(b'data:'):event.append(line[5:].lstrip(b' '))
            elif not line.startswith(b':'):raise ValueError('invalid SSE tail')
        consume(b'\n'.join(event))
        if not done or finish is None:
            error=ModelError('model_incomplete','模型流式输出未完整结束；未采用部分内容')
            error.finish_reason='missing_stream_terminator' if not done else 'missing_finish_reason'
            error.has_unsupported_tool_calls=tools;error.http_status=200
            raise error
        return {'model':model,'usage':usage,'choices':[{'finish_reason':finish,
            'message':{'content':''.join(parts),'tool_calls':[{}] if tools else None}}]}

    async def response_result(self,url,payload,headers,streaming,model):
        async with self.http.stream('POST',url.rstrip('/')+'/chat/completions',json=payload,headers=headers) as response:
            if response.status_code!=200:
                error=ModelError('model_http_error','模型服务暂不可用，请检查受控推理端点')
                error.http_status=response.status_code
                raise error
            if streaming:return await self.stream_result(response,model)
            raw=bytearray()
            async for chunk in response.aiter_bytes():
                raw.extend(chunk)
                if len(raw)>256*1024:raise ModelError('model_response_large','模型响应超过安全上限')
            return json.loads(raw)

    async def call(self, kind, messages, json_mode=False):
        url, model, key = self.config(kind)
        cloud = (self.settings.text_mode == 'approved_cloud' if kind == 'text'
                 else self.settings.vision_mode == 'approved_cloud')
        payload = {'model': model, 'messages': messages, 'temperature': 0,
                   'max_tokens': self.settings.max_output_tokens if kind == 'text' else self.settings.vision_max_output_tokens,
                   'stream': False}
        streaming=kind=='vision' and self.settings.vision_stream_responses
        if streaming:payload.update(stream=True,stream_options={'include_usage':True})
        if cloud:
            payload['enable_thinking'] = False
        else:
            payload['chat_template_kwargs'] = {
                'enable_thinking': kind == 'text' and self.settings.local_text_thinking,
            }
        if json_mode:
            payload['response_format'] = {'type': 'json_object'}
        headers = {'Authorization': 'Bearer ' + key.get_secret_value()} if key.get_secret_value() else {}
        start = time.monotonic()
        try:
            async with asyncio.timeout(self.settings.model_timeout if streaming else None):
                result=await self.response_result(url,payload,headers,streaming,model)
            choice = result['choices'][0]
            message = choice['message']
            text = message.get('content')
            if result.get('model') != model:
                raise ModelError('model_identity_mismatch', '模型响应身份与配置不一致')
            if choice.get('finish_reason') != 'stop' or message.get('tool_calls') or message.get('function_call'):
                error=ModelError('model_incomplete', '模型输出截断或包含不支持的工具请求')
                reason=choice.get('finish_reason')
                error.finish_reason=reason if reason in ('stop','length','tool_calls','function_call','content_filter') else 'unrecognized'
                error.has_unsupported_tool_calls=bool(message.get('tool_calls') or message.get('function_call'))
                error.http_status=200
                raise error
            if not isinstance(text, str) or not text.strip():
                raise ModelError('model_empty', '模型未返回有效内容')
            # Never display internal reasoning, even if accidentally emitted inside content.
            if '<think>' in text or '</think>' in text:
                raise ModelError('model_reasoning_exposed', '模型返回了不适合展示的内部推理，请检查模板配置')
            # Keys never belong in model messages; also prevent accidental echo from
            # a faulty upstream endpoint. Error text must not repeat the secret.
            for secret in (self.settings.gateway_key, self.settings.text_api_key, self.settings.vision_api_key,
                           self.settings.local_text_api_key, self.settings.local_vision_api_key,
                           self.settings.feishu_app_secret, self.settings.feishu_bridge_secret,
                           self.settings.feishu_encrypt_key, self.settings.feishu_verification_token):
                value = secret.get_secret_value()
                if len(value) >= 8 and value in text:
                    raise ModelError('model_secret_exposed', '模型响应包含受保护配置，已阻止展示')
            raw_usage = result.get('usage')
            usage = ({k: raw_usage[k] for k in ('prompt_tokens', 'completion_tokens', 'total_tokens')
                      if type(raw_usage.get(k)) is int and raw_usage[k] >= 0}
                     if isinstance(raw_usage, dict) else None)
            usage = usage or None
            info={'model': model, 'finish_reason': 'stop', 'usage': usage,
                  'elapsed_ms': round((time.monotonic() - start) * 1000)}
            if streaming:info['streamed']=True
            return text.strip(),info
        except (httpx.HTTPError, asyncio.TimeoutError) as exc:
            error=ModelError('model_unavailable', '模型连接失败或超时，请稍后重试')
            error.transport_type=type(exc).__name__
            raise error from None
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise ModelError('model_response_invalid', '模型响应格式无效') from None

    async def available(self, kind):
        url, model, key = self.config(kind)
        headers = {'Authorization': 'Bearer ' + key.get_secret_value()} if key.get_secret_value() else {}
        try:
            cloud=self.settings.text_mode=='approved_cloud' if kind=='text' else self.settings.vision_mode=='approved_cloud'
            if cloud and model == 'kimi-k3.1-pro':
                return await self.kimi_available(url, model, headers)
            response = await self.http.get(url.rstrip('/') + '/models', headers=headers,
                                           timeout=httpx.Timeout(30 if cloud else 10, connect=30 if cloud else 5))
            return response.status_code == 200 and any(x.get('id') == model
                for x in response.json().get('data', []))
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            return False

    async def kimi_available(self, url, model, headers):
        # Some DashScope workspaces can generate with Kimi while /models is unavailable.
        # Verify the actual route with a bounded synthetic request, shared by both roles.
        async with self._kimi_ready_lock:
            key = (url, model, headers.get('Authorization'))
            expires, available = self._kimi_ready.get(key, (0, False))
            if time.monotonic() < expires:
                return available
            payload = {'model': model, 'temperature': 0, 'max_tokens': 8, 'enable_thinking': False,
                       'messages': [{'role': 'user', 'content': '只回复 OK'}]}
            try:
                async with asyncio.timeout(25):
                    response = await self.response_result(url, payload, headers, False, model)
                available = (response.get('model') == model
                             and response['choices'][0]['finish_reason'] == 'stop')
            except (ModelError, httpx.HTTPError, TimeoutError, TypeError, KeyError, ValueError, IndexError):
                available = False
            self._kimi_ready[key] = (time.monotonic() + (900 if available else 30), available)
            return available


def text_artifact_state(settings):
    if settings.text_mode == 'approved_cloud':
        return 'approved_cloud'
    if settings.text_mode == 'base_preview':
        return 'base_preview'
    if settings.text_mode == 'finetuned_lora' and not settings.text_adapter_path:
        return 'text_adapter_missing'
    if settings.text_mode == 'finetuned_merged' and not settings.text_merged_model_path:
        return 'text_merged_missing'
    if not settings.model_verification_file:
        return 'artifact_verification_required'
    try:
        from .model_inventory import verify_receipt
        verify_receipt(settings)
        return settings.text_mode
    except (ValueError, OSError, KeyError, TypeError):
        return 'artifact_verification_invalid'


def vision_as_text(settings):
    """Reuse artifact verification for the independently trained vision component."""
    return settings.model_copy(update={
        'text_mode': settings.vision_mode, 'text_model_path': settings.vision_model_path,
        'text_adapter_path': settings.vision_adapter_path,
        'text_merged_model_path': settings.vision_merged_model_path,
        'model_verification_file': settings.vision_verification_file,
        'text_model_base_url': settings.vision_model_base_url,
        'text_served_model': settings.vision_served_model, 'text_api_key': settings.vision_api_key})


def vision_artifact_state(settings):
    if settings.vision_mode in ('vision_base', 'approved_cloud'):
        return settings.vision_mode
    return text_artifact_state(vision_as_text(settings))
