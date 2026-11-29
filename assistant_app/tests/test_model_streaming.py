import asyncio
import json

import httpx
import pytest

from assistant_app.backend.model_clients import ModelClients, ModelError
from assistant_app.backend.settings import Settings


def event(content=None, finish=None, **delta):
    return {'model':'test-vision','choices':[{'index':0,'delta':{'content':content,**delta},'finish_reason':finish}]}

def sse(events, done=True):
    result=b''.join(b'data: '+json.dumps(row,ensure_ascii=False).encode()+b'\n\n' for row in events)
    return result+(b'data: [DONE]\n\n' if done else b'')

class Bytes(httpx.AsyncByteStream):
    def __init__(self, raw):self.raw=raw
    async def __aiter__(self):
        step=7 if len(self.raw)<10000 else 4096
        for i in range(0,len(self.raw),step):yield self.raw[i:i+step]

async def call(raw, *, kind='vision', expected=None):
    s=Settings(vision_stream_responses=True,vision_served_model='test-vision',text_served_model='test-text')
    model=ModelClients(s);await model.http.aclose();seen=[]
    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200,headers={'Content-Type':'text/event-stream; charset=utf-8'},stream=Bytes(raw))
    model.http=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        if expected:
            with pytest.raises(ModelError) as error:await model.call(kind,[{'role':'user','content':'JSON'}],True)
            assert error.value.code==expected
            return error.value,seen
        return await model.call(kind,[{'role':'user','content':'JSON'}],True),seen
    finally:await model.close()


def test_stream_assembles_utf8_and_usage_only_after_complete_stop():
    raw=sse([event('{"可见":'),event('"瓶子"}',finish='stop'),
        {'model':'test-vision','choices':[],'usage':{'prompt_tokens':10,'completion_tokens':8,'total_tokens':18}}])
    (answer,info),sent=asyncio.run(call(raw))
    assert json.loads(answer)=={'可见':'瓶子'} and info['streamed'] is True
    assert info['usage']=={'prompt_tokens':10,'completion_tokens':8,'total_tokens':18}
    assert sent[0]['stream'] is True and sent[0]['stream_options']=={'include_usage':True}
    assert sent[0]['response_format']=={'type':'json_object'}


@pytest.mark.parametrize('events,done',[
    ([event('{}',finish='stop')],False),
    ([event('{}')],True),
])
def test_truncated_stream_never_accepts_even_valid_json(events,done):
    error,_=asyncio.run(call(sse(events,done),expected='model_incomplete'))
    assert error.http_status==200


@pytest.mark.parametrize('row',[
    event('{}',finish='length'),event('{}',finish='tool_calls',tool_calls=[{'id':'test'}]),
    event('{}',finish='stop',function_call={'name':'forbidden'}),
])
def test_nonstop_or_tools_are_never_adopted(row):
    error,_=asyncio.run(call(sse([row]),expected='model_incomplete'))
    assert error.finish_reason in ('length','tool_calls','stop')


def test_stream_checks_identity_on_usage_chunk_too():
    asyncio.run(call(sse([event('{}',finish='stop'),{'model':'wrong','choices':[],'usage':{}}]),
                     expected='model_identity_mismatch'))


def test_stream_rejects_reasoning():
    asyncio.run(call(sse([event('{}',finish='stop',reasoning_content='private reasoning')]),
                     expected='model_reasoning_exposed'))


@pytest.mark.parametrize('raw',[
    sse([event('{}',finish='stop')])+b'data: {}\n\n',
    b'data: not-json\n\n',sse([[]]),
    sse([event('{}',finish='stop'),event('extra')]),
])
def test_malformed_stream_rejected(raw):
    asyncio.run(call(raw,expected='model_response_invalid'))


def test_stream_accumulated_output_is_bounded():
    raw=sse([event('x'*140000),event('y'*140000,finish='stop')])
    asyncio.run(call(raw,expected='model_response_large'))


def test_stream_wire_overhead_is_bounded_even_for_comments():
    asyncio.run(call((b':'+b'x'*1000+b'\n\n')*8400,expected='model_response_large'))


def test_chat_text_does_not_enable_vision_streaming():
    async def run():
        s=Settings(vision_stream_responses=True,text_served_model='test-text');model=ModelClients(s);await model.http.aclose();sent=[]
        def handler(request):
            sent.append(json.loads(request.content))
            return httpx.Response(200,json={'model':'test-text','choices':[{'message':{'content':'OK'},'finish_reason':'stop'}]})
        model.http=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            assert (await model.call('text',[{'role':'user','content':'test'}]))[0]=='OK'
            assert sent[0]['stream'] is False and 'stream_options' not in sent[0]
        finally:await model.close()
    asyncio.run(run())


@pytest.mark.parametrize('mode,kind,thinking', [
    (True, 'text', True),
    (True, 'vision', False),
    (False, 'text', False),
])
def test_local_thinking_is_text_only_and_returns_the_final_answer(mode, kind, thinking):
    async def run():
        settings = Settings(local_text_thinking=mode, text_served_model='example', vision_served_model='example')
        client = ModelClients(settings)
        await client.http.aclose()

        def answer(request):
            payload = json.loads(request.content)
            assert payload['chat_template_kwargs']['enable_thinking'] is thinking
            return httpx.Response(200, json={'model':'example','choices':[{
                'message':{'reasoning':'hidden','content':'final'},'finish_reason':'stop'}]})

        client.http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
        try:
            final, _ = await client.call(kind, [{'role':'user','content':'question'}])
            assert final == 'final'
        finally:
            await client.close()
    asyncio.run(run())


def test_stream_heartbeats_cannot_exceed_overall_deadline():
    class Heartbeats(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(100):
                await asyncio.sleep(.05);yield b': keepalive\n\n'
    async def run():
        model=ModelClients(Settings(vision_stream_responses=True,model_timeout=1));await model.http.aclose()
        model.http=httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(200,
            headers={'Content-Type':'text/event-stream'},stream=Heartbeats())))
        try:
            with pytest.raises(ModelError) as error:await model.call('vision',[])
            assert error.value.code=='model_unavailable' and error.value.transport_type=='TimeoutError'
        finally:await model.close()
    asyncio.run(run())
