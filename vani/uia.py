"""One dedicated thread for all Windows UI Automation work.

UI Automation (COM) controls are apartment-bound: a Control or Pattern created in one thread must never be used
from another, and releasing COM objects after their thread uninitialized COM can crash the whole process with a
native access violation. Previously every task thread created and destroyed its own UI Automation context per
call while caching Controls across calls, and the alert watcher / system helpers / coding watcher called UI
Automation from their own threads. Now every UIA call runs on this single long-lived thread (COM initialized
once) and callers simply submit work and wait for the result.

`uia_call(fn, *args, timeout=..., **kwargs)` runs `fn(*args, **kwargs)` on the UIA thread and returns its result
(or raises its exception). It is re-entrant safe for different caller threads but must not be called from inside
the UIA thread itself (that would deadlock).
"""
from __future__ import annotations

import queue
import threading

_LOCK = threading.Lock()
_WORKER: "UiaWorker | None" = None


class UiaWorker(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="deep-uia")
        self._q: queue.Queue = queue.Queue()
        self._ready = threading.Event()
        self.error: BaseException | None = None
        self.start()
        self._ready.wait(8)

    def run(self) -> None:
        try:
            import uiautomation as auto
            try:
                auto.SetGlobalSearchTimeout(3.0)
            except Exception:
                pass
            # Hold one COM apartment for the lifetime of this thread (never uninitialized while controls live).
            cm = auto.UIAutomationInitializerInThread(debug=False)
            cm.__enter__()
            self._cm = cm
        except BaseException as e:  # pragma: no cover - depends on native library
            self.error = e
            self._ready.set()
            return
        self._ready.set()
        while True:
            item = self._q.get()
            if item is None:
                break
            fn, args, kwargs, box, done = item
            try:
                box.append(("ok", fn(*args, **kwargs)))
            except BaseException as e:
                box.append(("err", e))
            finally:
                done.set()

    def call(self, fn, args: tuple, kwargs: dict, timeout: float):
        if not self.is_alive() or self.error is not None:
            raise RuntimeError(f"UI Automation is not available: {self.error}")
        box: list = []
        done = threading.Event()
        self._q.put((fn, args, kwargs, box, done))
        if not done.wait(timeout):
            raise TimeoutError(f"UI Automation call timed out after {timeout:.0f}s")
        kind, value = box[0]
        if kind == "err":
            raise value
        return value


def _worker() -> UiaWorker:
    global _WORKER
    with _LOCK:
        if _WORKER is None or not _WORKER.is_alive():
            _WORKER = UiaWorker()
            if _WORKER.error is not None:
                raise RuntimeError(f"UI Automation is not available: {_WORKER.error}")
        return _WORKER


def uia_call(fn, *args, timeout: float = 60.0, **kwargs):
    """Run `fn(*args, **kwargs)` on the shared UI Automation thread and return its result."""
    return _worker().call(fn, args, kwargs, timeout)


def current_thread() -> bool:
    """True when called from inside the UIA worker thread (selftests)."""
    return threading.current_thread().name == "deep-uia"


def shutdown() -> None:
    global _WORKER
    with _LOCK:
        w, _WORKER = _WORKER, None
    if w is not None and w.is_alive():
        try:
            w._q.put(None)
            w.join(timeout=1.5)
        except Exception:
            pass
