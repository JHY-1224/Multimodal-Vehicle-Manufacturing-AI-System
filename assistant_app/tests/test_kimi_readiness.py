import asyncio
import json

import httpx

from assistant_app.backend.model_clients import ModelClients
from assistant_app.backend.manufacturing_guidance import guidance
from assistant_app.backend.settings import Settings


def test_kimi_cloud_health_uses_one_cached_real_route_for_text_and_vision():
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={"model": "kimi-k3.1-pro", "choices": [{"finish_reason": "stop"}]})

    async def run():
        settings = Settings(text_mode="approved_cloud", vision_mode="approved_cloud",
                            text_served_model="kimi-k3.1-pro", vision_served_model="kimi-k3.1-pro",
                            vision_model_base_url="http://127.0.0.1:5101/v1")
        clients = ModelClients(settings)
        await clients.http.aclose()
        clients.http = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        try:
            assert await asyncio.gather(clients.available("text"), clients.available("vision")) == [True, True]
        finally:
            await clients.close()

    asyncio.run(run())
    assert len(requests) == 1
    assert requests[0].url.path == "/v1/chat/completions"
    assert json.loads(requests[0].content)["max_tokens"] == 8


def test_thermal_guidance_separates_liquid_receiver_and_suction_separator():
    receiver = dict(guidance("汽车空调制冷剂回路的贮液器承担什么作用？"))
    assert "储存液态制冷剂" in receiver["refrigerant_receiver"]
    assert "稳定供液" in receiver["refrigerant_receiver"]
    assert "低压气液分离器" in receiver["refrigerant_receiver"]
    assert "refrigerant_receiver" not in dict(guidance("冷却水泵的作用是什么？"))
    assert "入口温度" in dict(guidance("把冷得更快写成验收要求"))["cooling_acceptance"]
