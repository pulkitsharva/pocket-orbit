# Setup and development

## Mac server

1. Install Python 3.10 or later, [uv](https://docs.astral.sh/uv/getting-started/installation/), and [Ollama](https://ollama.com/). The speech stack and Mac integrations are designed for Apple Silicon macOS.
2. Start Ollama and install an available model, e.g. `ollama pull gemma4:12b`.
3. From the repository root:

   ```sh
   cd server
   uv sync
   export DESK_AGENT_MODEL=gemma4:12b
   uv run python -m desk_agent
   ```

4. In another terminal run `curl http://127.0.0.1:8000/health`. Run `uv run pytest -q` from `server/` for the test suite.

The initial Whisper model may be downloaded on the first voice request. Model and application compatibility varies. The default source model is `gemma4:12b-mlx`; use `DESK_AGENT_MODEL` when that alias isn't installed locally.

## Experimental LAN setup

Only use a trusted network. The server intentionally rejects LAN binding without a specific host address, a matching allowed subnet and a token of at least 32 characters. It is still **unencrypted HTTP**, and the device's saved credentials are not encrypted. Router forwarding and firewall rules are external to the application.

1. Determine the Mac's active Wi-Fi IPv4 address and trusted network CIDR. The Waveshare and Mac must be able to reach one another; 2.4 GHz and 5 GHz can communicate if the network does not isolate clients.
2. In the server terminal, set `DESK_AGENT_HOST` to the Mac IP and `DESK_AGENT_LAN_NETWORK` to the trusted network. Choose a token privately, for example:

   ```sh
   export DESK_AGENT_LAN_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
   ```

   Do not put real tokens in source, commands saved to shell history, screenshots, logs or public issues. Keep the token available privately for device setup. Select a port with `DESK_AGENT_PORT` if needed.
3. Start the server with `uv run python -m desk_agent`. LAN requests require `Authorization: Bearer <token>`.
4. Connect the device over USB serial and provide its Wi-Fi name/password, Mac IP, server port and token at the prompts. The device stores them in unencrypted flash. Serial monitors may echo input; use a private terminal and do not share its output.

Optional personal integrations are disabled by default or require explicit configuration. Review the code and data permissions before enabling `DESK_AGENT_ENABLE_TOOLS`, `DESK_AGENT_ENABLE_AGENDA`, `DESK_AGENT_ENABLE_MEMORY`, `DESK_AGENT_AUTO_MEMORY`, `DESK_AGENT_ENABLE_MUSIC`, `DESK_AGENT_FILES_ROOT` or `DESK_AGENT_ALLOWED_MAC_APPS`. Automatic memory inference is heuristic and can save incorrect or sensitive information. Recognized speech is only written to diagnostic logs when `DESK_AGENT_LOG_TRANSCRIPTS=1`.

## Firmware build

Install [Arduino CLI](https://arduino.github.io/arduino-cli/) and the Espressif core and LVGL dependency:

```sh
arduino-cli core update-index --additional-urls https://espressif.github.io/arduino-esp32/package_esp32_index.json
arduino-cli core install esp32:esp32@3.2.0 --additional-urls https://espressif.github.io/arduino-esp32/package_esp32_index.json
arduino-cli lib install 'lvgl@9.3.0'
```

From the repository root:

```sh
arduino-cli compile \
  --fqbn 'esp32:esp32:esp32s3:FlashSize=16M,PartitionScheme=app3M_fat9M_16MB,PSRAM=opi,USBMode=default,CDCOnBoot=cdc' \
  --build-property 'compiler.cpp.extra_flags=-DLV_CONF_INCLUDE_SIMPLE' \
  firmware/desk_assistant
```

To upload, connect the device, hold BOOT, press and release RESET, then release BOOT. Use `arduino-cli board list` to identify the upload port, and run:

```sh
arduino-cli upload -p <PORT> \
  --fqbn 'esp32:esp32:esp32s3:FlashSize=16M,PartitionScheme=app3M_fat9M_16MB,PSRAM=opi,USBMode=default,CDCOnBoot=cdc' \
  firmware/desk_assistant
```

Replace `<PORT>` with the actual port. A regular upload normally retains NVS settings; a full flash erase can remove them. The source may contain features not yet verified on real hardware. OTA updates are not currently supported.

## Layout and source notices

The display/touch driver code was adapted from [Waveshare's ESP32-S3-Touch-LCD-1.85C examples](https://github.com/waveshareteam/ESP32-S3-Touch-LCD-1.85C). The existing source notices and [Waveshare Apache 2.0 license](WAVESHARE-APACHE-2.0.txt) are preserved. Codec files retain their Espressif SPDX headers. LVGL is installed separately and carries its own license.
