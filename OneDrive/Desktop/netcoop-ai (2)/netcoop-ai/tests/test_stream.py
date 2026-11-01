import json
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.data.scenarios import SCENARIOS


def test_diagnose_stream_get():
    client = TestClient(app)
    events = []
    with client.stream("GET", "/api/diagnose/stream?scenario=link_congestion") as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if line:
                events.append(line)

    assert len(events) > 0
    # verify we got message events and a report event
    has_message_event = any("event: message" in e for e in events)
    has_report_event = any("event: report" in e for e in events)
    assert has_message_event, "Should receive event: message lines"
    assert has_report_event, "Should receive event: report lines"

    # parse the report event data
    report_data = None
    for i, line in enumerate(events):
        if line == "event: report" and i + 1 < len(events):
            data_line = events[i + 1]
            if data_line.startswith("data: "):
                report_data = json.loads(data_line[6:])
                break

    assert report_data is not None
    assert report_data["status"] == "diagnosed"
    assert "congestion" in report_data["suspected_root_cause"]
    assert "agent_messages" in report_data


def test_diagnose_stream_post():
    client = TestClient(app)
    events = []
    payload = SCENARIOS["interface_fault"]
    with client.stream("POST", "/api/diagnose/stream", json=payload) as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if line:
                events.append(line)

    has_message = False
    report_data = None
    for i, line in enumerate(events):
        if line == "event: message":
            has_message = True
        elif line == "event: report" and i + 1 < len(events):
            data_line = events[i + 1]
            if data_line.startswith("data: "):
                report_data = json.loads(data_line[6:])

    assert has_message
    assert report_data is not None
    assert "interface fault" in report_data["suspected_root_cause"]


def test_diagnose_stream_with_simulated_failure():
    client = TestClient(app)
    events = []
    with client.stream("GET", "/api/diagnose/stream?scenario=link_congestion&simulate_failure=telemetry_agent") as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if line:
                events.append(line)

    report_data = None
    for i, line in enumerate(events):
        if line == "event: report" and i + 1 < len(events):
            data_line = events[i + 1]
            if data_line.startswith("data: "):
                report_data = json.loads(data_line[6:])

    assert report_data is not None
    # Orchestrator handles telemetry_agent failure via retry and error recording
    assert "agent_messages" in report_data


def test_export_markdown_endpoint():
    client = TestClient(app)
    # Get a report first
    res = client.post("/api/diagnose", json=SCENARIOS["link_congestion"])
    assert res.status_code == 200
    report = res.json()

    # Export to markdown
    md_res = client.post("/api/export/markdown", json=report)
    assert md_res.status_code == 200
    assert "text/markdown" in md_res.headers["content-type"]
    assert "# Incident" in md_res.text
    assert "congestion" in md_res.text.lower()

