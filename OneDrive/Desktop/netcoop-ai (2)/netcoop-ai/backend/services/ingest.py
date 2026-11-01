"""Load telemetry files: .json (object or list), .jsonl, and .csv (e.g. the output of a synthetic generator).
Also provides AsyncTelemetryPipeline with bounded asyncio.Queue, backpressure modes, worker and metrics.
"""
import asyncio
import collections
import csv
import json
import time
from enum import Enum
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

from .normalizer import DEVICE_KEYS, _key

BLANKS = {"", "nan", "null", "none", "n/a", "na"}


def _clean(row):
    return {k.strip(): v.strip() if isinstance(v, str) else v for k, v in row.items()
            if k and v is not None and str(v).strip().lower() not in BLANKS}


def load_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = [_clean(r) for r in csv.DictReader(f)]
    if not rows:
        raise ValueError("CSV file has no data rows")
    dev_col = next((k for k in rows[0] if _key(k) in DEVICE_KEYS), None)
    if dev_col is None:
        return {"samples": rows}   # no device column: the normalizer reports the missing device_id clearly
    groups = {}
    for r in rows:
        groups.setdefault(r.get(dev_col, ""), []).append({k: v for k, v in r.items() if k != dev_col})
    out = [{"device_id": dev, **({"samples": rs} if len(rs) > 1 else rs[0])} for dev, rs in groups.items()]
    return out[0] if len(out) == 1 else out


def load_telemetry(path):
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix == ".csv":
        return load_csv(p)
    text = p.read_text(encoding="utf-8")
    if suffix == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    return json.loads(text)


async def load_telemetry_async(path: str) -> Any:
    """Asynchronous non-blocking file loader for telemetry datasets."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, load_telemetry, path)


# =====================================================================
# Async Telemetry Pipeline & Backpressure Queue
# =====================================================================

class BackpressureMode(str, Enum):
    BLOCK = "block"
    DROP_OLDEST = "drop_oldest"
    DROP_NEWEST = "drop_newest"


class AsyncTelemetryPipeline:
    """Bounded asynchronous queue pipeline with explicit backpressure policies and metrics."""

    def __init__(
        self,
        maxsize: int = 1000,
        backpressure: str = "block",
        consumer_fn: Optional[Callable[[Dict[str, Any]], Awaitable[None]]] = None,
    ):
        self.maxsize = maxsize
        self.backpressure = backpressure.lower()
        self.consumer_fn = consumer_fn
        self._queue: asyncio.Queue = asyncio.Queue(maxsize=maxsize)
        self._dropped_count = 0
        self._enqueued_count = 0
        self._dequeued_count = 0
        self._latencies: collections.deque = collections.deque(maxlen=200)
        self._start_time = time.monotonic()
        self._worker_task: Optional[asyncio.Task] = None
        self._running = False

    def start(self) -> None:
        """Starts the background worker consumer."""
        if not self._running:
            self._running = True
            self._worker_task = asyncio.create_task(self._worker_loop())

    async def enqueue(self, item: Dict[str, Any]) -> bool:
        """Enqueues an item respecting the configured backpressure policy.
        
        Returns True if item was successfully enqueued, False if dropped.
        """
        now = time.monotonic()
        payload = (now, item)

        if self.backpressure == BackpressureMode.DROP_NEWEST.value:
            if self._queue.full():
                self._dropped_count += 1
                return False
            try:
                self._queue.put_nowait(payload)
                self._enqueued_count += 1
                return True
            except asyncio.QueueFull:
                self._dropped_count += 1
                return False

        elif self.backpressure == BackpressureMode.DROP_OLDEST.value:
            if self._queue.full():
                try:
                    self._queue.get_nowait()
                    self._queue.task_done()
                    self._dropped_count += 1
                except asyncio.QueueEmpty:
                    pass
            try:
                self._queue.put_nowait(payload)
                self._enqueued_count += 1
                return True
            except asyncio.QueueFull:
                self._dropped_count += 1
                return False

        else:  # "block"
            await self._queue.put(payload)
            self._enqueued_count += 1
            return True

    async def _worker_loop(self) -> None:
        """Continuous consumer loop processing enqueued items."""
        while self._running or not self._queue.empty():
            try:
                entry = await asyncio.wait_for(self._queue.get(), timeout=0.2)
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                break

            enqueue_time, item = entry
            dequeue_time = time.monotonic()
            latency = dequeue_time - enqueue_time
            self._latencies.append(latency)
            self._dequeued_count += 1

            try:
                if self.consumer_fn:
                    res = self.consumer_fn(item)
                    if asyncio.iscoroutine(res):
                        await res
                else:
                    # Default: append to global time series store if device_id is present
                    from .timeseries import GLOBAL_TIMESERIES_STORE
                    dev = item.get("device_id") or "STREAM_DEV"
                    GLOBAL_TIMESERIES_STORE.add_sample(dev, item)
            except Exception:
                pass
            finally:
                self._queue.task_done()

    async def flush(self, timeout: float = 5.0) -> None:
        """Awaits until all items currently in the queue are processed."""
        try:
            await asyncio.wait_for(self._queue.join(), timeout=timeout)
        except asyncio.TimeoutError:
            pass

    async def graceful_shutdown(self, timeout: float = 5.0) -> None:
        """Flushes remaining items and terminates background worker."""
        self._running = False
        await self.flush(timeout=timeout)
        if self._worker_task and not self._worker_task.done():
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass

    def get_metrics(self) -> Dict[str, Any]:
        """Returns real-time queue performance and saturation metrics."""
        elapsed = max(0.001, time.monotonic() - self._start_time)
        depth = self._queue.qsize()
        sat_pct = round((depth / max(1, self.maxsize)) * 100.0, 2)
        avg_lat = round(sum(self._latencies) / len(self._latencies) * 1000.0, 2) if self._latencies else 0.0

        return {
            "queue_depth": depth,
            "capacity": self.maxsize,
            "saturation_pct": sat_pct,
            "dropped_count": self._dropped_count,
            "enqueued_count": self._enqueued_count,
            "dequeued_count": self._dequeued_count,
            "enqueue_rate": round(self._enqueued_count / elapsed, 2),
            "dequeue_rate": round(self._dequeued_count / elapsed, 2),
            "avg_latency_ms": avg_lat,
            "backpressure_mode": self.backpressure,
        }


# Global singleton ingestion pipeline
GLOBAL_INGEST_PIPELINE = AsyncTelemetryPipeline(maxsize=1000, backpressure="block")
