from ..services.confidence import band
from ..services.knowledge import ACTIONS
from .connectivity_agent import DEFAULT_TOPOLOGY

# Every report, whatever its status, carries these keys (the challenge's required output format).
REQUIRED_FIELDS = ["incident_id", "status", "suspected_root_cause", "confidence", "affected_devices",
                   "supporting_evidence", "alternative_causes", "recommended_actions", "evidence_sources", "limitations"]

SEGMENTS = {"HOSTEL": "Hostel Network", "DEPT": "Department Network", "LAB": "Lab Network", "CORE": "Campus Core",
            "LH": "Lecture Hall Network", "LIB": "Library Network"}


def _segment(device):
    head = str(device).split("_")[0].upper()
    return SEGMENTS.get(head, f"{head.title()} segment")


def _impact(devices):
    if not devices:
        return "No impact identified"
    return f"Multiple users likely affected ({len(devices)} devices in scope)" if len(devices) > 1 \
        else "Single device affected"


def build_error_report(rec, v):
    """Rejected input still returns the full required structure so consumers never see missing keys."""
    return {"incident_id": rec.get("incident_id", "INC-AUTO"), "status": "validation_error",
            "suspected_root_cause": None, "conclusion": "Input rejected; no diagnosis attempted",
            "confidence": 0.0, "confidence_level": "Insufficient", "affected_devices": [],
            "affected_scope": {"devices": [], "segment": None, "common_component": None, "impact": "Unknown",
                               "scope_summary": "Not assessed"},
            "supporting_evidence": [], "alternative_causes": [],
            "recommended_actions": ["Fix the listed input errors and resubmit the telemetry"],
            "evidence_sources": [], "limitations": ["Input could not be normalized; no diagnosis attempted"],
            "errors": v["errors"], "normalization": v.get("normalization"), "normalization_notes": v["notes"],
            "agent_messages": [], "similar_incidents": [], "topology": rec.get("topology") or DEFAULT_TOPOLOGY}


