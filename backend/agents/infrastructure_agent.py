from .base import BaseAgent


class InfrastructureAgent(BaseAgent):
    """Are devices/interfaces unhealthy? (CPU, memory, queue drops, interface errors, status)"""
    name = "infrastructure_agent"
    finding_id = "F-002"
    metrics = ["cpu_utilization_pct", "memory_utilization_pct", "queue_drops", "interface_errors", "device_status"]
