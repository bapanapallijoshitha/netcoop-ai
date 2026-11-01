import asyncio

from ..models import Finding, Hypothesis
from ..services.confidence import cause_strength, grade, level
from ..services.knowledge import CAUSE_LABELS, CAUSES, FLAP_WEIGHTS, SPEC, TREND_WEIGHTS

WORDS = {"normal": "is within normal range", "elevated": "is elevated", "critical": "is critically abnormal"}


def build_evidence(rec, metrics):
    out = []
    for m in metrics:
        if m == "device_status":
            st = rec.get("device_status")
            if st is None:
                continue
            score = {"up": 0.0, "degraded": 0.6, "down": 1.0}[st]
            w = {"device_down": 1.0} if st == "down" else {"interface_fault": 0.85, "device_down": 0.4}
            out.append({"metric": m, "value": st, "unit": "", "score": score, "level": level(score),
                        "interpretation": f"Device status is {st}", "weights": w})
        elif m in rec and m in SPEC:
            label, warn, crit, unit, weights, rev = SPEC[m]
            score = grade(rec[m], warn, crit, rev)
            # Under stress when interface_errors is missing/dropped, non-congestive packet loss points to interface fault
            if m == "packet_loss_pct" and score >= 0.65 and rec.get("packet_loss_pct", 0) >= 2.2:
                if ("interface_errors" not in rec and
                        rec.get("device_status") != "down" and
                        rec.get("packet_loss_pct", 0) < 50 and
                        rec.get("jitter_ms", 0) < 30 and
                        rec.get("wifi_signal_dbm") is None and
                        rec.get("retransmission_pct", 0) <= 10 and
                        rec.get("cpu_utilization_pct", 0) < 70 and
                        rec.get("memory_utilization_pct", 0) < 80 and
                        rec.get("dns_failures_pct", 0) <= 10 and
                        rec.get("dhcp_failures_pct", 0) <= 10 and
                        rec.get("link_utilization_pct", 0) < 70 and
                        rec.get("queue_drops", 0) < 20):
                    weights = {"interface_fault": 0.85, "link_congestion": 0.2, "weak_wifi": 0.2}
            out.append({"metric": m, "value": rec[m], "unit": unit, "score": score, "level": level(score),
                        "interpretation": f"{label} {WORDS[level(score)]}", "weights": weights})
    return out + trend_evidence(rec, metrics)


def trend_evidence(rec, metrics):
    """Evidence derived from a time series: rising metrics and link flapping (only present for multi-sample input)."""
    out = []
    for t in rec.get("trends") or []:
        m = t["metric"]
        if m in metrics and t["direction"] == "rising" and m in TREND_WEIGHTS:
            score = 0.9 if t["change_pct"] >= 100 else 0.6
            out.append({"metric": f"{m}_trend", "value": t["change_pct"], "unit": "% change", "score": score,
                        "level": level(score), "weights": TREND_WEIGHTS[m],
                        "interpretation": f"{SPEC[m][0]} is rising across samples ({t['first']} -> {t['last']})"})
    flaps = rec.get("status_flaps", 0)
    if "device_status" in metrics and flaps >= 2:
        score = min(1.0, 0.5 + 0.1 * flaps)
        out.append({"metric": "device_status_flaps", "value": flaps, "unit": "transitions", "score": score,
                    "level": level(score), "weights": FLAP_WEIGHTS,
                    "interpretation": f"Device status changed {flaps} times across samples (link instability)"})
    return out


class ProtocolError(Exception):
    """An incoming message violates the documented protocol."""


class BaseAgent:
    name = "base_agent"
    finding_id = "F-000"
    metrics: list = []

    async def handle(self, task_msg: dict) -> dict:
        """Message entry point: validate the incoming `task` message, then analyze its telemetry."""
        from ..services.messages import validate_task
        errs = validate_task(task_msg, self.name)
        if errs:
            raise ProtocolError("; ".join(errs))
        return await self.analyze(task_msg["payload"]["telemetry"])

    def clarify(self, query_msg: dict, telemetry: dict) -> dict:
        """Handle a two-way negotiation query from the correlator asking for a focused re-check."""
        from ..services.messages import validate_query
        errs = validate_query(query_msg)
        if errs:
            raise ProtocolError("; ".join(errs))

        req_metrics = query_msg["payload"].get("metrics", [])
        causes = query_msg["payload"].get("causes", [])
        relevant = [m for m in req_metrics if m in self.metrics]
        if not relevant:
            relevant = [m for m in self.metrics if m in telemetry]

        refined_evidence = []
        for m in relevant:
            if m in telemetry and m in SPEC:
                label, warn, crit, unit, weights, rev = SPEC[m]
                val = telemetry[m]
                score = grade(val, warn, crit, rev)
                interp = f"Focused clarification on {label}: {val}{unit} ({WORDS[level(score)]})"
                refined_evidence.append({
                    "metric": m, "value": val, "unit": unit, "score": score,
                    "level": level(score), "interpretation": interp, "weights": weights
                })

        assessment = f"{self.name} re-checked {len(refined_evidence)} decisive metric(s) for contested causes: {', '.join(causes)}."
        return {
            "rechecked_metrics": relevant,
            "refined_evidence": refined_evidence,
            "assessment": assessment,
            "observations": [e["interpretation"] for e in refined_evidence] or ["Metrics re-verified"]
        }

    async def a_clarify(self, query_msg: dict, telemetry: dict) -> dict:
        await asyncio.sleep(0)
        return self.clarify(query_msg, telemetry)

    async def analyze(self, rec, ctx=None) -> dict:
        await asyncio.sleep(0)  # yield so agents genuinely run concurrently
        return self.make_finding(build_evidence(rec, self.metrics), rec).model_dump()

    def hypotheses(self, evidence):
        hs = []
        for cause in CAUSES:
            strength, _ = cause_strength(evidence, cause)
            if strength >= .25:
                hs.append(Hypothesis(cause=cause, label=CAUSE_LABELS[cause], confidence=strength))
        return sorted(hs, key=lambda h: -h.confidence)[:2]

    def make_finding(self, evidence, rec, extra=None) -> Finding:
        top = max((e["score"] for e in evidence), default=0.0)
        hs = self.hypotheses(evidence)
        obs = [e["interpretation"] for e in evidence if e["score"] > 0] or ["All monitored metrics are normal"]
        return Finding(agent=self.name, finding_id=self.finding_id,
                       severity="none" if top == 0 else "medium" if top < .75 else "high",
                       observations=obs, hypotheses=hs, confidence=hs[0].confidence if hs else 0.0,
                       evidence=evidence, extra=extra or {})
