import asyncio
import json

import httpx

from assistant_app.backend.model_clients import ModelClients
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
