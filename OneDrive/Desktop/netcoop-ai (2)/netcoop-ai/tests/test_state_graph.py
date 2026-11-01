"""Tests for Phase 2: State-Graph Orchestration (Supervisor-Critic)."""
import asyncio
import pytest
from backend.agents.anomaly_agent import AnomalyDefenseAgent, TrafficEngineeringAgent
from backend.agents.critic_agent import RemediationCriticAgent
from backend.agents.security_agent import BlastRadiusAgent, SecurityRiskAgent
from backend.agents.supervisor_agent import CognitiveSupervisorAgent
from backend.agents.vector_memory_agent import VectorMemoryAgent
from backend.data.scenarios import SCENARIOS
from backend.orchestrator import Orchestrator
from backend.services.messages import (
    MESSAGE_TYPES,
    validate_veto,
    veto_message
)
from backend.services.state_graph import (
    DiagnosticGraphState,
    StateGraph,
    append_reducer,
    max_confidence_reducer,
    merge_dict_reducer,
    set_once_reducer
)


def test_veto_message_type_and_validation():
    """Veto message type is supported and properly validated in envelope."""
    assert "veto" in MESSAGE_TYPES
    v = veto_message(
        source_agent="remediation_critic_agent",
        target_agent="cognitive_supervisor",
        reason="Action destabilizes core distribution link",
        incident_id="INC-V001",
        risk_score=92.0
    )
    assert v["message_type"] == "veto"
    assert v["payload"]["risk_score"] == 92.0
    assert validate_veto(v) == []

    # Invalid veto (empty reason)
    v_bad = dict(v)
    v_bad["payload"] = {"reason": "   ", "risk_score": 50}
    assert len(validate_veto(v_bad)) > 0


def test_state_graph_reducers():
    """State graph reducers handle append, merge, max_confidence, and set_once correctly."""
    # Append reducer
    assert append_reducer(["a"], "b") == ["a", "b"]
    assert append_reducer(["a"], ["b", "c"]) == ["a", "b", "c"]

    # Merge reducer
    m = merge_dict_reducer({"k1": 1}, {"k2": 2})
    assert m == {"k1": 1, "k2": 2}

    # Set once reducer
    assert set_once_reducer("EXISTING", "NEW") == "EXISTING"
    assert set_once_reducer(None, "INITIAL") == "INITIAL"

    # Max confidence reducer
    h1 = [{"cause": "link_congestion", "confidence": 0.70}]
    h2 = [{"cause": "link_congestion", "confidence": 0.90}, {"cause": "interface_fault", "confidence": 0.50}]
    merged_h = max_confidence_reducer(h1, h2)
    assert len(merged_h) == 2
    cong = next(h for h in merged_h if h["cause"] == "link_congestion")
    assert cong["confidence"] == 0.90


def test_blast_radius_and_security_risk():
    """BlastRadiusAgent identifies core dependencies; SecurityRiskAgent computes risk score & vetoes."""
    blast_agent = BlastRadiusAgent()
    sec_agent = SecurityRiskAgent()

    # Core switch with 3 dependents
    topo = {"CORE_SWITCH_01": ["DIST_SW_01", "DIST_SW_02", "HOSTEL_AP_05"]}
    blast = blast_agent.calculate_blast_radius("CORE_SWITCH_01", topo)
    assert blast["is_core"] is True
    assert blast["impacted_count"] == 4
    assert blast["blast_level"] == "critical"

    mock_state = DiagnosticGraphState(
        incident_id="INC-SEC",
        device_id="CORE_SWITCH_01",
        telemetry={"device_status": "down", "queue_drops": 250, "packet_loss_pct": 12.0}
    )
    assessment = sec_agent.assess_risk(mock_state, blast)
    assert assessment["risk_score"] > 70.0
    assert assessment["requires_human_approval"] is True
    assert assessment["isolation_veto"] is True


def test_remediation_critic_digital_twin_sandbox():
    """RemediationCriticAgent simulates post-fix model and returns approved or vetoed verdict."""
    critic = RemediationCriticAgent()
    telemetry = SCENARIOS["link_congestion"]

    # Normal approval
    review = critic.evaluate_plan("link_congestion", telemetry, isolation_veto=False)
    assert review["verdict"] == "approved"
    assert review["confidence"] >= 0.90
    assert review["sandbox_result"] is not None
    assert review["sandbox_result"]["post_remediation_report"]["status"] == "no_fault_detected"

    # Isolation veto by security guardrail
    vetoed_review = critic.evaluate_plan("link_congestion", telemetry, isolation_veto=True)
    assert vetoed_review["verdict"] == "vetoed"
    assert "Critic Veto" in vetoed_review["notes"]


def test_anomaly_defense_and_traffic_engineering():
    """AnomalyDefenseAgent detects statistical outliers; TrafficEngineeringAgent proposes rerouting."""
    anom_agent = AnomalyDefenseAgent(enabled=True)
    traffic_agent = TrafficEngineeringAgent(enabled=True)

    # Telemetry with extreme queue drops (1000)
    extreme_tel = {"link_utilization_pct": 98.0, "queue_drops": 1000, "latency_ms": 350.0}
    anom_res = anom_agent.detect_anomalies(extreme_tel)
    assert anom_res["is_anomalous"] is True
    assert anom_res["zero_day_risk"] in ("medium", "high")

    traffic_res = traffic_agent.analyze_traffic_paths(extreme_tel, "link_congestion")
    assert traffic_res["reroute_available"] is True
    assert "LAG" in traffic_res["suggested_action"]
    assert "AGGR_CORE_02" in traffic_res["alternate_path"]


def test_vector_memory_agent_search():
    """VectorMemoryAgent matches historical scenarios deterministically."""
    mem_agent = VectorMemoryAgent(log_dir="logs", samples_dir="samples")
    wifi_tel = SCENARIOS["weak_wifi"]
    matches = mem_agent.search(wifi_tel, top_k=2, min_similarity=0.4)
    assert isinstance(matches, list)
    if matches:
        assert matches[0]["similarity"] >= 0.4
        assert "cause_key" in matches[0]


def test_cognitive_supervisor_graph_execution():
    """CognitiveSupervisorAgent compiles StateGraph and executes end-to-end with all nodes."""
    async def _test():
        supervisor = CognitiveSupervisorAgent(log_dir="logs")
        graph = supervisor.build_graph()

        payload = SCENARIOS["link_congestion"]
        events = []

        def on_transition(evt):
            events.append(evt)

        final_state = await graph.invoke({"telemetry": payload}, on_event=on_transition)
        assert len(events) >= 4  # dispatch, correlate, safety, critic, reporting
        assert final_state.final_report is not None
        rep = final_state.final_report
        assert rep["status"] == "diagnosed"
        assert "congestion" in rep["suspected_root_cause"]
        assert rep.get("blast_radius") is not None
        assert rep.get("critic_review") is not None
        assert rep["critic_review"]["verdict"] == "approved"

    asyncio.run(_test())


def test_orchestrator_run_graph():
    """Orchestrator.run_graph executes StateGraph engine seamlessly."""
    async def _test():
        orch = Orchestrator(log_dir="logs")
        report = await orch.run_graph(SCENARIOS["interface_fault"])
        assert report["status"] == "diagnosed"
        assert "interface" in report["suspected_root_cause"].lower()
        assert "blast_radius" in report
        assert "critic_review" in report

    asyncio.run(_test())

