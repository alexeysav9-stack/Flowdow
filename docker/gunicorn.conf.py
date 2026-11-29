"""Gunicorn production configuration for Flowdow."""

import multiprocessing
import os

bind = f"0.0.0.0:{os.getenv('PORT', '8000')}"

_default_workers = min(max(multiprocessing.cpu_count() * 2 + 1, 2), 4)
workers = int(os.getenv("GUNICORN_WORKERS", str(_default_workers)))
threads = int(os.getenv("GUNICORN_THREADS", "2"))
worker_class = "gthread"
worker_tmp_dir = "/dev/shm" if os.path.isdir("/dev/shm") else "/tmp"

timeout = int(os.getenv("GUNICORN_TIMEOUT", "120"))
graceful_timeout = 30
keepalive = 5

max_requests = int(os.getenv("GUNICORN_MAX_REQUESTS", "1000"))
max_requests_jitter = 100

accesslog = "-"
errorlog = "-"
loglevel = os.getenv("GUNICORN_LOG_LEVEL", "info").lower()
# Omit query strings (?...) from access logs so no URL parameters are persisted
access_log_format = '%(h)s - "%(m)s %(U)s %(H)s" %(s)s %(b)s %(D)sµs'
capture_output = True
