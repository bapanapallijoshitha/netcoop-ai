# NetCoop AI: System Architecture & Cognitive Engine Specification

NetCoop AI is an explainable, multi-agent network fault diagnosis and autonomous operations platform designed for campus-scale network infrastructures. It implements Section 4 of the official Interoperability Challenge, combining deterministic state-graph orchestration, two-way agent negotiation, episodic memory recall, and a digital-twin simulation critic behind human-approved guardrails.

---

## 1. High-Level Cognitive Architecture

The platform operates across four primary planes:
1. **Telemetry & Ingestion Plane**: Asynchronous bounded ingestion queue with configurable backpressure policies (`block`, `drop_oldest`, `drop_newest`) and interchangeable telemetry drivers (`LiveTelemetrySource` vs `ReplayTelemetrySource`).
2. **Cognitive State-Graph Orchestration Plane**: A deterministic, zero-dependency async DAG engine (`StateGraph`) managing parallel specialist fan-out, adaptive routing, and two-way negotiation rounds.
3. **Safety & Containment Plane**: Spatial topology graph traversal (`BlastRadiusAgent`), operational risk scoring (`SecurityRiskAgent`), and digital-twin sandbox verification (`RemediationCriticAgent`) enforcing containment vetoes.
4. **Interoperability & Observability Plane**: Standards-compliant Model Context Protocol (MCP) server, WebSocket real-time event streaming (`/api/stream`), Server-Sent Events (`/api/diagnose/stream`), and an enterprise Network Operations Center (NOC) visualization workspace (`frontend/index.html`).

```mermaid
flowchart TD
    subgraph IngestionPlane ["1. Telemetry Ingestion Plane"]
        A1[Live Host & Gateway Probes] --> B[Async Ingestion Pipeline]
        A2[Replay Scenario Library] --> B
        B -->|Backpressure Policy: block / drop| Q[(Bounded Queue max=1000)]
    end

    subgraph StateGraphPlane ["2. Cognitive State-Graph Plane"]
        Q --> S[Cognitive Supervisor Agent]
        S -->|Fan-Out Dispatch| T[Telemetry Agent]
        S -->|Fan-Out Dispatch| I[Infrastructure Agent]
        S -->|Fan-Out Dispatch| C[Connectivity Agent]
        S -->|Fan-Out Dispatch| M[Vector Memory Agent]
        
        T --> CORR[Fault Correlation Agent]
        I --> CORR
        C --> CORR
        M --> CORR
        
        CORR -->|Margin < 0.10 Near-Tie| NEG{Negotiation Router}
        NEG -->|Query / Clarification| I
        NEG -->|Resolved| SAFE[Safety & Blast Radius]
    end

    subgraph SafetyPlane ["3. Safety & Containment Plane"]
        SAFE --> BR[Blast Radius Agent]
        SAFE --> SEC[Security Risk Agent]
        BR --> CRIT[Remediation Critic Agent]
        SEC -->|Isolation Veto on Core| CRIT
        CRIT -->|Digital-Twin Sandbox| REP[Reporting Agent]
    end

    subgraph ObservabilityPlane ["4. Interoperability & NOC Plane"]
        REP --> WS[WebSocket /api/stream]
        REP --> MCP[Model Context Protocol Server]
        REP --> UI[Interactive NOC Dashboard]
    end
```

---

## 2. State-Graph Engine Specification (`backend/services/state_graph.py`)

The state-graph engine provides deterministic, auditable execution inspired by LangGraph without external framework bloat.

### Graph State Schema (`DiagnosticGraphState`)
All transitions mutate an immutable typed Pydantic v2 model:

