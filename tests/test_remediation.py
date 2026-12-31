import pytest
from fastapi.testclient import TestClient
from backend.main import app
from backend.data.scenarios import SCENARIOS
from backend.services.remediation import simulate_remediation, REMEDIATION_PLANS


def test_remediation_plans_defined():
    for cause in ("weak_wifi", "link_congestion", "interface_fault", "dns_dhcp_issue", "device_overload", "device_down"):
        assert cause in REMEDIATION_PLANS
        plan = REMEDIATION_PLANS[cause]
        assert "title" in plan
        assert "steps" in plan and len(plan["steps"]) >= 3
        assert "metric_changes" in plan


@pytest.mark.parametrize("scenario_key,expected_cause", [
    ("weak_wifi", "weak Wi-Fi signal"),
    ("link_congestion", "link congestion"),
    ("interface_fault", "interface fault"),
    ("dns_dhcp_issue", "DNS/DHCP"),
    ("device_overload", "device resource overload")
])
def test_simulate_remediation_service(scenario_key, expected_cause):
    telemetry = SCENARIOS[scenario_key]
    result = simulate_remediation(telemetry, suspected_cause=expected_cause)
    
    assert result["status"] == "remediated_simulated"
    assert "action_taken" in result
    assert len(result["steps_executed"]) >= 3
    assert len(result["metric_comparison"]) > 0
    
    # The post-remediation report should now show no fault or significantly resolved metrics
    post_rep = result["post_remediation_report"]
    assert post_rep["status"] in ("no_fault_detected", "diagnosed")
    if post_rep["status"] == "no_fault_detected":
        assert post_rep["confidence"] >= 0.85


def test_api_remediate():
    client = TestClient(app)
    telemetry = SCENARIOS["weak_wifi"]
    res = client.post("/api/remediate", json={
        "telemetry": telemetry,
        "cause": "weak_wifi"
    })
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "remediated_simulated"
    assert "steps_executed" in data
    assert "post_remediation_report" in data
    assert data["post_remediation_report"]["status"] == "no_fault_detected"


def test_cli_remediate_flag(capsys):
    from backend.cli import main
    code = main(["--scenario", "weak_wifi", "--remediate"])
    assert code == 0
    out = capsys.readouterr().out
    assert "SIMULATED AUTOMATED REMEDIATION" in out
    assert "Action:" in out
    assert "Post-Remediation Multi-Agent Verdict:" in out


def test_mcp_server_protocol():
    from backend.mcp_server import handle_request
    
    # 1. Initialize
    init_res = handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert init_res["result"]["serverInfo"]["name"] == "netcoop-mcp"
    
    # 2. Tools list
    tools_res = handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tools = [t["name"] for t in tools_res["result"]["tools"]]
    assert "diagnose_telemetry" in tools
    assert "simulate_remediation" in tools
    assert "probe_network_target" in tools
    
    # 3. Call tool diagnose_telemetry
    call_res = handle_request({
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {
            "name": "diagnose_telemetry",
            "arguments": {"telemetry": SCENARIOS["weak_wifi"]}
        }
    })
    import json
    content = json.loads(call_res["result"]["content"][0]["text"])
    assert content["status"] == "diagnosed"
    assert "weak Wi-Fi" in content["suspected_root_cause"]


