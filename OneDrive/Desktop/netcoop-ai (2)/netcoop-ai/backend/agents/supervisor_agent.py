"""CognitiveSupervisorAgent: Central Coordinator & State-Graph Orchestration."""
import asyncio
from typing import Any, Dict, List, Optional

from ..agents.connectivity_agent import ConnectivityAgent
from ..agents.correlation_agent import FaultCorrelationAgent
from ..agents.infrastructure_agent import InfrastructureAgent
from ..agents.reporting_agent import ReportingAgent
from ..agents.telemetry_agent import TelemetryAgent
from ..models import MessageBus
from ..services.messages import finding_message
from ..services.state_graph import DiagnosticGraphState, StateGraph, ExecutableGraph
from ..services.timeseries import normalize_input
from .anomaly_agent import AnomalyDefenseAgent, TrafficEngineeringAgent
from .critic_agent import RemediationCriticAgent
from .security_agent import BlastRadiusAgent, SecurityRiskAgent
from .vector_memory_agent import VectorMemoryAgent


class CognitiveSupervisorAgent:
    """Central supervisor coordinating specialists, negotiation, safety, and criticism."""

    name = "cognitive_supervisor"
    role = "Central Cognitive Supervisor & State-Graph Orchestrator"

    def __init__(
        self,
        log_dir: str = "logs",
        check_stale: bool = True,
        on_message: Optional[Any] = None,
    ):
        self.log_dir = log_dir
        self.check_stale = check_stale
        self.on_message = on_message

        # Member agents
        self.telemetry_agent = TelemetryAgent()
        self.infra_agent = InfrastructureAgent()
        self.conn_agent = ConnectivityAgent()
        self.correlator = FaultCorrelationAgent()
        self.reporter = ReportingAgent()
        self.memory_agent = VectorMemoryAgent(log_dir=log_dir)
        self.blast_agent = BlastRadiusAgent()
        self.security_agent = SecurityRiskAgent()
        self.critic_agent = RemediationCriticAgent()
        self.anomaly_agent = AnomalyDefenseAgent()
        self.traffic_agent = TrafficEngineeringAgent()

    async def node_dispatch(self, state: DiagnosticGraphState) -> Dict[str, Any]:
        """Node 1: Normalizes telemetry and fans out to specialist diagnostic agents in parallel."""
        v = normalize_input(state.telemetry, check_stale=self.check_stale)
        rec = v["record"]
        inc_id = rec.get("incident_id", state.incident_id or "INC-AUTO")
        dev_id = rec.get("device_id", state.device_id or "DEV-AUTO")

        bus = MessageBus(inc_id, on_message=self.on_message)

        # Dispatch tasks
        tasks = [
            self.telemetry_agent.analyze(rec),
            self.infra_agent.analyze(rec),
            self.conn_agent.analyze(rec),
            self.memory_agent.execute_node(state),
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        t_res, i_res, c_res, m_res = results

        findings = []
        messages = []

        for agent, res in [(self.telemetry_agent, t_res), (self.infra_agent, i_res), (self.conn_agent, c_res)]:
            if isinstance(res, dict):
                findings.append({"agent": agent.name, **res})
                # Create message envelope
                t_msg = bus.send("cognitive_supervisor", agent.name, "task",
                                 {"task": "analyze", "metrics": agent.metrics, "telemetry": rec},
                                 summary="Analyze " + ", ".join(agent.metrics))
                f_msg = finding_message(agent.name, res, bus.get(t_msg))
                messages.append(bus.get(t_msg))
                messages.append(f_msg)

        similar_incidents = m_res.get("similar_incidents", []) if isinstance(m_res, dict) else []

        return {
            "incident_id": inc_id,
            "device_id": dev_id,
            "normalized_telemetry": rec,
            "findings": findings,
            "similar_incidents": similar_incidents,
            "messages": messages,
            "context": {"normalization": v, "missing_metrics": v.get("missing", [])}
        }

    async def node_correlate(self, state: DiagnosticGraphState) -> Dict[str, Any]:
        """Node 2: Evaluates hypotheses and checks for contested margins."""
        rec = state.normalized_telemetry or state.telemetry
        norm_ctx = state.context.get("normalization", {})
        missing = norm_ctx.get("missing", [])

        # Pass bus to allow correlation agent to send query if contested
        bus = MessageBus(state.incident_id, on_message=self.on_message)
        bus.messages = list(state.messages)

        agents_list = [self.telemetry_agent, self.infra_agent, self.conn_agent]
        corr = self.correlator.correlate(state.findings, rec, missing, [], bus=bus, agents=agents_list)

        hypotheses = corr.get("ranked_causes", [])
        cr = corr.get("conflict_resolution")
        neg = corr.get("negotiation")

        return {
            "hypotheses": hypotheses,
            "negotiation": neg,
            "messages": bus.messages,
            "context": {"correlation_result": corr, "conflict_resolution": cr}
        }

    def route_negotiation(self, state: DiagnosticGraphState) -> str:
        """Conditional router: checks if confidence margin is contested (< 0.10)."""
        cr = state.context.get("conflict_resolution")
        # If margin was already negotiated inside correlator or uncontested, proceed to safety
        if cr and cr.get("margin", 1.0) < 0.10 and not state.negotiation:
            return "negotiate"
        return "safety"

    async def node_safety(self, state: DiagnosticGraphState) -> Dict[str, Any]:
        """Node 3: Assesses blast radius, security risk, anomalies, and traffic engineering."""
        blast_res = await self.blast_agent.execute_node(state)
        state_with_blast = state.model_copy(update={"blast_radius": blast_res.get("blast_radius")})

        sec_res = await self.security_agent.execute_node(state_with_blast)
        anom_res = await self.anomaly_agent.execute_node(state)
        traffic_res = await self.traffic_agent.execute_node(state)

        updates: Dict[str, Any] = {
            "blast_radius": blast_res.get("blast_radius"),
            "anomaly_detection": anom_res.get("anomaly_detection"),
            "traffic_engineering": traffic_res.get("traffic_engineering"),
        }
        if "messages" in sec_res:
            updates["messages"] = sec_res["messages"]
        if "context" in sec_res:
            updates["context"] = sec_res["context"]

        return updates

    async def node_critic(self, state: DiagnosticGraphState) -> Dict[str, Any]:
        """Node 4: Evaluates proposed remediation in a digital-twin sandbox."""
        return await self.critic_agent.execute_node(state)

    async def node_reporting(self, state: DiagnosticGraphState) -> Dict[str, Any]:
        """Node 5: Builds the comprehensive explainable diagnostic report."""
        rec = state.normalized_telemetry or state.telemetry
        norm_ctx = state.context.get("normalization", {})
        missing = norm_ctx.get("missing", [])
        corr = state.context.get("correlation_result", {})

        report = self.reporter.build(
            corr,
            rec,
            state.findings,
            missing,
            [],
            norm_ctx.get("notes", []),
            (),
            norm_ctx.get("normalization"),
            ["telemetry_agent", "infrastructure_agent", "connectivity_agent"]
        )

        # Enrich report with supervisor and critic metadata
        report["blast_radius"] = state.blast_radius
        report["critic_review"] = state.critic_review
        report["anomaly_detection"] = state.anomaly_detection
        report["traffic_engineering"] = state.traffic_engineering
        report["similar_incidents"] = state.similar_incidents
        report["negotiation"] = state.negotiation
        report["agent_messages"] = state.messages

        return {"final_report": report}

    def build_graph(self) -> ExecutableGraph:
        """Constructs and compiles the full Supervisor-Critic State Graph."""
        graph = StateGraph()
        graph.add_node("dispatch", self.node_dispatch)
        graph.add_node("correlate", self.node_correlate)
        graph.add_node("safety", self.node_safety)
        graph.add_node("critic", self.node_critic)
        graph.add_node("reporting", self.node_reporting)

        graph.set_entry_point("dispatch")
        graph.add_edge("dispatch", "correlate")
        graph.add_conditional_edges(
            "correlate",
            self.route_negotiation,
            {"negotiate": "safety", "safety": "safety"}
        )
        graph.add_edge("safety", "critic")
        graph.add_edge("critic", "reporting")
        graph.set_finish_point("reporting")

        return graph.compile()
