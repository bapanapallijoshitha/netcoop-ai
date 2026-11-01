"""Time-series input: {"samples": [...]} is normalized sample by sample; the latest sample is diagnosed and the
history yields trends (rising/falling metrics) and link-flap counts that the agents use as extra evidence.
Also provides InMemoryTimeSeriesStore conforming to TimeSeriesStore protocol for live streaming/buffering.
"""
import collections
import statistics
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

from .knowledge import SPEC
from .normalizer import _empty_norm, normalize, parse_ts

MAX_SAMPLES = 1000
TREND_METRICS = ["latency_ms", "jitter_ms", "packet_loss_pct", "link_utilization_pct", "cpu_utilization_pct",
                 "memory_utilization_pct", "queue_drops", "interface_errors", "retransmission_pct",
                 "dns_failures_pct", "dhcp_failures_pct"]
MIN_TREND_SAMPLES = 3
TREND_CHANGE_PCT = 25     # first -> last change needed to call a metric rising/falling
TREND_MATERIAL = 0.5     # latest value must reach at least half of the metric's warning threshold
TREND_CONSISTENCY = 0.7   # share of consecutive steps that must move the same way


def _invalid(raw, message):
    inc = raw.get("incident_id", "INC-AUTO") if isinstance(raw, dict) else "INC-AUTO"
    return {"valid": False, "record": {"incident_id": str(inc)}, "errors": [message], "missing": [], "notes": [],
            "stale_minutes": None, "normalization": _empty_norm("n/a")}


def compute_trends(records):
    out = []
    for m in TREND_METRICS:
        vals = [r[m] for r in records if m in r and isinstance(r[m], (int, float))]
        if len(vals) < MIN_TREND_SAMPLES:
            continue
        first, last = vals[0], vals[-1]
        steps = list(zip(vals, vals[1:]))
        up = sum(b >= a for a, b in steps) / len(steps)
        down = sum(b <= a for a, b in steps) / len(steps)
        pct = round((last - first) / max(abs(first), 1) * 100, 1)
        direction = "stable"
        warn = SPEC[m][1] if m in SPEC else 0
        material = last >= TREND_MATERIAL * warn   # a tiny absolute change (2 -> 3 errors) is not a trend
        if pct >= TREND_CHANGE_PCT and up >= TREND_CONSISTENCY and material:
            direction = "rising"
        elif pct <= -TREND_CHANGE_PCT and down >= TREND_CONSISTENCY:
            direction = "falling"
        out.append({"metric": m, "first": first, "last": last, "min": min(vals), "max": max(vals),
                    "change_pct": pct, "direction": direction, "samples": len(vals)})
    return out


def normalize_input(raw, check_stale=True):
    """Normalize a snapshot (dict) or a series (dict with 'samples'). Same result shape as `normalize`."""
    if not (isinstance(raw, dict) and "samples" in raw):
        return normalize(raw, check_stale=check_stale)
    samples = raw["samples"]
    if not isinstance(samples, list) or not samples or not all(isinstance(s, dict) for s in samples):
        return _invalid(raw, "'samples' must be a non-empty list of telemetry objects")
    if len(samples) > MAX_SAMPLES:
        return _invalid(raw, f"Too many samples ({len(samples)}); the limit is {MAX_SAMPLES}")
    base = {k: v for k, v in raw.items() if k != "samples"}
    merged = [{**base, **s} for s in samples]
    norms = [normalize(m, check_stale=check_stale) for m in merged]
    errors = [f"samples[{i}]: {e}" for i, n in enumerate(norms) for e in n["errors"]]
    if all(any(k.lower() in ("timestamp", "time", "datetime", "ts", "date_time") and v for k, v in m.items()) for m in merged) and not errors:
        norms.sort(key=lambda n: parse_ts(n["record"]["timestamp"]))
    latest = dict(norms[-1])
    if errors:
        return {**latest, "valid": False, "errors": errors}
    recs = [n["record"] for n in norms]
    rec = latest["record"]
    rec["trends"] = compute_trends(recs)
    statuses = [r["device_status"] for r in recs if r.get("device_status")]
    if len(statuses) >= MIN_TREND_SAMPLES:
        rec["status_flaps"] = sum(a != b for a, b in zip(statuses, statuses[1:]))
    rec["samples_analyzed"] = len(recs)
    notes = list(latest["notes"])
    notes.append(f"Time series: {len(recs)} samples analyzed; the latest sample is diagnosed and trends are computed across all")
    rising = [t["metric"] for t in rec["trends"] if t["direction"] == "rising"]
    if rising:
        notes.append("Rising across samples: " + ", ".join(rising))
    if rec.get("status_flaps", 0) >= 2:
        notes.append(f"Device status changed {rec['status_flaps']} times across samples")
    return {**latest, "notes": notes}


