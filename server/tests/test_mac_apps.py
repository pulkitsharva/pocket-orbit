import asyncio
from types import SimpleNamespace

import pytest

from desk_agent import mac_apps, main


def test_open_only_explicitly_allowed_app(monkeypatch):
    calls = []
    monkeypatch.setattr(mac_apps.subprocess, 'run', lambda args, **kwargs: calls.append(args) or SimpleNamespace(returncode=0))
    assert mac_apps.open_app('Safari', {'safari'}) == 'Opened Safari on your Mac.'
    assert calls == [['/usr/bin/open', '-b', 'com.apple.Safari']]
    with pytest.raises(ValueError):
        mac_apps.open_app('Terminal', {'terminal'})
    with pytest.raises(ValueError):
        mac_apps.open_app('Music', {'safari'})
    assert len(calls) == 1


def test_open_app_failure_is_reported(monkeypatch):
    monkeypatch.setattr(mac_apps.subprocess, 'run', lambda *args, **kwargs: SimpleNamespace(returncode=1))
    with pytest.raises(ValueError):
        mac_apps.open_app('notes', {'notes'})


@pytest.mark.parametrize('phrase', [
    'Open Safari.',
    'open safari on my Mac',
    'Can you please open the Music app?',
    'launch Calendar on my MacBook',
    'Could you open reminders',
])
def test_allowed_app_phrases_are_handled_without_model(monkeypatch, phrase):
    calls = []
    monkeypatch.setattr(main, 'ALLOWED_MAC_APPS', {'safari', 'music', 'calendar', 'reminders'})
    monkeypatch.setattr(mac_apps, 'open_app', lambda name, allowed: calls.append(name) or f'Opened {name}.')
    monkeypatch.setattr(main, 'AsyncClient', lambda **kwargs: (_ for _ in ()).throw(AssertionError('model should not be called')))
    assert asyncio.run(main.ask_model(phrase)).startswith('Opened ')
    assert len(calls) == 1


def test_unlisted_app_does_not_trigger_open(monkeypatch):
    called = []
    monkeypatch.setattr(main, 'ALLOWED_MAC_APPS', {'safari'})
    monkeypatch.setattr(mac_apps, 'open_app', lambda *args: called.append(args))
    monkeypatch.setattr(main, 'ENABLE_TOOLS', False)
    class FakeClient:
        def __init__(self, **kwargs): pass
        async def chat(self, **kwargs):
            return SimpleNamespace(message=SimpleNamespace(content='I cannot open Terminal.', thinking='', tool_calls=[]), done_reason='stop', eval_count=1)
    monkeypatch.setattr(main, 'AsyncClient', FakeClient)
    assert 'cannot' in asyncio.run(main.ask_model('Open Terminal'))
    assert called == []
