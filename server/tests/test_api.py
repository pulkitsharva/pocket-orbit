from fastapi.testclient import TestClient
from desk_agent import main


def test_text_request_uses_provider(monkeypatch):
    async def fake_provider(message):
        assert message == "Hello"
        return "Hi!"
    monkeypatch.setattr(main, "ask_model", fake_provider)
    with TestClient(main.app) as client:
        response = client.post("/v1/assistant/text", json={"message": "Hello"})
    assert response.status_code == 200
    assert response.json()["answer"] == "Hi!"
    assert response.json()["request_id"]


def test_blank_request_rejected():
    with TestClient(main.app) as client:
        assert client.post("/v1/assistant/text", json={"message": "  "}).status_code == 422


def test_provider_error_returns_safe_message(monkeypatch):
    async def fake_provider(message):
        raise main.ProviderError("model_unavailable", "The local model service is unavailable.")
    monkeypatch.setattr(main, "ask_model", fake_provider)
    with TestClient(main.app) as client:
        response = client.post("/v1/assistant/text", json={"message": "Hello"})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "model_unavailable"


def test_lan_access_requires_token_and_subnet(monkeypatch):
    monkeypatch.setattr(main, "LAN_TOKEN", "test-secret")
    monkeypatch.setattr(main, "LAN_NETWORK", "192.168.1.0/24")
    import asyncio
    import httpx

    async def exercise(peer, token):
        transport = httpx.ASGITransport(app=main.app, client=(peer, 1234))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health", headers={"Authorization": token, "X-Forwarded-For": "192.168.1.5"})
            return response.status_code

    assert asyncio.run(exercise("192.168.1.5", "Bearer test-secret")) == 200
    assert asyncio.run(exercise("192.168.1.5", "Bearer wrong")) == 403
    assert asyncio.run(exercise("203.0.113.8", "Bearer test-secret")) == 403


def test_device_time_has_current_epoch_and_offset():
    import time
    with TestClient(main.app) as client:
        response = client.get('/v1/device/time')
    assert response.status_code == 200
    data = response.json()
    assert abs(data['epoch'] - time.time()) < 5
    assert -86400 < data['utc_offset_seconds'] < 86400
    assert isinstance(data['timezone'], str)
