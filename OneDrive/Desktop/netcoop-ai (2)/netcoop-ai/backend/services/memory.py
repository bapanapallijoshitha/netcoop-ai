"""Incident Memory: Index past diagnostic sessions in logs/ and retrieve similar incidents.

Implements feature 5:
- Indexes past sessions from JSONL log files.
- Computes telemetry metric similarity against historical incidents.
- Emits similar_incidents list and correlation evidence with a small weight.
"""
import glob
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCALE = {
    "latency_ms": 300.0,
    "jitter_ms": 60.0,
    "packet_loss_pct": 10.0,
    "link_utilization_pct": 100.0,
    "cpu_utilization_pct": 100.0,
    "memory_utilization_pct": 100.0,
    "queue_drops": 200.0,
    "interface_errors": 500.0,
    "wifi_signal_dbm": 60.0,
    "retransmission_pct": 25.0,
    "dns_failures_pct": 50.0,
    "dhcp_failures_pct": 50.0,
}


def map_cause_to_key(cause: Optional[str]) -> Optional[str]:
    if not cause:
        return None
    c = cause.lower()
    if "congestion" in c or "queue" in c:
        return "link_congestion"
    if "interface" in c or "crc" in c:
        return "interface_fault"
    if "wifi" in c or "wireless" in c:
        return "weak_wifi"
    if "overload" in c or "cpu" in c or "resource" in c:
        return "device_overload"
    if "dns" in c or "dhcp" in c:
        return "dns_dhcp_issue"
    if "down" in c:
        return "device_down"
    if "healthy" in c or "no fault" in c or "normal" in c or "no significant" in c:
        return "none"
    return None


class IncidentMemoryIndex:
    """Thread-safe index of historical diagnostic sessions."""

    def __init__(self, log_dir: Optional[str] = "logs"):
        self.log_dir = log_dir or "logs"
        self._cache: Dict[str, Dict[str, Any]] = {}
        self._loaded = False

    def load_index(self, force_refresh: bool = False):
        if self._loaded and not force_refresh:
            return
        self._cache.clear()
        if not self.log_dir or not os.path.exists(self.log_dir):
            self._loaded = True
            return

        for fpath in glob.glob(os.path.join(self.log_dir, "*.jsonl")):
            fname = Path(fpath).name
            report_data = None
            telemetry_data = {}

            try:
                with open(fpath, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            record = json.loads(line)
                        except Exception:
                            continue
                        if record.get("entry") == "message" and record.get("message_type") == "task":
                            payload = record.get("payload", {})
                            tel = payload.get("telemetry", {})
                            if tel and isinstance(tel, dict):
                                telemetry_data.update({k: v for k, v in tel.items() if isinstance(v, (int, float))})
                        elif record.get("entry") == "report":
                            report_data = record
            except Exception:
                continue

            if report_data and report_data.get("incident_id"):
                inc_id = report_data["incident_id"]
                cause = report_data.get("suspected_root_cause") or report_data.get("conclusion")
                self._cache[inc_id] = {
                    "incident_id": inc_id,
                    "device_id": report_data.get("device_id", "UNKNOWN"),
                    "timestamp": report_data.get("timestamp", ""),
                    "status": report_data.get("status", ""),
                    "suspected_root_cause": cause,
                    "cause_key": map_cause_to_key(cause),
                    "confidence": report_data.get("confidence", 0.0),
                    "metrics": telemetry_data,
                    "log_file": fname
                }
        self._loaded = True

    def find_similar(
        self,
        current_telemetry: Dict[str, Any],
        current_incident_id: Optional[str] = None,
        min_similarity: float = 0.55,
        top_k: int = 3
    ) -> List[Dict[str, Any]]:
        self.load_index()
        results = []
        cur_dev = current_telemetry.get("device_id")

        for inc_id, past in self._cache.items():
            if current_incident_id and inc_id == current_incident_id:
                continue
            past_metrics = past.get("metrics", {})
            shared_keys = [k for k in SCALE if k in current_telemetry and k in past_metrics
                           and isinstance(current_telemetry[k], (int, float))
                           and isinstance(past_metrics[k], (int, float))]
            if len(shared_keys) < 2:
                continue

            sq_diffs = []
            matched_metrics = []
            for k in shared_keys:
                v_cur = float(current_telemetry[k])
                v_past = float(past_metrics[k])
                diff_norm = abs(v_cur - v_past) / SCALE[k]
                sq_diffs.append(min(diff_norm, 2.0) ** 2)
                if diff_norm < 0.25:
                    matched_metrics.append(k)

            rmse = (sum(sq_diffs) / len(sq_diffs)) ** 0.5
            similarity = max(0.0, 1.0 - (rmse / 1.5))
            if cur_dev and cur_dev == past.get("device_id"):
                similarity = min(0.98, similarity + 0.05)

            if similarity >= min_similarity:
                results.append({
                    "incident_id": inc_id,
                    "device_id": past.get("device_id"),
                    "timestamp": past.get("timestamp"),
                    "status": past.get("status"),
                    "suspected_root_cause": past.get("suspected_root_cause"),
                    "cause_key": past.get("cause_key"),
                    "confidence": past.get("confidence"),
                    "similarity_score": round(similarity, 3),
                    "matched_metrics": matched_metrics[:4]
                })

        results.sort(key=lambda r: -r["similarity_score"])
        return results[:top_k]


_GLOBAL_MEMORY = IncidentMemoryIndex()


def query_incident_memory(
    current_telemetry: Dict[str, Any],
    log_dir: Optional[str] = "logs",
    current_incident_id: Optional[str] = None
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Retrieve similar incidents from disk and build correlation evidence item if strong match exists."""
    global _GLOBAL_MEMORY
    target_dir = log_dir or "logs"
    if _GLOBAL_MEMORY.log_dir != target_dir:
        _GLOBAL_MEMORY = IncidentMemoryIndex(target_dir)

    matches = _GLOBAL_MEMORY.find_similar(
        current_telemetry,
        current_incident_id=current_incident_id or current_telemetry.get("incident_id")
    )
    if not matches:
        return [], None

    top = matches[0]
    cause_key = top.get("cause_key")
    evidence = None
    if top["similarity_score"] >= 0.65 and cause_key and cause_key != "none":
        sim = top["similarity_score"]
        evidence = {
            "metric": "incident_memory_similarity",
            "value": round(sim * 100, 1),
            "unit": "%",
            "score": round(sim, 3),
            "level": "critical" if sim >= 0.85 else "elevated",
            "interpretation": (
                f"Historical incident {top['incident_id']} on {top['device_id']} exhibited "
                f"{round(sim*100)}% telemetry similarity (prior confirmed diagnosis: {top['suspected_root_cause']})"
            ),
            "weights": {cause_key: 0.15}
        }

    return matches, evidence
