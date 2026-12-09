"""In-memory dataset store. Stateless by design: nothing is written to disk, and
datasets expire after a period of inactivity or when the server stops."""

from __future__ import annotations

import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass

from ..tools import AnalysisContext


@dataclass
class Entry:
    ctx: AnalysisContext
    synthetic: bool
    touched: float


class DatasetStore:
    def __init__(self, max_datasets: int = 20, ttl_seconds: int = 3600) -> None:
        self.max_datasets = max_datasets
        self.ttl_seconds = ttl_seconds
        self._items: OrderedDict[str, Entry] = OrderedDict()
        self._lock = threading.Lock()

    def _evict_expired(self) -> None:
        now = time.monotonic()
        for key in [k for k, e in self._items.items() if now - e.touched > self.ttl_seconds]:
            del self._items[key]

    def add(self, ctx: AnalysisContext, synthetic: bool) -> str:
        dataset_id = "ds_" + secrets.token_hex(6)
        with self._lock:
            self._evict_expired()
            self._items[dataset_id] = Entry(ctx, synthetic, time.monotonic())
            while len(self._items) > self.max_datasets:
                self._items.popitem(last=False)  # drop the least recently used
        return dataset_id

    def get(self, dataset_id: str) -> Entry | None:
        with self._lock:
            self._evict_expired()
            entry = self._items.get(dataset_id)
            if entry:
                entry.touched = time.monotonic()
                self._items.move_to_end(dataset_id)
            return entry

    def delete(self, dataset_id: str) -> bool:
        with self._lock:
            return self._items.pop(dataset_id, None) is not None
