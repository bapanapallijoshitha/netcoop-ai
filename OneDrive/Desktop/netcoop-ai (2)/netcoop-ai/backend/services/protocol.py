"""Machine-readable description of the agent interoperability protocol (served at /api/protocol)."""
from .knowledge import CAUSE_LABELS
from .confidence import BANDS
from .messages import CORRUPTION_MODES
from .normalizer import ALIASES, LEGACY_SCHEMAS, MAX_AGE_MIN, RANGES, SUPPORTED_SCHEMAS

FIELD_DOCS = {
    "latency_ms": ("ms", "Round-trip latency"), "jitter_ms": ("ms", "Variation in latency between packets"),
    "packet_loss_pct": ("%", "Share of packets lost"), "link_utilization_pct": ("%", "Link load relative to capacity"),
    "throughput_mbps": ("Mbps", "Measured traffic rate"), "bandwidth_mbps": ("Mbps", "Link capacity"),
    "cpu_utilization_pct": ("%", "Device CPU load"), "memory_utilization_pct": ("%", "Device memory use"),
    "queue_drops": ("count/interval", "Egress queue drops in the sample interval"),
    "interface_errors": ("count/interval", "CRC/input errors in the sample interval"),
    "wifi_signal_dbm": ("dBm", "Wireless signal strength (RSSI); closer to 0 is stronger"),
    "retransmission_pct": ("%", "Share of retransmitted frames/packets"),
    "dns_failures_pct": ("%", "Share of failed DNS lookups"), "dhcp_failures_pct": ("%", "Share of failed DHCP exchanges"),
}
STATUSES = {
    "diagnosed": "A root cause was identified from complete data.",
    "partial_diagnosis": "A root cause was identified, but data was missing, stale, or an agent failed. Confidence is reduced.",
    "no_fault_detected": "All metrics are within expected ranges.",
    "inconclusive": "Evidence is insufficient for a reliable root cause; suspected_root_cause is null and none is claimed.",
    "validation_error": "The input could not be normalized; no diagnosis was attempted.",
}


def protocol_spec():
    aliases = {}
    for a, c in ALIASES.items():
        aliases.setdefault(c, []).append(a)
    fields = {k: {"unit": FIELD_DOCS.get(k, ("", ""))[0], "description": FIELD_DOCS.get(k, ("", ""))[1],
                  "valid_range": list(RANGES[k]), "aliases": aliases.get(k, [])} for k in RANGES}
    return {
        "schema_version": "1.0", "supported_schemas": sorted(SUPPORTED_SCHEMAS), "legacy_schemas_adapted": sorted(LEGACY_SCHEMAS),
        "max_telemetry_age_minutes": MAX_AGE_MIN, "telemetry_fields": fields,
        "other_fields": {"incident_id": "string", "device_id": "string (required)", "timestamp": "ISO-8601",
                         "device_status": "up | down | degraded", "topology": "{parent: [children]}",
                         "affected_devices": "[device_id]", "unit/units": "time unit for latency/jitter (s, ms, us)"},
        "message_envelope": ["message_id", "incident_id", "source_agent", "target_agent", "message_type",
                             "timestamp", "schema_version", "in_reply_to", "summary", "payload"],
        "message_types": {"task": "orchestrator -> agent", "finding": "agent -> correlation agent (in_reply_to = its task)",
                          "query": "correlation agent -> specialist agent (focused re-check of separating metrics)",
                          "clarification": "specialist agent -> correlation agent (refined evidence in reply to query)",
                          "diagnosis": "correlation agent -> reporting agent", "report": "reporting agent -> orchestrator",
                          "error": "agent -> orchestrator"},
        "confidence": {"formula": "0.40 x EvidenceStrength + 0.30 x AgentAgreement + 0.20 x Severity + 0.10 x DataCompleteness",
                       "bands": [{"min": lo, "label": l, "meaning": m} for lo, l, m in BANDS],
                       "max_confidence": 0.95,
                       "penalties": {"stale_telemetry": 0.85, "unverified_primary_indicator": 0.4, "contested_diagnosis": 0.75}},
        "message_validation": ["envelope fields and types", "schema_version == 1.0", "message_type and routing", "in_reply_to",
                               "finding payload shape", "evidence score/weights ranges"],
        "rest_endpoints": {"GET /api/agents": "list agents", "POST /api/agents/{name}/analyze": "task message -> finding message",
                           "POST /api/correlate": "{telemetry, findings[]} -> report", "POST /api/diagnose": "snapshot | series | list"},
        "corruption_modes": CORRUPTION_MODES,
        "required_report_fields": ["incident_id", "status", "suspected_root_cause", "confidence", "affected_devices",
                                   "supporting_evidence", "alternative_causes", "recommended_actions", "evidence_sources",
                                   "limitations"],
        "finding_payload": ["finding_id", "severity", "confidence", "observations", "hypotheses", "evidence"],
        "evidence_item": ["metric", "value", "unit", "score (0-1)", "level", "interpretation", "weights {cause: 0-1}"],
        "causes": CAUSE_LABELS, "statuses": STATUSES,
    }
