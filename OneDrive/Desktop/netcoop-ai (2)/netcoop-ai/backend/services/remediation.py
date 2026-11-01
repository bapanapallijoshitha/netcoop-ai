"""Automated remediation simulation service for NetCoop AI.

In accordance with Hackathon Problem Statement Section 4:
"Automated remediation OPTIONAL: May simulate corrective actions.
 Do not modify production campus infrastructure without explicit authorization."
"""
from copy import deepcopy
from typing import Dict, Any, List, Optional
from ..orchestrator import diagnose_sync


REMEDIATION_PLANS: Dict[str, Dict[str, Any]] = {
    "weak_wifi": {
        "title": "Wi-Fi AP Channel Switching & 5 GHz Band Steering",
        "description": "Remediates severe wireless interference and low RSSI by switching AP to an uncongested channel and steering client to 5 GHz.",
        "steps": [
            "Scan neighboring 2.4 GHz BSSIDs to detect co-channel interference",
            "Switch AP primary channel from congested channel 6 to clean channel 11",
            "Calibrate AP transmit power (+3 dBm EIRP boost)",
            "Steer client to 5 GHz (802.11ax) radio band for higher SNR"
        ],
        "metric_changes": {
            "wifi_signal_dbm": -58,
            "retransmission_pct": 1.5,
            "packet_loss_pct": 0.0,
            "latency_ms": 18.0,
            "jitter_ms": 3.0
        }
    },
    "link_congestion": {
        "title": "QoS Dynamic Queue Shaping & Bufferbloat Mitigation",
        "description": "Applies Weighted Fair Queuing (WFQ) and rate shaping on the egress uplink to drain bloated drop-tail buffers.",
        "steps": [
            "Identify top-talker bulk flows on congested egress interface",
            "Enable Weighted Fair Queuing (WFQ) with strict priority for interactive traffic",
            "Apply token-bucket rate shaper to cap non-critical background sync",
            "Expand transient burst buffer allocation from 64 to 256 packets to eliminate drops"
        ],
        "metric_changes": {
            "link_utilization_pct": 52.0,
            "queue_drops": 0,
            "latency_ms": 22.0,
            "jitter_ms": 4.0,
            "packet_loss_pct": 0.1
        }
    },
    "interface_fault": {
        "title": "Physical Interface Soft-Reset & Auto-Renegotiation",
        "description": "Clears hardware framing buffer, restarts auto-negotiation, and resets MTU to eliminate CRC and FCS packet corruption.",
        "steps": [
            "Issue soft-reset command to physical Ethernet MAC controller",
            "Renegotiate auto-MDIX and Full-Duplex 1000BASE-T link speed",
            "Flush corrupted CRC error counter and reset ring buffer pointers",
            "Verify transceiver optical/copper link signal integrity"
        ],
        "metric_changes": {
            "interface_errors": 0,
            "packet_loss_pct": 0.0,
            "latency_ms": 15.0,
            "jitter_ms": 2.5
        }
    },
    "dns_dhcp_issue": {
        "title": "DNS Resolver Cache Flush & Secondary Resolver Failover",
        "description": "Flushes stale local DNS cache and switches upstream resolution to verified secondary nameservers.",
        "steps": [
            "Flush corrupted operating system and local router DNS client cache",
            "Switch primary forwarder to campus secondary HA resolver (1.1.1.1 / 8.8.8.8)",
            "Send DHCP INFORM request to verify default lease parameters",
            "Re-probe DNS resolution latency across 5 canonical campus endpoints"
        ],
        "metric_changes": {
            "dns_failures_pct": 0.0,
            "dhcp_failures_pct": 0.0
        }
    },
    "device_overload": {
        "title": "Control-Plane Process Throttling & Memory Garbage Collection",
        "description": "Throttles background SNMP/telemetry polling routines and triggers memory reclaim on routing engines.",
        "steps": [
            "Throttle high-frequency SNMP/gNMI telemetry collection rate",
            "Signal routing process daemon to trigger explicit memory garbage collection",
            "Isolate runaway control-plane tasks to non-forwarding core",
            "Verify CPU temperature and core clock frequency stabilization"
        ],
        "metric_changes": {
            "cpu_utilization_pct": 34.0,
            "memory_utilization_pct": 48.0,
            "queue_drops": 0,
            "latency_ms": 22.0,
            "jitter_ms": 3.0,
            "packet_loss_pct": 0.0
        }
    },
    "device_down": {
        "title": "Power-over-Ethernet (PoE) Remote Cycle & Standby Link Failover",
        "description": "Performs a clean remote PoE power cycle on the unresponsive device and activates standby upstream route.",
        "steps": [
            "Trigger PoE port power bounce (cut power for 5s and re-enable)",
            "Switch default gateway route to redundant VRRP/HSRP standby router",
            "Wait for device bootloader self-test and management agent heartbeat",
            "Verify bidirectional ping and management reachability"
        ],
        "metric_changes": {
            "device_status": "up",
            "packet_loss_pct": 0.0,
            "latency_ms": 20.0,
            "jitter_ms": 3.0
        }
    }
}


