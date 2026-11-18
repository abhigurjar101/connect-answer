"""Container HEALTHCHECK: GET a local probe path, exit 0 on HTTP 2xx.

Used by Docker and Compose only. Kubernetes uses its own httpGet probes.
Usage: python /app/healthcheck.py <port> [path]
"""

import sys
import urllib.error
import urllib.request


def main() -> int:
    port = sys.argv[1] if len(sys.argv) > 1 else "8080"
    path = sys.argv[2] if len(sys.argv) > 2 else "/health/live"
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as response:
            return 0 if 200 <= response.status < 300 else 1
    except (urllib.error.URLError, TimeoutError, OSError):
        return 1


if __name__ == "__main__":
    sys.exit(main())
