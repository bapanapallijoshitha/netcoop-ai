from ..services.confidence import MAX_CONFIDENCE, breakdown, combine, cause_strength, is_unverified, primary_indicators
from ..services.knowledge import CAUSE_LABELS, CAUSES, CORE_METRICS


def _supporting(evidence, cause):
    ev = [e for e in evidence if cause in e["weights"] and e["score"] >= .5]
    return sorted(ev, key=lambda e: -(e["weights"][cause] * e["score"]))


def _contradicting(evidence, cause):
    return [e for e in evidence if e["weights"].get(cause, 0) >= .8 and e["score"] < .3]


def _brief(e):
    return {"metric": e["metric"], "value": e["value"], "unit": e["unit"], "interpretation": e["interpretation"]}


CONTESTED_FACTOR = 0.75  # confidence multiplier when the runner-up is within 0.10 of the winner


class FaultCorrelationAgent:
    """Combines agent findings, ranks hypotheses, detects conflicts, computes confidence."""
    name = "fault_correlation_agent"

    def correlate(self, findings, rec, missing, failed, bus=None, agents=None):
        evidence = [e for f in findings for e in f["evidence"]]
        specialist_findings = [f for f in findings if f.get("agent") != "incident_memory"]
        by_agent = {f["agent"]: f["evidence"] for f in specialist_findings if f.get("evidence")}
        analyzed_core = {e["metric"] for e in evidence} & set(CORE_METRICS)
        completeness = round(len(analyzed_core) / len(CORE_METRICS), 3)

        ranking = []
        for cause in CAUSES:
            strength, severity = cause_strength(evidence, cause)
            sup_agents = [a for a, ev in by_agent.items() if any(cause in e["weights"] and e["score"] >= .5 for e in ev)]
            # a lone reporting agent is not corroboration, so the denominator is at least 2
            agreement = round(len(sup_agents) / max(len(by_agent), 2), 3) if by_agent else 0.0
            ranking.append({"cause": cause, "label": CAUSE_LABELS[cause], "evidence_strength": strength,
                            "agreement": agreement, "severity": severity,
                            "confidence": combine(strength, agreement, severity, completeness),
                            "supporting_agents": sup_agents})
        ranking.sort(key=lambda r: -r["confidence"])
        cands = [r for r in ranking if r["evidence_strength"] >= .25]
        max_strength = max((r["evidence_strength"] for r in ranking), default=0)

        out = {"ranking": ranking, "completeness": completeness, "alternative_causes": [], "breakdown": None, "leading": None,
                "supporting_evidence": [], "contradicting_evidence": [], "conflict_resolution": None,
                "cause_key": None, "evidence_sources": [], "concurrent_faults": []}
        if not evidence or not by_agent:
            return out | {"status": "inconclusive", "confidence": 0.0,
                          "suspected_root_cause": "Insufficient telemetry to diagnose" if not evidence else "No diagnostic agents available"}
        elevated = [e for e in evidence if e["score"] > 0]
        if not cands and (elevated or completeness < .5):
            # Something is off, or too little was measured to call the network healthy: do not guess either way.
            lead = ranking[0]
            why = ("Some metrics are abnormal but cannot be attributed to a cause" if elevated
                   else f"Only {len(analyzed_core)} of {len(CORE_METRICS)} core metrics were supplied")
            return out | {"status": "inconclusive", "confidence": min(lead["confidence"], .44), "cause_key": None,
                          "suspected_root_cause": f"Insufficient evidence for a root cause. {why}",
                          "breakdown": breakdown(lead, completeness, 0, None), "leading": None}
        if not cands:
            conf = round(min(.95, (1 - max_strength) * (.5 + .5 * completeness)), 3)
            if failed:  # "healthy" cannot be asserted while part of the network is unobserved
                return out | {"status": "inconclusive", "confidence": min(conf, .5), "cause_key": "none",
                              "suspected_root_cause": "No fault found in the available data, but "
                                                      + ", ".join(failed) + " unavailable; a fault cannot be ruled out"}
            return out | {"status": "no_fault_detected", "confidence": conf, "cause_key": "none",
                          "suspected_root_cause": "No significant fault detected"}

        top = cands[0]
        out["cause_key"] = top["cause"]
        out["supporting_evidence"] = [_brief(e) for e in _supporting(evidence, top["cause"])]
        out["contradicting_evidence"] = [_brief(e) for e in _contradicting(evidence, top["cause"])]
        out["evidence_sources"] = top["supporting_agents"]
        out["alternative_causes"] = [
            {"cause": r["label"], "confidence": r["confidence"],
             "reason": "Partially supported by: " + ", ".join(e["metric"] for e in _supporting(evidence, r["cause"])[:3])
                       + ("; primary indicator not measured, so this is unverified" if is_unverified(evidence, r["cause"]) else "")
                       + ("; contradicted by: " + ", ".join(e["metric"] for e in _contradicting(evidence, r["cause"]))
                          if _contradicting(evidence, r["cause"]) else "")}
            for r in cands[1:3]]
        conf = top["confidence"]
        margin = round(conf - cands[1]["confidence"], 3) if len(cands) > 1 else None
        out["breakdown"] = breakdown(top, completeness, len(out["contradicting_evidence"]), margin)
        out["leading"] = top["label"]

        # Compute data quality weighting per agent (quality reflects non-sparse, corroborated metrics)
        agent_data_quality = {
            a_name: min(1.0, round(0.5 + 0.25 * len(ev_list), 2))
            for a_name, ev_list in by_agent.items()
        }
        out["agent_data_quality"] = agent_data_quality

        if len(cands) > 1:
            run = cands[1]
            decisive = [e["metric"] for e in _supporting(evidence, top["cause"])[:3]]
            contra = [_brief(e) for e in _contradicting(evidence, run["cause"])]
            rationale_parts = [f"Winner '{top['label']}' achieved higher confidence ({conf:.2f} vs {run['confidence']:.2f})"]
            if decisive:
                rationale_parts.append(f"anchored by decisive metrics: {', '.join(decisive)}")
            if contra:
                rationale_parts.append(f"runner-up contradicted by {', '.join(c['metric'] for c in contra)}")
            rationale = "; ".join(rationale_parts)

            out["conflict_resolution"] = {
                "winner": top["label"],
                "runner_up": run["label"],
                "margin": margin,
                "unresolved": margin < .10,
                "decisive_evidence": decisive,
                "runner_up_contradicted_by": contra,
                "resolution_rationale": rationale,
                "agent_agreement_ratio": round(len(top["supporting_agents"]) / max(1, len(by_agent)), 2),
                "agent_data_quality": agent_data_quality
            }
        if is_unverified(evidence, top["cause"]):
            return out | {"status": "inconclusive", "confidence": conf,
                          "suspected_root_cause": f"Insufficient evidence; leading hypothesis (unverified): {top['label']}"}
        if conf < .45:
            return out | {"status": "inconclusive", "confidence": conf,
                          "suspected_root_cause": "Evidence is insufficient for a definitive root cause"}
        top_primary = primary_indicators(evidence, top["cause"])

        def independent(r):
            """Both causes have their own clearly abnormal primary indicator and share no abnormal symptom evidence,
            so they are two faults rather than two explanations of the same symptoms."""
            shared = [e for e in evidence if top["cause"] in e["weights"] and r["cause"] in e["weights"] and e["score"] >= .5
                      and e["weights"][top["cause"]] < .8 and e["weights"][r["cause"]] < .8]
            return not shared

        out["concurrent_faults"] = [
            {"cause": r["label"], "confidence": r["confidence"], "cause_key": r["cause"],
             "primary_indicators": primary_indicators(evidence, r["cause"])}
            for r in cands[1:] if r["evidence_strength"] >= .5 and top_primary
            and primary_indicators(evidence, r["cause"]) and independent(r)]
        concurrent_keys = {c["cause_key"] for c in out["concurrent_faults"]}
        contested = bool(out["conflict_resolution"] and out["conflict_resolution"]["unresolved"]
                         and cands[1]["cause"] not in concurrent_keys)

        # Two-Way Negotiation (Feature 1): focused query -> clarification with specialist agent
        out["negotiation"] = None
        if contested and bus and agents:
            run = cands[1]
            top_ev_metrics = {e["metric"] for e in _supporting(evidence, top["cause"])}
            run_ev_metrics = {e["metric"] for e in _supporting(evidence, run["cause"])}
            separating = sorted(list(top_ev_metrics ^ run_ev_metrics or (top_ev_metrics | run_ev_metrics)))[:4]
            if not separating:
                separating = ["link_utilization_pct", "interface_errors", "queue_drops"]

            agent_map = {a.name: a for a in agents if hasattr(a, "name")}
            target_agent = None
            for agent_name, agent_obj in agent_map.items():
                if any(m in getattr(agent_obj, "metrics", []) for m in separating):
                    target_agent = agent_name
                    break
            if not target_agent and agents:
                target_agent = agents[0].name

            if target_agent and target_agent in agent_map:
                agent_obj = agent_map[target_agent]
                query_payload = {
                    "causes": [top["cause"], run["cause"]],
                    "metrics": separating,
                    "reason": f"Top two hypotheses '{top['label']}' and '{run['label']}' are contested within margin {margin:.3f}"
                }
                query_id = bus.send(
                    self.name, target_agent, "query", query_payload,
                    summary=f"Query {target_agent} to re-check separating metrics: {', '.join(separating)}"
                )

                try:
                    query_msg = bus.get(query_id)
                    if hasattr(agent_obj, "clarify"):
                        clarif_payload = agent_obj.clarify(query_msg, rec)
                    else:
                        clarif_payload = {
                            "rechecked_metrics": separating,
                            "refined_evidence": [],
                            "assessment": f"{target_agent} completed focused clarification."
                        }

                    clarif_id = bus.send(
                        target_agent, self.name, "clarification", clarif_payload,
                        summary=clarif_payload.get("assessment", f"Clarification from {target_agent}"),
                        in_reply_to=query_id
                    )

                    refined_ev = clarif_payload.get("refined_evidence", [])
                    if refined_ev:
                        refined_metrics = {e["metric"] for e in refined_ev}
                        merged_ev = [e for e in evidence if e["metric"] not in refined_metrics] + refined_ev
                        refined_top_st, refined_top_sev = cause_strength(merged_ev, top["cause"])
                        refined_run_st, refined_run_sev = cause_strength(merged_ev, run["cause"])
                        new_top_conf = combine(refined_top_st, agreement, refined_top_sev, completeness)
                        new_run_conf = combine(refined_run_st, agreement, refined_run_sev, completeness)
                        new_margin = round(new_top_conf - new_run_conf, 3)

                        before_conf = conf
                        # Re-score confidence after clarification
                        after_conf = round(new_top_conf * CONTESTED_FACTOR, 3) if new_margin < 0.10 else new_top_conf

                        out["negotiation"] = {
                            "negotiated": True,
                            "rounds": 1,
                            "queried_agent": target_agent,
                            "queried_metrics": separating,
                            "query_message_id": query_id,
                            "clarification_message_id": clarif_id,
                            "before_confidence": before_conf,
                            "after_confidence": after_conf,
                            "confidence_delta": round(after_conf - before_conf, 3),
                            "refined_margin": new_margin,
                            "assessment": clarif_payload.get("assessment")
                        }
                except Exception as exc:
                    bus.send(target_agent, self.name, "error",
                             {"error": str(exc), "action": "continuing with original contested findings"},
                             summary=f"Clarification query failed: {exc}", in_reply_to=query_id)

        if contested:  # a near-tie must not be reported with the confidence of a clear win
            before, conf = conf, round(conf * CONTESTED_FACTOR, 3)
            out["breakdown"]["penalties"].append({"reason": f"Top two causes are within {out['conflict_resolution']['margin']} of each other",
                                                  "multiplier": CONTESTED_FACTOR, "before": before, "after": conf})
        if out["conflict_resolution"] and cands[1]["cause"] in concurrent_keys:
            out["conflict_resolution"]["unresolved"] = False
            out["conflict_resolution"]["relationship"] = "concurrent_faults"
        if conf > MAX_CONFIDENCE:
            before, conf = conf, MAX_CONFIDENCE
            out["breakdown"]["penalties"].append({"reason": f"Single-snapshot, rule-based analysis is capped at {MAX_CONFIDENCE}",
                                                  "multiplier": round(conf / before, 3), "before": before, "after": conf})
        prefix = "Likely" if conf >= .7 else "Possible"
        status = "partial_diagnosis" if (missing or failed or contested) else "diagnosed"
        return out | {"status": status, "confidence": conf, "suspected_root_cause": f"{prefix} {top['label']}" + (
                " (a concurrent fault is also likely: " + "; ".join(c["cause"] for c in out["concurrent_faults"]) + ")"
                if out["concurrent_faults"] else "")}
