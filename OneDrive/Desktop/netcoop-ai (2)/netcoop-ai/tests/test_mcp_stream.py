"""Tests for Phase 3: MCP Server, Official Schemas, Injection Safety & Streaming APIs."""
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.mcp_server import (
    DiagnoseFaultArgs,
    ProbeEndpointArgs,
    SimulateRemediationArgs,
    execute_mcp_tool,
    handle_request,
)
from backend.data.scenarios import SCENARIOS


def test_mcp_tool_schemas_and_listing():
    """MCP server lists official tools with strict Pydantic JSON schemas."""
    res = handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert "result" in res
    tools = res["result"]["tools"]
    tool_names = {t["name"] for t in tools}
    assert "diagnose_network_fault" in tool_names
    assert "probe_live_endpoint" in tool_names
    assert "simulate_remediation_action" in tool_names
    assert "get_incident_memory" in tool_names
    assert "get_telemetry_metrics" in tool_names
    # Aliases
    assert "diagnose_telemetry" in tool_names


def test_mcp_diagnose_and_metrics_execution():
    """MCP tools execute correctly and return structured results."""
    # 1. Diagnose fault
    diag_res = execute_mcp_tool("diagnose_network_fault", {"telemetry": SCENARIOS["link_congestion"]})
    assert diag_res["status"] == "diagnosed"
    assert "congestion" in diag_res["suspected_root_cause"]

    # 2. Ingest metrics tool
    metrics_res = execute_mcp_tool("get_telemetry_metrics", {})
    assert "queue_depth" in metrics_res
    assert "capacity" in metrics_res

    # 3. Incident memory tool
    mem_res = execute_mcp_tool("get_incident_memory", {"telemetry": SCENARIOS["weak_wifi"], "top_k": 2})
    assert "matches" in mem_res


def test_mcp_injection_protection():
    """MCP parameter models reject shell injections, unauthorized commands, and extra fields."""
    # 1. Shell injection in cause
    with pytest.raises(Exception):
        SimulateRemediationArgs(telemetry=SCENARIOS["link_congestion"], cause="link_congestion; rm -rf /")

    with pytest.raises(Exception):
        SimulateRemediationArgs(telemetry=SCENARIOS["link_congestion"], cause="`whoami`")

    # 2. Shell injection in target IP/hostname
    with pytest.raises(Exception):
        ProbeEndpointArgs(target="192.168.1.1; cat /etc/passwd")

    with pytest.raises(Exception):
        ProbeEndpointArgs(target="gateway | nc -e /bin/sh")

    # 3. Extra forbidden fields
    with pytest.raises(Exception):
        DiagnoseFaultArgs(telemetry={}, malicious_payload="malware")


def test_rest_targets_and_monitoring():
    """Target management endpoints list targets, diagnose targets, and monitor assets."""
    client = TestClient(app)

    # 1. List targets
    resp = client.get("/api/targets")
    assert resp.status_code == 200
    targets = resp.json()
    assert len(targets) >= 3
    target_ids = {t["id"] for t in targets}
    assert "gateway" in target_ids
    assert "hostel_core" in target_ids

    # 2. Diagnose target
    diag_resp = client.post("/api/targets/hostel_core/diagnose")
    assert diag_resp.status_code == 200
    diag_data = diag_resp.json()
    assert diag_data["status"] == "diagnosed"
    assert diag_data["target"]["id"] == "hostel_core"

    # 3. Monitor target
    mon_resp = client.get("/api/targets/gateway/monitor")
    assert mon_resp.status_code == 200
    assert "latency_ms" in mon_resp.json()


def test_rest_simulate_flood_and_metrics():
    """Burst flood simulation enqueues items and reports real-time queue saturation metrics."""
    client = TestClient(app)

    # 1. Simulate flood burst
    flood_resp = client.post("/api/simulate/flood", json={"count": 25, "scenario": "link_congestion"})
    assert flood_resp.status_code == 200
    f_data = flood_resp.json()
    assert f_data["status"] == "flood_completed"
    assert f_data["enqueued_count"] > 0
    assert "queue_metrics" in f_data

    # 2. Dashboard metrics
    m_resp = client.get("/api/metrics")
    assert m_resp.status_code == 200
    m_data = m_resp.json()
    assert "benchmark_accuracy_pct" in m_data
    assert "pipeline" in m_data
    assert m_data["pipeline"]["capacity"] == 1000


def test_rest_topology_benchmark_and_memory():
    """Topology graph, benchmark JSON, and episodic memory matching endpoints."""
    client = TestClient(app)

    # 1. Topology
    topo_resp = client.get("/api/topology")
    assert topo_resp.status_code == 200
    topo = topo_resp.json()
    assert len(topo["nodes"]) >= 5
    assert len(topo["edges"]) >= 4

    # 2. Benchmark
    bench_resp = client.get("/api/benchmark")
    assert bench_resp.status_code == 200
    bench = bench_resp.json()
    assert bench["interface_fault_recall_pct"] == 100.0
    assert len(bench["tiers"]) == 3

    # 3. Memory matches
    mem_resp = client.get("/api/memory/matches?scenario=weak_wifi&top_k=2")
    assert mem_resp.status_code == 200
    assert "matches" in mem_resp.json()


def test_websocket_stream_endpoint():
    """WebSocket /api/stream accepts connection, handles diagnosis, and streams events."""
    client = TestClient(app)
    with client.websocket_connect("/api/stream") as ws:
        ws.send_json({"scenario": "link_congestion"})
        
        # Expect dispatched event
        e1 = ws.receive_json()
        assert e1["event"] == "agent_dispatched"

        # Receive events until final_report
        events_received = [e1["event"]]
        final_rep = None
        for _ in range(15):
            evt = ws.receive_json()
            events_received.append(evt["event"])
            if evt["event"] == "final_report":
                final_rep = evt["report"]
                break

        assert "state_transition" in events_received
        assert "final_report" in events_received
        assert final_rep is not None
        assert final_rep["status"] == "diagnosed"

