"""Generate 16 kHz mono PCM locally using macOS speech tools."""
import re
import os
import numpy as np
import subprocess
import tempfile
import wave
from pathlib import Path

MAX_TEXT_LENGTH = 1000
MAX_AUDIO_BYTES = 16000 * 2 * 60
# Software gain can be tuned without reflashing the device.
SPEECH_GAIN = float(os.getenv("DESK_AGENT_TTS_GAIN", "0.5"))


class SpeechOutputError(Exception):
    pass


def synthesize(text: str) -> bytes:
    # Markdown remains unchanged on screen; don't pronounce formatting marks.
    spoken = re.sub(r'[*_`#]', '', text).strip()
    if not spoken or len(spoken) > MAX_TEXT_LENGTH:
        raise SpeechOutputError('The answer is too long or empty for speech.')
    try:
        with tempfile.TemporaryDirectory(prefix='desk-agent-tts-') as directory:
            source = Path(directory) / 'speech.aiff'
            output = Path(directory) / 'speech.wav'
            subprocess.run(['/usr/bin/say', '-o', str(source), '--', spoken], check=True, timeout=30, capture_output=True)
            subprocess.run(['/usr/bin/afconvert', '-f', 'WAVE', '-d', 'LEI16@16000', '-c', '1', str(source), str(output)], check=True, timeout=30, capture_output=True)
            with wave.open(str(output), 'rb') as wav:
                if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getcomptype()) != (1, 2, 16000, 'NONE'):
                    raise SpeechOutputError('Speech output had an unsupported audio format.')
                if wav.getnframes() * 2 > MAX_AUDIO_BYTES:
                    raise SpeechOutputError('Speech output is too long.')
                pcm = wav.readframes(wav.getnframes())
                if not pcm:
                    raise SpeechOutputError('Speech output was empty.')
                if not 0.0 <= SPEECH_GAIN <= 1.0:
                    raise SpeechOutputError('Speech gain must be between 0 and 1.')
                samples = np.frombuffer(pcm, dtype='<i2').astype(np.float32)
                return (samples * SPEECH_GAIN).astype('<i2').tobytes()
    except (OSError, subprocess.SubprocessError, wave.Error) as exc:
        raise SpeechOutputError('Speech generation failed.') from exc
