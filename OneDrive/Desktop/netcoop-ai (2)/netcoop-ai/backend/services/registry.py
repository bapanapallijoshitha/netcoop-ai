"""NetCoop AI: Centralized Agent Registry & Discovery Service.

Implements official Hackathon Problem Statement Section 4 (Agent Interoperability):
"Provide an extensible agent registry so specialized diagnostic agents from anywhere
 can dynamically register their schema version, transport, capabilities, and required metrics."
"""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class AgentRecord(BaseModel):
    name: str = Field(..., description="Unique agent identifier (e.g. 'telemetry_agent', 'external_rf_sensor_agent')")
    role: str = Field(..., description="Functional domain responsibility")
    transport: str = Field("in_process", description="Transport layer: in_process | rest | mcp")
    endpoint: Optional[str] = Field(None, description="API endpoint URL or in-process callable")
    schema_version: str = Field("1.0", description="Supported protocol envelope schema version")
    capabilities: List[str] = Field(default_factory=list, description="List of physical/network conditions analyzed")
    required_metrics: List[str] = Field(default_factory=list, description="Mandatory telemetry metrics required")
    optional_metrics: List[str] = Field(default_factory=list, description="Supported optional telemetry metrics")
    output_evidence: List[str] = Field(default_factory=list, description="Evidence metrics emitted in findings")
    registered_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat(), description="Registration timestamp")
    status: str = Field("active", description="Operational status: active | degraded | suspended")


