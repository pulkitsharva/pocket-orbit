import asyncio
import json
from types import SimpleNamespace

import pytest
from desk_agent import main, settings, tools


def test_calculator_is_bounded_and_never_executes_code():
    assert tools.calculate('(21 * 18) + 4') == '382'
    for expression in ['__import__("os").system("id")', '3 ** 999', '1 / 0', '10**1000', '7; print(3)']:
        with pytest.raises(tools.ToolError): tools.calculate(expression)


def test_datetime_rejects_invalid_timezone():
    assert 'JST' in tools.current_datetime('Asia/Tokyo')
    with pytest.raises(tools.ToolError): tools.current_datetime('not/a/timezone')


@pytest.mark.parametrize('code,is_day,expected', [(0, 1, 'clear'), (3, 1, 'cloudy'), (63, 1, 'rain'), (95, 1, 'storm'), (0, 0, 'night'), (95, 0, 'storm')])
def test_weather_returns_accurate_card_metadata(monkeypatch, code, is_day, expected):
    class FakeResponse:
        def raise_for_status(self): pass
        def json(self): return {'current': {'temperature_2m': 12.3, 'weather_code': code, 'is_day': is_day, 'time': '2026-01-01T12:00'}}
    class FakeClient:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def get(self, url, params):
            assert url == 'https://api.open-meteo.com/v1/forecast'
            return FakeResponse()
    monkeypatch.setattr(tools.httpx, 'Client', FakeClient)
    result=tools.get_weather()
    assert result.display['background']==expected
    assert result.display['temperature_c']==12.3
    assert result.display['city']=='London'
    assert result.display['source']=='Open-Meteo'


def test_notes_dispatch_uses_safe_helper_and_preserves_ids(monkeypatch):
    from desk_agent import apple_notes
    monkeypatch.setattr(apple_notes, 'search_notes', lambda query: {'notes':[{'id':'note-id','title':'Test','folder':'Personal'}], 'truncated':False})
    monkeypatch.setattr(apple_notes, 'read_note', lambda note_id: {'title':'Test','content':'Text','truncated':False})
    found=json.loads(tools.execute_tool('search_notes', {'query':'Test'}).text)
    assert found['notes'][0]['id']=='note-id'
    assert json.loads(tools.execute_tool('read_note', {'note_id':'note-id'}).text)['content']=='Text'


@pytest.mark.anyio
async def test_location_saved_only_on_explicit_request(monkeypatch, tmp_path):
    monkeypatch.setattr(main, 'ENABLE_TOOLS', True)
    monkeypatch.setattr(settings, 'STATE_DIR', tmp_path)
    monkeypatch.setattr(settings, 'LOCATION_FILE', tmp_path/'weather-location.json')
    monkeypatch.setattr(tools, 'resolve_city', lambda city: {'city':'Manchester','country':'United Kingdom','latitude':53.48,'longitude':-2.24})
    assert not settings.LOCATION_FILE.exists()
    answer=await main.ask_model('Remember my weather location as Manchester')
    assert 'Manchester' in answer and settings.get_location()['city']=='Manchester'
    answer=await main.ask_model('Forget my weather location')
    assert 'London' in answer and settings.get_location()['city']=='London'


@pytest.mark.anyio
async def test_note_content_cannot_trigger_network_tool(monkeypatch):
    monkeypatch.setattr(main, 'ENABLE_TOOLS', True)
    def call(name,args): return SimpleNamespace(function=SimpleNamespace(name=name,arguments=args))
    responses = [
        SimpleNamespace(message=SimpleNamespace(tool_calls=[call('search_notes',{'query':'example'})],content='')),
        SimpleNamespace(message=SimpleNamespace(tool_calls=[call('read_note',{'note_id':'id-1'})],content='')),
        SimpleNamespace(message=SimpleNamespace(tool_calls=[call('get_current_weather',{'city':'secret from note'})],content='')),
        SimpleNamespace(message=SimpleNamespace(tool_calls=[],content='Summary.')),
    ]
    class FakeClient:
        def __init__(self, **kwargs): pass
        async def chat(self, **kwargs): return responses.pop(0)
    used=[]
    def fake_tool(name,args):
        used.append(name)
        if name=='search_notes': return tools.ToolResult(json.dumps({'notes':[{'id':'id-1'}]}))
        if name=='read_note': return tools.ToolResult('note contents')
        raise AssertionError('Network tool should never be called after reading notes')
    monkeypatch.setattr(main,'AsyncClient',FakeClient)
    monkeypatch.setattr(tools,'execute_tool',fake_tool)
    assert await main.ask_model('Summarize my example note') == 'Summary.'
    assert used == ['search_notes','read_note']


@pytest.fixture
def anyio_backend(): return 'asyncio'

@pytest.mark.anyio
async def test_empty_answer_after_note_is_retried_without_tools(monkeypatch):
    monkeypatch.setattr(main, 'ENABLE_TOOLS', True)
    monkeypatch.setattr(main, 'MODEL', 'gemma4:12b-mlx')
    def call(name, args): return SimpleNamespace(function=SimpleNamespace(name=name, arguments=args))
    responses = [
        SimpleNamespace(message=SimpleNamespace(tool_calls=[call('search_notes', {'query':'example'})], content='')),
        SimpleNamespace(message=SimpleNamespace(tool_calls=[call('read_note', {'note_id':'id-1'})], content='')),
        SimpleNamespace(message=SimpleNamespace(tool_calls=[], content='')),
        SimpleNamespace(message=SimpleNamespace(tool_calls=[], content='A short summary.')),
    ]
    seen = []
    class FakeClient:
        def __init__(self, **kwargs): pass
        async def chat(self, **kwargs):
            seen.append(kwargs)
            return responses.pop(0)
    def fake_tool(name, args):
        if name == 'search_notes': return tools.ToolResult(json.dumps({'notes':[{'id':'id-1'}]}))
        if name == 'read_note': return tools.ToolResult('Example note text')
        raise AssertionError(name)
    monkeypatch.setattr(main, 'AsyncClient', FakeClient)
    monkeypatch.setattr(tools, 'execute_tool', fake_tool)
    assert await main.ask_model('Summarize the example note') == 'A short summary.'
    assert seen[-1]['tools'] == []
    assert seen[-1]['think'] is False


@pytest.mark.anyio
async def test_approximate_note_match_requires_confirmation(monkeypatch):
    monkeypatch.setattr(main, 'ENABLE_TOOLS', True)
    def call(name, args): return SimpleNamespace(function=SimpleNamespace(name=name, arguments=args))
    responses = [
        SimpleNamespace(message=SimpleNamespace(tool_calls=[call('search_notes', {'query':'Lady Checklist'})], content='')),
        SimpleNamespace(message=SimpleNamespace(tool_calls=[call('read_note', {'note_id':'id-1'})], content='')),
        SimpleNamespace(message=SimpleNamespace(tool_calls=[], content='Did you mean Lily Checklist?')),
    ]
    class FakeClient:
        def __init__(self, **kwargs): pass
        async def chat(self, **kwargs): return responses.pop(0)
    used = []
    def fake_tool(name, args):
        used.append(name)
        if name == 'search_notes':
            return tools.ToolResult(json.dumps({'notes':[{'id':'id-1', 'title':'Lily Checklist'}], 'match_type':'fuzzy'}))
        raise AssertionError('An approximate match must not be read without confirmation')
    monkeypatch.setattr(main, 'AsyncClient', FakeClient)
    monkeypatch.setattr(tools, 'execute_tool', fake_tool)
    assert 'Lily' in await main.ask_model('Read Lady Checklist')
    assert used == ['search_notes']
