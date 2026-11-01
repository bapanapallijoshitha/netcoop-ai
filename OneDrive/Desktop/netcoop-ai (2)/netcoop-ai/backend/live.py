"""Live mode: probe a network address, diagnose the measurements with the multi-agent pipeline,
locate the lag, collect real Wi-Fi telemetry, and correlate user-reported symptoms."""
from typing import Optional
from .orchestrator import Orchestrator
from .services.lag import locate
from .services.probe import run_probe_async


def extract_symptoms(text: Optional[str]) -> dict:
    """Extracts symptom categories and matching metrics from user problem description."""
    if not text:
        return {"reported": False, "symptoms": [], "highlight_metrics": []}
    t = text.lower()
    symptoms = []
    highlight_metrics = []
    if any(w in t for w in ["slow", "lag", "delay", "buffer", "buffering", "ping", "high latency", "youtube"]):
        symptoms.append("High latency / streaming buffering")
        highlight_metrics.extend(["latency_ms", "jitter_ms", "packet_loss_pct", "link_utilization_pct"])
    if any(w in t for w in ["drop", "disconnect", "disconnecting", "weak", "wifi", "wi-fi", "range", "signal"]):
        symptoms.append("Weak wireless signal / frequent disconnections")
        highlight_metrics.extend(["wifi_signal_dbm", "retransmission_pct", "packet_loss_pct"])
    if any(w in t for w in ["dns", "resolve", "website", "open", "cannot load", "url", "domain"]):
        symptoms.append("DNS resolution / service failure")
        highlight_metrics.extend(["dns_failures_pct", "dhcp_failures_pct"])
    if any(w in t for w in ["down", "unreachable", "offline", "dead"]):
        symptoms.append("Device / gateway reachability failure")
        highlight_metrics.extend(["device_status", "packet_loss_pct"])

    return {
        "reported": True,
        "raw_text": text,
        "symptoms": symptoms,
        "highlight_metrics": sorted(list(set(highlight_metrics)))
    }


async def diagnose_address(target, port=None, count=10, trace=True, timeout=2.0,
                           problem_description=None, hybrid=False, real_host=False,
                           scenario=None, **orch_kw) -> dict:
    probe = await run_probe_async(target, port=port, count=count, trace=trace, timeout=timeout,
                                  hybrid=hybrid, real_host=real_host, scenario=scenario)
    
    # Run through the multi-agent orchestrator
    orch = Orchestrator(**orch_kw)
    report = await orch.run(probe["telemetry"])
    
    lag = locate(probe)
    t, d, w = probe["tcp"], probe["dns"], probe.get("wifi", {})
    
    report["tested_scenario"] = scenario
    report["problem_description"] = problem_description
    report["symptom_analysis"] = extract_symptoms(problem_description)
    report["telemetry_mode"] = "hybrid" if hybrid else "real_live" if real_host else "live"
    
    report["live_probe"] = {
        "target": probe["target"],
        "resolved_ip": probe["ip"],
        "port": t["port"],
        "port_state": t["port_state"],
        "dns": {k: d[k] for k in ("performed", "first_ms", "failures", "attempts", "error")},
        "tcp": {k: t[k] for k in ("sent", "received", "loss_pct", "avg_ms", "min_ms", "max_ms", "p95_ms", "jitter_ms")},
        "wifi": w,
        "trace_tool": probe["path"].get("tool"),
        "trace_reached": probe["path"].get("reached"),
        "duration_s": probe["duration_s"],
        "telemetry_sent_to_agents": probe["telemetry"]
    }
    report["lag_analysis"] = lag
    
    top = lag["possible_cases"][0] if lag["possible_cases"] and not lag["healthy"] else None
    report["live_verdict"] = {
        "status": "healthy" if lag["healthy"] else "degraded" if top and top["likelihood"] < 0.75 else "fault",
        "headline": lag["verdict"],
        "most_likely_cause": top["cause"] if top else None,
        "likelihood": top["likelihood"] if top else None
    }
    
    # Limitations update
    extra_note = ("Live probe measures latency, jitter, loss, DNS and local Wi-Fi signal; "
                  + ("simulated AP infrastructure telemetry was merged (Hybrid Mode)." if hybrid else
                     "AP CPU/queue counters were not polled via SNMP (enable Hybrid Mode to simulate AP counters)."))
    report["limitations"] = list(report.get("limitations", [])) + [extra_note]
    
    return report
