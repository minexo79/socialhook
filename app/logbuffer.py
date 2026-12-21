"""Keep recent log lines in memory so the admin UI can show them."""
from __future__ import annotations

import logging
import threading
from collections import deque
from datetime import datetime


class RingBufferHandler(logging.Handler):
    def __init__(self, capacity: int = 500):
        super().__init__()
        self.records: deque[dict] = deque(maxlen=capacity)
        self._lock = threading.Lock()
        self._seq = 0

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
            if record.exc_info:
                msg += "\n" + logging.Formatter().formatException(record.exc_info)
            with self._lock:
                self._seq += 1
                self.records.append(
                    {
                        "seq": self._seq,
                        "time": datetime.fromtimestamp(record.created).strftime("%m-%d %H:%M:%S"),
                        "level": record.levelname,
                        "name": record.name,
                        "message": msg,
                    }
                )
        except Exception:  # noqa: BLE001
            self.handleError(record)

    def since(self, seq: int = 0) -> list[dict]:
        with self._lock:
            return [r for r in self.records if r["seq"] > seq]


buffer_handler = RingBufferHandler()


def setup_logging() -> None:
    root = logging.getLogger("socialhook")
    if getattr(root, "_configured", False):
        return
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)
    root.addHandler(buffer_handler)
    root.propagate = False
    root._configured = True  # type: ignore[attr-defined]
