# Pocket Orbit

Pocket Orbit is an experimental, local-first voice assistant built around a Waveshare ESP32-S3 touchscreen and a Mac. The device handles touch, microphone, speaker and display; the Mac runs a FastAPI service, local speech recognition, Ollama model inference and local speech synthesis.

**Status:** v1.0.0 is an initial prototype, not a production-ready or fully hardware-validated release. See [release notes](RELEASE_NOTES.md) for tested and pending work. A Mac and the assistant server must remain reachable while the device is in use; adding a battery does not make the Mac-hosted model run on the device.

## Features

- Voice questions with on-device recording, local transcription and spoken replies.
- Clock, weather, conversation history, speaker volume controls and a proposed Apple Music now-playing view.
- Optional tools for time, calculations, weather, Apple Notes, local files, Calendar and Reminders, selected Mac apps and user-controlled memory.
- Saved Wi-Fi and server settings on the device, so a full setup need not be repeated after every ordinary power cycle.

Not every feature has been verified end-to-end on hardware. The released source can be ahead of firmware already flashed onto a device. Apple services and music integration require macOS permissions; their availability depends on the user's setup.

## Security and privacy

The default server binds to localhost. The optional LAN mode uses a bearer token and subnet restriction, but **transport is plain HTTP**. Devices on the network may observe the token, audio, transcripts, personal data and responses. A subnet restriction does not prove internet isolation. Use a trusted network and non-sensitive data until secure transport and router/firewall settings are reviewed.

The prototype saves Wi-Fi passwords and the server token in device flash **without encryption**; someone with physical access may be able to extract them. Logs can contain recognized speech when optional transcript debugging is enabled. Never commit tokens, OAuth credentials, user content, local state, recordings or debug logs. Review the user's authorization before enabling personal integrations.

## Quick start on macOS

Requirements: Apple Silicon Mac, Python 3.10+, [uv](https://docs.astral.sh/uv/), [Ollama](https://ollama.com/), and a locally available model. The firmware build additionally needs Arduino CLI, ESP32 Arduino core 3.2.0 and LVGL 9.3.0. See [setup](docs/setup.md) for full commands and the device connection flow.

```sh
cd server
uv sync
ollama pull gemma4:12b
export DESK_AGENT_MODEL=gemma4:12b
uv run python -m desk_agent
```

In another terminal:

```sh
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/v1/assistant/text \
  -H 'Content-Type: application/json' \
  -d '{"message":"What is the capital of France?"}'
```

The default source configuration uses `gemma4:12b-mlx`, a local model alias that may not exist on another machine. Set `DESK_AGENT_MODEL` to a model actually installed in Ollama. The first speech transcription can download a Whisper model. Ollama must be running. Basic responses use no paid model API; weather and model downloads use the network.

## Repository

- `server/`: assistant API, Mac integrations and tests.
- `firmware/desk_assistant/`: Waveshare Rev 2 Arduino firmware and device drivers.
- `docs/`: setup, approved device concept, and third-party license information.
- `orchestration/`: experimental local coding-agent adapter; optional and not part of the product runtime.

## Development

```sh
cd server
uv sync
uv run pytest -q
```

See [setup](docs/setup.md) for the firmware build and upload commands. Inspect and test changes before flashing hardware. OTA updates are not implemented.

## Third-party code

The firmware includes Waveshare device driver code and Espressif codec sources; preserve their notices. The Waveshare examples license is included in [docs/WAVESHARE-APACHE-2.0.txt](docs/WAVESHARE-APACHE-2.0.txt). LVGL is a separately installed dependency. No project-wide license is declared in this initial version; consult the included third-party notices before redistribution.
