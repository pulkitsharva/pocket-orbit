"""Local transcription of raw 16 kHz mono signed 16-bit PCM."""
import os
import numpy as np

MODEL = os.getenv("DESK_AGENT_STT_MODEL", "mlx-community/whisper-tiny")
SAMPLE_RATE = 16000
MAX_AUDIO_BYTES = SAMPLE_RATE * 2 * 10
MIN_AUDIO_BYTES = SAMPLE_RATE // 2  # 250 ms of 16-bit mono


class SpeechError(Exception):
    def __init__(self, code: str, message: str, status: int = 422):
        self.code, self.message, self.status = code, message, status


def transcribe_pcm(pcm: bytes) -> str:
    if len(pcm) < MIN_AUDIO_BYTES or len(pcm) > MAX_AUDIO_BYTES or len(pcm) % 2:
        raise SpeechError("invalid_audio", "Audio must be 0.25–10 seconds of 16 kHz mono PCM.")
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    if float(np.max(np.abs(samples))) < 0.002:
        raise SpeechError("no_speech", "No audible speech was detected. Please try again.")
    try:
        import mlx_whisper
        result = mlx_whisper.transcribe(samples, path_or_hf_repo=MODEL, verbose=None)
    except Exception as exc:
        raise SpeechError("transcription_failed", "Local transcription failed. Check that the speech model is available.", 503) from exc
    text = str(result.get("text", "")).strip()
    if not text:
        raise SpeechError("no_speech", "No speech was recognized. Please try again.")
    return text
