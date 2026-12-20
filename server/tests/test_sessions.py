import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from desk_agent import main, speech


@pytest.fixture
def anyio_backend():
    return 'asyncio'


def test_session_history_is_trimmed_to_limit_and_scoped(monkeypatch):
    main._sessions.clear()
    calls = []

    async def fake_model(text, history=None):
        calls.append((text, list(history or [])))
        return 'reply to ' + text

    monkeypatch.setattr(main, 'ask_model', fake_model)

    async def run():
        for i in range(main.SESSION_MAX_TURNS + 3):
            await main.session_answer(f'question {i}', 'device-a')
        await main.session_answer('other', 'device-b')
        return list(main._sessions['device-a'][1])

    history = asyncio.run(run())
    assert len(history) == 2 * main.SESSION_MAX_TURNS
    assert history[0]['role'] == 'user' and history[-1]['role'] == 'assistant'
    assert calls[-1][1] == []
    with pytest.raises(main.ProviderError) as error:
        asyncio.run(main.session_answer('hi', 'bad id!'))
    assert error.value.code == 'invalid_session'


def test_sessions_expire_and_evict_oldest(monkeypatch):
    main._sessions.clear()

    async def fake_model(text, history=None):
        return 'ok'

    monkeypatch.setattr(main, 'ask_model', fake_model)

    async def run():
        main._sessions['expired'] = (time.monotonic() - main.SESSION_TTL_SECONDS - 1, [
            {'role': 'user', 'content': 'old'}, {'role': 'assistant', 'content': 'old'}])
        await main.session_answer('hello', 'fresh')
        assert 'expired' not in main._sessions
        main._sessions.clear()
        for i in range(main.SESSION_MAX_COUNT):
            main._sessions[f'old-{i}'] = (time.monotonic() - 1000 + i, [])
        await main.session_answer('newest', 'new-device')
        assert len(main._sessions) == main.SESSION_MAX_COUNT
        assert 'new-device' in main._sessions
        assert 'old-0' not in main._sessions

    asyncio.run(run())


def test_sessions_are_serialized(monkeypatch):
    main._sessions.clear()
    active = 0
    peak = 0

    async def fake_model(text, history=None):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return 'ok'

    monkeypatch.setattr(main, 'ask_model', fake_model)

    async def run():
        await asyncio.gather(
            main.session_answer('first', 'device-1'),
            main.session_answer('second', 'device-2'),
            main.session_answer('third', 'device-3'),
        )

    asyncio.run(run())
    assert peak == 1


def test_voice_endpoint_passes_session_header(monkeypatch):
    seen = []
    monkeypatch.setattr(speech, 'transcribe_pcm', lambda pcm: 'hello there')

    async def fake_session_answer(message, session_id):
        seen.append((message, session_id))
        return 'general kenobi'

    monkeypatch.setattr(main, 'session_answer', fake_session_answer)
    pcm = b'\x01\x00' * 8000
    with TestClient(main.app) as client:
        response = client.post('/v1/assistant/voice', content=pcm,
                               headers={'content-type': 'application/octet-stream', 'X-Desk-Session': 'abc-123'})
    assert response.status_code == 200
    assert seen == [('hello there', 'abc-123')]
    assert response.json()['answer'] == 'general kenobi'


def test_auto_memory_inference_does_not_block_answer_or_hold_session_lock(monkeypatch):
    main._sessions.clear()
    monkeypatch.setattr(main, 'ENABLE_MEMORY', True)
    monkeypatch.setattr(main, 'AUTO_MEMORY', True)
    calls = []

    async def fake_model(text, history=None):
        calls.append(text)
        return 'sure'

    monkeypatch.setattr(main, 'ask_model', fake_model)
    started = asyncio.Event()
    release = asyncio.Event()
    inferred = []

    async def fake_infer(user_messages):
        inferred.append(list(user_messages))
        started.set()
        await release.wait()

    monkeypatch.setattr(main, 'infer_preferences', fake_infer)

    async def run():
        assert await main.session_answer('I prefer tea', 'device-1') == 'sure'
        await asyncio.wait_for(started.wait(), 1)
        # While the background inference is still waiting, another session can be served.
        assert await main.session_answer('What time is it?', 'device-2') == 'sure'
        release.set()
        await asyncio.gather(*list(main._inference_tasks))
        return inferred

    result = asyncio.run(run())
    assert result[0] == ['I prefer tea']
    assert len(main._sessions) == 2
