"""Standalone External Agent for NetCoop AI.

Demonstrates real interoperability (Hackathon Problem Statement Section 4 & Evaluation 30%):
"Write a standalone script (a separate process) that registers over REST,
 receives/sends valid messages according to the documented protocol.
 Proves that agents from anywhere on the network can collaboratively join."

Run standalone:
    python external_agent.py
    python external_agent.py --url http://localhost:8000
"""
import argparse
import hashlib
import hmac
import json
import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict
import urllib.request
import urllib.error


EXTERNAL_AGENT_NAME = "external_rf_sensor_agent"


def discover_orchestrator_capabilities(base_url: str) -> Dict[str, Any]:
    """Query capability discovery endpoint."""
    url = f"{base_url.rstrip('/')}/api/agents"
    req = urllib.request.Request(url, headers={"User-Agent": "NetCoop-External-Agent/1.0"})
    with urllib.request.urlopen(req, timeout=0.6) as resp:
        return json.loads(resp.read().decode("utf-8"))


def register_with_orchestrator(base_url: str, agent_name: str = EXTERNAL_AGENT_NAME) -> Dict[str, Any]:
    """Registers external agent with NetCoop orchestrator before sending findings."""
    url = f"{base_url.rstrip('/')}/api/agents/register"
    data = json.dumps({
        "agent_name": agent_name,
        "capabilities": ["wifi_signal_dbm", "retransmission_pct"],
        "role": "External RF spectrum and wireless collision sensor"
    }).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", "User-Agent": "NetCoop-External-Agent/1.0"})
    with urllib.request.urlopen(req, timeout=1.5) as resp:
        return json.loads(resp.read().decode("utf-8"))


def analyze_rf_environment(telemetry: Dict[str, Any]) -> Dict[str, Any]:
    """External agent's domain analysis logic: RF interference & co-channel contention."""
    sig = telemetry.get("wifi_signal_dbm", -50)
    retrans = telemetry.get("retransmission_pct", 0)

    observations = []
    evidence = []
    severity = "normal"

    if sig <= -80:
        severity = "high"
        observations.append(f"Severe RF path loss detected (RSSI {sig} dBm <= -80 dBm threshold)")
        evidence.append({
            "metric": "wifi_signal_dbm",
            "value": sig,
            "unit": "dBm",
            "score": 0.95,
            "level": "critical",
            "interpretation": "Critical wireless signal attenuation",
            "weights": {"weak_wifi": 1.0}
        })

    if retrans >= 15:
        severity = "high"
        observations.append(f"Excessive 802.11 MAC frame collisions ({retrans}% retransmissions)")
        evidence.append({
            "metric": "retransmission_pct",
            "value": retrans,
            "unit": "%",
            "score": 0.90,
            "level": "critical",
            "interpretation": "High wireless frame collision rate",
            "weights": {"weak_wifi": 0.85, "link_congestion": 0.15}
        })

    return {
        "finding_id": f"FIND-EXT-{datetime.now(timezone.utc).strftime('%H%M%S')}",
        "severity": severity,
        "observations": observations or ["Wireless RF spectrum is clear"],
        "hypotheses": [
            {"cause": "weak_wifi", "label": "weak Wi-Fi signal or wireless interference", "confidence": 0.88}
        ] if evidence else [],
        "confidence": 0.88 if evidence else 0.1,
        "evidence": evidence,
        "extra": {"sensor_hardware": "External_Atheros_AR9271_Monitor", "band": "2.4GHz/5GHz"}
    }


