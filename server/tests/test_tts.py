from fastapi.testclient import TestClient
from desk_agent import main, tts


def test_speech_endpoint_returns_pcm(monkeypatch):
    monkeypatch.setattr(tts, 'synthesize', lambda text: b'\x01\x00\x02\x00')
    with TestClient(main.app) as client:
        response = client.post('/v1/assistant/speech', json={'message': 'Hello'})
    assert response.status_code == 200
    assert response.content == b'\x01\x00\x02\x00'
    assert response.headers['x-audio-format'] == 'pcm-s16le; rate=16000; channels=1'
    assert response.headers['cache-control'] == 'no-store'


def test_speech_failure_does_not_return_audio(monkeypatch):
    def fail(text):
        raise tts.SpeechOutputError('Speech generation failed.')
    monkeypatch.setattr(tts, 'synthesize', fail)
    with TestClient(main.app) as client:
        response = client.post('/v1/assistant/speech', json={'message': 'Hello'})
    assert response.status_code == 422
    assert response.json()['error']['code'] == 'speech_output_failed'