class ReportingAgent:
    """Turns the correlated diagnosis into the unified JSON report + a human-readable summary."""
    name = "recommendation_reporting_agent"

    def build(self, corr, rec, findings, missing, failed, notes, extra_limits=(), normalization=None, agents=()):
        conn = next((f for f in findings if f["agent"] == "connectivity_agent"), None)
        extra = conn["extra"] if conn else {}
        has_cause = corr["status"] != "inconclusive" and corr.get("cause_key") not in (None, "none")
        affected = (extra.get("scope_devices") or [rec["device_id"]]) if has_cause else []
        inconclusive = corr["status"] == "inconclusive"
        limits = []
        if missing:
            limits.append("Missing data: " + ", ".join(missing))
        if inconclusive and not has_cause and len(missing) >= 4:
            limits.append(f"Insufficient telemetry: only {8 - len(missing)} of 8 core metrics were supplied")
        if failed:
            limits.append("Agents unavailable: " + ", ".join(failed))
        cr = corr["conflict_resolution"]
        if cr and cr["unresolved"]:
            limits.append(f"Competing hypotheses are close (margin {cr['margin']}); verify before acting")
        conc = corr.get("concurrent_faults") or []
        if conc:
            limits.append("Other independent primary indicators are also abnormal (" + "; ".join(
                f"{c['cause']}: {', '.join(c['primary_indicators'])}" for c in conc) + "); these may be concurrent faults")
        limits += list(extra_limits)
        if corr["status"] in ("diagnosed", "partial_diagnosis"):
            n = rec.get("samples_analyzed", 1)
            limits.append("Root cause requires further verification (rule-based analysis of "
                          + ("a single snapshot)" if n == 1 else f"{n} samples)"))
        if inconclusive and not limits:
            limits.append("Evidence is insufficient for a reliable root cause")
        if corr["cause_key"] == "none" and inconclusive:
            actions = ["Restore the unavailable agents and re-run to confirm the network is healthy"]
        elif missing and inconclusive and len(missing) >= 4:
            actions = ["Collect additional telemetry: " + ", ".join(missing[:5]) + (" ..." if len(missing) > 5 else ""),
                       "Verify device connectivity and that every monitoring agent is reporting", "Re-run the diagnosis"]
        elif corr["cause_key"] and inconclusive:
            actions = ["Gather the missing evidence and re-run before acting; the leading hypothesis is unverified"] \
                      + ACTIONS[corr["cause_key"]][:2]
        elif corr["cause_key"]:
            actions = ACTIONS[corr["cause_key"]]
        elif missing:
            actions = ["Collect additional telemetry: " + ", ".join(missing[:5]) + (" ..." if len(missing) > 5 else ""),
                       "Verify device connectivity and that every monitoring agent is reporting", "Re-run the diagnosis"]
        else:
            actions = ["Restore the unavailable agents or supply more telemetry, then re-run the diagnosis"]
        if conc and corr["cause_key"] and not inconclusive:
            actions = list(actions) + [f"Also investigate possible concurrent fault ({c['cause']}): {ACTIONS[c['cause_key']][0]}"
                                       for c in conc]
        summary = f"{corr['suspected_root_cause']} on {rec['device_id']} (confidence {corr['confidence']:.2f})."
        if corr["supporting_evidence"]:
            summary += " Key evidence: " + "; ".join(
                f"{e['metric']}={e['value']}{e['unit']}" for e in corr["supporting_evidence"][:3]) + "."
        scope_devices = affected
        scope = {"devices": scope_devices, "segment": _segment(extra.get("common_component") or rec["device_id"]) if has_cause else None,
                 "common_component": extra.get("common_component") if has_cause else None,
                 "impact": _impact(scope_devices) if has_cause else "No fault localized",
                 "scope_summary": (extra.get("scope") or "Single device") if has_cause else "No fault localized",
                 "localization_confidence": extra.get("localization_confidence") if has_cause else None}
        metric_sources = rec.get("metric_sources", {})
        tagged_evidence = []
        for e in corr["supporting_evidence"]:
            item = dict(e)
            item["source"] = metric_sources.get(e["metric"], "simulated")
            tagged_evidence.append(item)

        evidence_sources = [a for a in corr["evidence_sources"] if a in ("telemetry_agent", "infrastructure_agent", "connectivity_agent")]

        # Generate plain-language executive explanation (with deterministic fallback)
        exec_summary = summary
        if has_cause:
            dev_str = f"{rec['device_id']}" + (f" and {len(affected)-1} downstream device(s)" if len(affected) > 1 else "")
            ev_str = ", ".join(f"{e['metric']} ({e['value']}{e['unit']})" for e in corr['supporting_evidence'][:2])
            top_action = actions[0] if actions else "Review network telemetry"
            exec_summary = (
                f"Incident {rec.get('incident_id', 'AUTO')} on {dev_str} has been diagnosed with "
                f"{band(corr['confidence'])} confidence ({corr['confidence']:.2f}) as {corr['suspected_root_cause']}. "
                f"Collaborative agent evidence indicates abnormal {ev_str}. "
                f"Recommended immediate operator action: {top_action}."
            )

        return {
            "incident_id": rec["incident_id"], "device_id": rec["device_id"], "timestamp": rec["timestamp"],
            "status": corr["status"],
            "status_alias": "insufficient_evidence" if inconclusive else corr["status"],
            # an inconclusive result never names a root cause; the explanation lives in `conclusion`
            "suspected_root_cause": None if inconclusive else corr["suspected_root_cause"],
            "conclusion": corr["suspected_root_cause"], "leading_hypothesis": corr.get("leading") if inconclusive else None,
            "confidence": corr["confidence"], "confidence_level": band(corr["confidence"]),
            "confidence_breakdown": corr.get("breakdown"),
            "affected_devices": affected, "affected_scope": scope,
            "fault_scope": extra.get("scope"), "common_component": extra.get("common_component"),
            "supporting_evidence": tagged_evidence,
            "contradicting_evidence": corr["contradicting_evidence"],
            "alternative_causes": [a["cause"] for a in corr["alternative_causes"]],
            "alternative_cause_details": corr["alternative_causes"], "conflict_resolution": cr,
            "negotiation": corr.get("negotiation"),
            "similar_incidents": corr.get("similar_incidents", []),
            "topology": rec.get("topology") or DEFAULT_TOPOLOGY,
            "agent_data_quality": corr.get("agent_data_quality", {}),
            "recommended_actions": actions, "evidence_sources": evidence_sources,
            "agents_consulted": [f["agent"] for f in findings], "agents_unavailable": list(failed),
            "concurrent_faults": conc, "hypothesis_ranking": corr["ranking"], "data_completeness": corr["completeness"],
            "missing_data": missing, "normalization": normalization, "normalization_notes": notes,
            "limitations": limits, "summary": summary, "executive_summary": exec_summary}

