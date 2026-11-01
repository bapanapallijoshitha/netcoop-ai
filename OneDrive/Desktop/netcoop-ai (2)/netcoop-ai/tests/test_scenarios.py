import json
import pytest

from backend.data.scenarios import SCENARIOS
from backend.orchestrator import diagnose_sync


def run(name, **kw):
    return diagnose_sync(SCENARIOS[name], **kw)


def test_normal_operation():
    r = run("normal")
    assert r["status"] == "no_fault_detected" and r["confidence"] > .9


def test_link_congestion():
    r = run("link_congestion")
    assert r["status"] == "diagnosed" and "congestion" in r["suspected_root_cause"]
    assert r["confidence"] >= .85
    assert "HOSTEL_AP_01" in r["affected_devices"]  # scope covers downstream devices
    assert all(isinstance(a, str) for a in r["alternative_causes"])
    wifi = next(a for a in r["alternative_cause_details"] if "Wi-Fi" in a["cause"])
    assert "unverified" in wifi["reason"] and wifi["confidence"] < .6  # no signal reading, so only a guess


def test_weak_wifi():
    r = run("weak_wifi")
    assert "Wi-Fi" in r["suspected_root_cause"] and r["status"] == "diagnosed"


def test_interface_fault():
    r = run("interface_fault")
    assert "interface fault" in r["suspected_root_cause"]


def test_dns_dhcp():
    r = run("dns_dhcp_issue")
    assert "DNS/DHCP" in r["suspected_root_cause"]


def test_interoperability_normalizes_to_same_diagnosis():
    r, base = run("interoperability_failure"), run("link_congestion")
    assert r["suspected_root_cause"] == base["suspected_root_cause"]
    assert any("Converted" in n for n in r["normalization_notes"])
    assert any("Renamed" in n for n in r["normalization_notes"])


def test_missing_data_gives_partial_diagnosis_with_lower_confidence():
    r = run("missing_latency")
    assert r["status"] == "partial_diagnosis" and r["missing_data"] == ["latency_ms"]
    assert r["confidence_breakdown"]["base_confidence"] < run("link_congestion")["confidence_breakdown"]["base_confidence"]


def test_unsupported_schema_and_invalid_values():
    r = run("unsupported_schema")
    assert r["status"] == "validation_error" and "schema_version" in r["errors"][0]
    bad = diagnose_sync({"device_id": "D", "latency_ms": "abc", "packet_loss_pct": 140})
    assert bad["status"] == "validation_error" and len(bad["errors"]) == 2
    batch = diagnose_sync([1, 2])   # a list is a batch: each element is diagnosed (and here rejected) on its own
    assert batch["status"] == "batch" and all(x["status"] == "validation_error" for x in batch["reports"])
    assert diagnose_sync([])["status"] == "validation_error" and diagnose_sync("text")["status"] == "validation_error"


@pytest.mark.parametrize("agent", ["telemetry_agent", "infrastructure_agent", "connectivity_agent"])
def test_agent_failure_degrades_gracefully(agent):
    r = run("link_congestion", fail_agents=[agent])
    assert r["status"] in ("partial_diagnosis", "inconclusive")
    assert any(m["message_type"] == "error" for m in r["agent_messages"])
    base = run("link_congestion")["confidence"]
    # the connectivity agent holds no metrics in this scenario: its loss costs scope detail, not confidence
    assert r["confidence"] < base if agent != "connectivity_agent" else r["confidence"] <= base
    assert any("unavailable" in l for l in r["limitations"])


def test_all_agents_down_is_inconclusive_not_a_crash():
    r = run("link_congestion", fail_agents=["telemetry_agent", "infrastructure_agent", "connectivity_agent"])
    assert r["status"] == "inconclusive" and r["confidence"] == 0.0
    assert "No action required" not in " ".join(r["recommended_actions"])


def test_message_protocol_fields():
    msgs = run("link_congestion")["agent_messages"]
    assert {m["message_type"] for m in msgs} >= {"task", "finding", "diagnosis"}
    assert all(m["schema_version"] == "1.0" and m["message_id"].startswith("MSG-") for m in msgs)


