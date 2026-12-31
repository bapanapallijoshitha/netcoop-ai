"""CLI: python -m backend.cli --scenario link_congestion | --all | path/to/telemetry.json"""
import argparse
import json
import sys
from pathlib import Path

from .data.scenarios import SCENARIOS
from .orchestrator import diagnose_sync
from .live import diagnose_address
from .services.probe import ProbeError
from .services.ingest import load_telemetry
from .services.markdown import live_text, to_markdown
from .services.messages import CORRUPTION_MODES


def _maybe_remediate(r, telemetry):
    from .services.remediation import simulate_remediation
    cause = r.get("suspected_root_cause") or r.get("conclusion")
    rem = simulate_remediation(telemetry, cause)
    print("\n" + "=" * 62)
    print("      SIMULATED AUTOMATED REMEDIATION (CORRECTIVE ACTION)")
    print("=" * 62)
    print(f"Action:       {rem['action_taken']}")
    print(f"Description:  {rem['description']}")
    print("\nExecuted Steps:")
    for step in rem['steps_executed']:
        print(f"  [x] {step}")
    print("\nMetric Impact (Before -> After):")
    for m in rem['metric_comparison']:
        print(f"  - {m['metric']:24}: {m['before']} -> {m['after']}")
    post_rep = rem['post_remediation_report']
    post_cause = post_rep.get('suspected_root_cause') or post_rep.get('conclusion')
    print(f"\nPost-Remediation Multi-Agent Verdict:")
    print(f"  Status:     {post_rep['status']} ({post_cause})")
    print(f"  Confidence: {post_rep.get('confidence', 0):.2f}")
    print(f"\nNote: {rem['note']}\n")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="netcoop", description="NetCoop AI multi-agent network fault diagnosis")
    ap.add_argument("file", nargs="?", help="telemetry file: .json, .jsonl or .csv (one row per sample; a device column groups rows)")
    ap.add_argument("--scenario", choices=list(SCENARIOS), help="run a built-in scenario")
    ap.add_argument("--all", action="store_true", help="run every built-in scenario and print a summary table")
    ap.add_argument("--markdown", action="store_true", help="print the Markdown report instead of JSON")
    ap.add_argument("--messages", action="store_true", help="include agent messages in JSON output")
    ap.add_argument("--fail", action="append", default=[], metavar="AGENT", help="simulate an agent failure")
    ap.add_argument("--corrupt", action="append", default=[], metavar="AGENT:MODE",
                    help="damage an agent's finding message to demo protocol validation; modes: " + ", ".join(CORRUPTION_MODES))
    ap.add_argument("--no-stale-check", action="store_true", help="do not penalize old timestamps (e.g. recorded/synthetic data)")
    ap.add_argument("--probe", metavar="ADDRESS", help="live mode: probe an IP/hostname, gateway or BSSID/MAC, diagnose it and locate the lag")
    ap.add_argument("--real", action="store_true", help="collect authentic live telemetry from host hardware and active network interfaces")
    ap.add_argument("--series", type=int, default=1, metavar="COUNT", help="number of time-series samples to collect with --real (default 1)")
    ap.add_argument("--export-real", metavar="PATH", help="save the collected live telemetry to a JSON file")
    ap.add_argument("--monitor", nargs="?", const=5, type=int, metavar="SECONDS", help="continuously collect and diagnose real telemetry every N seconds (default 5)")
    ap.add_argument("--problem", help="user-reported problem description (e.g. 'slow video buffering', 'wifi dropping')")
    ap.add_argument("--hybrid", action="store_true", help="merge simulated AP controller metrics with live probe")
    ap.add_argument("--real-host", action="store_true", help="include live host hardware telemetry in --probe")
    ap.add_argument("--port", type=int, help="TCP port for --probe (default: try 443, then 80)")
    ap.add_argument("--count", type=int, default=10, help="connection samples for --probe (default 10)")
    ap.add_argument("--json", action="store_true", help="print the full JSON report for --probe instead of the text summary")
    ap.add_argument("--no-trace", action="store_true", help="skip the hop-by-hop trace in --probe")
    ap.add_argument("--log-dir", help="write per-incident JSONL logs here")
    ap.add_argument("--export-samples", metavar="DIR", help="write the built-in scenarios as JSON files")
    ap.add_argument("-i", "--interactive", action="store_true", help="interactive mode: prompts for target IP and scenario to test")
    ap.add_argument("--remediate", action="store_true", help="simulate automated corrective remediation for any diagnosed fault")
    a = ap.parse_args(argv)
    corrupt = {}
    for item in a.corrupt:
        agent, _, mode = item.partition(":")
        if mode not in CORRUPTION_MODES:
            ap.error(f"--corrupt expects AGENT:MODE with MODE in {', '.join(CORRUPTION_MODES)}")
        corrupt[agent] = mode
    kw = {"fail_agents": a.fail, "log_dir": a.log_dir, "corrupt": corrupt, "check_stale": not a.no_stale_check}

    if a.real or a.monitor or a.export_real:
        from .services.real_telemetry import collect_real_telemetry, collect_real_timeseries
        from .live import extract_symptoms
        import time
        from datetime import datetime

        def _get_live_report():
            if a.series > 1:
                telemetry = collect_real_timeseries(samples_count=a.series, target_host=a.probe)
            else:
                telemetry = collect_real_telemetry(target_host=a.probe)
            if a.problem:
                telemetry["problem_description"] = a.problem
            if a.export_real:
                Path(a.export_real).write_text(json.dumps(telemetry, indent=2) + "\n", encoding="utf-8")
                print(f"Exported live telemetry to {a.export_real}", file=sys.stderr)

            rep = diagnose_sync(telemetry, **kw)
            if a.problem:
                rep["problem_description"] = a.problem
                rep["symptom_analysis"] = extract_symptoms(a.problem)
            rep["telemetry_mode"] = "real_system_hardware"
            return rep

        if a.monitor:
            interval = max(1, a.monitor)
            print(f"Starting continuous real-time diagnostic monitor (interval: {interval}s). Press Ctrl+C to stop.\n")
            try:
                while True:
                    rep = _get_live_report()
                    now_str = datetime.now().strftime("%H:%M:%S")
                    status = rep["status"]
                    conf = rep.get("confidence", 0.0)
                    cause = rep.get("suspected_root_cause") or rep.get("conclusion")
                    print(f"[{now_str}] Status: {status:<18} Conf: {conf:4.2f}  Cause: {cause}")
                    time.sleep(interval)
            except KeyboardInterrupt:
                print("\nMonitoring stopped.")
                return 0

        rep = _get_live_report()
        if a.markdown:
            print(to_markdown(rep))
        else:
            if not a.messages:
                rep = {k: v for k, v in rep.items() if k != "agent_messages"}
            print(json.dumps(rep, indent=2))
        return 0

    if a.probe:
        import asyncio
        try:
            r = asyncio.run(diagnose_address(a.probe, port=a.port, count=a.count, trace=not a.no_trace,
                                            problem_description=a.problem, hybrid=a.hybrid,
                                            real_host=a.real_host, scenario=a.scenario, **kw))
        except ProbeError as exc:
            print(f"Invalid address: {exc}", file=sys.stderr)
            return 2
        if a.markdown:
            print(to_markdown(r))
        elif a.json:
            print(json.dumps(r, indent=2))
        else:
            print(live_text(r))
        if a.remediate and r.get("status") in ("diagnosed", "partial_diagnosis"):
            tel = (r.get("live_probe") or {}).get("telemetry_sent_to_agents") or {}
            if tel:
                _maybe_remediate(r, tel)
        return 0
    if a.export_samples:
        d = Path(a.export_samples)
        d.mkdir(parents=True, exist_ok=True)
        for name, payload in SCENARIOS.items():
            (d / f"{name}.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {len(SCENARIOS)} sample files to {d}")
        return 0
    if a.all:
        print(f"{'scenario':26} {'status':18} {'conf':>5}  root cause")
        for name, payload in SCENARIOS.items():
            r = diagnose_sync(payload, **kw)
            print(f"{name:26} {r['status']:18} {r.get('confidence', 0):5.2f}  {'; '.join(r['errors']) if r.get('errors') else (r.get('suspected_root_cause') or r.get('conclusion'))}")
        return 0
    if a.scenario:
        payload = SCENARIOS[a.scenario]
    elif a.file:
        try:
            payload = load_telemetry(a.file)
        except (OSError, ValueError) as exc:   # json.JSONDecodeError is a ValueError
            print(f"Cannot read telemetry file: {exc}", file=sys.stderr)
            return 2
    elif a.interactive or (not (a.probe or a.real or a.monitor or a.export_real or a.all or a.export_samples) and sys.stdin.isatty()):
        import asyncio
        print("=" * 62)
        print("         NetCoop AI - Network & Wi-Fi Diagnostic")
        print("=" * 62)
        try:
            target_in = input("\nEnter Target IP, hostname, or Wi-Fi gateway [default: gateway]: ").strip()
            target = target_in if target_in else "gateway"

            print("\nSelect scenario to test on this target:")
            print("  1) Live Real Network (Authentic live Wi-Fi, ping & host metrics)")
            print("  2) Weak Wi-Fi Signal (-82 dBm low RSSI & frame drops)")
            print("  3) Link Congestion & Bufferbloat (94% util & queue drops)")
            print("  4) Interface Fault (Packet corruption & CRC errors)")
            print("  5) DNS / DHCP Outage (Resolution timeout & failure)")
            print("  6) System Overload (97% CPU & 92% RAM saturation)")
            print("  7) Device Down / Degraded (100% packet loss)")
            print("  8) Normal Operation (All metrics within healthy limits)")

            scen_choice = input("\nEnter choice [1-8, default 1]: ").strip()
            scen_map = {
                "1": None,
                "2": "weak_wifi",
                "3": "link_congestion",
                "4": "interface_fault",
                "5": "dns_dhcp_issue",
                "6": "device_overload",
                "7": "device_down",
                "8": "normal"
            }
            scenario_selected = scen_map.get(scen_choice, None)

            prob_desc = input("\nProblem description (optional, press Enter to skip): ").strip() or None

            print(f"\n[+] Testing '{target}' with condition: {scenario_selected or 'Live Real Network'}...\n")
            r = asyncio.run(diagnose_address(target, count=a.count or 10, trace=not a.no_trace,
                                             problem_description=prob_desc, real_host=True,
                                             scenario=scenario_selected, **kw))
            if a.markdown:
                print(to_markdown(r))
            elif a.json:
                print(json.dumps(r, indent=2))
            else:
                print(live_text(r))
            if r.get("status") in ("diagnosed", "partial_diagnosis"):
                try:
                    ans = input("\nWould you like to simulate automated corrective remediation? [Y/n]: ").strip().lower()
                    if ans in ("", "y", "yes"):
                        tel = (r.get("live_probe") or {}).get("telemetry_sent_to_agents") or {}
                        if tel:
                            _maybe_remediate(r, tel)
                except (EOFError, StopIteration):
                    pass
            return 0
        except (KeyboardInterrupt, EOFError):
            print("\nCancelled.")
            return 0
    else:
        ap.print_help()
        return 2
    r = diagnose_sync(payload, **kw)
    if r["status"] == "batch":
        if a.markdown:
            print("\n---\n".join(to_markdown(x) for x in r["reports"]))
        else:
            print(f"{'incident':10} {'device':20} {'status':18} {'conf':>5}  root cause")
            for x in r["summary"]:
                print(f"{str(x['incident_id']):10} {str(x['device_id']):20} {x['status']:18} {x['confidence']:5.2f}  "
                      f"{'; '.join(x['errors']) if x['errors'] else x['root_cause']}")
            print(f"\n{r['count']} devices/incidents: {r['status_counts']}")
        return 0
    if a.markdown:
        print(to_markdown(r))
    else:
        if not a.messages:
            r = {k: v for k, v in r.items() if k != "agent_messages"}
        print(json.dumps(r, indent=2))
    if a.remediate and r.get("status") in ("diagnosed", "partial_diagnosis"):
        _maybe_remediate(r, payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
