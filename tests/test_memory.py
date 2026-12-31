import os
import pytest
from backend.services.memory import IncidentMemoryIndex, query_incident_memory, map_cause_to_key
from backend.data.scenarios import SCENARIOS
from backend.orchestrator import diagnose_sync


def test_map_cause_to_key():
    assert map_cause_to_key("link congestion causing egress queue drops") == "link_congestion"
    assert map_cause_to_key("interface fault (physical or driver-level errors)") == "interface_fault"
    assert map_cause_to_key("weak Wi-Fi signal or wireless interference") == "weak_wifi"
    assert map_cause_to_key("device resource overload (CPU/memory)") == "device_overload"
    assert map_cause_to_key("DNS/DHCP service failure") == "dns_dhcp_issue"
    assert map_cause_to_key("device down or degraded") == "device_down"
    assert map_cause_to_key("No significant fault detected") == "none"
    assert map_cause_to_key(None) is None


def test_memory_indexing_and_similarity():
    idx = IncidentMemoryIndex(log_dir="logs")
    idx.load_index(force_refresh=True)

    # If logs exist, find similar incidents for link_congestion telemetry
    tel = dict(SCENARIOS["link_congestion"])
    matches = idx.find_similar(tel, current_incident_id="INC-NEW-999", min_similarity=0.50)
    assert isinstance(matches, list)

    if matches:
        top = matches[0]
        assert "incident_id" in top
        assert "similarity_score" in top
        assert 0.0 <= top["similarity_score"] <= 1.0


def test_query_incident_memory_evidence():
    tel = dict(SCENARIOS["link_congestion"])
    matches, ev = query_incident_memory(tel, log_dir="logs", current_incident_id="INC-NEW-999")
    assert isinstance(matches, list)
    if ev:
        assert ev["metric"] == "incident_memory_similarity"
        assert "weights" in ev
        assert any(v <= 0.4 for v in ev["weights"].values()), "Evidence weight should be small (<= 0.4)"


def test_report_includes_similar_incidents():
    r = diagnose_sync(SCENARIOS["link_congestion"])
    assert "similar_incidents" in r
    assert isinstance(r["similar_incidents"], list)