def test_api_roundtrip():
    from fastapi.testclient import TestClient
    from backend.main import app
    c = TestClient(app)
    assert c.get("/api/health").json() == {"status": "ok"}
    r = c.post("/api/diagnose", json=SCENARIOS["link_congestion"]).json()
    assert r["status"] == "diagnosed"
    r = c.post("/api/diagnose?simulate_failure=telemetry_agent", json=SCENARIOS["link_congestion"]).json()
    assert r["status"] in ("partial_diagnosis", "inconclusive")


def test_legacy_schema_is_adapted_not_rejected():
    r, base = run("legacy_schema_v0_9"), run("link_congestion")
    assert r["suspected_root_cause"] == base["suspected_root_cause"]
    assert any("legacy schema 0.9" in n for n in r["normalization_notes"])


def test_stale_telemetry_lowers_confidence():
    r, base = run("stale_telemetry"), run("link_congestion")
    assert r["status"] == "partial_diagnosis" and r["confidence"] < base["confidence"]
    assert any("minutes old" in l for l in r["limitations"])


def test_utilization_derived_from_throughput_and_bandwidth():
    r = run("throughput_only")
    assert "congestion" in r["suspected_root_cause"]
    assert any("Derived link_utilization_pct" in n for n in r["normalization_notes"])
    bad = diagnose_sync({"device_id": "D", "latency_ms": 10, "throughput_mbps": 2000, "bandwidth_mbps": 1000})
    assert any(n.startswith("Inconsistent") for n in bad["normalization_notes"])


def test_logs_and_markdown_and_protocol(tmp_path):
    from backend.services.markdown import to_markdown
    from backend.services.protocol import protocol_spec
    r = diagnose_sync(SCENARIOS["link_congestion"], log_dir=str(tmp_path))
    assert (tmp_path / "INC-1001.jsonl").read_text().count("\n") == len(r["agent_messages"]) + 1
    assert "## Supporting evidence" in to_markdown(r)
    assert "latency_ms" in protocol_spec()["telemetry_fields"]


def test_cli_runs_all_and_exports(tmp_path, capsys):
    from backend.cli import main
    assert main(["--all"]) == 0 and "link_congestion" in capsys.readouterr().out
    assert main(["--export-samples", str(tmp_path)]) == 0
    assert main([str(tmp_path / "weak_wifi.json")]) == 0
    assert main([str(tmp_path / "missing.json")]) == 2


def test_unverified_hypothesis_is_not_claimed_as_root_cause():
    # The connectivity agent holds the Wi-Fi signal reading; without it, "weak Wi-Fi" is only a guess.
    r = run("weak_wifi", fail_agents=["infrastructure_agent", "connectivity_agent"])
    assert r["status"] == "inconclusive" and r["suspected_root_cause"] is None and "unverified" in r["conclusion"]
    assert r["confidence"] < .6 and any("Gather the missing evidence" in a for a in r["recommended_actions"])
    full = run("weak_wifi")
    assert full["status"] == "diagnosed" and "Wi-Fi" in full["suspected_root_cause"]


def test_healthy_is_not_asserted_when_an_agent_is_down():
    r = run("dns_dhcp_issue", fail_agents=["connectivity_agent"])  # the DNS/DHCP evidence lives in that agent
    assert r["status"] == "inconclusive" and "cannot be ruled out" in r["conclusion"] and r["confidence"] <= .5
    assert run("normal")["status"] == "no_fault_detected"


# ---- Output contract, visibility and robustness additions ------------------------------------------------------
from backend.agents.reporting_agent import REQUIRED_FIELDS  # noqa: E402


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_every_scenario_returns_every_required_field(name):
    r = run(name)
    assert all(f in r for f in REQUIRED_FIELDS), [f for f in REQUIRED_FIELDS if f not in r]
    assert isinstance(r["limitations"], list)
    if r["status"] != "no_fault_detected":  # any non-trivial outcome must state its uncertainty
        assert r["limitations"], r["status"]
    assert r["confidence_level"] in ("High", "Medium", "Low", "Insufficient")


def test_insufficient_evidence_is_inconclusive_and_claims_no_root_cause():
    r = run("insufficient_telemetry")
    assert r["status"] == "inconclusive" and r["suspected_root_cause"] is None
    assert r["confidence"] < .45 and r["confidence_level"] == "Insufficient"
    assert any("Insufficient telemetry" in l for l in r["limitations"])
    assert any("Collect additional telemetry" in a for a in r["recommended_actions"])


