"""RemediationCriticAgent: Digital-Twin Sandbox Validator & Critic."""
from copy import deepcopy
from typing import Any, Dict, Optional
from ..services.knowledge import SPEC
from ..services.confidence import grade
from ..services.messages import veto_message
from ..services.remediation import get_remediation_plan


class RemediationCriticAgent:
    """Simulates proposed corrective actions against a digital-twin model to approve, modify, or veto."""

    name = "remediation_critic_agent"
    role = "Digital-twin sandbox validator evaluating proposed remediations"

    def evaluate_plan(
        self,
        suspected_cause: Optional[str],
        telemetry: Dict[str, Any],
        isolation_veto: bool = False,
    ) -> Dict[str, Any]:
        """Runs digital-twin simulation and critiques safety and efficacy."""
        if not suspected_cause or suspected_cause in ("normal", "no_fault_detected", "none"):
            return {
                "verdict": "approved",
                "confidence": 0.95,
                "notes": "No active fault requiring remediation intervention.",
                "sandbox_result": None
            }

        plan = get_remediation_plan(suspected_cause)
        if not plan:
            return {
                "verdict": "modified",
                "confidence": 0.60,
                "notes": f"No canonical remediation plan mapped for '{suspected_cause}'; operator inspection required.",
                "sandbox_result": None
            }

        if isolation_veto:
            return {
                "verdict": "vetoed",
                "confidence": 0.90,
                "notes": "Critic Veto: Action involves high-risk path perturbation on critical core node. Hold for human override.",
                "sandbox_result": {
                    "action_taken": plan["title"],
                    "status": "vetoed_by_guardrail",
                    "post_remediation_report": {"status": "vetoed"}
                }
            }

        # Clone model to guarantee zero side effects
        model_copy = deepcopy(telemetry)
        for k, v in plan["metric_changes"].items():
            model_copy[k] = v

        # Check if projected metrics recover to normal
        anomalies_left = []
        for k, v in plan["metric_changes"].items():
            if k in SPEC:
                lbl, warn, crit, unit, _, rev = SPEC[k]
                score = grade(v, warn, crit, rev)
                if score > 0:
                    anomalies_left.append(k)

        if not anomalies_left:
            return {
                "verdict": "approved",
                "confidence": 0.95,
                "notes": f"Sandbox simulation verified: Metric recovery confirmed normal ({plan['title']}).",
                "sandbox_result": {
                    "action_taken": plan["title"],
                    "status": "remediated_simulated",
                    "post_remediation_report": {"status": "no_fault_detected", "confidence": 0.95}
                }
            }
        else:
            return {
                "verdict": "modified",
                "confidence": 0.70,
                "notes": f"Sandbox simulation yielded partial resolution (residual anomalies: {anomalies_left}).",
                "sandbox_result": {
                    "action_taken": plan["title"],
                    "status": "partial_remediation",
                    "post_remediation_report": {"status": "partial_diagnosis", "confidence": 0.70}
                }
            }

    async def execute_node(self, state: Any) -> Dict[str, Any]:
        """State graph node execution."""
        rec = state.normalized_telemetry or state.telemetry
        top_cause = None
        if state.hypotheses:
            top_cause = state.hypotheses[0].get("cause")
        elif state.final_report:
            top_cause = state.final_report.get("suspected_root_cause")

        isolation_veto = bool(state.context.get("isolation_veto", False))
        review = self.evaluate_plan(top_cause, rec, isolation_veto=isolation_veto)

        updates: Dict[str, Any] = {"critic_review": review}
        if review["verdict"] == "vetoed":
            updates["messages"] = [
                veto_message(
                    source_agent=self.name,
                    target_agent="cognitive_supervisor",
                    reason=review["notes"],
                    incident_id=state.incident_id,
                    risk_score=90.0,
                    suggested_action="Reject automated execution; manual review required"
                )
            ]
        return updates
