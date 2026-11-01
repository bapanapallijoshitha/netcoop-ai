# NetCoop AI: Autonomous Explainable Multi-Agent Network Fault Diagnosis

![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)
![Tests](https://img.shields.io/badge/pytest-258%20passing-emerald.svg)
![IF Recall](https://img.shields.io/badge/Interface%20Fault%20Recall-100%25-brightgreen.svg)
![Stress Accuracy](https://img.shields.io/badge/Severe%20Stress%20Acc-93.2%25-blue.svg)
![Architecture](https://img.shields.io/badge/State--Graph-Supervisor--Critic-purple.svg)
![MCP](https://img.shields.io/badge/MCP-Protocol%202024--11--05-orange.svg)
![License](https://img.shields.io/badge/license-MIT-gray.svg)

NetCoop AI is a production-grade, explainable, multi-agent network fault diagnosis platform designed for campus-scale network infrastructures (built for the IIT Bhubaneswar Network Diagnostic & Interoperability Challenge).

It features a deterministic asynchronous **StateGraph engine**, two-way **agent negotiation**, **episodic memory retrieval** via vector similarity, an **in-memory backpressure queue pipeline**, and a digital-twin **sandbox critic** enforcing containment vetoes before any corrective action is suggested. No paid external APIs or cloud keys are required; the platform is 100% self-contained and reproducible.

---

## Architecture Flowchart

```mermaid
flowchart TD
    subgraph Ingress ["1. Async Telemetry Ingestion"]
        L[Live OS & Network Probes] --> P[Async Ingestion Pipeline]
        R[Replay Scenario Library] --> P
        P -->|Backpressure: block / drop_oldest| Q[(Bounded Queue max=1000)]
    end

    subgraph StateGraph ["2. Cognitive State-Graph Orchestration"]
        Q --> SUP[Cognitive Supervisor Agent]
        SUP -->|Parallel Fan-Out| TEL[Telemetry Specialist]
        SUP -->|Parallel Fan-Out| INF[Infrastructure Specialist]
        SUP -->|Parallel Fan-Out| CON[Connectivity Specialist]
        SUP -->|Parallel Fan-Out| MEM[Vector Memory Agent]

        TEL --> CORR[Fault Correlation Agent]
        INF --> CORR
        CON --> CORR
        MEM --> CORR

        CORR -->|Margin < 0.10 Near-Tie| NEG{2-Way Negotiation}
        NEG -->|Query / Clarification| INF
        NEG -->|Re-Scored Consensus| SAFE[Safety & Blast Radius]
    end

    subgraph Containment ["3. Spatial Safety & Sandbox Critic"]
        SAFE --> BR[Blast Radius Agent]
        SAFE --> SEC[Security Risk Agent]
        BR --> CRIT[Remediation Critic Agent]
        SEC -->|Isolation Veto on Core Switch| CRIT
        CRIT -->|Digital-Twin Sandbox Simulation| REP[Recommendation & Reporting Agent]
    end

    subgraph Outputs ["4. Interoperability & NOC Workspace"]
        REP --> DASH[Enterprise NOC Dashboard /index.html]
        REP --> WS[WebSocket /api/stream & SSE]
        REP --> MCP[Model Context Protocol Server]
    end
```

---

## Quick Start (Judges' One-Command Run)

### 1. Verification & Automated Demo
```bash
# Install dependencies (fastapi, uvicorn, pydantic, psutil, websockets, pytest, httpx)
pip install -r requirements.txt

# Run the 15-second 5-capability programmatic verification demo
python demo.py

# Run the complete test suite (258 unit, integration, and scenario tests)
python -m pytest -q

# Run empirical stress benchmark with confusion matrix
python benchmark.py --hard --runs 40 --save docs/BENCHMARK.md
```

### 2. Launch the Web NOC Dashboard
```bash
# Start the unified FastAPI backend & interactive dashboard
uvicorn backend.main:app --host 0.0.0.0 --port 8000
```
Open **`http://localhost:8000`** in any browser. Click **"Run 30s Guided Demo"** in the top-right corner to experience an automated tour across all panels.

### 3. Docker Deployment
```bash
# Single command build & run
docker compose up --build
```

---

## Core Capabilities & Problem Statement Mapping

| Challenge Section | Requirement | NetCoop AI Implementation | Evidence & Test |
|---|---|---|---|
| **Interoperability (30%)** | Dynamic Agent Registry & Discovery | `AgentRegistry` with REST capability catalog at `GET /api/agents` and machine-readable JSON Schemas at `GET /api/schema`. | `test_scenarios.py`, `external_agent.py` |
| **Interoperability (30%)** | External Agent Participation | Standalone Python process joins, registers over REST, receives `task`, and emits valid `finding`. | `python external_agent.py` |
| **Interoperability (30%)** | Message Envelope & RFC HMAC Signing | Envelope with `in_reply_to`, timestamp, and HMAC-SHA256 signature verification (`NETCOOP_SECRET`). | `tests/test_signing.py` |
| **Diagnostic Accuracy (25%)** | High Accuracy Under Stress | Multi-agent voting, statistical thresholding, and trend analysis achieve **93.2% accuracy** under severe stress. | `docs/BENCHMARK.md` |
| **Diagnostic Accuracy (25%)** | 100% Interface Fault Recall | Recalls 40/40 (100.0%) interface faults even with 40% noise and 20% field dropouts. | `benchmark.py --hard` |
| **Diagnostic Accuracy (25%)** | Calibrated Uncertainty | Wrong diagnoses have lower mean confidence (0.488) than correct ones (0.826). Misses safely opt for `inconclusive`. | `docs/BENCHMARK.md` |
| **Conflict Resolution (15%)** | Competing Hypothesis Disambiguation | Resolves near-ties using decisive evidence margins; penalizes uncertainty when margin < 0.10. | `tests/test_negotiation.py` |
| **Conflict Resolution (15%)** | Two-Way Agent Negotiation | Correlation agent sends `query` to specialist agent; specialist replies with `clarification` carrying refined evidence. | `tests/test_negotiation.py` |
| **Robustness (15%)** | Fuzz Testing & Malformed Input | Recovers gracefully from corrupted, missing, out-of-range, or junk input without unhandled exceptions. | `tests/test_fuzz.py` |
| **Robustness (15%)** | Legacy Schema Self-Healing | Automatically adapts legacy Schema 0.9 (nested metrics, latency in seconds) to Schema 1.0. | `demo.py` [Step 2] |
| **Innovation & Usability (10%)** | Official Model Context Protocol (MCP) | Full MCP Server exposing `diagnose_network_fault`, `probe_live_endpoint`, `simulate_remediation_action`, `get_incident_memory`. | `backend/mcp_server.py`, `tests/test_mcp_stream.py` |
| **Innovation & Usability (10%)** | Real Hardware & Wi-Fi Probing | Measures authentic live host CPU, RAM, gateway ICMP/TCP latency, and Wi-Fi radio RSSI/channel. | `backend/services/real_telemetry.py` |
| **Packaging & Polish (5%)** | Self-Contained NOC Dashboard | Single-file UI (`frontend/index.html`) with Tailwind, D3 state-graph, Chart.js metrics, and terminal emulator. | `frontend/index.html` |

---

## Empirical Benchmark Results

Evaluated across 280 test runs per tier using synthetic noise and field dropouts (see [docs/BENCHMARK.md](docs/BENCHMARK.md)):

| Evaluation Tier | Accuracy | Mean Correct Conf | Mean Wrong Conf | Uncertainty Calibration Verdict |
|---|---|---|---|---|
| **Moderate Noise (±30%, no drops)** | **100.0%** | 0.862 | 0.000 | Zero false diagnoses; perfectly separated |
| **High Noise (±50%, no drops)** | **98.2%** | 0.846 | 0.594 | Degraded runs correctly penalised |
| **Severe Stress (±40% noise, 20% drops)** | **93.2%** | 0.826 | 0.488 | **100.0% IF Recall**; 68.4% of misses safely deferred to `inconclusive` |

---

## API Reference & Endpoints

### Core Diagnostic Endpoints
- `GET /api/diagnose?scenario={name}`: Diagnose built-in scenario (`link_congestion`, `weak_wifi`, `interface_fault`, etc.).
- `POST /api/diagnose`: Diagnose custom JSON telemetry body.
- `GET /api/diagnose/stream?scenario={name}`: Server-Sent Events (SSE) stream emitting real-time messages then report.
- `WebSocket /api/stream`: Bi-directional WebSocket streaming structured agent events (`agent_dispatched`, `state_transition`, `final_report`).

### Target Management & Live Probing
- `GET /api/targets`: Lists monitored targets (Campus Gateway, Core Switches, Wi-Fi APs, DNS).
- `POST /api/targets/{id}/diagnose`: Triggers targeted diagnosis on specific asset.
- `GET /api/targets/{id}/monitor`: Streams real-time telemetry snapshot for target.
- `POST /api/probe`: Live network address probe (DNS, TCP, hop-by-hop traceroute, Wi-Fi radio).
- `GET /api/real-telemetry`: Collects authentic host OS & gateway counters.

### Ingestion, Backpressure & Pipeline
- `GET /api/config/source`: Inspect active telemetry driver (`live` vs `replay`).
- `POST /api/config/source`: Switch active driver at runtime without restarting server.
- `POST /api/simulate/flood`: Rapid burst ingestion simulation testing queue backpressure and saturation.
- `GET /api/ingest/metrics`: Queue backlog, capacity, saturation %, drops, and processing latency.

### Interoperability, Memory & Safety
- `GET /api/agents`: Agent capability discovery catalog.
- `POST /api/agents/register`: Register new external agent over REST.
- `GET /api/schema`: Machine-readable Pydantic JSON Schemas for all protocol models.
- `GET /api/memory/matches`: Episodic memory similarity search across historical incidents.
- `GET /api/topology`: Campus network topology graph annotated with blast radius and risk index.
- `POST /api/remediate`: Domain-modeled simulated corrective actions evaluated in digital-twin sandbox.
- `GET /api/benchmark`: Empirical benchmark confusion matrix and calibration summary.

---

## Model Context Protocol (MCP) Server

NetCoop AI implements the Model Context Protocol (MCP) specification (schema `2024-11-05`), allowing external LLMs (such as Claude, Gemini, or Antigravity) to call diagnostic tools natively.

```bash
# Start MCP stdio JSON-RPC server
python -m backend.mcp_server
```

### Supported MCP Tools:
1. `diagnose_network_fault(telemetry: dict)`: Full multi-agent diagnostic state-graph.
2. `probe_live_endpoint(target: str, count: int, trace: bool)`: Real active ping probe and Wi-Fi diagnostics.
3. `simulate_remediation_action(telemetry: dict, cause: str)`: Sandbox evaluation with strict injection rejection.
4. `get_incident_memory(telemetry: dict, top_k: int)`: Vector similarity search over past incidents.
5. `get_telemetry_metrics()`: Ingestion queue depth, drop count, and saturation.

---

## Safety Model & Virtual Sandbox Guardrails

In strict compliance with the Hackathon Problem Statement:
> *"Automated remediation is OPTIONAL: May simulate corrective actions. Do not modify production campus infrastructure without explicit authorization."*

1. **Digital-Twin Isolation**: All corrective actions (`weak_wifi` channel steering, `link_congestion` QoS queue shaping, `interface_fault` soft resets) are applied to in-memory cloned models.
2. **Containment Veto**: The `SecurityRiskAgent` and `BlastRadiusAgent` evaluate device topology. Actions affecting backbone switches with $\ge 3$ dependents trigger an immediate `veto` envelope.
3. **Zero Shell Execution**: No dangerous subprocess commands or shell executions are performed by the remediation engine. All changes remain safe virtual simulations.
