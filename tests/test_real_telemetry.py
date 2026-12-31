"""Tests for authentic real-time hardware & network telemetry collection and diagnosis."""
import json
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.orchestrator import diagnose_sync
from backend.services.real_telemetry import (
    collect_real_telemetry,
    collect_real_timeseries,
    get_active_interface_info
)

REQUIRED_REPORT_FIELDS = [
    "incident_id", "status", "suspected_root_cause", "confidence",
    "affected_devices", "supporting_evidence", "alternative_causes",
    "recommended_actions", "evidence_sources", "limitations"
]


def test_active_interface_info():
    info = get_active_interface_info()
    assert isinstance(info, dict)
    assert "name" in info and "speed_mbps" in info
    assert info["speed_mbps"] > 0


def test_collect_real_telemetry_structure():
    telemetry = collect_real_telemetry(ping_count=2, nic_sample_duration=0.1)
    assert isinstance(telemetry, dict)
    assert telemetry["schema_version"] == "1.0"
    assert telemetry["incident_id"].startswith("REAL-")
    assert telemetry["device_id"]
    assert "timestamp" in telemetry
    
    # 8 Core metrics must all be present
    core = [
        "latency_ms", "jitter_ms", "packet_loss_pct", "link_utilization_pct",
        "cpu_utilization_pct", "memory_utilization_pct", "queue_drops", "interface_errors"
    ]
    for m in core:
        assert m in telemetry, f"Core metric {m} missing from real telemetry"
        assert isinstance(telemetry[m], (int, float)), f"Metric {m} must be numeric"

    assert 0 <= telemetry["cpu_utilization_pct"] <= 100
    assert 0 <= telemetry["memory_utilization_pct"] <= 100
    assert 0 <= telemetry["packet_loss_pct"] <= 100
    assert 0 <= telemetry["link_utilization_pct"] <= 100


def test_collect_real_timeseries():
    ts = collect_real_timeseries(samples_count=3, interval_seconds=0.2)
    assert isinstance(ts, dict)
    assert ts["schema_version"] == "1.0"
    assert "samples" in ts
    assert len(ts["samples"]) == 3
    for s in ts["samples"]:
        assert "latency_ms" in s
        assert "cpu_utilization_pct" in s


def test_diagnose_real_telemetry_pipeline():
    telemetry = collect_real_telemetry(ping_count=2, nic_sample_duration=0.1)
    report = diagnose_sync(telemetry)
    
    assert report["status"] != "validation_error", f"Validation error: {report.get('errors')}"
    assert report["status"] in ("no_fault_detected", "diagnosed", "partial_diagnosis", "inconclusive")
    assert report["data_completeness"] == 1.0
    assert len(report["missing_data"]) == 0
    assert all(k in report for k in REQUIRED_REPORT_FIELDS)


def test_api_real_telemetry_endpoints():
    client = TestClient(app)
    
    # Snapshot
    res = client.get("/api/real-telemetry?series=1")
    assert res.status_code == 200
    data = res.json()
    assert data["schema_version"] == "1.0"
    assert "cpu_utilization_pct" in data

    # Time series
    res_ts = client.get("/api/real-telemetry?series=2&interval=0.1")
    assert res_ts.status_code == 200
    data_ts = res_ts.json()
    assert "samples" in data_ts
    assert len(data_ts["samples"]) == 2


def test_api_diagnose_real():
    client = TestClient(app)
    res = client.post("/api/diagnose-real", json={"series": 1, "problem_description": "slow ping"})
    assert res.status_code == 200
    data = res.json()
    assert all(k in data for k in REQUIRED_REPORT_FIELDS)
    assert data["telemetry_mode"] == "real_system_hardware"
    assert data["problem_description"] == "slow ping"


def test_cli_real_flags(tmp_path):
    from backend.cli import main
    export_file = tmp_path / "real_test.json"
    code = main(["--real", "--export-real", str(export_file)])
    assert code == 0
    assert export_file.is_file()
    saved = json.loads(export_file.read_text(encoding="utf-8"))
    assert saved["schema_version"] == "1.0"
    assert "cpu_utilization_pct" in saved


def test_collect_real_telemetry_gateway_alias(monkeypatch):
    import backend.services.real_telemetry as rt

    seen_targets = []

    def fake_ping(target_ip, count=5, timeout=1.0):
        seen_targets.append(target_ip)
        return {"latency_ms": 5.0, "jitter_ms": 0.5, "packet_loss_pct": 0.0}

    monkeypatch.setattr(rt, "get_default_gateway_ip", lambda: "10.0.0.1")
    monkeypatch.setattr(rt, "measure_gateway_ping", fake_ping)

    t_alias = collect_real_telemetry(target_host="gateway", ping_count=1, nic_sample_duration=0.05)
    t_none = collect_real_telemetry(target_host=None, ping_count=1, nic_sample_duration=0.05)
    t_explicit = collect_real_telemetry(target_host="127.0.0.1", ping_count=1, nic_sample_duration=0.05)

    assert seen_targets == ["10.0.0.1", "10.0.0.1", "127.0.0.1"]
    assert any(k == "gateway_10.0.0.1" for k in t_alias["topology"])
    assert any(k == "gateway_10.0.0.1" for k in t_none["topology"])
    assert any(k == "gateway_127.0.0.1" for k in t_explicit["topology"])


def test_cli_interactive(monkeypatch, capsys):
    from backend.cli import main
    inputs = iter(["127.0.0.1", "2", "", "y"])
    monkeypatch.setattr("builtins.input", lambda _: next(inputs))
    code = main(["-i", "--count", "1", "--no-trace"])
    assert code == 0
    out = capsys.readouterr().out
    assert "Testing '127.0.0.1' with condition: weak_wifi" in out
    assert "SIMULATED AUTOMATED REMEDIATION" in out