class AgentRegistry:
    """Thread-safe registry managing authorized diagnostic agents."""

    def __init__(self):
        self._agents: Dict[str, AgentRecord] = {}
        self._initialize_builtins()

    def _initialize_builtins(self):
        """Registers the 3 built-in core specialist agents."""
        self.register(AgentRecord(
            name="telemetry_agent",
            role="Analyzes network transmission metrics: latency, jitter, packet loss, and link utilization.",
            transport="in_process",
            endpoint="/api/agents/telemetry_agent/analyze",
            schema_version="1.0",
            capabilities=["latency", "jitter", "packet loss", "link utilization"],
            required_metrics=[],
            optional_metrics=["latency_ms", "jitter_ms", "packet_loss_pct", "link_utilization_pct", "throughput_mbps", "bandwidth_mbps"],
            output_evidence=["latency_ms", "jitter_ms", "packet_loss_pct", "link_utilization_pct"]
        ))
        self.register(AgentRecord(
            name="infrastructure_agent",
            role="Examines device hardware health: CPU/memory usage, interface errors, queue drops, and status.",
            transport="in_process",
            endpoint="/api/agents/infrastructure_agent/analyze",
            schema_version="1.0",
            capabilities=["CPU utilization", "memory utilization", "egress queue drops", "interface errors", "device status"],
            required_metrics=[],
            optional_metrics=["cpu_utilization_pct", "memory_utilization_pct", "queue_drops", "interface_errors", "device_status"],
            output_evidence=["cpu_utilization_pct", "memory_utilization_pct", "queue_drops", "interface_errors", "device_status"]
        ))
        self.register(AgentRecord(
            name="connectivity_agent",
            role="Analyzes topology reachability, Wi-Fi RF signal quality, frame collisions, and DNS/DHCP services.",
            transport="in_process",
            endpoint="/api/agents/connectivity_agent/analyze",
            schema_version="1.0",
            capabilities=["Wi-Fi RSSI signal", "frame retransmissions", "DNS failures", "DHCP lookups", "network topology scope"],
            required_metrics=[],
            optional_metrics=["wifi_signal_dbm", "retransmission_pct", "dns_failures_pct", "dhcp_failures_pct", "topology"],
            output_evidence=["wifi_signal_dbm", "retransmission_pct", "dns_failures_pct", "dhcp_failures_pct"]
        ))
        self.register(AgentRecord(
            name="cognitive_supervisor",
            role="State-Graph Supervisor coordinating multi-agent diagnostics, dynamic routing, and safety.",
            transport="in_process",
            schema_version="1.0",
            capabilities=["state graph execution", "adaptive routing", "supervisor-critic consensus"]
        ))
        self.register(AgentRecord(
            name="vector_memory_agent",
            role="Performs deterministic cosine similarity over historical incidents in logs and samples.",
            transport="in_process",
            schema_version="1.0",
            capabilities=["vector similarity", "episodic memory recall"]
        ))
        self.register(AgentRecord(
            name="blast_radius_agent",
            role="Calculates network topology dependencies and downstream impacted device radius.",
            transport="in_process",
            schema_version="1.0",
            capabilities=["topology graph traversal", "blast radius analysis"]
        ))
        self.register(AgentRecord(
            name="security_risk_agent",
            role="Computes operational risk scores (0-100) and enforces safety isolation veto guardrails.",
            transport="in_process",
            schema_version="1.0",
            capabilities=["risk scoring", "containment veto"]
        ))
        self.register(AgentRecord(
            name="remediation_critic_agent",
            role="Digital-twin sandbox validator evaluating proposed remediations before execution.",
            transport="in_process",
            schema_version="1.0",
            capabilities=["digital twin simulation", "remediation verification", "critic review"]
        ))
        self.register(AgentRecord(
            name="anomaly_defense_agent",
            role="Zero-day signature detection and multi-metric statistical outlier clustering.",
            transport="in_process",
            schema_version="1.0",
            capabilities=["zero-day detection", "outlier clustering"]
        ))
        self.register(AgentRecord(
            name="traffic_engineering_agent",
            role="Proposes route adjustments, LAG rebalancing, and ECMP alternate path selection.",
            transport="in_process",
            schema_version="1.0",
            capabilities=["traffic engineering", "LAG balancing", "ECMP alternate routing"]
        ))

    def register(self, record: AgentRecord) -> AgentRecord:
        """Registers or updates an agent in the registry."""
        self._agents[record.name] = record
        return record

    def unregister(self, name: str) -> bool:
        """Unregisters an agent from the registry."""
        if name in self._agents:
            del self._agents[name]
            return True
        return False

    def get(self, name: str) -> Optional[AgentRecord]:
        return self._agents.get(name)

    def is_registered(self, name: str) -> bool:
        return bool(name and name in self._agents and self._agents[name].status == "active")

    def is_registered_external(self, name: str) -> bool:
        """Returns True if the agent is registered as an external third-party agent."""
        if not name or not isinstance(name, str):
            return False
        record = self.get(name)
        builtin = {
            "telemetry_agent", "infrastructure_agent", "connectivity_agent",
            "orchestrator", "fault_correlation_agent", "recommendation_reporting_agent",
            "cognitive_supervisor", "vector_memory_agent", "blast_radius_agent",
            "security_risk_agent", "remediation_critic_agent", "anomaly_defense_agent",
            "traffic_engineering_agent"
        }
        return bool(record and record.status == "active" and name not in builtin)

    def list_agents(self, all_nodes: bool = False) -> List[Dict[str, Any]]:
        """Returns discovery catalog for registered active agents. Defaults to specialist diagnostic agents."""
        if all_nodes:
            return [record.model_dump() for record in self._agents.values()]
        core_or_external = {"telemetry_agent", "infrastructure_agent", "connectivity_agent"}
        return [
            record.model_dump() for record in self._agents.values()
            if record.name in core_or_external or self.is_registered_external(record.name)
        ]

    def validate_source_agent(self, name: Optional[str]) -> Optional[str]:
        """Validates that a message source_agent is officially declared in the registry."""
        if not name or not isinstance(name, str):
            return "Missing or invalid source_agent identifier in message envelope"
        if not self.is_registered(name):
            available = sorted(list(self._agents.keys()))
            return (
                f"Unknown or unregistered source_agent '{name}'. "
                f"Agent must register with the NetCoop AgentRegistry (POST /api/agents/register) "
                f"prior to submitting findings. Active registered agents: {available}"
            )
        return None


# Global singleton instance
GLOBAL_AGENT_REGISTRY = AgentRegistry()

# Re-export DI container and protocol abstractions
from .container import (
    Clock,
    DIContainer,
    FileIncidentMemory,
    GLOBAL_CONTAINER,
    IncidentMemory,
    LiveTelemetrySource,
    RemediationExecutor,
    ReplayTelemetrySource,
    SimulatedRemediationExecutor,
    SystemClock,
    TelemetrySource,
    TimeSeriesStore,
)