| Field | Type | Reducer | Description |
|---|---|---|---|
| `incident_id` | `str` | `set_once` | Canonical incident tracking identifier |
| `device_id` | `str` | `set_once` | Target hostname or network device IP |
| `telemetry` | `Dict[str, Any]` | `merge` | Raw incoming telemetry payload |
| `normalized_telemetry` | `Dict[str, Any]` | `merge` | Normalized Schema 1.0 telemetry snapshot |
| `messages` | `List[Dict[str, Any]]` | `append` | Immutable audit trail of agent-to-agent envelopes |
| `findings` | `List[Dict[str, Any]]` | `append` | Findings returned by specialist agents |
| `similar_incidents` | `List[Dict[str, Any]]` | `append` | Historical matches retrieved from memory |
| `hypotheses` | `List[Dict[str, Any]]` | `max_confidence` | Ranked fault hypotheses sorted by strength |
| `blast_radius` | `Optional[Dict[str, Any]]` | `set` | Impacted downstream node count and zone |
| `critic_review` | `Optional[Dict[str, Any]]` | `set` | Digital-twin sandbox review (`approved` / `vetoed`) |
| `transition_history` | `List[Dict[str, Any]]` | `append` | Step-by-step state mutation diffs for UI streaming |

### Reducer Functions
- **`append_reducer`**: Concatenates new findings, messages, or transitions to prevent state clobbering.
- **`merge_dict_reducer`**: Shallow-merges updated context dictionaries.
- **`max_confidence_reducer`**: When multiple specialist agents yield conflicting confidence for the same fault cause, retains the strongest calibrated evidence.
- **`set_once_reducer`**: Protects immutable incident IDs and initial target names from overwrite.

### Graph Execution Nodes
1. **`dispatch`**: Normalizes telemetry into Schema 1.0; invokes `TelemetryAgent`, `InfrastructureAgent`, `ConnectivityAgent`, and `VectorMemoryAgent` concurrently.
2. **`correlate`**: Calculates multi-agent voting agreement, evaluates hypothesis margin, and checks for near-ties.
3. **`negotiation`**: (Conditional branch when margin < 0.10). Sends focused `query` envelope to the decisive specialist agent requesting metric re-verification, receives `clarification`, and re-scores hypotheses.
4. **`safety`**: Invokes `BlastRadiusAgent` and `SecurityRiskAgent` to evaluate graph topology and assign a 0–100 operational risk index.
5. **`critic`**: Invokes `RemediationCriticAgent` to simulate corrective plans against a cloned in-memory model.
6. **`reporting`**: Constructs the final explainable diagnosis report with full audit history and HMAC verification badges.

---

## 3. Dependency Injection Container (`backend/services/container.py`)

A thread-safe Dependency Injection (DI) container (`DIContainer`) decouples system components and enables zero-downtime runtime switching.

### Service Protocol Interfaces
```python
@runtime_checkable
class TelemetrySource(Protocol):
    name: str
    async def fetch_snapshot(self) -> Dict[str, Any]: ...
    async def fetch_timeseries(self, samples_count: int = 5) -> Dict[str, Any]: ...
    def get_status(self) -> Dict[str, Any]: ...

@runtime_checkable
class TimeSeriesStore(Protocol):
    def add_sample(self, device_id: str, sample: Dict[str, Any]) -> None: ...
    def get_window(self, device_id: str, limit: int = 100) -> List[Dict[str, Any]]: ...
    def query(self, device_id: str, start_time: Optional[str] = None, ...) -> List[Dict[str, Any]]: ...
    def summary_stats(self, device_id: str, metric: str) -> Dict[str, Any]: ...

@runtime_checkable
class IncidentMemory(Protocol):
    def search_similar(self, current_telemetry: Dict[str, Any], top_k: int = 3) -> List[Dict[str, Any]]: ...
    def index_incident(self, incident: Dict[str, Any]) -> None: ...

@runtime_checkable
class RemediationExecutor(Protocol):
    def plan_remediation(self, cause: str, telemetry: Optional[Dict[str, Any]] = None) -> Dict[str, Any]: ...
    def execute_simulation(self, plan: Dict[str, Any], initial_telemetry: Dict[str, Any]) -> Dict[str, Any]: ...

@runtime_checkable
class Clock(Protocol):
    def now_utc(self) -> datetime: ...
    def monotonic(self) -> float: ...
```