def test_sparse_but_normal_data_is_not_called_healthy():
    r = diagnose_sync({"device_id": "D", "latency_ms": 10, "packet_loss_pct": 0.1})
    assert r["status"] == "inconclusive" and r["suspected_root_cause"] is None


def test_conflicting_findings_are_flagged_and_penalised():
    r = run("conflicting_findings")
    cr = r["conflict_resolution"]
    assert cr["unresolved"] and cr["margin"] < .10
    assert r["status"] == "partial_diagnosis" and r["confidence"] < .75
    assert any(p["multiplier"] == .75 for p in r["confidence_breakdown"]["penalties"])
    assert r["alternative_cause_details"] and r["conflict_resolution"]["runner_up"]


def test_malformed_input_reports_every_problem():
    r = run("malformed_input")
    assert r["status"] == "validation_error" and len(r["errors"]) == 3
    assert r["suspected_root_cause"] is None and r["recommended_actions"]


def test_normalization_record_shows_raw_to_normalized():
    n = run("interoperability_failure")["normalization"]
    lat = next(t for t in n["transformations"] if t["raw_field"] == "latency")
    assert (lat["raw_value"], lat["raw_unit"], lat["field"], lat["value"], lat["unit"]) == (0.28, "seconds", "latency_ms", 280, "ms")
    assert "unit_converted" in lat["actions"] and "renamed" in lat["actions"]
    loss = next(t for t in n["transformations"] if t["raw_field"] == "loss_pct")
    assert "string_to_number" in loss["actions"] and loss["value"] == 8
    leg = run("legacy_schema_v0_9")["normalization"]["schema"]
    assert leg["detected"] == "0.9" and leg["target"] == "1.0" and leg["adapted"] and leg["structural_changes"]
    assert run("throughput_only")["normalization"]["derived"][0]["field"] == "link_utilization_pct"
    assert run("missing_latency")["normalization"]["missing_fields"] == ["latency_ms"]


def test_confidence_breakdown_reproduces_the_confidence_value():
    r = run("link_congestion")
    cb = r["confidence_breakdown"]
    assert round(sum(f["contribution"] for f in cb["factors"]), 2) == round(cb["base_confidence"], 2)
    assert r["confidence"] == 0.95 and cb["penalties"][0]["after"] == 0.95   # capped, and the cap is explained
    mild = run("weak_wifi")["confidence_breakdown"]
    assert round(sum(f["contribution"] for f in mild["factors"]), 2) == round(mild["base_confidence"], 2)
    assert {f["key"] for f in cb["factors"]} == {"evidence_strength", "agent_agreement", "severity", "data_completeness"}
    assert cb["conflicting_evidence"] == "Low" and r["confidence_level"] == "High"
    stale = run("stale_telemetry")["confidence_breakdown"]["penalties"]
    assert any(p["multiplier"] == .85 for p in stale)


def test_affected_scope_is_structured():
    s = run("link_congestion")["affected_scope"]
    assert s["segment"] == "Hostel Network" and s["common_component"] == "HOSTEL_CORE_SW_01"
    assert len(s["devices"]) == 3 and "Multiple users" in s["impact"]
    assert run("normal")["affected_scope"]["devices"] == []


def test_messages_link_findings_to_tasks_and_end_with_a_report():
    msgs = run("link_congestion")["agent_messages"]
    ids = {m["message_id"]: m for m in msgs}
    findings = [m for m in msgs if m["message_type"] == "finding"]
    assert len(findings) == 3
    for f in findings:
        task = ids[f["in_reply_to"]]
        assert task["message_type"] == "task" and task["target_agent"] == f["source_agent"] and f["summary"]
    assert msgs[-1]["message_type"] == "report" and msgs[-1]["target_agent"] == "orchestrator"
    assert {m["target_agent"] for m in findings} == {"fault_correlation_agent"}


# ---------------------------------------------------------------------------------------------------------------
# Protocol-level interoperability: agents validate each other's messages
# ---------------------------------------------------------------------------------------------------------------
from backend.services.messages import CORRUPTION_MODES, finding_message, validate_finding, validate_task  # noqa: E402


