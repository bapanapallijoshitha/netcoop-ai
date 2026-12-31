"""NetCoop AI: One-Command Hackathon Demonstration Script.

Walks through every key evaluation capability in ~10 seconds:
  1. Multi-Agent Fault Diagnosis & 10-Field Report Generation
  2. Protocol Interoperability & Self-Healing Legacy Schema Adaptation
  3. Evidence Conflict Resolution & Calibration
  4. Authentic Real Hardware & Network Telemetry Probing
  5. Automated Corrective Remediation Simulation (Option A)

Run via:
    python demo.py
"""
import sys
import time
from backend.orchestrator import diagnose_sync
from backend.data.scenarios import SCENARIOS
from backend.services.remediation import simulate_remediation
from backend.services.real_telemetry import collect_real_telemetry


def print_banner(text: str):
    print("\n" + "=" * 68)
    print(f" {text}")
    print("=" * 68)


def demo():
    print_banner("NetCoop AI: Multi-Agent Network Fault Diagnosis Demo")
    print("IIT Bhubaneswar Campus Network Diagnostic & Interoperability Challenge\n")

    checks_passed = []

    # -------------------------------------------------------------------------
    # PART 1: Core Multi-Agent Fault Diagnosis
    # -------------------------------------------------------------------------
    print_banner("[1/5] Multi-Agent Fault Diagnosis: Link Congestion Scenario")
    payload = SCENARIOS["link_congestion"]
    print(f"Input Telemetry (Device: {payload['device_id']}):")
    print(f"  - Latency: {payload['latency_ms']} ms | Queue Drops: {payload['queue_drops']} | Link Util: {payload['link_utilization_pct']}%")

    t0 = time.perf_counter()
    rep = diagnose_sync(payload)
    dt = (time.perf_counter() - t0) * 1000

    print(f"\n[Result in {dt:.1f}ms]")
    print(f"  Status:       {rep['status']}")
    print(f"  Root Cause:   {rep['suspected_root_cause']}")
    print(f"  Confidence:   {rep['confidence']:.2f} ({rep['confidence_level']})")
    print(f"  Active Agents: {', '.join(rep['agents_consulted'])}")
    print(f"  Evidence Used: {len(rep['supporting_evidence'])} metrics ({', '.join(e['metric'] for e in rep['supporting_evidence'][:3])})")
    print(f"  Top Action:   {rep['recommended_actions'][0]}")

    c1 = (rep["status"] == "diagnosed" and
          "congestion" in (rep.get("suspected_root_cause") or "").lower() and
          len(rep["supporting_evidence"]) >= 3 and
          all(k in rep for k in ["incident_id", "status", "suspected_root_cause", "confidence",
                                 "affected_devices", "supporting_evidence", "alternative_causes",
                                 "recommended_actions", "evidence_sources", "limitations"]))
    checks_passed.append(("Core Multi-Agent Diagnosis (10/10 Report Fields)", "PASS" if c1 else "FAIL"))
    print(f"  --> Verification: [{'PASS' if c1 else 'FAIL'}]")

    # -------------------------------------------------------------------------
    # PART 2: Protocol Interoperability & Self-Healing Legacy Schema
    # -------------------------------------------------------------------------
    print_banner("[2/5] Interoperability: Legacy Schema 0.9 Auto-Adaptation")
    legacy = SCENARIOS["legacy_schema_v0_9"]
    print(f"Input: Incompatible schema 0.9 with nested 'metrics' and latency in seconds ({legacy['metrics']['latency']} s)")

    rep_legacy = diagnose_sync(legacy)
    norm = rep_legacy.get("normalization", {})
    schema_trans = norm.get("schema", {})
    print(f"\n[Normalizer Adaptation]")
    print(f"  Schema Conversion: {schema_trans.get('detected')} -> {schema_trans.get('target')} (adapted: {schema_trans.get('adapted')})")
    latency_ev = next((e for e in rep_legacy["supporting_evidence"] if e.get("metric") == "latency_ms"), None)
    latency_val = latency_ev["value"] if latency_ev else "N/A"
    print(f"  Unit Converted:    latency {legacy['metrics']['latency']}s -> {latency_val}ms")
    print(f"  Diagnosis Result:  {rep_legacy['suspected_root_cause']} (Confidence: {rep_legacy['confidence']:.2f})")

    c2 = (schema_trans.get("detected") == "0.9" and
          schema_trans.get("target") == "1.0" and
          "congestion" in (rep_legacy.get("suspected_root_cause") or "").lower())
    checks_passed.append(("Legacy Schema 0.9 Self-Healing Adaptation", "PASS" if c2 else "FAIL"))
    print(f"  --> Verification: [{'PASS' if c2 else 'FAIL'}]")

    # -------------------------------------------------------------------------
    # PART 3: Conflict Resolution & Tie-Breaking
    # -------------------------------------------------------------------------
    print_banner("[3/5] Conflict Resolution: Resolving Competing Hypotheses")
    conflict = SCENARIOS["conflicting_findings"]
    print("Telemetry exhibits high utilization (86%) AND high interface errors (70).")

    rep_conf = diagnose_sync(conflict)
    cr = rep_conf.get("conflict_resolution")
    print(f"\n[Correlation Agent Resolution]")
    print(f"  Primary Winner:    {rep_conf['suspected_root_cause']}")
    if cr:
        print(f"  Runner-up:         {cr.get('runner_up')} (Margin: {cr.get('margin')})")
        print(f"  Decisive Metrics:  {', '.join(cr.get('decisive_evidence', []))}")
        print(f"  Uncertainty Flag:  {'Too close to call (Margin ' + str(cr.get('margin')) + ')' if cr.get('unresolved') else 'Clear Winner'}")
    print(f"  Calibrated Conf:   {rep_conf['confidence']:.2f} (Confidence penalised due to contested runner-up)")

    c3 = (cr is not None and
          cr.get("runner_up") is not None and
          cr.get("margin") is not None and
          rep_conf["confidence"] < rep["confidence"])
    checks_passed.append(("Conflict Resolution & Uncertainty Penalization", "PASS" if c3 else "FAIL"))
    print(f"  --> Verification: [{'PASS' if c3 else 'FAIL'}]")

    # -------------------------------------------------------------------------
    # PART 4: Real Hardware & Live Network Telemetry
    # -------------------------------------------------------------------------
    print_banner("[4/5] Real Data: Live Physical Host & Gateway Telemetry")
    try:
        real_data = collect_real_telemetry(target_host="gateway")
        print(f"Authentic Live Measurement from this PC:")
        print(f"  - Gateway Ping:    {real_data.get('latency_ms', 'N/A')} ms (Loss: {real_data.get('packet_loss_pct', 0)}%)")
        print(f"  - Host CPU & RAM:  CPU {real_data.get('cpu_utilization_pct', 'N/A')}% | RAM {real_data.get('memory_utilization_pct', 'N/A')}%")
        if "wifi_signal_dbm" in real_data:
            print(f"  - Wi-Fi Radio:     SSID '{real_data.get('ssid')}' | RSSI {real_data.get('wifi_signal_dbm')} dBm | Channel {real_data.get('channel')}")
        rep_real = diagnose_sync(real_data)
        print(f"  - Real Diagnosis:  {rep_real['status']} -> {rep_real.get('suspected_root_cause') or rep_real.get('conclusion')} (Conf: {rep_real['confidence']:.2f})")
        c4 = (isinstance(real_data, dict) and "cpu_utilization_pct" in real_data and rep_real["status"] in ("diagnosed", "no_fault_detected", "partial_diagnosis", "inconclusive"))
        ping_unreachable = float(real_data.get("packet_loss_pct", 0.0)) >= 100.0
    except Exception as exc:
        print(f"  [Real collection fallback]: {exc}")
        c4 = False
        ping_unreachable = False

    if not c4:
        c4_status = "FAIL"
    elif ping_unreachable:
        c4_status = "WARN"
        print("  [Note: Gateway ping was unreachable (100% packet loss); host metrics collected]")
    else:
        c4_status = "PASS"

    checks_passed.append(("Live Physical Host & Network Telemetry Probing", c4_status))
    print(f"  --> Verification: [{c4_status}]")

    # -------------------------------------------------------------------------
    # PART 5: Automated Remediation Simulation (Option A)
    # -------------------------------------------------------------------------
    print_banner("[5/5] Automated Corrective Remediation (Option A - Simulation)")
    print("Projecting domain-modeled remediation for 'weak_wifi' scenario...")
    print("[Note: Recovery is evaluated via simulated post-fix telemetry models to guarantee zero disruption to live network]")

    wifi_sample = SCENARIOS["weak_wifi"]
    rem = simulate_remediation(wifi_sample, "weak_wifi")

    print(f"Simulated Action: {rem['action_taken']}")
    for step in rem["steps_executed"]:
        print(f"  [x] {step}")

    print("\nProjected Metric Recovery (Before -> Simulated After):")
    for m in rem["metric_comparison"][:3]:
        print(f"  - {m['metric']:20}: {m['before']} -> {m['after']}")

    post_rep = rem["post_remediation_report"]
    print(f"\nSimulated Re-Diagnosis Verdict:")
    print(f"  Status:     {post_rep['status']} ({post_rep.get('suspected_root_cause') or post_rep.get('conclusion')})")
    print(f"  Confidence: {post_rep['confidence']:.2f}")
    print(f"  Safety:     {rem['note']}")

    c5 = ("remediated" in rem["status"] and
          len(rem["steps_executed"]) >= 2 and
          post_rep["status"] == "no_fault_detected")
    checks_passed.append(("Simulated Remediation Plan & Post-Fix Re-Diagnosis", "PASS" if c5 else "FAIL"))
    print(f"  --> Verification: [{'PASS' if c5 else 'FAIL'}]")

    # -------------------------------------------------------------------------
    # Summary & Programmatic Verification
    # -------------------------------------------------------------------------
    total_checks = len(checks_passed)
    passed_count = sum(1 for _, status in checks_passed if status == "PASS")
    warn_count = sum(1 for _, status in checks_passed if status == "WARN")
    failed_count = sum(1 for _, status in checks_passed if status == "FAIL")

    print("\n" + "-" * 68)
    print(" Capability Verification Summary:")
    for name, status in checks_passed:
        print(f"   [{status}] {name}")
    print("-" * 68)

    if failed_count == 0 and warn_count == 0:
        print_banner(f"DEMO COMPLETE: All {total_checks} Capabilities Programmatically Verified ({passed_count}/{total_checks})")
    elif failed_count == 0:
        print_banner(f"DEMO COMPLETE WITH WARNINGS: {passed_count}/{total_checks} Passed, {warn_count} Warning")
    else:
        print_banner(f"DEMO INCOMPLETE: {passed_count}/{total_checks} Passed, {warn_count} Warning, {failed_count} Failed")
        sys.exit(1)


if __name__ == "__main__":
    demo()
