"""One independent renewal thread per process, including time queued for a worker."""

import logging
import os
import threading
from itertools import batched

from django.conf import settings
from django.db import connections

from apps.generation.lease_services import Lease, duration, recover_expired, renew

logger = logging.getLogger(__name__)


class Heartbeat:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._leases: dict[str, Lease] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def watch(self, lease: Lease) -> None:
        with self._lock:
            self._leases[lease.owner] = lease
            if self._thread is None:
                self._stop = threading.Event()
                self._thread = threading.Thread(
                    target=self._run, args=(self._stop,), name="flowdow-heartbeat", daemon=True
                )
                try:
                    self._thread.start()
                except RuntimeError:
                    self._thread = None
                    self._leases.pop(lease.owner)
                    raise

    def forget(self, lease: Lease) -> None:
        with self._lock:
            if self._leases.get(lease.owner) != lease:
                return
            self._leases.pop(lease.owner)
            if self._leases or not self._thread:
                return
            self._stop.set()
            thread, self._thread = self._thread, None
        thread.join()

    def _run(self, stop: threading.Event) -> None:
        interval = min(
            max(0.02, settings.FLOWDOW_GENERATION_HEARTBEAT_SECONDS), duration().total_seconds() / 3
        )
        delay = interval
        while not stop.wait(delay):
            with self._lock:
                if stop.is_set():
                    break
                leases = tuple(self._leases.values())
            try:
                for group in batched(leases, 150):
                    renew(group)
                recover_expired()
                delay = interval
            except Exception:
                logger.warning("Generation lease renewal interrupted; retrying", exc_info=True)
                delay = min(interval, 0.5)
            finally:
                connections.close_all()


heartbeat = Heartbeat()
if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=heartbeat.__init__)