### Runtime Driver Switching
The active telemetry driver can be switched on the fly without restarting the server via `POST /api/config/source`:
- **`LiveTelemetrySource`**: Wraps real host OS counters (`psutil`), ping latency, DNS lookups, and Wi-Fi radio parameters (`netsh`/`nmcli`).
- **`ReplayTelemetrySource`**: Replays historical sample datasets from `samples/` in a deterministic continuous loop with synthetic timestamps.

---

## 4. Backpressure Queue Policy & Saturation Management (`backend/services/ingest.py`)

Under burst network congestion or telemetry flooding, `AsyncTelemetryPipeline` prevents event loop starvation using explicit backpressure modes:
- **`block`**: Standard backpressure mode. The producer awaits available queue capacity.
- **`drop_oldest`**: Evicts the head of the queue (`queue.get_nowait()`) to accept incoming real-time telemetry while incrementing `dropped_count`.
- **`drop_newest`**: Drops newly arriving frames immediately if `queue.qsize() >= maxsize` to protect downstream consumers.

### Queue Telemetry Metrics (`GET /api/ingest/metrics`)
- `queue_depth`: Current item backlog in memory.
- `capacity`: Maximum queue capacity (default 1000).
- `saturation_pct`: Saturation percentage ($(\text{depth} / \text{capacity}) \times 100$).
- `dropped_count`: Total packets discarded under backpressure.
- `enqueue_rate` & `dequeue_rate`: Rates per second.
- `avg_latency_ms`: Processing latency from enqueue to dequeue.

---

## 5. Supervisor-Critic Consensus & Safety Guardrails

To prevent hallucinated or dangerous actions on campus core network equipment:
1. **Spatial Blast-Radius Traversal (`BlastRadiusAgent`)**: Recursively traverses the parent-child topology tree. Identifies whether an asset is a critical core switch (`CORE`, `GW`, `DIST`) and calculates total downstream dependent devices.
2. **Operational Risk Index (`SecurityRiskAgent`)**: Scores operational impact from 0 to 100. Core switches with $\ge 3$ dependents are flagged with `isolation_veto = True`.
3. **Digital-Twin Sandbox Simulation (`RemediationCriticAgent`)**: Corrective actions are evaluated exclusively against cloned telemetry/topology models. If an action trips an isolation veto or fails to restore target metrics to normal ranges, the critic emits an official signed `veto` message envelope.
4. **Human-in-the-Loop Safeguard**: Remediation remains strictly virtual and simulated. No destructive or unapproved shell commands are ever executed.

---

## 6. Model Context Protocol (MCP) Catalog (`backend/mcp_server.py`)

NetCoop AI exposes standards-compliant MCP tools for autonomous AI agent clients (Claude, Gemini, Antigravity):

| Tool Name | Parameters | Constraints | Description |
|---|---|---|---|
| `diagnose_network_fault` | `telemetry: dict` | `extra="forbid"` | Runs full cognitive multi-agent diagnosis |
| `probe_live_endpoint` | `target: str`, `count: int`, `trace: bool` | `regex`, no shell metachars | Active ICMP/TCP ping probe and latency analysis |
| `simulate_remediation_action` | `telemetry: dict`, `cause: str` | Allow-listed causes only | Safe digital-twin sandbox remediation evaluation |
| `get_incident_memory` | `telemetry: dict`, `top_k: int` | `top_k` $\in [1, 20]$ | Cosine similarity episodic memory search |
| `get_telemetry_metrics` | None | `extra="forbid"` | Returns ingestion queue depth and saturation % |

---

## 7. Real-Time Streaming & WebSocket Protocol

- **WebSocket (`ws://localhost:8000/api/stream`)**: Dispatches real-time structured events:
  - `agent_dispatched`: Specialist agents launched in parallel.
  - `state_transition`: State mutation diff with updated keys.
  - `final_report`: Complete validated report with confidence and audit trail.
- **Server-Sent Events (`GET /api/diagnose/stream?scenario=...`)**: Dispatches individual message envelopes followed by the final report event.