@pytest.mark.parametrize("mode", list(CORRUPTION_MODES))
def test_invalid_agent_message_is_rejected_and_pipeline_continues(mode):
    r = run("link_congestion", corrupt={"telemetry_agent": mode})
    assert [x["agent"] for x in r["rejected_messages"]] == ["telemetry_agent"] and r["rejected_messages"][0]["errors"]
    assert "telemetry_agent" in r["agents_unavailable"] and "telemetry_agent" not in r["evidence_sources"]
    assert r["status"] in ("partial_diagnosis", "inconclusive") and r["confidence"] < run("link_congestion")["confidence"] + 1e-9
    assert any(m["message_type"] == "error" and "Rejected" in m["summary"] for m in r["agent_messages"])
    assert any("Rejected invalid message" in l for l in r["limitations"])
    assert all(f in r for f in REQUIRED_FIELDS)


def test_unknown_corruption_mode_is_an_error():
    from backend.services.messages import corrupt_message
    with pytest.raises(ValueError):
        corrupt_message({"payload": {}}, "nope")


def test_agents_consume_task_messages_and_validate_them():
    import asyncio
    from backend.agents.base import ProtocolError
    from backend.orchestrator import Orchestrator
    agent = Orchestrator().agents[0]
    with pytest.raises(ProtocolError):
        asyncio.run(agent.handle({"message_type": "task", "payload": {}}))
    assert validate_task("not a message", agent.name)
    assert validate_finding({"message_type": "finding"})   # incomplete envelope is reported, not a crash


def test_findings_travel_only_inside_messages():
    r = run("link_congestion")
    finding_msgs = [m for m in r["agent_messages"] if m["message_type"] == "finding"]
    assert len(finding_msgs) == 3 and all("evidence" in m["payload"] and "extra" in m["payload"] for m in finding_msgs)
    assert all(validate_finding(m) == [] for m in finding_msgs)
    tasks = [m for m in r["agent_messages"] if m["message_type"] == "task"]
    assert all(m["payload"]["telemetry"]["device_id"] == "HOSTEL_CORE_SW_01" for m in tasks)


def test_rest_agents_and_external_correlation():
    from fastapi.testclient import TestClient
    from backend.main import app
    c = TestClient(app)
    assert {a["name"] for a in c.get("/api/agents").json()} == {"telemetry_agent", "infrastructure_agent", "connectivity_agent"}
    rec = {"device_id": "HOSTEL_CORE_SW_01", "latency_ms": 280, "jitter_ms": 45, "packet_loss_pct": 8,
           "link_utilization_pct": 94, "cpu_utilization_pct": 65, "memory_utilization_pct": 70, "queue_drops": 160,
           "interface_errors": 5}
    findings = []
    for name in ("telemetry_agent", "infrastructure_agent", "connectivity_agent"):
        task = {"message_id": "MSG-001", "incident_id": "INC-X", "source_agent": "orchestrator", "target_agent": name,
                "message_type": "task", "timestamp": "2026-10-31T10:00:00Z", "schema_version": "1.0",
                "payload": {"task": "analyze", "metrics": [], "telemetry": rec}}
        resp = c.post(f"/api/agents/{name}/analyze", json=task)
        assert resp.status_code == 200 and resp.json()["message_type"] == "finding"
        findings.append(resp.json())
    bad = c.post("/api/agents/telemetry_agent/analyze", json={"message_type": "task"})
    assert bad.status_code == 422 and c.post("/api/agents/nope/analyze", json={}).status_code == 404
    rep = c.post("/api/correlate", json={"telemetry": rec, "findings": findings}).json()
    assert rep["status"] == "diagnosed" and "congestion" in rep["suspected_root_cause"]
    findings[0]["schema_version"] = "9.9"   # one agent speaks an incompatible version
    rep = c.post("/api/correlate", json={"telemetry": rec, "findings": findings}).json()
    assert rep["rejected_messages"][0]["agent"] == "telemetry_agent" and rep["status"] != "diagnosed"
    assert c.post("/api/correlate", json={"telemetry": rec, "findings": "oops"}).json()["status"] == "inconclusive"
    assert c.post("/api/diagnose?corrupt=bad", json=rec).status_code == 422


