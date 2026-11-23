"""Gunicorn for the api and bff images (blueprint decision D26).

Gunicorn manages the processes (restarts a dead worker, graceful reloads on SIGHUP, a clean
drain on SIGTERM); each worker is one asyncio process run by `uvicorn_worker.UvicornWorker`.
Local development on Windows keeps `connect-api` / `connect-bff`, which run uvicorn directly.
"""

import os

bind = f"0.0.0.0:{os.environ.get('CONNECT_HTTP_PORT', '8080')}"
workers = int(os.environ.get("CONNECT_HTTP_WORKERS", "2"))
worker_class = "uvicorn_worker.UvicornWorker"
# Kubernetes sends SIGTERM and waits terminationGracePeriodSeconds (30 s): finish in time.
graceful_timeout = 25
timeout = 60
keepalive = 5
# Recycle workers now and then so a slow leak cannot grow without bound.
max_requests = 5000
max_requests_jitter = 500
accesslog = None  # structlog in the app logs requests
errorlog = "-"
worker_tmp_dir = "/dev/shm"
forwarded_allow_ips = "*"  # behind the ingress; the app trusts X-Forwarded-* from it only
