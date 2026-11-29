"""Container healthcheck script probing Django /health/ without external binaries."""

import json
import os
import sys
import urllib.error
import urllib.request


def main() -> int:
    port = os.getenv("PORT", "8000").strip() or "8000"
    allowed_hosts = [
        host.strip() for host in os.getenv("ALLOWED_HOSTS", "localhost").split(",") if host.strip()
    ]
    probe_host = allowed_hosts[0] if allowed_hosts else "localhost"
    url = f"http://127.0.0.1:{port}/health/"
    request = urllib.request.Request(url, headers={"Host": probe_host})

    try:
        with urllib.request.urlopen(request, timeout=4) as response:
            if response.status != 200:
                return 1
            payload = json.loads(response.read().decode("utf-8"))
            return 0 if payload.get("status") == "healthy" else 1
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return 1


if __name__ == "__main__":
    sys.exit(main())
