from types import SimpleNamespace
import pytest
from desk_agent import main, tools


def test_only_allowlisted_tool_and_valid_arguments():
    assert 'UTC' in tools.execute_tool('get_current_datetime', {}).text
    with pytest.raises(ValueError):
        tools.execute_tool('run_shell', {'command': 'anything'})
    with pytest.raises(ValueError):
        tools.execute_tool('get_current_datetime', {'unexpected': True})


@pytest.mark.anyio
async def test_tool_call_result_is_sent_back_to_model(monkeypatch):
    calls = []
    class FakeClient:
        def __init__(self, **kwargs): pass
        async def chat(self, **kwargs):
            calls.append(list(kwargs['messages']))
            if len(calls) == 1:
                call = SimpleNamespace(function=SimpleNamespace(name='get_current_datetime', arguments={}))
                return SimpleNamespace(message=SimpleNamespace(tool_calls=[call], content=''))
            return SimpleNamespace(message=SimpleNamespace(tool_calls=[], content='It is noon.'))
    monkeypatch.setattr(main, 'ENABLE_TOOLS', True)
    monkeypatch.setattr(main, 'AsyncClient', FakeClient)
    monkeypatch.setattr(tools, 'execute_tool', lambda name, args: 'Today at noon')
    assert await main.ask_model('What time is it?') == 'It is noon.'
    assert calls[1][-1] == {'role': 'tool', 'tool_name': 'get_current_datetime', 'content': 'Today at noon'}


@pytest.fixture
def anyio_backend():
    return 'asyncio'