# ---------------------------------------------------------------------------------------------------------------
# Additional causes, concurrent faults, confidence cap
# ---------------------------------------------------------------------------------------------------------------
def test_device_overload_and_device_down():
    assert "overload" in run("device_overload")["suspected_root_cause"]
    r = run("device_down")
    assert "down" in r["suspected_root_cause"] and r["status"] in ("diagnosed", "partial_diagnosis")


def test_concurrent_independent_faults_are_both_reported_and_not_called_a_tie():
    r = run("concurrent_faults")
    assert r["status"] == "diagnosed" and r["concurrent_faults"] and "concurrent" in r["suspected_root_cause"]
    causes = r["suspected_root_cause"] + " ".join(c["cause"] for c in r["concurrent_faults"])
    assert "DNS" in causes and "congestion" in causes
    assert any("concurrent" in a for a in r["recommended_actions"])
    assert not r["conflict_resolution"]["unresolved"]
    assert not any(p["multiplier"] == .75 for p in r["confidence_breakdown"]["penalties"])


def test_overlapping_symptoms_are_still_a_contested_tie():
    r = run("conflicting_findings")
    assert r["conflict_resolution"]["unresolved"] and not r["concurrent_faults"]


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_confidence_never_exceeds_cap(name):
    assert run(name)["confidence"] <= .95


# ---------------------------------------------------------------------------------------------------------------
# Time series, batch, files
# ---------------------------------------------------------------------------------------------------------------
def test_rising_interface_errors_trend_is_evidence():
    r = run("rising_interface_errors")
    assert "interface fault" in r["suspected_root_cause"] and r["samples_analyzed"] == 5
    assert "interface_errors_trend" in [e["metric"] for e in r["supporting_evidence"]]
    assert next(t for t in r["trends"] if t["metric"] == "interface_errors")["direction"] == "rising"
    assert any("5 samples" in l for l in r["limitations"])


def test_link_flapping_is_evidence():
    r = run("link_flapping")
    assert "interface fault" in r["suspected_root_cause"]
    assert "device_status_flaps" in [e["metric"] for e in r["supporting_evidence"]]


def test_tiny_changes_are_not_a_trend():
    series = {"device_id": "D", "samples": [{"interface_errors": 2, "latency_ms": 20, "packet_loss_pct": .1},
                                            {"interface_errors": 2, "latency_ms": 20, "packet_loss_pct": .1},
                                            {"interface_errors": 3, "latency_ms": 21, "packet_loss_pct": .1}]}
    r = diagnose_sync(series)
    assert not any(t["direction"] == "rising" for t in r["trends"])


def test_bad_samples_are_reported_with_their_index():
    r = diagnose_sync({"device_id": "D", "samples": [{"latency_ms": 20}, {"latency_ms": "x"}]})
    assert r["status"] == "validation_error" and r["errors"][0].startswith("samples[1]")
    assert diagnose_sync({"device_id": "D", "samples": []})["status"] == "validation_error"
    assert diagnose_sync({"device_id": "D", "samples": [1]})["status"] == "validation_error"


def test_batch_diagnoses_each_device():
    batch = diagnose_sync([SCENARIOS["link_congestion"], SCENARIOS["normal"], SCENARIOS["malformed_input"]])
    assert batch["status"] == "batch" and batch["count"] == 3
    assert [x["status"] for x in batch["summary"]] == ["diagnosed", "no_fault_detected", "validation_error"]


def test_invalid_timestamp_topology_and_affected_devices_are_rejected():
    assert "timestamp" in run("invalid_timestamp")["errors"][0]
    assert "topology" in run("invalid_topology")["errors"][0]
    r = diagnose_sync({**SCENARIOS["normal"], "affected_devices": "A"})
    assert r["status"] == "validation_error" and "affected_devices" in r["errors"][0]


def test_generator_style_column_names_normalize_to_the_congestion_diagnosis():
    r = run("generator_style_names")
    assert "congestion" in r["suspected_root_cause"] and r["device_id"] == "HOSTEL_CORE_SW_01"


