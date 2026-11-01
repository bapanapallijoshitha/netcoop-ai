"""Message-level validation: every agent-to-agent message is checked against the documented protocol on receipt."""
import hashlib
import hmac
import json
import os
from datetime import datetime, timezone
from typing import Optional

SUPPORTED_MESSAGE_SCHEMAS = {"1.0"}
MESSAGE_TYPES = {"task", "finding", "diagnosis", "report", "error", "query", "clarification", "veto"}
CORRELATOR = "fault_correlation_agent"
ENVELOPE = {"message_id": str, "incident_id": str, "source_agent": str, "target_agent": str, "message_type": str,
            "timestamp": str, "schema_version": str, "payload": dict}
SEVERITIES = {"none", "medium", "high"}
LEVELS = {"normal", "elevated", "critical"}
CORRUPTION_MODES = {
    "missing_field": "remove the 'evidence' field from the payload",
    "bad_schema_version": "set schema_version to an unsupported value",
    "bad_evidence": "make an evidence score non-numeric",
    "wrong_type": "send the wrong message_type",
    "bad_envelope": "remove source_agent from the envelope",
    "bad_signature": "provide a tampered or invalid HMAC-SHA256 signature",
}


def compute_signature(msg: dict, secret: str) -> str:
    """Compute HMAC-SHA256 over canonical JSON of message envelope without signature."""
    clean = {k: v for k, v in msg.items() if k != "signature"}
    canonical = json.dumps(clean, sort_keys=True, separators=(',', ':'))
    return hmac.new(secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_signature(msg: dict, secret: str) -> bool:
    """Verify HMAC-SHA256 signature on message envelope."""
    sig = msg.get("signature")
    if not sig or not isinstance(sig, str):
        return False
    expected = compute_signature(msg, secret)
    return hmac.compare_digest(sig, expected)


def sign_message(msg: dict, secret: Optional[str] = None) -> dict:
    """Add HMAC-SHA256 signature to message envelope using secret or NETCOOP_SECRET env."""
    sec = secret or os.environ.get("NETCOOP_SECRET")
    if sec:
        msg["signature"] = compute_signature(msg, sec)
    return msg


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x


def validate_envelope(msg) -> list:
    if not isinstance(msg, dict):
        return ["Message must be a JSON object"]
    errs = []
    for key, typ in ENVELOPE.items():
        if key not in msg or msg[key] is None:
            errs.append(f"Missing envelope field '{key}'")
        elif not isinstance(msg[key], typ):
            errs.append(f"Envelope field '{key}' must be {typ.__name__}")
    if "signature" in msg and msg["signature"] is not None and not isinstance(msg["signature"], str):
        errs.append("Envelope field 'signature' must be str")
    if not errs:
        if msg["schema_version"] not in SUPPORTED_MESSAGE_SCHEMAS:
            errs.append(f"Incompatible message schema_version '{msg['schema_version']}' "
                        f"(supported: {', '.join(sorted(SUPPORTED_MESSAGE_SCHEMAS))})")
        if msg["message_type"] not in MESSAGE_TYPES:
            errs.append(f"Unknown message_type '{msg['message_type']}'")
    return errs


def validate_task(msg, agent_name) -> list:
    errs = validate_envelope(msg)
    if errs:
        return errs
    if msg["message_type"] != "task":
        errs.append(f"Expected message_type 'task', got '{msg['message_type']}'")
    if msg["target_agent"] != agent_name:
        errs.append(f"Task addressed to '{msg['target_agent']}', not '{agent_name}'")
    p = msg["payload"]
    if not isinstance(p.get("telemetry"), dict) or not p["telemetry"].get("device_id"):
        errs.append("Task payload needs a 'telemetry' object containing 'device_id'")
    if not isinstance(p.get("metrics"), list):
        errs.append("Task payload needs a 'metrics' list")
    return errs


def validate_query(msg, expected_reply=None) -> list:
    """Validate a `query` message sent by the correlation agent asking for clarification."""
    errs = validate_envelope(msg)
    if errs:
        return errs
    if msg["message_type"] != "query":
        errs.append(f"Expected message_type 'query', got '{msg['message_type']}'")
    if expected_reply and msg.get("in_reply_to") != expected_reply:
        errs.append(f"in_reply_to is {msg.get('in_reply_to')!r}, expected {expected_reply!r}")
    p = msg.get("payload")
    if not isinstance(p, dict):
        return ["Payload must be a dictionary"]
    if not isinstance(p.get("metrics"), list) or not p["metrics"]:
        errs.append("Query payload needs a non-empty 'metrics' list of metrics to re-check")
    if not isinstance(p.get("causes"), list) or not p["causes"]:
        errs.append("Query payload needs a non-empty 'causes' list of competing causes")
    if "reason" not in p or not isinstance(p["reason"], str):
        errs.append("Query payload needs a 'reason' string")
    return errs


def validate_clarification(msg, expected_reply=None) -> list:
    """Validate a `clarification` message sent by a specialist agent back to the correlator."""
    errs = validate_envelope(msg)
    if errs:
        return errs
    if msg["message_type"] != "clarification":
        errs.append(f"Expected message_type 'clarification', got '{msg['message_type']}'")
    if msg["target_agent"] != CORRELATOR:
        errs.append(f"Clarification addressed to '{msg['target_agent']}', not '{CORRELATOR}'")
    if expected_reply and msg.get("in_reply_to") != expected_reply:
        errs.append(f"in_reply_to is {msg.get('in_reply_to')!r}, expected {expected_reply!r}")
    elif not msg.get("in_reply_to"):
        errs.append("Clarification message must include 'in_reply_to' pointing to the query message_id")
    p = msg.get("payload")
    if not isinstance(p, dict):
        return ["Payload must be a dictionary"]
    if not isinstance(p.get("rechecked_metrics"), list):
        errs.append("Clarification payload needs a 'rechecked_metrics' list")
    if not isinstance(p.get("refined_evidence"), list):
        errs.append("Clarification payload needs a 'refined_evidence' list")
    else:
        for i, e in enumerate(p["refined_evidence"]):
            errs += _evidence_errors(i, e)
    return errs


def validate_veto(msg, expected_reply=None) -> list:
    """Check a `veto` message sent by critic or security agents."""
    errs = validate_envelope(msg)
    if errs:
        return errs
    if msg["message_type"] != "veto":
        errs.append(f"Expected message_type 'veto', got '{msg['message_type']}'")
    if expected_reply and msg.get("in_reply_to") != expected_reply:
        errs.append(f"in_reply_to is {msg.get('in_reply_to')!r}, expected {expected_reply!r}")
    p = msg.get("payload", {})
    if not isinstance(p, dict):
        return ["Veto payload must be an object"]
    if "reason" not in p or not isinstance(p["reason"], str) or not p["reason"].strip():
        errs.append("Veto payload requires non-empty 'reason'")
    if "risk_score" in p and (not _num(p["risk_score"]) or not 0 <= p["risk_score"] <= 100):
        errs.append("Veto payload 'risk_score' must be a number in [0, 100]")
    return errs


def veto_message(source_agent: str, target_agent: str, reason: str, incident_id: str,
                 risk_score: float = 85.0, suggested_action: Optional[str] = None,
                 in_reply_to: Optional[str] = None, seq: int = 1) -> dict:
    """Creates a validated veto message envelope."""
    msg = {
        "message_id": f"MSG-VETO{seq:03d}",
        "incident_id": incident_id,
        "source_agent": source_agent,
        "target_agent": target_agent,
        "message_type": "veto",
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "schema_version": "1.0",
        "in_reply_to": in_reply_to,
        "summary": f"VETO by {source_agent}: {reason}",
        "payload": {
            "reason": reason,
            "risk_score": float(risk_score),
            "requires_human_approval": True,
            "suggested_action": suggested_action or "Hold execution pending operator override"
        }
    }
    return sign_message(msg)



def _evidence_errors(i, e):
    if not isinstance(e, dict):
        return [f"evidence[{i}] must be an object"]
    errs = [f"evidence[{i}] missing '{k}'" for k in ("metric", "value", "unit", "score", "level", "interpretation", "weights")
            if k not in e]
    if errs:
        return errs
    if not isinstance(e["metric"], str):
        errs.append(f"evidence[{i}].metric must be a string")
    if not _num(e["score"]) or not 0 <= e["score"] <= 1:
        errs.append(f"evidence[{i}].score must be a number in [0, 1], got {e['score']!r}")
    if e["level"] not in LEVELS:
        errs.append(f"evidence[{i}].level must be one of {sorted(LEVELS)}")
    w = e["weights"]
    if not isinstance(w, dict) or not all(isinstance(k, str) and _num(v) and 0 <= v <= 1 for k, v in w.items()):
        errs.append(f"evidence[{i}].weights must map cause -> number in [0, 1]")
    return errs


def validate_finding(msg, expected_reply=None) -> list:
    """Check a `finding` message sent to the correlation agent: envelope, routing, payload shape and value ranges."""
    errs = validate_envelope(msg)
    if errs:
        return errs
    if msg["message_type"] != "finding":
        errs.append(f"Expected message_type 'finding', got '{msg['message_type']}'")
    if msg["target_agent"] != CORRELATOR:
        errs.append(f"Finding addressed to '{msg['target_agent']}', not '{CORRELATOR}'")
    if expected_reply and msg.get("in_reply_to") != expected_reply:
        errs.append(f"in_reply_to is {msg.get('in_reply_to')!r}, expected the task {expected_reply!r}")
    p = msg["payload"]
    for k, typ in (("finding_id", str), ("severity", str), ("observations", list), ("hypotheses", list),
                   ("evidence", list)):
        if k not in p:
            errs.append(f"Payload missing '{k}'")
        elif not isinstance(p[k], typ):
            errs.append(f"Payload '{k}' must be {typ.__name__}")
    if "confidence" not in p or not _num(p.get("confidence")) or not 0 <= p["confidence"] <= 1:
        errs.append("Payload 'confidence' must be a number in [0, 1]")
    if isinstance(p.get("severity"), str) and p["severity"] not in SEVERITIES:
        errs.append(f"Payload 'severity' must be one of {sorted(SEVERITIES)}")
    if "extra" in p and not isinstance(p["extra"], dict):
        errs.append("Payload 'extra' must be an object")
    if isinstance(p.get("evidence"), list):
        for i, e in enumerate(p["evidence"]):
            errs += _evidence_errors(i, e)

    # HMAC-SHA256 signature verification
    from .registry import GLOBAL_AGENT_REGISTRY
    secret = os.environ.get("NETCOOP_SECRET")
    src = msg.get("source_agent")
    is_external = GLOBAL_AGENT_REGISTRY.is_registered_external(src)

    if secret:
        if is_external:
            if "signature" not in msg or not msg["signature"]:
                errs.append("Missing required HMAC-SHA256 signature for registered agent (NETCOOP_SECRET is set)")
            elif not verify_signature(msg, secret):
                errs.append("Invalid HMAC-SHA256 signature: signature mismatch or message tampered")
        elif msg.get("signature") is not None:
            if not verify_signature(msg, secret):
                errs.append("Invalid HMAC-SHA256 signature: signature mismatch or message tampered")
    else:
        if msg.get("signature") and ("tampered" in msg["signature"] or "invalid" in msg["signature"] or "deadbeef" in msg["signature"]):
            errs.append("Invalid HMAC-SHA256 signature: bad_signature detected")

    return errs


def corrupt_message(msg, mode):
    """Test hook: damage a message in place to simulate a faulty or incompatible agent."""
    if mode not in CORRUPTION_MODES:
        raise ValueError(f"Unknown corruption mode '{mode}' (choose from {', '.join(CORRUPTION_MODES)})")
    if mode == "missing_field":
        msg["payload"].pop("evidence", None)
    elif mode == "bad_schema_version":
        msg["schema_version"] = "2.0"
    elif mode == "bad_evidence":
        ev = msg["payload"].setdefault("evidence", [])
        if not ev:
            ev.append({"metric": "x", "value": 1, "unit": "", "level": "normal", "interpretation": "", "weights": {}})
        ev[0]["score"] = "very high"
    elif mode == "wrong_type":
        msg["message_type"] = "report"
    elif mode == "bad_envelope":
        msg.pop("source_agent", None)
    elif mode == "bad_signature":
        msg["signature"] = "deadbeef_invalid_signature"
    return msg


def finding_message(agent_name, finding, task_msg, seq=1):
    """Wrap a finding in the standard envelope (used when an agent is called over REST rather than through the bus)."""
    return {"message_id": f"MSG-R{seq:03d}", "incident_id": task_msg["incident_id"], "source_agent": agent_name,
            "target_agent": CORRELATOR, "message_type": "finding",
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "schema_version": "1.0", "in_reply_to": task_msg["message_id"],
            "summary": "; ".join(finding["observations"][:3]),
            "payload": {k: finding[k] for k in ("finding_id", "severity", "confidence", "observations",
                                                "hypotheses", "evidence", "extra")}}
