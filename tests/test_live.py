"""Live address probing: target validation, traceroute parsing, lag location rules, API and CLI."""
import asyncio
import socket

import pytest
from fastapi.testclient import TestClient

from backend.live import diagnose_address
from backend.main import app
from backend.services import probe as P
from backend.services.lag import locate
from backend.services.markdown import live_text

HDR = "traceroute to x (x), 20 hops max\n"
LINUX = HDR + (" 1  192.168.1.1  1.2 ms  1.1 ms  1.3 ms\n 2  10.20.0.1  8.5 ms  9.1 ms  *\n 3  * * *\n"
               " 4  72.14.1.1  45 ms 72.14.1.2  46 ms  44 ms\n 5  8.8.8.8  47 ms  46 ms  48 ms")
WINDOWS = ("Tracing route to 8.8.8.8 over a maximum of 20 hops\n\n  1    <1 ms    <1 ms    <1 ms  192.168.1.1\n"
           "  2     8 ms     9 ms    10 ms  10.20.0.1\n  3     *        *        *     Request timed out.\n"
           "  4    45 ms    46 ms    44 ms  72.14.1.1\n  5    47 ms    46 ms    48 ms  8.8.8.8\n\nTrace complete.")


def fake_probe(trace, connect_ms, lost=(), reached=True, ip="8.8.8.8", dns=None):
    samples = [{"seq": i, "state": "timeout" if i in lost else "open", "ms": None if i in lost else m}
               for i, m in enumerate(connect_ms)]
    return {"ip": ip, "dns": dns or {"performed": False, "ip": ip, "first_ms": None, "failures": 0, "attempts": 0, "error": None},
            "tcp": P.tcp_stats(samples, 443), "path": {"available": True, "hops": P.parse_trace(trace), "reached": reached}}


# ---- target validation ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("raw,expect", [("example.com", ("example.com", None)), ("10.0.0.1:8080", ("10.0.0.1", 8080)),
                                        ("[2001:db8::1]:443", ("2001:db8::1", 443)), ("https://a.b/x?y", ("a.b", None)),
                                        ("2001:db8::1", ("2001:db8::1", None))])
def test_parse_target_ok(raw, expect):
    assert P.parse_target(raw) == expect


@pytest.mark.parametrize("raw", ["", "a b", "x;rm -rf /", "-oProxyCommand=x", "$(id)", "host:99999", "host:abc", "a" * 300])
def test_parse_target_rejects_unsafe_or_invalid(raw):
    with pytest.raises(P.ProbeError):
        P.parse_target(raw)


# ---- traceroute parsing --------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", [LINUX, WINDOWS])
def test_parse_trace_linux_and_windows(text):
    hops = P.parse_trace(text)
    assert [h["hop"] for h in hops] == [1, 2, 3, 4, 5]
    assert hops[2]["ip"] is None and hops[2]["loss_pct"] == 100
    assert hops[4]["ip"] == "8.8.8.8" and hops[4]["avg_ms"] == pytest.approx(47, abs=1)


def test_parse_trace_partial_loss_and_multiple_ips_per_hop():
    hops = P.parse_trace(LINUX)
    assert hops[1]["loss_pct"] == pytest.approx(33.3, abs=0.1)
    assert hops[3]["ip"] == "72.14.1.1" and len(hops[3]["rtts_ms"]) == 3


# ---- lag location --------------------------------------------------------------------------------------------
def test_healthy_path_has_no_cases():
    r = locate(fake_probe(HDR + " 1 192.168.1.1 1 ms 1 ms 1 ms\n 2 10.0.0.1 8 ms 8 ms 9 ms\n 3 8.8.8.8 22 ms 21 ms 22 ms", [22, 21, 22, 23]))
    assert r["healthy"] and r["possible_cases"] == [] and r["primary"] is None


