"""One background worker for synthesis jobs.

Jobs are processed one at a time, as PLAN.md requires for GPU stages. A job is
written to the encrypted store before it is queued, so the queue itself holds
nothing that a restart can lose: on start the worker picks up every job still
marked queued or running. The speech adapter is created on first use and
released after an idle period.
"""
import queue
import threading
import time

from .. import log
from ..voice import adapters, jobs
from ..voice.errors import VoiceError
from ..voice.store import Store

logger = log.get_logger("service.worker")


class Worker:
    def __init__(self, registry, adapter_name, idle_seconds=300):
        self.registry = registry
        self.adapter_name = adapter_name
        self.idle_seconds = idle_seconds
        self._queue = queue.Queue()
        self._adapter = None
        self._last_used = 0.0
        self._thread = None
        self._stop = threading.Event()
        self.processed = 0

    # -- adapter lifetime ----------------------------------------------------
    def _get_adapter(self):
        if self._adapter is None:
            self._adapter = adapters.get_adapter(self.adapter_name)
            logger.info("adapter_loaded", extra={"adapter": self.adapter_name})
        self._last_used = time.monotonic()
        return self._adapter

    def release_if_idle(self, force=False):
        if self._adapter is not None and (
                force or time.monotonic() - self._last_used >= self.idle_seconds):
            self._adapter.release()
            self._adapter = None
            logger.info("adapter_released", extra={"adapter": self.adapter_name})

    @property
    def adapter_loaded(self):
        return self._adapter is not None

    # -- queue ---------------------------------------------------------------
    def enqueue(self, job_id):
        self._queue.put(job_id)

    def recover(self):
        """Queue every stored job that never finished. Returns how many."""
        count = 0
        for job_id in self.registry.store.job_ids():
            job = self.registry.store.read_json(Store.job_path(job_id))
            if job and job.get("status") in ("queued", "running"):
                self.enqueue(job_id)
                count += 1
        if count:
            logger.info("jobs_recovered", extra={"count": count})
        return count

    def _process(self, job_id):
        try:
            jobs.mark(self.registry, job_id, "running")
            jobs.run(self.registry, job_id, self._get_adapter())
        except VoiceError as error:
            jobs.fail(self.registry, job_id, error.code, str(error))
        except Exception as error:  # keep the worker alive, record a neutral reason
            logger.error("job_crashed", extra={"job_id": job_id, "kind": type(error).__name__})
            jobs.fail(self.registry, job_id, "internal_error", "The job failed unexpectedly.")
        self.processed += 1

    def drain(self):
        """Process everything queued in the calling thread. For tests and tools."""
        while True:
            try:
                job_id = self._queue.get_nowait()
            except queue.Empty:
                return
            self._process(job_id)

    def _loop(self):
        while not self._stop.is_set():
            try:
                job_id = self._queue.get(timeout=1.0)
            except queue.Empty:
                self.release_if_idle()
                continue
            self._process(job_id)

    def start(self):
        if self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="dtvox-worker", daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
            self._thread = None
        self.release_if_idle(force=True)

    @property
    def pending(self):
        return self._queue.qsize()