def get_remediation_plan(cause: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Returns canonical remediation plan dictionary for a diagnosed root cause."""
    if not cause:
        return None
    c = str(cause).lower()
    if "wifi" in c or "wireless" in c:
        return REMEDIATION_PLANS.get("weak_wifi")
    elif "congestion" in c or "queue" in c:
        return REMEDIATION_PLANS.get("link_congestion")
    elif "interface" in c or "crc" in c or "error" in c:
        return REMEDIATION_PLANS.get("interface_fault")
    elif "dns" in c or "dhcp" in c:
        return REMEDIATION_PLANS.get("dns_dhcp_issue")
    elif "overload" in c or "cpu" in c or "memory" in c:
        return REMEDIATION_PLANS.get("device_overload")
    elif "down" in c:
        return REMEDIATION_PLANS.get("device_down")
    return REMEDIATION_PLANS.get(c)


def _run_diagnosis_safely(payload: Dict[str, Any]) -> Dict[str, Any]:
    try:
        import asyncio
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop and loop.is_running():
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(diagnose_sync, payload).result()
    return diagnose_sync(payload)


def simulate_remediation(telemetry_payload: Dict[str, Any], suspected_cause: Optional[str] = None) -> Dict[str, Any]:
    """Simulates applying a corrective action for the identified fault.
    
    Returns the remediation plan, before/after telemetry metrics, and the
    resulting post-remediation diagnostic report.
    """
    cause = (suspected_cause or "").lower()
    
    # Map common aliases or variations
    if "wifi" in cause or "wireless" in cause:
        plan_key = "weak_wifi"
    elif "congestion" in cause or "queue" in cause:
        plan_key = "link_congestion"
    elif "interface" in cause or "crc" in cause or "error" in cause:
        plan_key = "interface_fault"
    elif "dns" in cause or "dhcp" in cause:
        plan_key = "dns_dhcp_issue"
    elif "overload" in cause or "cpu" in cause or "memory" in cause:
        plan_key = "device_overload"
    elif "down" in cause:
        plan_key = "device_down"
    else:
        plan_key = "link_congestion"  # fallback default plan

    plan = REMEDIATION_PLANS.get(plan_key, REMEDIATION_PLANS["link_congestion"])
    
    # Clone and record initial state
    before_metrics = {}
    remediated_telemetry = deepcopy(telemetry_payload)
    
    # Track the metrics that change
    for k, v in plan["metric_changes"].items():
        if k in remediated_telemetry:
            before_metrics[k] = remediated_telemetry[k]
        remediated_telemetry[k] = v

    # Re-run multi-agent diagnosis on the post-remediation telemetry safely
    post_report = _run_diagnosis_safely(remediated_telemetry)
    
    # Compare before and after values for visual presentation
    metric_comparison: List[Dict[str, Any]] = []
    for k, new_v in plan["metric_changes"].items():
        old_v = before_metrics.get(k, telemetry_payload.get(k, "N/A"))
        metric_comparison.append({
            "metric": k,
            "before": old_v,
            "after": new_v
        })

    return {
        "status": "remediated_simulated",
        "action_taken": plan["title"],
        "description": plan["description"],
        "steps_executed": plan["steps"],
        "metric_comparison": metric_comparison,
        "post_remediation_telemetry": remediated_telemetry,
        "post_remediation_report": post_report,
        "note": "Simulated corrective action. Production campus infrastructure was not modified."
    }