class InMemoryTimeSeriesStore:
    """Thread-safe in-memory rolling-window time series store per device."""

    def __init__(self, max_samples_per_device: int = MAX_SAMPLES):
        self.max_samples = max_samples_per_device
        self._buffers: Dict[str, collections.deque] = {}
        self._lock = threading.RLock()

    def add_sample(self, device_id: str, sample: Dict[str, Any]) -> None:
        """Appends a sample to device buffer; evicts oldest when exceeding max_samples."""
        if not device_id:
            device_id = sample.get("device_id") or "UNKNOWN_DEVICE"
        with self._lock:
            if device_id not in self._buffers:
                self._buffers[device_id] = collections.deque(maxlen=self.max_samples)
            self._buffers[device_id].append(dict(sample))

    def get_window(self, device_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        """Returns the latest N samples for a device in chronological order."""
        with self._lock:
            buf = self._buffers.get(device_id)
            if not buf:
                return []
            items = list(buf)
            return items[-limit:]

    def query(
        self,
        device_id: str,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        metrics: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Filters samples by device and time range, projecting requested metrics."""
        with self._lock:
            buf = self._buffers.get(device_id)
            if not buf:
                return []
            samples = list(buf)

        t_start = parse_ts(start_time) if start_time else None
        t_end = parse_ts(end_time) if end_time else None

        filtered = []
        for s in samples:
            ts_str = s.get("timestamp")
            if ts_str and (t_start or t_end):
                try:
                    s_ts = parse_ts(ts_str)
                    if t_start and s_ts < t_start:
                        continue
                    if t_end and s_ts > t_end:
                        continue
                except Exception:
                    pass

            if metrics:
                proj = {k: s[k] for k in metrics if k in s}
                if "timestamp" in s:
                    proj["timestamp"] = s["timestamp"]
                if "device_id" in s:
                    proj["device_id"] = s["device_id"]
                filtered.append(proj)
            else:
                filtered.append(dict(s))

        return filtered

    def summary_stats(self, device_id: str, metric: str) -> Dict[str, Any]:
        """Calculates count, mean, min, max, p95 and trend for a device metric."""
        with self._lock:
            buf = self._buffers.get(device_id)
            if not buf:
                return {"count": 0, "mean": None, "min": None, "max": None, "p95": None, "trend": "none"}
            records = list(buf)

        vals = [float(r[metric]) for r in records if metric in r and isinstance(r[metric], (int, float))]
        if not vals:
            return {"count": 0, "mean": None, "min": None, "max": None, "p95": None, "trend": "none"}

        vals_sorted = sorted(vals)
        count = len(vals)
        mean_val = round(statistics.mean(vals), 2)
        min_val = round(vals_sorted[0], 2)
        max_val = round(vals_sorted[-1], 2)

        # 95th percentile
        idx = int(0.95 * (count - 1))
        p95_val = round(vals_sorted[idx], 2)

        # Trend calculation
        trends = compute_trends(records)
        trend_dir = "stable"
        for t in trends:
            if t["metric"] == metric:
                trend_dir = t["direction"]
                break

        return {
            "device_id": device_id,
            "metric": metric,
            "count": count,
            "mean": mean_val,
            "min": min_val,
            "max": max_val,
            "p95": p95_val,
            "trend": trend_dir
        }


# Global store instance and DI registration
GLOBAL_TIMESERIES_STORE = InMemoryTimeSeriesStore()

from .container import GLOBAL_CONTAINER, TimeSeriesStore
GLOBAL_CONTAINER.register_instance(TimeSeriesStore, GLOBAL_TIMESERIES_STORE)
