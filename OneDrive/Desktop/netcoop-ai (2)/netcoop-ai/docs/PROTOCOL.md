# NetCoop AI Interoperability Protocol (schema_version 1.0)

Everything agents exchange is JSON. This document is the contract; the same content is served live at `GET /api/protocol`.

## 1. Telemetry input

Required: `device_id`. Optional: `incident_id`, `timestamp` (ISO-8601, defaults to now), `device_status` (`up` | `down` | `degraded`),
`topology` (`{parent: [children]}`), `affected_devices` (`[device_id]`), and any of the metrics below.

| Field | Unit | Meaning | Valid range | Accepted aliases |
|---|---|---|---|---|
| `latency_ms` | ms | Round-trip latency | 0 to 1e+06 | `latency`, `delay_ms` |
| `jitter_ms` | ms | Variation in latency between packets | 0 to 1e+06 | `jitter` |
| `packet_loss_pct` | % | Share of packets lost | 0 to 100 | `loss_pct`, `packet_loss` |
| `link_utilization_pct` | % | Link load relative to capacity | 0 to 100 | `util_pct`, `link_utilization` |
| `cpu_utilization_pct` | % | Device CPU load | 0 to 100 | `cpu`, `cpu_pct` |
| `memory_utilization_pct` | % | Device memory use | 0 to 100 | `mem`, `memory_pct` |
| `queue_drops` | count/interval | Egress queue drops in the sample interval | 0 to 1e+12 | `drops` |
| `interface_errors` | count/interval | CRC/input errors in the sample interval | 0 to 1e+12 | `errors` |
| `wifi_signal_dbm` | dBm | Wireless signal strength (RSSI); closer to 0 is stronger | -120 to 0 | `rssi_dbm`, `wifi_signal` |
| `retransmission_pct` | % | Share of retransmitted frames/packets | 0 to 100 | `retransmissions_pct` |
| `dns_failures_pct` | % | Share of failed DNS lookups | 0 to 100 | `dns_failures` |
| `dhcp_failures_pct` | % | Share of failed DHCP exchanges | 0 to 100 | `dhcp_failures` |
| `throughput_mbps` | Mbps | Measured traffic rate | 0 to 1e+07 | - |
| `bandwidth_mbps` | Mbps | Link capacity | 0 to 1e+07 | - |

**Field-name tolerance.** Keys are lower-cased and punctuation is collapsed (`Latency (ms)` -> `latency_ms`, `Packet Loss %` -> `packet_loss_pct`). Device, incident, status and time fields accept `device`/`hostname`/`node`, `incident`, `status`/`state`, `time`/`datetime`/`ts`. See `ALIASES` in `backend/services/normalizer.py` for the full list.

**Time series and batch.** `{"device_id": "X", "samples": [{...}, ...]}` (max 1000 samples; top-level fields apply to every sample). Samples are normalized individually, sorted by `timestamp` when all have one, and the **latest** is diagnosed. Added to the record: `trends` (`metric`, `first`, `last`, `min`, `max`, `change_pct`, `direction` = rising/falling/stable, `samples`; needs 3+ samples, a change of at least 25%, 70% consistent steps, and a latest value of at least half the warning threshold) and `status_flaps` (number of `device_status` transitions). Rising `interface_errors`/`queue_drops`/`link_utilization_pct`/`cpu_utilization_pct` and 2+ flaps become evidence items named `<metric>_trend` and `device_status_flaps`. A JSON list is a batch: one report per element, returned as `{"status": "batch", "count", "status_counts", "summary", "reports"}`.

**Rejected input.** Non-numeric or out-of-range values, unsupported `schema_version`, invalid `device_status`, unparseable `timestamp` (ISO-8601 required), `topology` that is not `{parent: [child]}`, and `affected_devices` that is not a list of strings are all `validation_error`s, listed together.

**Time units.** `latency_ms` and `jitter_ms` are canonical milliseconds. Senders may use `s`, `sec`, `seconds`, `us`, `ms`
through a key suffix (`latency_s`, `jitter_us`), a top-level `"unit": "seconds"` next to `latency`, or `"units": {"latency_ms": "s"}`.

**Schema versions.** Supported: 0.9, 1.0. Version `0.9` is adapted automatically: metrics nested under `"metrics"`,
`id`/`device` renamed to `incident_id`/`device_id`, latency/jitter read as seconds. Any other version is rejected with `validation_error`.

