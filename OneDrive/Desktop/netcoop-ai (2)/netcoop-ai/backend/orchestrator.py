import asyncio
import json
import re
from pathlib import Path

from .agents.connectivity_agent import ConnectivityAgent
from .agents.correlation_agent import FaultCorrelationAgent
from .agents.infrastructure_agent import InfrastructureAgent
from .agents.reporting_agent import ReportingAgent
from .agents.telemetry_agent import TelemetryAgent
from .models import MessageBus
from .agents.reporting_agent import build_error_report
from .services.messages import corrupt_message, validate_finding
from .services.timeseries import normalize_input
from .services.registry import GLOBAL_AGENT_REGISTRY, AgentRecord


def register_agent(agent_name: str, role: str = "External Diagnostic Agent", capabilities: list = None) -> None:
    """Register an external or custom agent name in the authorized agent registry."""
    if agent_name and isinstance(agent_name, str):
        clean = agent_name.strip()
        GLOBAL_AGENT_REGISTRY.register(AgentRecord(
            name=clean,
            role=role,
            transport="rest",
            schema_version="1.0",
            capabilities=capabilities or ["external domain metrics"]
        ))


def is_agent_registered(agent_name: str) -> bool:
    """Check if an agent is authorized in the registry."""
    return GLOBAL_AGENT_REGISTRY.is_registered(agent_name)


