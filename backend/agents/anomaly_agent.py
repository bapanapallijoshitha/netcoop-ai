"""AnomalyDefenseAgent & TrafficEngineeringAgent: Extensible zero-day detection and traffic routing."""
from typing import Any, Dict, List, Optional
from ..services.knowledge import SPEC


class AnomalyDefenseAgent:
    """Zero-day anomaly defense detecting unusual telemetry distributions outside known fault baselines."""

    name = "anomaly_defense_agent"
    role = "Zero-day signature detection and anomaly clustering"

    def __init__(self, enabled: bool = True):
        self.enabled = enabled

    def detect_anomalies(self, telemetry: Dict[str, Any]) -> Dict[str, Any]:
        if not self.enabled:
            return {"enabled": False, "is_anomalous": False, "anomalous_metrics": [], "confidence": 0.0}

        anomalies = []
        # Check for extreme statistical outliers (> 3x critical threshold)
        for m, (label, warn, crit, unit, _, _) in SPEC.items():
            val = telemetry.get(m)
            if val is not None and isinstance(val, (int, float)):
                if crit > warn and val >= crit * 2.5:
                    anomalies.append({
                        "metric": m,
                        "value": val,
                        "unit": unit,
                        "threshold": crit,
                        "deviation_factor": round(val / max(crit, 1.0), 1),
                        "classification": "extreme_statistical_outlier"
                    })

        # Check for multi-domain divergence (e.g., zero throughput with 100% link utilization)
        if telemetry.get("link_utilization_pct", 0) > 90 and telemetry.get("throughput_mbps", 100) == 0:
            anomalies.append({
                "metric": "utilization_vs_throughput",
                "value": 0,
                "unit": "mbps",
                "classification": "divergent_signature_zero_day"
            })

        is_anomalous = len(anomalies) > 0
        return {
            "enabled": True,
            "is_anomalous": is_anomalous,
            "anomalous_metrics": anomalies,
            "zero_day_risk": "high" if len(anomalies) >= 2 else "medium" if is_anomalous else "low",
            "confidence": 0.85 if is_anomalous else 0.95,
            "notes": f"Detected {len(anomalies)} anomalous telemetry pattern(s)" if is_anomalous else "No zero-day divergence detected"
        }

    async def execute_node(self, state: Any) -> Dict[str, Any]:
        """State graph node execution."""
        rec = state.normalized_telemetry or state.telemetry
        res = self.detect_anomalies(rec)
        return {"anomaly_detection": res}


class TrafficEngineeringAgent:
    """Proposes automated Link Aggregation (LAG) balancing and ECMP path failover for congested routes."""

    name = "traffic_engineering_agent"
    role = "Proposes route adjustments and Link Aggregation (LAG) rebalancing"

    def __init__(self, enabled: bool = True):
        self.enabled = enabled

    def analyze_traffic_paths(self, telemetry: Dict[str, Any], suspected_cause: Optional[str]) -> Dict[str, Any]:
        if not self.enabled:
            return {"enabled": False, "reroute_available": False, "recommendation": "Disabled"}

        link_util = telemetry.get("link_utilization_pct", 0)
        drops = telemetry.get("queue_drops", 0)
        cause = str(suspected_cause).lower() if suspected_cause else ""

        is_congested = link_util >= 80 or drops >= 50 or "congestion" in cause

        if is_congested:
            return {
                "enabled": True,
                "reroute_available": True,
                "suggested_action": "LAG Hash Rebalancing & ECMP Weight Shift",
                "alternate_path": "Bypass via AGGR_CORE_02 (Available Bandwidth: 10 Gbps)",
                "lag_member_tuning": "Shift flow hashing from L2/L3 to L4 (IP + Port 5-tuple)",
                "expected_utilization_drop_pct": 35.0,
                "confidence": 0.90
            }
        else:
            return {
                "enabled": True,
                "reroute_available": False,
                "suggested_action": "Optimal path maintained",
                "alternate_path": "Primary uplink in nominal SLA",
                "confidence": 0.95
            }

    async def execute_node(self, state: Any) -> Dict[str, Any]:
        """State graph node execution."""
        rec = state.normalized_telemetry or state.telemetry
        top_cause = state.hypotheses[0].get("cause") if state.hypotheses else None
        res = self.analyze_traffic_paths(rec, top_cause)
        return {"traffic_engineering": res}

