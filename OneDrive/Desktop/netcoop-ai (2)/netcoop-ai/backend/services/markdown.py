def _bullets(items):
    return "\n".join(f"- {i}" for i in items) if items else "- None"


def to_markdown(r):
    if r["status"] == "validation_error":
        return (f"# Incident {r['incident_id']}: input rejected\n\n**Status:** validation_error\n\n"
                f"## Errors\n{_bullets(r['errors'])}\n\nNo diagnosis was attempted.\n")
    ev = "\n".join(f"| {e['metric']} | {e['value']}{e['unit']} | {e['interpretation']} |" for e in r["supporting_evidence"])
    out = [f"# Incident {r['incident_id']}: {r['suspected_root_cause'] or r['conclusion']}", "",
           f"**Status:** {r['status']}  \n**Device:** {r['device_id']}  \n**Confidence:** {r['confidence']:.2f}  \n"
           f"**Affected devices:** {', '.join(r['affected_devices']) or 'none'}", "", r["summary"], ""]
    if ev:
        out += ["## Supporting evidence", "| Metric | Value | Interpretation |", "|---|---|---|", ev, ""]
    if r["contradicting_evidence"]:
        out += ["## Contradicting evidence", _bullets(f"{e['metric']}={e['value']}{e['unit']}: {e['interpretation']}"
                                                      for e in r["contradicting_evidence"]), ""]
    cr = r["conflict_resolution"]
    if cr:
        out += ["## Conflict resolution",
                f"{cr['winner']} outranks {cr['runner_up']} by {cr['margin']:.2f}"
                + (" (too close to call)" if cr["unresolved"] else "") + ".", "",
                "Alternatives:", _bullets(f"{a['cause']} ({a['confidence']:.2f}): {a['reason']}"
                                          for a in r["alternative_cause_details"]), ""]
    cb = r.get("confidence_breakdown")
    if cb:
        out += ["## Confidence breakdown", f"`{cb['formula']}`", "", "| Factor | Value | Weight | Rating |", "|---|---|---|---|"]
        out += [f"| {f['factor']} | {f['value']:.2f} | {f['weight']:.2f} | {f['rating']} |" for f in cb["factors"]]
        out += ["", f"Conflicting evidence: {cb['conflicting_evidence']}"]
        out += [f"Penalty: {p['reason']} (x{p['multiplier']})" for p in cb["penalties"]] + [""]
    out += ["## Recommended actions", _bullets(r["recommended_actions"]), "", "## Limitations", _bullets(r["limitations"])]
    if r.get("normalization") and r["normalization"]["transformations"]:
        out += ["", "## Input normalization", "| Raw field | Raw value | Normalized field | Normalized value |", "|---|---|---|---|"]
        out += [f"| {t['raw_field']} | {t['raw_value']}{(' ' + t['raw_unit']) if t['raw_unit'] else ''} | {t['field']} | {t['value']} {t['unit']} |"
                for t in r["normalization"]["transformations"]]
    elif r["normalization_notes"]:
        out += ["", "## Input normalization", _bullets(r["normalization_notes"])]
    out += ["", "## Agent messages", "| ID | From | To | Type |", "|---|---|---|---|"]
    out += [f"| {m['message_id']} | {m['source_agent']} | {m['target_agent']} | {m['message_type']} |"
            for m in r["agent_messages"]]
    if r.get("lag_analysis"):
        out += ["", live_markdown(r)]
    return "\n".join(out) + "\n"


def live_text(r):
    """Plain-text summary for `--probe`: stages, hop table, lag location, ranked possible cases."""
    lag, lp = r["lag_analysis"], r["live_probe"]
    out = [f"Target: {lp['target']}" + (f"  ->  {lp['resolved_ip']}" if lp["resolved_ip"] and lp["resolved_ip"] != lp["target"] else "")
           + f"   (port {lp['port']}, {lp['port_state']}, probed in {lp['duration_s']} s)", "",
           f"VERDICT: {lag['verdict']}", ""]
    out.append("Where the time goes")
    for s in lag["stages"]:
        out.append(f"  {s['stage']:<26} {('%.1f ms' % s['ms']) if s['ms'] is not None else '-':>10}  [{s['status']}]  {s['detail']}")
    if lag["hops"]:
        out += ["", "Path (hop by hop)", f"  {'hop':>3}  {'address':<40} {'avg ms':>8} {'step':>8} {'loss':>6}  zone"]
        for h in lag["hops"]:
            flag = {"latency_jump": "  <-- lag starts here", "icmp_spike": "  (ICMP slow only)", "loss": "  <-- loss starts here",
                    "icmp_loss": "  (ICMP rate-limit)"}.get(next((f for f in h["flags"] if f in ("latency_jump", "icmp_spike", "loss", "icmp_loss")), ""), "")
            avg = "%.1f" % h["avg_ms"] if h["avg_ms"] is not None else "*"
            step = ("%+.1f" % h["delta_ms"]) if h["delta_ms"] is not None else ""
            out.append(f"  {h['hop']:>3}  {(h['ip'] or '*'):<40} {avg:>8} {step:>8} {h['loss_pct']:>5.0f}%  {h['zone']}{flag}")
    out += ["", "Possible cases (most likely first)"]
    if lag["healthy"]:
        out.append("  none: nothing abnormal measured")
    for i, c in enumerate(lag["possible_cases"], 1):
        out.append(f"  {i}. [{c['likelihood']:.0%}] {c['cause']}  ({c['zone']})")
        out += [f"       evidence: {e}" for e in c["evidence"]] + [f"       check:    {x}" for x in c["next_checks"][:3]]
    out += ["", f"Agent diagnosis (from probe metrics): {r['status']}, {r.get('suspected_root_cause') or r.get('conclusion')} (confidence {r['confidence']:.2f})"]
    out += [f"Note: {n}" for n in lag["notes"]]
    return "\n".join(out)


def live_markdown(r):
    return "\n".join(["## Live probe and lag location", "", "```", live_text(r), "```", ""])
