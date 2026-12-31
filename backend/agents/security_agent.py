"""SecurityRiskAgent & BlastRadiusAgent: Spatial risk assessment & containment guardrails."""
from typing import Any, Dict, List, Optional, Set
from ..services.messages import veto_message


class BlastRadiusAgent:
    """Evaluates topology dependencies and calculates downstream fault blast radius."""

    name = "blast_radius_agent"
    role = "Evaluates topology dependencies and downstream impacted device radius"

    def calculate_blast_radius(self, device_id: str, topology: Optional[Dict[str, List[str]]]) -> Dict[str, Any]:
        """Traverses downstream topology to compute impacted node count and blast radius."""
        if not topology or not isinstance(topology, dict):
            # Default flat topology fallback
            is_core = any(c in device_id.upper() for c in ("CORE", "GW", "GATEWAY", "DIST"))
            impacted = [device_id]
            if is_core:
                impacted.extend([f"HOSTEL_SW_{i:02d}" for i in range(1, 4)])
            return {
                "root_device": device_id,
                "is_core": is_core,
                "impacted_devices": impacted,
                "impacted_count": len(impacted),
                "containment_zone": "Core Backbone" if is_core else "Edge Access",
                "blast_level": "critical" if is_core and len(impacted) >= 3 else "moderate" if len(impacted) > 1 else "contained"
            }

        # Graph BFS traversal
        visited: Set[str] = set()
        queue = [device_id]
        while queue:
            curr = queue.pop(0)
            if curr not in visited:
                visited.add(curr)
                # Look for children where curr is parent or where curr is in edge
                children = topology.get(curr, [])
                for child in children:
                    if child not in visited:
                        queue.append(child)

        impacted = list(visited)
        is_core = any(c in device_id.upper() for c in ("CORE", "GW", "GATEWAY", "DIST")) or len(impacted) >= 3

        return {
            "root_device": device_id,
            "is_core": is_core,
            "impacted_devices": impacted,
            "impacted_count": len(impacted),
            "containment_zone": "Core Distribution" if is_core else "Edge Access",
            "blast_level": "critical" if len(impacted) >= 3 else "moderate" if len(impacted) > 1 else "contained"
        }

    async def execute_node(self, state: Any) -> Dict[str, Any]:
        """State graph node execution."""
        rec = state.normalized_telemetry or state.telemetry
        dev = state.device_id or rec.get("device_id", "UNKNOWN_DEV")
        topo = rec.get("topology")
        blast = self.calculate_blast_radius(dev, topo)
        return {"blast_radius": blast}


class SecurityRiskAgent:
    """Computes composite 0-100 operational risk score and guardrail veto conditions."""

    name = "security_risk_agent"
    role = "Operational risk scoring and autonomous safety guardrails"

    def assess_risk(self, state: Any, blast: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        rec = state.normalized_telemetry or state.telemetry
        dev = state.device_id or rec.get("device_id", "UNKNOWN_DEV")
        is_core = blast.get("is_core", False) if blast else ("CORE" in dev.upper())
        impacted_count = blast.get("impacted_count", 1) if blast else 1

        # Base risk from telemetry stress
        base_risk = 15.0
        if rec.get("device_status") == "down":
            base_risk += 45.0
        elif rec.get("device_status") == "degraded":
            base_risk += 20.0

        if rec.get("queue_drops", 0) > 100:
            base_risk += 15.0
        if rec.get("packet_loss_pct", 0) > 5.0:
            base_risk += 15.0

        # Topology multiplier
        if is_core:
            base_risk += 25.0
        base_risk += min(20.0, impacted_count * 5.0)

        risk_score = round(min(100.0, max(0.0, base_risk)), 1)
        requires_human_approval = risk_score >= 40.0
        isolation_veto = (is_core and impacted_count >= 3)

        res = {
            "risk_score": risk_score,
            "requires_human_approval": requires_human_approval,
            "isolation_veto": isolation_veto,
            "safety_flags": [
                *(["HIGH_RISK_CORE_INFRASTRUCTURE"] if is_core else []),
                *(["WIDE_BLAST_RADIUS"] if impacted_count >= 3 else []),
                *(["MANDATORY_HUMAN_APPROVAL"] if requires_human_approval else ["SAFE_FOR_SIMULATION"])
            ]
        }
        return res

    async def execute_node(self, state: Any) -> Dict[str, Any]:
        """State graph node execution."""
        blast = state.blast_radius
        assessment = self.assess_risk(state, blast)

        messages_to_add = []
        # If isolation veto is triggered, emit signed veto message
        if assessment.get("isolation_veto"):
            v_msg = veto_message(
                source_agent=self.name,
                target_agent="orchestrator",
                reason=f"Isolation veto on critical core infrastructure ({state.device_id}) impacting {blast.get('impacted_count', 1)} devices",
                incident_id=state.incident_id,
                risk_score=assessment["risk_score"],
                suggested_action="Simulated soft-shaping only; hardware interface isolation disallowed"
            )
            messages_to_add.append(v_msg)

        updates = {
            "context": {
                "security_risk_score": assessment["risk_score"],
                "requires_human_approval": assessment["requires_human_approval"],
                "isolation_veto": assessment["isolation_veto"],
            }
        }
        if messages_to_add:
            updates["messages"] = messages_to_add
        return updates