def test_lag_in_local_network_is_located_at_first_hop():
    r = locate(fake_probe(HDR + " 1 192.168.1.1 90 ms 120 ms 85 ms\n 2 10.0.0.1 95 ms 130 ms 99 ms\n 3 8.8.8.8 112 ms 121 ms 118 ms", [115, 140, 110]))
    assert r["primary"]["hop"] == 1 and r["primary"]["zone"] == "Local network / gateway"


def test_lag_on_upstream_path_is_located_at_the_jump():
    r = locate(fake_probe(HDR + " 1 192.168.1.1 1 ms 1 ms 1 ms\n 2 10.0.0.1 8 ms 8 ms 9 ms\n 3 72.14.1.1 160 ms 170 ms 165 ms\n"
                          " 4 8.8.8.8 170 ms 171 ms 169 ms", [170, 172, 169]))
    assert r["primary"]["hop"] == 3 and r["primary"]["zone"] == "ISP / internet path"
    assert r["hops"][2]["flags"] == ["latency_jump"] and r["hops"][2]["delta_ms"] == pytest.approx(156.7, abs=0.5)


def test_icmp_only_spike_is_not_reported_as_lag():
    r = locate(fake_probe(HDR + " 1 192.168.1.1 1 ms 1 ms 1 ms\n 2 10.0.0.1 150 ms 160 ms 155 ms\n 3 72.14.1.1 20 ms 21 ms 20 ms\n"
                          " 4 8.8.8.8 22 ms 21 ms 22 ms", [22, 21, 22]))
    assert r["healthy"] and r["hops"][1]["flags"] == ["icmp_spike"]


def test_loss_is_reported_once_where_it_starts():
    r = locate(fake_probe(HDR + " 1 192.168.1.1 1 ms 1 ms 1 ms\n 2 72.14.1.1 20 ms * *\n 3 8.8.8.8 22 ms * 22 ms", [22, 21, 22, 23, 22], lost=(1, 3)))
    loss_cases = [c for c in r["possible_cases"] if c["key"].startswith("loss_hop")]
    assert len(loss_cases) == 1 and loss_cases[0]["hop"] == 2


def test_blocked_path_names_last_answering_hop():
    r = locate(fake_probe(HDR + " 1 192.168.1.1 1 ms 1 ms 1 ms\n 2 72.14.1.1 20 ms 21 ms 20 ms\n 3 * * *\n 4 * * *\n 5 * * *",
                          [0] * 4, lost=(0, 1, 2, 3), reached=False))
    assert r["possible_cases"][0]["key"] == "unreachable" and r["primary"]["hop"] == 2


def test_dns_failure_and_slow_dns():
    failed = {"performed": True, "ip": None, "first_ms": None, "failures": 3, "attempts": 3, "failure_pct": 100.0, "error": "gaierror"}
    p = fake_probe("", [0] * 3, lost=(0, 1, 2), ip=None, dns=failed)
    p["path"] = {"available": False, "hops": [], "reached": False, "note": "skipped"}
    assert locate(p)["possible_cases"][0]["key"] == "dns_failure"
    slow = {"performed": True, "ip": "8.8.8.8", "first_ms": 450.0, "failures": 0, "attempts": 3, "failure_pct": 0.0, "error": None}
    r = locate(fake_probe(HDR + " 1 8.8.8.8 22 ms 21 ms 22 ms", [22, 21, 22], dns=slow))
    assert r["possible_cases"][0]["key"] == "dns_slow" and r["stages"][0]["status"] == "critical"


def test_port_filtered_but_host_reachable():
    r = locate(fake_probe(HDR + " 1 192.168.1.1 1 ms 1 ms 1 ms\n 2 8.8.8.8 22 ms 21 ms 22 ms", [0] * 3, lost=(0, 1, 2)))
    assert r["possible_cases"][0]["key"] == "service_blocked"


# ---- real sockets, full pipeline ----------------------------------------------------------------------------
@pytest.fixture
def listener():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(50)
    yield s.getsockname()[1]
    s.close()


