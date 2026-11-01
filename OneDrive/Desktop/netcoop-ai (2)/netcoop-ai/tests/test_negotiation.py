"""Tests for Two-Way Agent Negotiation Protocol (Query & Clarification)."""
import pytest
from backend.data.scenarios import SCENARIOS
from backend.orchestrator import Orchestrator, diagnose_sync
from backend.services.messages import (
    MESSAGE_TYPES,
    validate_query,
    validate_clarification,
    validate_envelope
)


def test_message_types_includes_query_and_clarification():
    assert "query" in MESSAGE_TYPES
    assert "clarification" in MESSAGE_TYPES


def test_validate_query_payload_rules():
    base_query = {
        "message_id": "MSG-Q001",
        "incident_id": "INC-TEST",
        "source_agent": "fault_correlation_agent",
        "target_agent": "infrastructure_agent",
        "message_type": "query",
        "timestamp": "2026-11-01T00:00:00Z",
        "schema_version": "1.0",
        "summary": "Re-check queue drops",
        "payload": {
            "causes": ["link_congestion", "interface_fault"],
            "metrics": ["queue_drops", "interface_errors"],
            "reason": "Margin < 0.10 near-tie"
        }
    }
    # Valid query
    assert validate_query(base_query) == []

    # Wrong message type
    bad_type = dict(base_query, message_type="task")
    assert any("Expected message_type 'query'" in e for e in validate_query(bad_type))

    # Missing metrics
    bad_metrics = dict(base_query, payload={"causes": ["link_congestion"], "reason": "test"})
    assert any("needs a non-empty 'metrics' list" in e for e in validate_query(bad_metrics))

    # Missing causes
    bad_causes = dict(base_query, payload={"metrics": ["queue_drops"], "reason": "test"})
    assert any("needs a non-empty 'causes' list" in e for e in validate_query(bad_causes))


def test_validate_clarification_payload_rules():
    base_clarif = {
        "message_id": "MSG-C001",
        "incident_id": "INC-TEST",
        "source_agent": "infrastructure_agent",
        "target_agent": "fault_correlation_agent",
        "message_type": "clarification",
        "timestamp": "2026-11-01T00:00:00Z",
        "schema_version": "1.0",
        "in_reply_to": "MSG-Q001",
        "summary": "Clarification on queue drops",
        "payload": {
            "rechecked_metrics": ["queue_drops"],
            "refined_evidence": [
                {
                    "metric": "queue_drops",
                    "value": 80,
                    "unit": "",
                    "score": 0.75,
                    "level": "elevated",
                    "interpretation": "Queue drops are moderately elevated",
                    "weights": {"link_congestion": 1.0}
                }
            ],
            "assessment": "Interface queue buffer moderately loaded"
        }
    }
    # Valid clarification
    assert validate_clarification(base_clarif) == []

    # Missing in_reply_to
    no_reply = dict(base_clarif)
    no_reply.pop("in_reply_to", None)
    assert any("in_reply_to" in e for e in validate_clarification(no_reply))

    # Bad evidence item
    bad_ev = dict(base_clarif)
    bad_ev["payload"] = {
        "rechecked_metrics": ["queue_drops"],
        "refined_evidence": [{"metric": "queue_drops", "value": 80}]
    }
    assert len(validate_clarification(bad_ev)) > 0


def test_two_way_negotiation_executed_on_contested_findings():
    """In conflicting_findings, top two causes are contested within 0.10 confidence.
    Orchestrator must execute a two-way negotiation: query -> clarification."""
    report = diagnose_sync(SCENARIOS["conflicting_findings"])
    
    # 1. Negotiation recorded in report
    neg = report.get("negotiation")
    assert neg is not None, "Negotiation must be recorded in report for contested hypotheses"
    assert neg["negotiated"] is True
    assert neg["rounds"] == 1
    assert neg["queried_agent"] in ("telemetry_agent", "infrastructure_agent")
    assert "before_confidence" in neg
    assert "after_confidence" in neg

    # 2. Both query and clarification messages exist on the bus
    messages = report["agent_messages"]
    query_msgs = [m for m in messages if m["message_type"] == "query"]
    clarif_msgs = [m for m in messages if m["message_type"] == "clarification"]

    assert len(query_msgs) == 1, "Exactly one query message must be sent"
    assert len(clarif_msgs) == 1, "Exactly one clarification message must be returned"

    q = query_msgs[0]
    c = clarif_msgs[0]

    assert q["source_agent"] == "fault_correlation_agent"
    assert q["target_agent"] == neg["queried_agent"]
    assert c["source_agent"] == neg["queried_agent"]
    assert c["target_agent"] == "fault_correlation_agent"
    assert c["in_reply_to"] == q["message_id"]

    # 3. Both messages strictly pass protocol validation
    assert validate_query(q) == []
    assert validate_clarification(c) == []


def test_no_negotiation_on_clear_cut_diagnosis():
    """Clear winners (e.g. normal or standard link congestion) do not trigger negotiation."""
    normal_rep = diagnose_sync(SCENARIOS["normal"])
    assert normal_rep.get("negotiation") is None

    clear_rep = diagnose_sync(SCENARIOS["link_congestion"])
    assert clear_rep.get("negotiation") is None