**Normalization rules** (every change is listed in the report's `normalization_notes`):
alias renaming, unit conversion, numeric-string coercion, range checks, `device_status` aliases (`ok`, `online`, `offline`),
utilization derived from `throughput_mbps / bandwidth_mbps` when absent, and an inconsistency flag when the two disagree by more than 25 points
or throughput exceeds bandwidth. Telemetry older than 60 minutes is flagged stale and lowers confidence (x0.85).
Missing core metrics are listed in `missing_data` and lower data completeness.

## 2. Agent message envelope

```json
{
  "message_id": "MSG-004",
  "incident_id": "INC-1001",
  "source_agent": "telemetry_agent",
  "target_agent": "fault_correlation_agent",
  "message_type": "finding",
  "timestamp": "2026-10-31T10:30:00Z",
  "schema_version": "1.0",
  "in_reply_to": "MSG-001",
  "summary": "Latency is critically abnormal; Packet loss is critically abnormal",
  "signature": "optional HMAC-SHA256 hex digest when NETCOOP_SECRET is set",
  "payload": { }
}
```

| `message_type` | Direction | Payload |
|---|---|---|
| `task` | orchestrator to agent | `task`, `metrics` the agent owns, `telemetry` (the normalized record: this is the agent's only input) |
| `finding` | agent to fault_correlation_agent | `finding_id`, `severity` (none/medium/high), `confidence` (0-1), `observations`, `hypotheses`, `evidence`, `extra` (agent-specific context, e.g. the connectivity agent's fault scope) |
| `query` | fault_correlation_agent to specialist agent | `causes`, `metrics` to re-check, `reason` (contested hypotheses within 0.10 confidence) |
| `clarification` | specialist agent to fault_correlation_agent | `rechecked_metrics`, `refined_evidence`, `assessment` (in reply to query) |
| `veto` | remediation_critic_agent or security_risk_agent to supervisor | `reason`, `risk_score` (0-100), `requires_human_approval`, `suggested_action` |
| `diagnosis` | fault_correlation_agent to reporting agent | `status`, `cause`, `confidence`, `conflict_resolution` |
| `report` | reporting agent to orchestrator | `status`, `confidence`, `incident_id` |
| `error` | agent to orchestrator, or correlation agent to orchestrator | `error`, `attempts`, `action`; for a rejected message also `rejected_message` (its id) and `details` (every violation) |

`in_reply_to` links a `finding` or `error` to the `task` it answers. `summary` is a one-line human-readable rendering of the payload (shown in the dashboard's message table).

**Evidence item** (the unit of exchange between agents):

```json
{"metric": "link_utilization_pct", "value": 94, "unit": "%", "score": 1.0, "level": "critical",
  "interpretation": "Link utilization is critically abnormal", "weights": {"link_congestion": 1.0}}
```
`score` runs 0 (normal) to 1 (critical). `weights` states how strongly the metric points at each cause (0.8 or more marks a primary indicator).
Because evidence carries its own weights, the correlation agent never needs to know how a specialist computed it.

### Validation on receipt

`backend/services/messages.py` checks every message before it is used:

| Check | Rule |
|---|---|
| Envelope | all of `message_id`, `incident_id`, `source_agent`, `target_agent`, `message_type`, `timestamp`, `schema_version` (strings) and `payload` (object) present; `message_type` in task/finding/diagnosis/report/error/query/clarification |
| Version | message `schema_version` must be `1.0` (otherwise: incompatible) |
| Routing | a `task` must target the receiving agent; a `finding` or `clarification` must target `fault_correlation_agent`; a `query` targets the relevant specialist; `in_reply_to` must link findings to tasks and clarifications to queries; `source_agent` must be a registered agent; one finding per agent |
| Finding payload | `finding_id`, `severity`, `confidence` (0..1), `observations`, `hypotheses`, `evidence` present with the right types; `extra` an object |
| Query payload | `causes` (list of contested causes), `metrics` (list of separating metrics to re-check), `reason` (string) |
| Clarification payload | `rechecked_metrics` (list), `refined_evidence` (list of evidence items), `assessment` (string); `in_reply_to` pointing to the query |
| Evidence items | all seven keys present; `score` a number in 0..1; `level` in normal/elevated/critical; `weights` maps cause -> number in 0..1 |

### Two-Way Agent Negotiation Flow
When the correlation agent evaluates findings and discovers a near-tie where the top two causes are within 0.10 confidence (`margin < 0.10`), it triggers a two-way negotiation round:
1. The `fault_correlation_agent` sends a `query` message to the specialist agent that observes the metrics separating the two competing causes.
2. The specialist agent re-evaluates the decisive metrics with focused sensitivity and responds with a `clarification` message carrying `refined_evidence` and an assessment.
3. The correlation agent re-scores the competing hypotheses with the refined evidence, records the before/after confidence in the report (`report["negotiation"]`), and applies calibrated uncertainty.
4. The negotiation is limited to 1 round and completes well within the 2.0 s agent timeout.

A message that fails is **rejected with every violation listed**, never partially used. The report then carries `rejected_messages` (`agent`, `message_id`, `errors`), the agent is added to `agents_unavailable`, a limitation is written, and the diagnosis continues with the remaining evidence (status `partial_diagnosis` or `inconclusive`).

### REST transport

The same messages travel over HTTP, so agents can run as separate services:

| Endpoint | Request | Response |
|---|---|---|
| `GET /api/agents` | none | name, role, owned metrics, endpoint of each specialist |
| `POST /api/agents/{name}/analyze` | a `task` message | the agent's `finding` message (422 `{message, errors}` for an invalid task, 404 for an unknown agent) |
| `POST /api/correlate` | `{"telemetry": ..., "findings": [finding messages]}` | the final report; invalid finding messages are rejected as above |
| `POST /api/diagnose` | telemetry (snapshot, series or list); `?simulate_failure=AGENT`, `?corrupt=AGENT:MODE`, `?check_stale=false` | the report (or a batch) |
| `GET /api/diagnose/stream` | `?scenario=KEY`, `?simulate_failure=AGENT`, `?corrupt=AGENT:MODE` | Server-Sent Events (SSE) stream of `event: message` then `event: report` |
| `POST /api/diagnose/stream` | telemetry body with optional simulation query parameters | Server-Sent Events (SSE) stream of `event: message` then `event: report` |

Corruption modes (fault injection for demos and tests): `missing_field`, `bad_schema_version`, `bad_evidence`, `wrong_type`, `bad_envelope`, `bad_signature`.

## 3. Final report

`status`, `suspected_root_cause`, `confidence`, `affected_devices`, `fault_scope`, `common_component`, `supporting_evidence`,
`contradicting_evidence`, `alternative_causes` (strings), `alternative_cause_details` (cause, confidence, reason), `conflict_resolution`,
`recommended_actions`, `evidence_sources`, `hypothesis_ranking`, `data_completeness`, `missing_data`, `normalization_notes`, `limitations`,
`summary`, `agent_messages`, plus:

- `conclusion`: always-present human-readable result. `suspected_root_cause` equals it except when `status` is `inconclusive` or `validation_error`, where it is `null`. `leading_hypothesis` holds the closest unverified guess.
- `confidence_level`: `High` (>= 0.80), `Medium` (>= 0.60), `Low` (>= 0.45), `Insufficient`.
- `confidence_breakdown`: `factors[]` (evidence_strength, agent_agreement, severity, data_completeness, each with `value`, `weight`, `contribution`, `rating`), `base_confidence` (sum of contributions), `penalties[]` (`reason`, `multiplier`, `before`, `after`), `conflicting_evidence` (Low/Medium/High), `bands[]`.
- `affected_scope`: `devices`, `segment`, `common_component`, `impact`, `scope_summary`, `localization_confidence`.
- `normalization`: `schema {detected, target, adapted, assumed, structural_changes}`, `transformations[] {raw_field, raw_value, raw_unit, field, value, unit, actions}`, `derived[]`, `ignored_fields`, `missing_fields`, `stale_minutes`, `inconsistencies`.
- `agents_consulted`, `agents_unavailable`, `rejected_messages`.
- `similar_incidents`: `[{incident_id, device_id, timestamp, status, suspected_root_cause, similarity_score, matched_metrics}]` indexed from historical sessions in `logs/`.
- `concurrent_faults`: `[{cause, cause_key, confidence, primary_indicators}]`, other independent causes whose own primary indicators are abnormal and that share no abnormal symptoms with the winner.
- `trends` and `samples_analyzed` (1 for a snapshot).

The ten fields required by the challenge (`incident_id`, `status`, `suspected_root_cause`, `confidence`, `affected_devices`, `supporting_evidence`, `alternative_causes`, `recommended_actions`, `evidence_sources`, `limitations`) are present in **every** report, including `validation_error`; a test asserts this for every scenario.

**Confidence penalties** applied after the weighted sum: confidence cap of 0.95 (listed as a penalty when it applies); stale telemetry x0.85; contested diagnosis (top two causes within 0.10 and sharing abnormal symptoms) x0.75; a cause whose primary indicator was never measured has its strength and severity scaled by 0.4.

| `status` | Meaning |
|---|---|
| `diagnosed` | A root cause was identified from complete data. |
| `partial_diagnosis` | A root cause was identified, but data was missing, stale, or an agent failed. Confidence is reduced. |
| `no_fault_detected` | All metrics are within expected ranges. |
| `inconclusive` | Evidence is insufficient for a reliable root cause; `suspected_root_cause` is `null` and none is claimed. |
| `validation_error` | The input could not be normalized; no diagnosis was attempted. |

## 4. Failure behaviour

An agent that raises or times out (2 s) is retried once, then reported through an `error` message. The pipeline continues with the remaining
evidence, marks the result `partial_diagnosis` (or `inconclusive` when no evidence remains), and lists the unavailable agents under `limitations`.