def test_live_probe_of_local_listener_end_to_end(listener):
    r = asyncio.run(diagnose_address(f"127.0.0.1:{listener}", count=5, trace=False))
    assert r["live_probe"]["port_state"] == "open" and r["live_probe"]["tcp"]["received"] == 5
    assert r["live_verdict"]["status"] == "healthy"
    assert all(k in r for k in ("incident_id", "status", "suspected_root_cause", "confidence", "affected_devices",
                                "supporting_evidence", "alternative_causes", "recommended_actions", "evidence_sources", "limitations"))
    assert "Where the time goes" in live_text(r)


def test_live_probe_closed_port_is_not_reported_as_lag():
    r = asyncio.run(diagnose_address("127.0.0.1:1", count=3, trace=False))
    assert r["live_probe"]["port_state"] == "refused" and r["live_verdict"]["status"] == "healthy"


def test_live_probe_unresolvable_host_points_at_dns():
    r = asyncio.run(diagnose_address("no-such-host.invalid", count=2, trace=False))
    assert r["lag_analysis"]["possible_cases"][0]["key"] == "dns_failure" and r["live_verdict"]["status"] == "fault"


# ---- API ----------------------------------------------------------------------------------------------------
def test_api_probe(listener):
    c = TestClient(app)
    r = c.post("/api/probe", json={"target": f"127.0.0.1:{listener}", "count": 3, "trace": False})
    assert r.status_code == 200 and r.json()["lag_analysis"]["stages"]


@pytest.mark.parametrize("body", [{"target": "bad host!"}, {"target": "x;y"}, {"target": "example.com", "count": 500},
                                  {"target": "example.com", "port": 70000}])
def test_api_probe_rejects_bad_input(body):
    assert TestClient(app).post("/api/probe", json=body).status_code == 422


# ---- New features tests -------------------------------------------------------------------------------------
def test_parse_target_gateway_and_bssid():
    from backend.services.probe import parse_target
    gw, port = parse_target("gateway")
    assert gw and port is None
    gw2, port2 = parse_target("default:80")
    assert gw2 and port2 == 80
    bssid_ip, _ = parse_target("c2:07:1d:67:2c:17")
    assert bssid_ip


def test_wifi_telemetry_collector():
    from backend.services.wifi import get_wifi_telemetry
    w = get_wifi_telemetry()
    assert isinstance(w, dict)
    assert "connected" in w and "source" in w


def test_live_probe_with_problem_description(listener):
    r = asyncio.run(diagnose_address(f"127.0.0.1:{listener}", count=3, trace=False,
                                    problem_description="videos keep buffering and youtube is slow"))
    assert r["problem_description"] == "videos keep buffering and youtube is slow"
    assert r["symptom_analysis"]["reported"] is True
    assert "latency_ms" in r["symptom_analysis"]["highlight_metrics"]


def test_live_probe_hybrid_mode(listener):
    r = asyncio.run(diagnose_address(f"127.0.0.1:{listener}", count=3, trace=False, hybrid=True))
    assert r["telemetry_mode"] == "hybrid"
    rec = r["live_probe"]["telemetry_sent_to_agents"]
    assert "cpu_utilization_pct" in rec
    assert rec["metric_sources"]["cpu_utilization_pct"] == "simulated"
    assert rec["metric_sources"]["packet_loss_pct"] == "live"


def test_status_alias_insufficient_evidence():
    from backend.orchestrator import Orchestrator
    # Minimal payload that lacks enough evidence for a diagnosis
    report = asyncio.run(Orchestrator().run({
        "schema_version": "1.0",
        "incident_id": "INC-TEST-INSUFF",
        "device_id": "AP_TEST",
        "latency_ms": 25
    }))
    assert report["status"] == "inconclusive"
    assert report["status_alias"] == "insufficient_evidence"


def test_live_probe_with_scenario(listener):
    r = asyncio.run(diagnose_address(f"127.0.0.1:{listener}", count=2, trace=False, scenario="weak_wifi"))
    assert r["tested_scenario"] == "weak_wifi"
    assert "Wi-Fi" in (r.get("suspected_root_cause") or "")
    assert r["device_id"] == "127.0.0.1"


