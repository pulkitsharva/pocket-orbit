import numpy as np
from fastapi.testclient import TestClient
from desk_agent import main, speech


def test_voice_end_to_end_with_fake_providers(monkeypatch):
    monkeypatch.setattr(speech, "transcribe_pcm", lambda pcm: "What is Python?")
    async def fake_model(text):
        assert text == "What is Python?"
        return "A programming language."
    monkeypatch.setattr(main, "ask_model", fake_model)
    pcm = (np.ones(8000, dtype="<i2") * 500).tobytes()
    with TestClient(main.app) as client:
        response = client.post("/v1/assistant/voice", content=pcm, headers={"content-type": "application/octet-stream"})
    assert response.status_code == 200
    assert response.json()["transcript"] == "What is Python?"
    assert response.json()["answer"] == "A programming language."


def test_voice_rejects_invalid_audio_and_silence():
    with TestClient(main.app) as client:
        assert client.post("/v1/assistant/voice", content=b"123", headers={"content-type": "text/plain"}).status_code == 415
        assert client.post("/v1/assistant/voice", content=b"\0" * (speech.MAX_AUDIO_BYTES + 2), headers={"content-type": "application/octet-stream"}).status_code == 413
        response = client.post("/v1/assistant/voice", content=b"\0" * 16000, headers={"content-type": "application/octet-stream"})
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "no_speech"


def test_transcript_logging_is_opt_in(monkeypatch, caplog):
    import logging
    monkeypatch.setattr(speech, 'transcribe_pcm', lambda pcm: 'private example phrase')
    async def fake_model(text): return 'ok'
    monkeypatch.setattr(main, 'ask_model', fake_model)
    caplog.set_level(logging.INFO, logger='uvicorn.error.desk_agent')
    pcm = b'\x01\x00' * 8000
    with TestClient(main.app) as client:
        monkeypatch.setattr(main, 'LOG_TRANSCRIPTS', False)
        assert client.post('/v1/assistant/voice', content=pcm, headers={'content-type':'application/octet-stream'}).status_code == 200
        assert 'private example phrase' not in caplog.text
        caplog.clear()
        monkeypatch.setattr(main, 'LOG_TRANSCRIPTS', True)
        assert client.post('/v1/assistant/voice', content=pcm, headers={'content-type':'application/octet-stream'}).status_code == 200
        assert 'private example phrase' in caplog.text


def test_sessions_remember_reset_and_isolate(monkeypatch):
    import asyncio
    main._sessions.clear()
    calls = []
    async def fake_model(text, history=None):
        calls.append((text, list(history or [])))
        return 'answer to ' + text
    monkeypatch.setattr(main, 'ask_model', fake_model)
    async def run():
        await main.session_answer('first', 'device_a')
        await main.session_answer('follow up', 'device_a')
        await main.session_answer('other device', 'device_b')
        assert await main.session_answer('start a new conversation', 'device_a') == 'Started a new conversation.'
        await main.session_answer('after reset', 'device_a')
    asyncio.run(run())
    assert calls[1][1] == [{'role':'user', 'content':'first'}, {'role':'assistant', 'content':'answer to first'}]
    assert calls[2][1] == []
    assert calls[3][1] == []


def test_session_limit_and_invalid_id(monkeypatch):
    import asyncio
    import pytest
    main._sessions.clear()
    async def fake_model(text, history=None): return 'ok'
    monkeypatch.setattr(main, 'ask_model', fake_model)
    async def run():
        for i in range(9): await main.session_answer(str(i), 'device')
        assert len(main._sessions['device'][1]) == 2 * main.SESSION_MAX_TURNS
        with pytest.raises(main.ProviderError): await main.session_answer('hi', 'invalid session')
    asyncio.run(run())
