"""Synthetic telemetry for the six required test scenarios plus edge cases."""
_BASE = {"schema_version": "1.0"}  # timestamp omitted: the normalizer stamps the current time

SCENARIOS = {
    "normal": {**_BASE, "incident_id": "INC-1000", "device_id": "HOSTEL_CORE_SW_01", "latency_ms": 22, "jitter_ms": 3,
               "packet_loss_pct": 0.1, "link_utilization_pct": 35, "cpu_utilization_pct": 30,
               "memory_utilization_pct": 45, "queue_drops": 2, "interface_errors": 0},
    "link_congestion": {**_BASE, "incident_id": "INC-1001", "device_id": "HOSTEL_CORE_SW_01", "latency_ms": 280,
                        "jitter_ms": 45, "packet_loss_pct": 8, "link_utilization_pct": 94, "cpu_utilization_pct": 65,
                        "memory_utilization_pct": 70, "queue_drops": 160, "interface_errors": 5},
    "weak_wifi": {**_BASE, "incident_id": "INC-1002", "device_id": "HOSTEL_AP_01", "latency_ms": 160, "jitter_ms": 50,
                  "packet_loss_pct": 3, "link_utilization_pct": 30, "cpu_utilization_pct": 40,
                  "memory_utilization_pct": 50, "queue_drops": 4, "interface_errors": 3,
                  "wifi_signal_dbm": -82, "retransmission_pct": 18},
    "interface_fault": {**_BASE, "incident_id": "INC-1003", "device_id": "DEPT_SW_01", "latency_ms": 120, "jitter_ms": 18,
                        "packet_loss_pct": 4, "link_utilization_pct": 40, "cpu_utilization_pct": 35,
                        "memory_utilization_pct": 48, "queue_drops": 5, "interface_errors": 600},
    "dns_dhcp_issue": {**_BASE, "incident_id": "INC-1004", "device_id": "DEPT_SW_01", "latency_ms": 30, "jitter_ms": 4,
                       "packet_loss_pct": 0.2, "link_utilization_pct": 40, "cpu_utilization_pct": 30,
                       "memory_utilization_pct": 40, "queue_drops": 3, "interface_errors": 0,
                       "dns_failures_pct": 40, "dhcp_failures_pct": 25},
    # Different field names, seconds instead of ms, string numbers: normalizes to the congestion case.
    "interoperability_failure": {"schema_version": "1.0", "incident_id": "INC-1005", "device_id": "HOSTEL_CORE_SW_01",
                                 "latency": 0.28, "unit": "seconds",
                                 "jitter_s": 0.045, "loss_pct": "8", "util_pct": 94, "cpu": 65, "mem": 70,
                                 "drops": 160, "errors": 5},
    "missing_latency": {k: v for k, v in {**_BASE, "incident_id": "INC-1006", "device_id": "HOSTEL_CORE_SW_01",
                                          "latency_ms": 280, "jitter_ms": 45, "packet_loss_pct": 8,
                                          "link_utilization_pct": 94, "cpu_utilization_pct": 65,
                                          "memory_utilization_pct": 70, "queue_drops": 160,
                                          "interface_errors": 5}.items() if k != "latency_ms"},
    # Legacy schema 0.9: nested "metrics", different key names, latency/jitter in seconds -> adapted to 1.0.
    "legacy_schema_v0_9": {"schema_version": "0.9", "id": "INC-1008", "device": "HOSTEL_CORE_SW_01",
                           "metrics": {"latency": 0.28, "jitter": 0.045, "loss_pct": 8, "util_pct": 94,
                                       "cpu": 65, "mem": 70, "drops": 160, "errors": 5}},
    # Outdated telemetry: diagnosed, but confidence is reduced and the limitation is reported.
    "stale_telemetry": {**_BASE, "incident_id": "INC-1009", "device_id": "HOSTEL_CORE_SW_01", "timestamp": "2026-10-01T00:00:00",
                        "latency_ms": 280, "jitter_ms": 45, "packet_loss_pct": 8, "link_utilization_pct": 94,
                        "cpu_utilization_pct": 65, "memory_utilization_pct": 70, "queue_drops": 160, "interface_errors": 5},
    # No utilization field: derived from throughput / bandwidth.
    "throughput_only": {**_BASE, "incident_id": "INC-1010", "device_id": "HOSTEL_CORE_SW_01", "latency_ms": 260,
                        "jitter_ms": 40, "packet_loss_pct": 7, "throughput_mbps": 940, "bandwidth_mbps": 1000,
                        "cpu_utilization_pct": 60, "memory_utilization_pct": 65, "queue_drops": 150, "interface_errors": 4},
    "unsupported_schema": {"schema_version": "2.5", "incident_id": "INC-1007", "device_id": "X", "latency_ms": 50},
    # Too little telemetry to decide: the system must return "inconclusive" and claim no root cause.
    "insufficient_telemetry": {**_BASE, "incident_id": "INC-1011", "device_id": "HOSTEL_AP_02", "latency_ms": 95,
                               "packet_loss_pct": 1.5},
    # Two causes both fit: heavy utilization AND rising interface errors. Margin is small, so it is flagged unresolved.
    "conflicting_findings": {**_BASE, "incident_id": "INC-1012", "device_id": "DEPT_SW_01", "latency_ms": 150,
                             "jitter_ms": 25, "packet_loss_pct": 5, "link_utilization_pct": 86,
                             "cpu_utilization_pct": 40, "memory_utilization_pct": 50, "queue_drops": 80,
                             "interface_errors": 70},
    # True Agent Disagreement: Telemetry agent suspects congestion from elevated latency (260ms),
    # but Infrastructure agent refutes it because queue drops are 0 and link utilization is healthy (30%).
    # The Correlation Agent resolves the conflict by flagging the runner-up as contradicted by queue_drops = 0.
    "agent_disagreement": {**_BASE, "incident_id": "INC-1019", "device_id": "DEPT_SW_01",
                           "latency_ms": 260, "jitter_ms": 40, "packet_loss_pct": 2.5,
                           "link_utilization_pct": 30, "cpu_utilization_pct": 35,
                           "memory_utilization_pct": 45, "queue_drops": 0, "interface_errors": 0},
    # Malformed input: non-numeric value, out-of-range value, string with a percent sign, no device_id.
    "malformed_input": {"schema_version": "1.0", "incident_id": "INC-1013", "latency_ms": "n/a",
                        "packet_loss_pct": 140, "link_utilization_pct": "94%"},
    # --- additional causes (device-level) ---
    "device_overload": {**_BASE, "incident_id": "INC-1014", "device_id": "DEPT_SW_01", "latency_ms": 130, "jitter_ms": 15,
                        "packet_loss_pct": 1.5, "link_utilization_pct": 45, "cpu_utilization_pct": 97,
                        "memory_utilization_pct": 92, "queue_drops": 12, "interface_errors": 2},
    "device_down": {**_BASE, "incident_id": "INC-1015", "device_id": "HOSTEL_CORE_SW_01", "device_status": "down",
                    "latency_ms": 900, "packet_loss_pct": 100, "link_utilization_pct": 0},
    # Two unrelated faults at once (congestion on the uplink AND DNS failures): both are reported, not just one.
    "concurrent_faults": {**_BASE, "incident_id": "INC-1016", "device_id": "HOSTEL_CORE_SW_01", "latency_ms": 40,
                          "jitter_ms": 6, "packet_loss_pct": 0.3, "link_utilization_pct": 90,
                          "cpu_utilization_pct": 40, "memory_utilization_pct": 50, "queue_drops": 150,
                          "interface_errors": 1, "dns_failures_pct": 40},
    # --- time series: the history matters, not just the last reading ---
    "rising_interface_errors": {**_BASE, "incident_id": "INC-1017", "device_id": "DEPT_SW_01", "samples": [
        {"latency_ms": 25, "packet_loss_pct": 0.2, "link_utilization_pct": 35, "cpu_utilization_pct": 30, "memory_utilization_pct": 45, "queue_drops": 2, "interface_errors": 4, "jitter_ms": 3},
        {"latency_ms": 40, "packet_loss_pct": 0.8, "link_utilization_pct": 36, "cpu_utilization_pct": 30, "memory_utilization_pct": 45, "queue_drops": 3, "interface_errors": 14, "jitter_ms": 5},
        {"latency_ms": 70, "packet_loss_pct": 1.8, "link_utilization_pct": 35, "cpu_utilization_pct": 31, "memory_utilization_pct": 45, "queue_drops": 3, "interface_errors": 45, "jitter_ms": 9},
        {"latency_ms": 95, "packet_loss_pct": 2.9, "link_utilization_pct": 37, "cpu_utilization_pct": 30, "memory_utilization_pct": 46, "queue_drops": 4, "interface_errors": 120, "jitter_ms": 12},
        {"latency_ms": 118, "packet_loss_pct": 4.0, "link_utilization_pct": 36, "cpu_utilization_pct": 31, "memory_utilization_pct": 46, "queue_drops": 4, "interface_errors": 260, "jitter_ms": 16}]},
    "link_flapping": {**_BASE, "incident_id": "INC-1018", "device_id": "LAB_SYS_01", "samples": [
        {"device_status": "up", "latency_ms": 30, "packet_loss_pct": 0.5, "interface_errors": 12, "link_utilization_pct": 30, "cpu_utilization_pct": 30, "memory_utilization_pct": 40, "queue_drops": 2, "jitter_ms": 4},
        {"device_status": "down", "latency_ms": 400, "packet_loss_pct": 60, "interface_errors": 35, "link_utilization_pct": 5, "cpu_utilization_pct": 30, "memory_utilization_pct": 40, "queue_drops": 2, "jitter_ms": 40},
        {"device_status": "up", "latency_ms": 45, "packet_loss_pct": 3, "interface_errors": 50, "link_utilization_pct": 30, "cpu_utilization_pct": 30, "memory_utilization_pct": 40, "queue_drops": 2, "jitter_ms": 12},
        {"device_status": "down", "latency_ms": 380, "packet_loss_pct": 55, "interface_errors": 70, "link_utilization_pct": 5, "cpu_utilization_pct": 30, "memory_utilization_pct": 40, "queue_drops": 2, "jitter_ms": 38},
        {"device_status": "up", "latency_ms": 60, "packet_loss_pct": 4, "interface_errors": 85, "link_utilization_pct": 30, "cpu_utilization_pct": 30, "memory_utilization_pct": 40, "queue_drops": 2, "jitter_ms": 15}]},
    # --- more invalid inputs ---
    "invalid_timestamp": {**_BASE, "incident_id": "INC-1019", "device_id": "DEPT_SW_01", "timestamp": "yesterday",
                          "latency_ms": 30, "packet_loss_pct": 0.2},
    "invalid_topology": {**_BASE, "incident_id": "INC-1020", "device_id": "DEPT_SW_01", "topology": "core->dept",
                         "latency_ms": 30, "packet_loss_pct": 0.2},
    # Column names as a spreadsheet/generator export might write them.
    "generator_style_names": {"Incident ID": "INC-1021", "Device": "HOSTEL_CORE_SW_01",
                              "Latency (ms)": 280, "Jitter (ms)": 45, "Packet Loss %": 8, "Link Utilization %": 94,
                              "CPU Usage %": 65, "Memory Usage %": 70, "Queue Drops": 160, "Interface Errors": 5,
                              "Status": "up"},
}

# Real live telemetry collected from host hardware and active network interfaces
try:
    import json
    from pathlib import Path
    _samples_dir = Path(__file__).resolve().parent.parent.parent / "samples"
    _snap_file = _samples_dir / "real_system_telemetry.json"
    if _snap_file.is_file():
        with open(_snap_file, "r", encoding="utf-8") as _f:
            SCENARIOS["real_system_telemetry"] = json.load(_f)
    _ts_file = _samples_dir / "real_system_timeseries.json"
    if _ts_file.is_file():
        with open(_ts_file, "r", encoding="utf-8") as _f:
            SCENARIOS["real_system_timeseries"] = json.load(_f)
except Exception:
    pass