def build_finding_envelope(incident_id: str, analysis: Dict[str, Any], task_id: str = "MSG-TASK-001") -> Dict[str, Any]:
    """Wraps domain analysis in an official NetCoop Schema 1.0 Message Envelope."""
    now_str = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    msg = {
        "message_id": f"MSG-EXT-{datetime.now(timezone.utc).strftime('%M%S')}",
        "incident_id": incident_id,
        "source_agent": EXTERNAL_AGENT_NAME,
        "target_agent": "fault_correlation_agent",
        "message_type": "finding",
        "timestamp": now_str,
        "schema_version": "1.0",
        "in_reply_to": task_id,
        "summary": f"External RF sensor observed {analysis['severity']} wireless interference",
        "payload": analysis
    }
    secret = os.environ.get("NETCOOP_SECRET")
    if secret:
        canonical = json.dumps(msg, sort_keys=True, separators=(',', ':'))
        msg["signature"] = hmac.new(secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()
    return msg


def submit_to_correlation(base_url: str, telemetry: Dict[str, Any], finding_envelope: Dict[str, Any]) -> Dict[str, Any]:
    """Submits external finding message to NetCoop correlation service over REST."""
    url = f"{base_url.rstrip('/')}/api/correlate"
    payload = {
        "telemetry": telemetry,
        "findings": [finding_envelope]
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", "User-Agent": "NetCoop-External-Agent/1.0"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_standalone_agent(base_url: str):
    print("=" * 64)
    print(f" NetCoop AI: External Standalone Agent ({EXTERNAL_AGENT_NAME})")
    print("=" * 64)
    print(f"[1] Connecting to NetCoop Orchestrator at: {base_url}")
    
    try:
        agents = discover_orchestrator_capabilities(base_url)
        print(f"[OK] Successfully connected! Discovered {len(agents)} active cluster agents:")
        for a in agents:
            print(f"     - {a['name']:24} (Schema {a.get('schema_version', '1.0')}) -> {', '.join(a.get('capabilities', [])[:2])}")
        
        reg_resp = register_with_orchestrator(base_url, EXTERNAL_AGENT_NAME)
        print(f"[OK] Registered agent '{EXTERNAL_AGENT_NAME}' with Orchestrator (Active: {len(reg_resp.get('active_registered_agents', []))})")
    except Exception as exc:
        print(f"[WARN] Could not reach HTTP server at {base_url} ({exc}). Running self-contained test.")
        return run_in_process_demo()

    # 2. Simulate edge telemetry sample with Wi-Fi interference
    incident_id = f"INC-EXT-{datetime.now(timezone.utc).strftime('%m%d%H%M')}"
    telemetry = {
        "schema_version": "1.0",
        "incident_id": incident_id,
        "device_id": "HOSTEL_AP_OUTDOOR_09",
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "wifi_signal_dbm": -84.0,
        "retransmission_pct": 22.0,
        "latency_ms": 170.0,
        "packet_loss_pct": 4.5,
        "queue_drops": 2
    }

    # 3. Analyze and construct message envelope
    print(f"\n[2] External Agent analyzing edge telemetry for device: {telemetry['device_id']}...")
    analysis = analyze_rf_environment(telemetry)
    envelope = build_finding_envelope(incident_id, analysis)
    print(f"[OK] Constructed Schema 1.0 Finding Envelope:")
    print(f"     Message ID:   {envelope['message_id']}")
    print(f"     Source Agent: {envelope['source_agent']}")
    print(f"     Target Agent: {envelope['target_agent']}")
    print(f"     Observations: {analysis['observations']}")

    # 4. Transmit over REST to correlation agent
    print(f"\n[3] Transmitting finding message to POST {base_url}/api/correlate...")
    report = submit_to_correlation(base_url, telemetry, envelope)
    
    print("\n[OK] Correlation Agent accepted external message and produced report:")
    print(f"     Incident ID:   {report['incident_id']}")
    print(f"     Status:        {report['status']}")
    print(f"     Root Cause:    {report['suspected_root_cause']}")
    print(f"     Confidence:    {report['confidence']:.2f}")
    print(f"     Evidence Used: {len(report.get('supporting_evidence', []))} items")
    print("\n[SUCCESS] Proved multi-agent interoperability: external agent seamlessly collaborated over REST!\n")
    return report


def run_in_process_demo():
    """Runs against the orchestrator directly if web server is offline."""
    from backend.orchestrator import Orchestrator, register_agent
    register_agent(EXTERNAL_AGENT_NAME)
    incident_id = "INC-EXT-LOCAL"
    telemetry = {
        "schema_version": "1.0", "incident_id": incident_id, "device_id": "HOSTEL_AP_OUTDOOR_09",
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "wifi_signal_dbm": -84.0, "retransmission_pct": 22.0, "latency_ms": 170.0, "packet_loss_pct": 4.5
    }
    analysis = analyze_rf_environment(telemetry)
    envelope = build_finding_envelope(incident_id, analysis)
    orch = Orchestrator(check_stale=False)
    report = orch.consolidate_external(telemetry, [envelope])
    print(f"[OK] In-process correlation: {report['status']} -> {report['suspected_root_cause']} (Confidence: {report['confidence']:.2f})")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="NetCoop AI External Interoperability Agent")
    parser.add_argument("--url", default="http://localhost:8000", help="Base URL of NetCoop REST API")
    args = parser.parse_args()
    run_standalone_agent(args.url)
