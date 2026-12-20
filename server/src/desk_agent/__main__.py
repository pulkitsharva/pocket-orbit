"""Localhost by default; LAN requires explicit address, subnet, and token."""
import ipaddress
import os
import sys
import uvicorn

if __name__ == "__main__":
    host = os.getenv("DESK_AGENT_HOST", "127.0.0.1")
    try:
        address = ipaddress.ip_address(host)
        if not address.is_loopback:
            network = ipaddress.ip_network(os.environ["DESK_AGENT_LAN_NETWORK"], strict=False)
            token = os.environ["DESK_AGENT_LAN_TOKEN"]
            if address.is_unspecified or address not in network or len(token) < 32:
                raise ValueError("LAN host must be a specific address in the allowed network and token must have at least 32 characters")
    except (ValueError, KeyError) as exc:
        sys.exit(f"Server not started: LAN mode requires a valid host, network and token: {exc}")
    uvicorn.run("desk_agent.main:app", host=host, port=int(os.getenv("DESK_AGENT_PORT", "8000")), proxy_headers=False)
