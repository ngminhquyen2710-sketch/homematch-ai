"""Single-flight chat analysis shared by copilot and find in one worker process."""
import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context


class AnalysisBusyError(Exception):
    pass


class ConsultationCache:
    def __init__(self, workers=4, capacity=500, ttl=1800):
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="consultation")
        self.slots = threading.BoundedSemaphore(workers)
        self.lock = threading.Lock()
        self.entries = {}
        self.capacity = capacity
        self.ttl = ttl

    def get(self, conversation_id, snapshot, analyze, *, scope_key=None):
        if not conversation_id:
            raise ValueError("conversation_id is required for shared analysis")
        digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        key = (scope_key, conversation_id, digest)
        with self.lock:
            now = time.monotonic()
            for old, (future, accessed) in list(self.entries.items()):
                if future.done() and (now - accessed > self.ttl or old[:2] == key[:2] and old != key):
                    del self.entries[old]
            if key in self.entries:
                future, _ = self.entries[key]
                self.entries[key] = (future, now)
                return future, True
            if len(self.entries) >= self.capacity or not self.slots.acquire(blocking=False):
                raise AnalysisBusyError("Chat analysis capacity reached")
            try:
                future = self.pool.submit(copy_context().run, analyze, snapshot)
                self.entries[key] = (future, now)
                future.add_done_callback(lambda _: self.slots.release())
                return future, False
            except Exception:
                self.slots.release()
                raise

    def close(self):
        self.pool.shutdown(wait=True)
