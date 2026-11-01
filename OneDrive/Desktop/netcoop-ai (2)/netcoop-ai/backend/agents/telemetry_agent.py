from .base import BaseAgent


class TelemetryAgent(BaseAgent):
    """Is network performance abnormal? (latency, jitter, loss, utilization)"""
    name = "telemetry_agent"
    finding_id = "F-001"
    metrics = ["latency_ms", "jitter_ms", "packet_loss_pct", "link_utilization_pct"]
