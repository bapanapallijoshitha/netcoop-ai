import os
import pytest
from backend.services.messages import compute_signature, verify_signature, sign_message, validate_finding, corrupt_message
from backend.services.registry import GLOBAL_AGENT_REGISTRY, AgentRecord
from backend.orchestrator import diagnose_sync
from backend.data.scenarios import SCENARIOS


@pytest.fixture(autouse=True)
def cleanup_registry():
    # Make sure test agent is cleaned up after tests
    yield
    GLOBAL_AGENT_REGISTRY.unregister("test_custom_agent")


def test_compute_and_verify_signature():
    secret = "netcoop-super-secret-key-2026"
    msg = {
        "message_id": "MSG-001",
        "incident_id": "INC-001",
        "source_agent": "telemetry_agent",
        "target_agent": "fault_correlation_agent",
        "message_type": "finding",
        "timestamp": "2026-11-01T10:00:00Z",
        "schema_version": "1.0",
        "payload": {}
    }
    sig = compute_signature(msg, secret)
    assert isinstance(sig, str) and len(sig) == 64

    # Envelope with valid signature
    signed_msg = {**msg, "signature": sig}
    assert verify_signature(signed_msg, secret) is True

    # Tampered message content
    tampered_msg = {**signed_msg, "timestamp": "2026-11-01T10:05:00Z"}
    assert verify_signature(tampered_msg, secret) is False

    # Tampered signature
    bad_sig_msg = {**signed_msg, "signature": "0" * 64}
    assert verify_signature(bad_sig_msg, secret) is False


def test_registered_agent_signing_enforcement(monkeypatch):
    monkeypatch.setenv("NETCOOP_SECRET", "test-secret-42")

    # Register external agent
    GLOBAL_AGENT_REGISTRY.register(AgentRecord(
        name="test_custom_agent",
        role="External test agent",
        transport="rest"
    ))

    msg = {
        "message_id": "MSG-TEST-1",
        "incident_id": "INC-100",
        "source_agent": "test_custom_agent",
        "target_agent": "fault_correlation_agent",
        "message_type": "finding",
        "timestamp": "2026-11-01T10:00:00Z",
        "schema_version": "1.0",
        "payload": {
            "finding_id": "FIND-1",
            "severity": "medium",
            "confidence": 0.8,
            "observations": ["high latency"],
            "hypotheses": [],
            "evidence": []
        }
    }

    # 1. Unsigned message from registered agent when NETCOOP_SECRET is set -> rejected
    errs_unsigned = validate_finding(msg)
    assert any("Missing required HMAC-SHA256 signature" in e for e in errs_unsigned)

    # 2. Tampered signature -> rejected
    msg_tampered = {**msg, "signature": "bad_signature_deadbeef"}
    errs_tampered = validate_finding(msg_tampered)
    assert any("Invalid HMAC-SHA256 signature" in e for e in errs_tampered)

    # 3. Valid signature -> accepted
    msg_signed = sign_message(dict(msg))
    errs_valid = validate_finding(msg_signed)
    assert errs_valid == []


def test_corrupt_bad_signature_mode():
    msg = {
        "message_id": "MSG-CORR-1",
        "incident_id": "INC-100",
        "source_agent": "telemetry_agent",
        "target_agent": "fault_correlation_agent",
        "message_type": "finding",
        "timestamp": "2026-11-01T10:00:00Z",
        "schema_version": "1.0",
        "payload": {
            "finding_id": "FIND-1",
            "severity": "medium",
            "confidence": 0.8,
            "observations": ["normal"],
            "hypotheses": [],
            "evidence": []
        }
    }
    corrupt_message(msg, "bad_signature")
    assert "signature" in msg
    errs = validate_finding(msg)
    assert any("Invalid HMAC-SHA256 signature" in e for e in errs)


def test_corrupt_bad_signature_in_pipeline():
    # Injected bad signature into telemetry_agent via corrupt parameter
    r = diagnose_sync(SCENARIOS["link_congestion"], corrupt={"telemetry_agent": "bad_signature"})
    # Orchestrator should reject the corrupted message and continue
    assert len(r["rejected_messages"]) == 1
    assert r["rejected_messages"][0]["agent"] == "telemetry_agent"
    assert any("signature" in e.lower() for e in r["rejected_messages"][0]["errors"])
    # Pipeline still reaches a diagnosis using remaining agents
    assert r["status"] in ("diagnosed", "partial_diagnosis")

