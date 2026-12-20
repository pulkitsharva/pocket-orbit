# Pocket Orbit server

The FastAPI server, local speech pipeline, Ollama integration, optional Mac tools and tests live here. Follow the [project setup guide](../docs/setup.md) and read the [security and privacy notes](../README.md#security-and-privacy) before enabling LAN access or personal tools.

```sh
uv sync
export DESK_AGENT_MODEL=gemma4:12b
uv run python -m desk_agent
```

Run `uv run pytest -q` for the backend suite. The default bind address is localhost; LAN mode requires an explicitly configured host, subnet and bearer token and still uses unencrypted HTTP.