class Orchestrator:
    """Validates input, fans out to specialist agents in parallel, retries/recovers, then correlates and reports."""
    name = "orchestrator"
    STALE_FACTOR = 0.85  # confidence multiplier for outdated telemetry

    def __init__(self, fail_agents=(), timeout=2.0, retries=1, log_dir=None, corrupt=None, check_stale=True, on_message=None):
        self.log_dir, self.check_stale = log_dir, check_stale
        self.corrupt = dict(corrupt or {})   # {agent_name: corruption_mode}: simulate a faulty/incompatible agent
        self.fail_agents, self.timeout, self.retries = set(fail_agents), timeout, retries
        self.on_message = on_message
        self.agents = [TelemetryAgent(), InfrastructureAgent(), ConnectivityAgent()]
        self.correlator, self.reporter = FaultCorrelationAgent(), ReportingAgent()

    async def _run_agent(self, agent, bus, task_id=None):
        err = None
        for attempt in range(1, self.retries + 2):
            try:
                if agent.name in self.fail_agents:
                    raise RuntimeError("simulated agent failure")
                return await asyncio.wait_for(agent.handle(bus.get(task_id)), self.timeout)
            except Exception as exc:  # noqa: BLE001 - any agent failure must be survivable
                err = f"{type(exc).__name__}: {exc}"
        bus.send(agent.name, self.name, "error", {"error": err, "attempts": self.retries + 1,
                                                  "action": "continuing with reduced confidence"},
                 summary=f"No response after {self.retries + 1} attempts ({err}); continuing without this agent",
                 in_reply_to=task_id)
        return None

    async def run(self, payload) -> dict:
        if isinstance(payload, list):   # batch: one diagnosis per device / incident
            if not payload:
                return build_error_report({}, {"errors": ["Batch payload is an empty list"], "notes": [], "normalization": None})
            return await self.run_batch(payload)
        report = await self._run(payload)
        self._log(report)
        return report

    async def run_batch(self, payloads) -> dict:
        reports = [await self.run(p) for p in payloads]
        summary = [{"incident_id": r.get("incident_id"), "device_id": r.get("device_id"), "status": r["status"],
                    "confidence": r["confidence"], "root_cause": r.get("suspected_root_cause") or r.get("conclusion"),
                    "errors": r.get("errors", [])} for r in reports]
        counts = {}
        for r in reports:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        return {"status": "batch", "count": len(reports), "status_counts": counts, "summary": summary, "reports": reports}

    def _log(self, report):
        """Basic persistent log: one JSONL file per incident (every message, then the final report)."""
        if not self.log_dir:
            return
        d = Path(self.log_dir)
        d.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", str(report.get("incident_id", "INC-AUTO")))
        with open(d / f"{name}.jsonl", "a", encoding="utf-8") as f:
            for m in report.get("agent_messages", []):
                f.write(json.dumps({"entry": "message", **m}) + "\n")
            f.write(json.dumps({"entry": "report", **{k: v for k, v in report.items() if k != "agent_messages"}}) + "\n")

    @staticmethod
    def _finding_summary(f):
        obs = [o for o in f["observations"] if not o.startswith("Fault scope")][:3]
        text = "; ".join(obs) if obs else "No abnormal readings"
        scope = f["extra"].get("scope")
        return f"{text}. Scope: {scope}" if scope else text

    async def _run(self, payload) -> dict:
        v = normalize_input(payload, check_stale=self.check_stale)
        rec = v["record"]
        bus = MessageBus(rec.get("incident_id", "INC-AUTO"), on_message=self.on_message)
        if not v["valid"]:
            return build_error_report(rec, v)
        task_ids = {a.name: bus.send(self.name, a.name, "task",
                                     {"task": "analyze", "metrics": a.metrics, "telemetry": rec},
                                     summary="Analyze " + ", ".join(a.metrics)) for a in self.agents}
        results = await asyncio.gather(*(self._run_agent(a, bus, task_ids[a.name]) for a in self.agents))
        finding_ids = {}
        for a, f in zip(self.agents, results):
            if f:
                finding_ids[a.name] = bus.send(
                    f["agent"], self.correlator.name, "finding",
                    {"finding_id": f["finding_id"], "severity": f["severity"], "confidence": f["confidence"],
                     "observations": f["observations"], "hypotheses": f["hypotheses"], "evidence": f["evidence"],
                     "extra": f["extra"]},
                    summary=self._finding_summary(f), in_reply_to=task_ids[f["agent"]])
        for agent, mode in self.corrupt.items():   # test hook: damage a message "in transit"
            if agent in finding_ids:
                corrupt_message(bus.get(finding_ids[agent]), mode)
        return self._consolidate(bus, v, [(n, bus.get(i)) for n, i in finding_ids.items()], task_ids)

    def consolidate_external(self, raw_telemetry, finding_messages) -> dict:
        """Correlate + report from finding messages produced elsewhere (e.g. agents called over REST)."""
        v = normalize_input(raw_telemetry, check_stale=self.check_stale)
        rec = v["record"]
        bus = MessageBus(rec.get("incident_id", "INC-AUTO"), on_message=self.on_message)
        if not v["valid"]:
            return build_error_report(rec, v)
        pairs = []
        for m in finding_messages if isinstance(finding_messages, list) else []:
            bus.messages.append(m)   # keep exactly what was received, valid or not
            pairs.append((m.get("source_agent") if isinstance(m, dict) else None, m))
        report = self._consolidate(bus, v, pairs, None)
        self._log(report)
        return report

    def _consolidate(self, bus, v, pairs, task_ids) -> dict:
        """Validate every finding message, correlate the valid ones, and build the report."""
        rec, names = v["record"], [a.name for a in self.agents]
        findings, rejected, seen = [], [], set()
        for agent, msg in pairs:
            errs = validate_finding(msg, task_ids.get(agent) if task_ids else None)
            reg_err = GLOBAL_AGENT_REGISTRY.validate_source_agent(agent)
            if not errs and reg_err:
                errs = [reg_err]
            if not errs and agent in seen:
                errs = [f"Duplicate finding from '{agent}'"]
            if errs:
                mid = msg.get("message_id") if isinstance(msg, dict) else None
                rejected.append({"agent": agent or "unknown", "message_id": mid, "errors": errs})
                bus.send(self.correlator.name, self.name, "error",
                         {"error": "Rejected invalid finding message", "rejected_message": mid, "details": errs,
                          "action": "continuing without this agent's evidence"},
                         summary=f"Rejected message from {agent or 'unknown'}: {errs[0]}"
                                 + (f" (+{len(errs) - 1} more)" if len(errs) > 1 else ""), in_reply_to=mid)
            else:
                seen.add(agent)
                findings.append({"agent": agent, **msg["payload"]})
        failed = [n for n in names if n not in seen]

        # Incident Memory (Feature 5): Index past sessions in logs/ and find similar incidents
        from .services.memory import query_incident_memory
        similar_incidents, mem_evidence = query_incident_memory(rec, log_dir=self.log_dir)
        if mem_evidence:
            findings.append({
                "agent": "incident_memory",
                "finding_id": "FIND-MEM-001",
                "severity": "medium",
                "confidence": mem_evidence["score"],
                "observations": [mem_evidence["interpretation"]],
                "hypotheses": [],
                "evidence": [mem_evidence],
                "extra": {}
            })

        corr = self.correlator.correlate(findings, rec, v["missing"], failed, bus=bus, agents=self.agents)
        corr["similar_incidents"] = similar_incidents
        extra_limits = [f"Rejected invalid message from {r['agent']} ({r['message_id']}): " + "; ".join(r["errors"][:3])
                        for r in rejected]
        if v["stale_minutes"] is not None and corr["cause_key"]:
            before = corr["confidence"]
            corr["confidence"] = round(before * self.STALE_FACTOR, 3)
            if corr["breakdown"]:
                corr["breakdown"]["penalties"].append({"reason": f"Telemetry is {v['stale_minutes']} minutes old",
                                                       "multiplier": self.STALE_FACTOR, "before": before, "after": corr["confidence"]})
            if corr["status"] == "diagnosed":
                corr["status"] = "partial_diagnosis"
            extra_limits.append(f"Telemetry is {v['stale_minutes']} minutes old; confidence reduced")
        if any(x.startswith("Inconsistent") for x in v["notes"]):
            extra_limits.append("Input contained inconsistent values (see normalization_notes)")
        cr = corr["conflict_resolution"]
        bus.send(self.correlator.name, self.reporter.name, "diagnosis",
                 {"status": corr["status"], "cause": corr["suspected_root_cause"], "confidence": corr["confidence"],
                  "conflict_resolution": cr},
                 summary=(f"{corr['suspected_root_cause']} (confidence {corr['confidence']:.2f})"
                          + (f"; beat '{cr['runner_up']}' by {cr['margin']:.2f}" if cr else "")))
        report = self.reporter.build(corr, rec, findings, v["missing"], failed, v["notes"], extra_limits,
                                     normalization=v["normalization"], agents=names)
        report["rejected_messages"] = rejected
        report["trends"] = rec.get("trends")
        report["samples_analyzed"] = rec.get("samples_analyzed", 1)

        # Spatial blast radius, security risk, and critic simulation
        from .agents.security_agent import BlastRadiusAgent, SecurityRiskAgent
        from .agents.critic_agent import RemediationCriticAgent
        from .agents.anomaly_agent import AnomalyDefenseAgent, TrafficEngineeringAgent

        dev_id = report.get("device_id", rec.get("device_id", "UNKNOWN"))
        blast = BlastRadiusAgent().calculate_blast_radius(dev_id, rec.get("topology"))
        report["blast_radius"] = blast

        mock_state = type("StateObj", (), {"normalized_telemetry": rec, "device_id": dev_id})()
        sec = SecurityRiskAgent().assess_risk(mock_state, blast)
        report["security_risk"] = sec

        top_cause = corr.get("suspected_root_cause")
        report["critic_review"] = RemediationCriticAgent().evaluate_plan(top_cause, rec, isolation_veto=sec.get("isolation_veto", False))
        report["anomaly_detection"] = AnomalyDefenseAgent().detect_anomalies(rec)
        report["traffic_engineering"] = TrafficEngineeringAgent().analyze_traffic_paths(rec, top_cause)

        bus.send(self.reporter.name, self.name, "report",
                 {"status": report["status"], "confidence": report["confidence"], "incident_id": report["incident_id"]},
                 summary=f"Final report ready: {report['status']}, confidence {report['confidence']:.2f}")
        report["agent_messages"] = bus.messages
        return report

    async def run_graph(self, payload) -> dict:
        """Executes the StateGraph engine with supervisor-critic consensus."""
        from .agents.supervisor_agent import CognitiveSupervisorAgent
        supervisor = CognitiveSupervisorAgent(log_dir=self.log_dir, check_stale=self.check_stale, on_message=self.on_message)
        graph = supervisor.build_graph()
        initial_state = {"telemetry": payload if isinstance(payload, dict) else {}}
        state = await graph.invoke(initial_state)
        report = state.final_report or {}
        self._log(report)
        return report



def diagnose_sync(payload, **kw) -> dict:
    return asyncio.run(Orchestrator(**kw).run(payload))