def test_csv_and_jsonl_ingest(tmp_path):
    from backend.services.ingest import load_telemetry
    csv_file = tmp_path / "t.csv"
    csv_file.write_text("Timestamp,Device,Latency (ms),Packet Loss %,wifi_signal_dbm\n"
                        "2026-10-31T10:00:00Z,A,20,0.1,NaN\n2026-10-31T10:05:00Z,A,25,0.2,\n"
                        "2026-10-31T10:00:00Z,B,30,0.1,-60\n", encoding="utf-8")
    data = load_telemetry(csv_file)
    assert [d["device_id"] for d in data] == ["A", "B"] and len(data[0]["samples"]) == 2
    assert "wifi_signal_dbm" not in data[0]["samples"][0]   # NaN / empty cells are missing data, not errors
    r = diagnose_sync(data, check_stale=False)
    assert r["status"] == "batch" and r["count"] == 2
    jl = tmp_path / "t.jsonl"
    jl.write_text(json.dumps(SCENARIOS["normal"]) + "\n" + json.dumps(SCENARIOS["link_congestion"]) + "\n")
    assert len(load_telemetry(jl)) == 2
    nodev = tmp_path / "n.csv"
    nodev.write_text("latency_ms\n20\n")
    assert diagnose_sync(load_telemetry(nodev))["status"] == "validation_error"


def test_stale_check_can_be_disabled():
    p = {**SCENARIOS["link_congestion"], "timestamp": "2026-01-01T00:00:00Z"}
    assert diagnose_sync(p)["status"] == "partial_diagnosis"
    assert diagnose_sync(p, check_stale=False)["status"] == "diagnosed"


def test_cli_batch_corrupt_and_csv(tmp_path, capsys):
    from backend.cli import main
    assert main(["samples/campus_batch.json"]) == 0 and "4 devices/incidents" in capsys.readouterr().out
    assert main(["--scenario", "link_congestion", "--corrupt", "telemetry_agent:wrong_type"]) == 0
    assert '"rejected_messages"' in capsys.readouterr().out
    assert main(["samples/generator_export.csv", "--no-stale-check"]) == 0 and "HOSTEL_AP_01" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["--scenario", "normal", "--corrupt", "x:nope"])


def test_agent_registry_and_unregistered_agent_rejection():
    from backend.orchestrator import Orchestrator, register_agent, is_agent_registered
    from backend.services.messages import finding_message
    
    orch = Orchestrator(check_stale=False)
    telemetry = dict(SCENARIOS["weak_wifi"])
    
    # Rogue / unregistered agent
    rogue_msg = {
        "message_id": "MSG-ROGUE-001",
        "incident_id": telemetry["incident_id"],
        "source_agent": "rogue_bot_hacker",
        "target_agent": "fault_correlation_agent",
        "message_type": "finding",
        "timestamp": "2026-11-01T00:00:00Z",
        "schema_version": "1.0",
        "in_reply_to": "MSG-001",
        "payload": {
            "finding_id": "F-ROGUE-1",
            "severity": "high",
            "observations": ["fake data"],
            "hypotheses": [],
            "confidence": 0.9,
            "evidence": [],
            "extra": {}
        }
    }
    
    rep = orch.consolidate_external(telemetry, [rogue_msg])
    assert len(rep["rejected_messages"]) == 1
    assert "Unknown or unregistered source_agent 'rogue_bot_hacker'" in rep["rejected_messages"][0]["errors"][0]
    
    # Now register the agent
    register_agent("authorized_external_agent")
    assert is_agent_registered("authorized_external_agent")
    
    valid_external_msg = dict(rogue_msg)
    valid_external_msg["source_agent"] = "authorized_external_agent"
    valid_external_msg["message_id"] = "MSG-AUTH-001"
    
    rep2 = orch.consolidate_external(telemetry, [valid_external_msg])
    assert len(rep2["rejected_messages"]) == 0


def test_api_agent_registration():
    from fastapi.testclient import TestClient
    from backend.main import app
    c = TestClient(app)
    
    res = c.post("/api/agents/register", json={
        "agent_name": "rf_spectrum_agent_v2",
        "capabilities": ["wifi_signal_dbm", "snr_db"],
        "role": "Wireless spectrum analyzer"
    })
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "registered"
    assert "rf_spectrum_agent_v2" in data["active_registered_agents"]
    
    # Check schema endpoint includes agent_register_request
    schema_res = c.get("/api/schema")
    assert schema_res.status_code == 200
    assert "agent_register_request" in schema_res.json()

