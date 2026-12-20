# Pocket Orbit v1.0.0

Initial public prototype release. The version number is a project milestone, not a claim of production readiness.

## Included

- Mac FastAPI backend using Ollama for local language-model inference, local MLX Whisper transcription, and macOS speech synthesis.
- ESP32-S3 touchscreen firmware for the Waveshare ESP32-S3-Touch-LCD-1.85C-BOX Rev 2, with voice capture/playback, clock, weather view, volume controls and saved connection settings.
- Source for automatic voice sending, multi-turn conversations, local memory, scoped personal-file reading, Apple Notes, Calendar/Reminders, allowed Mac app launching and Apple Music now-playing/seek support.
- Backend tests, Arduino build instructions, device UI design notes and an experimental OpenCode adapter.

## Validation and limitations

- The backend test suite passes 82 tests locally; these include mocked integrations and do not establish end-to-end hardware functionality.
- Firmware compiles for the target with ESP32 Arduino core 3.2.0 and LVGL 9.3.0. The full feature set in this source release has not been verified on the device; previously flashed firmware can differ.
- Calendar/Reminders permissions and live behavior, personal file boundaries, automatic memory inference, automatic speech detection, the volume blur and Apple Music view/seek require further real-device testing.
- Network transport to the device is unencrypted HTTP. Saved Wi-Fi passwords and access tokens are not encrypted on the prototype device. Use only on a trusted network with non-sensitive data. Router/firewall and secure transport work remain open.
- OTA firmware updates, a Mac companion app, Gmail and broader distribution onboarding are not included.
- No real user tokens, runtime state, private logs or audio recordings belong in the repository.
