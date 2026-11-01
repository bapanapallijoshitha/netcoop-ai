"""VectorMemoryAgent: Deterministic similarity search over past incident logs and samples."""
import glob
import json
import math
import os
from pathlib import Path
from typing import Any, Dict, List, Tuple
from ..services.memory import SCALE, map_cause_to_key

VECTOR_METRICS = [
    "latency_ms", "jitter_ms", "packet_loss_pct", "link_utilization_pct",
    "cpu_utilization_pct", "memory_utilization_pct", "queue_drops",
    "interface_errors", "wifi_signal_dbm", "retransmission_pct",
    "dns_failures_pct", "dhcp_failures_pct"
]


def _extract_vector(telemetry: Dict[str, Any]) -> List[float]:
    """Converts telemetry dictionary into a normalized feature vector."""
    vec = []
    for m in VECTOR_METRICS:
        val = telemetry.get(m)
        if val is None or not isinstance(val, (int, float)):
            vec.append(0.0)
        else:
            scale = SCALE.get(m, 100.0)
            if m == "wifi_signal_dbm":
                norm_val = max(0.0, min(1.0, (-val - 30.0) / scale))
            else:
                norm_val = min(1.0, max(0.0, float(val) / scale))
            vec.append(norm_val)
    return vec


def _cosine_similarity(v1: List[float], v2: List[float]) -> float:
    """Computes cosine similarity between two numeric vectors."""
    dot = sum(a * b for a, b in zip(v1, v2))
    norm1 = math.sqrt(sum(a * a for a in v1))
    norm2 = math.sqrt(sum(b * b for b in v2))
    if norm1 == 0.0 or norm2 == 0.0:
        return 0.0
    return max(0.0, min(1.0, dot / (norm1 * norm2)))


class VectorMemoryAgent:
    """Performs deterministic vector similarity search over historical incidents."""

    name = "vector_memory_agent"
    role = "Historical episodic memory and vector similarity search"

    def __init__(self, log_dir: str = "logs", samples_dir: str = "samples"):
        self.log_dir = log_dir
        self.samples_dir = samples_dir

    def search(self, current_telemetry: Dict[str, Any], top_k: int = 3, min_similarity: float = 0.5) -> List[Dict[str, Any]]:
        """Finds top_k most similar historical incidents using cosine similarity."""
        cur_vec = _extract_vector(current_telemetry)
        if all(x == 0.0 for x in cur_vec):
            return []

        candidates: List[Tuple[float, Dict[str, Any]]] = []

        # 1. Search logs/*.jsonl
        log_path = Path(self.log_dir)
        if log_path.exists():
            for p in log_path.glob("*.jsonl"):
                try:
                    entries = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
                    report_entry = next((e for e in entries if e.get("entry") == "report"), None)
                    msg_entries = [e for e in entries if e.get("entry") == "message"]
                    if report_entry:
                        snap = {}
                        for m in msg_entries:
                            if m.get("message_type") == "task" and "telemetry" in m.get("payload", {}):
                                snap = m["payload"]["telemetry"]
                                break
                        if snap:
                            sim = _cosine_similarity(cur_vec, _extract_vector(snap))
                            if sim >= min_similarity:
                                cause = report_entry.get("suspected_root_cause") or report_entry.get("conclusion")
                                candidates.append((sim, {
                                    "incident_id": report_entry.get("incident_id", p.stem),
                                    "device_id": report_entry.get("device_id", snap.get("device_id", "UNKNOWN")),
                                    "similarity": round(sim, 3),
                                    "resolved_cause": cause,
                                    "cause_key": map_cause_to_key(cause),
                                    "recommended_action": (report_entry.get("recommended_actions") or ["Monitor"])[0],
                                    "source": "incident_log"
                                }))
                except Exception:
                    pass

        # 2. Search samples/*.json
        sample_path = Path(self.samples_dir)
        if sample_path.exists():
            for p in sample_path.glob("*.json"):
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    item = data[0] if isinstance(data, list) else data
                    if isinstance(item, dict) and "samples" in item:
                        item = item["samples"][-1]
                    sim = _cosine_similarity(cur_vec, _extract_vector(item))
                    if sim >= min_similarity:
                        stem = p.stem.replace("_", " ").title()
                        candidates.append((sim, {
                            "incident_id": item.get("incident_id", f"SAMPLE-{p.stem}"),
                            "device_id": item.get("device_id", "SAMPLE_DEV"),
                            "similarity": round(sim, 3),
                            "resolved_cause": stem,
                            "cause_key": map_cause_to_key(stem) or p.stem,
                            "recommended_action": f"Apply canonical remediation for {p.stem}",
                            "source": "sample_library"
                        }))
                except Exception:
                    pass

        candidates.sort(key=lambda x: x[0], reverse=True)
        # Deduplicate by resolved cause / incident_id
        seen = set()
        deduped = []
        for sim, match in candidates:
            key = (match["cause_key"], match["incident_id"])
            if key not in seen:
                seen.add(key)
                deduped.append(match)
            if len(deduped) >= top_k:
                break

        return deduped

    async def execute_node(self, state: Any) -> Dict[str, Any]:
        """State graph node execution."""
        rec = state.normalized_telemetry or state.telemetry
        matches = self.search(rec, top_k=3, min_similarity=0.45)
        return {
            "similar_incidents": matches,
            "context": {"vector_memory_matches_count": len(matches)}
        }

