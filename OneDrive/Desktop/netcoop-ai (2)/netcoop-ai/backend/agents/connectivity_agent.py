from .base import BaseAgent, build_evidence

DEFAULT_TOPOLOGY = {
    "INTERNET": ["CORE_ROUTER"],
    "CORE_ROUTER": ["HOSTEL_CORE_SW_01", "DEPT_SW_01"],
    "HOSTEL_CORE_SW_01": ["HOSTEL_AP_01", "HOSTEL_AP_02"],
    "DEPT_SW_01": ["LAB_SYS_01"],
}


def _path(node, parent):
    p = [node]
    while node in parent:
        node = parent[node]
        p.append(node)
    return p


def _descendants(node, children):
    out = []
    for c in children.get(node, []):
        out += [c] + _descendants(c, children)
    return out


class ConnectivityAgent(BaseAgent):
    """Where is the problem and how far does it spread? Also owns Wi-Fi and DNS/DHCP evidence."""
    name = "connectivity_agent"
    finding_id = "F-003"
    metrics = ["wifi_signal_dbm", "retransmission_pct", "dns_failures_pct", "dhcp_failures_pct"]

    async def analyze(self, rec, ctx=None) -> dict:
        evidence = build_evidence(rec, self.metrics)
        children = rec.get("topology") or DEFAULT_TOPOLOGY
        parent = {c: p for p, cs in children.items() for c in cs}
        affected = rec.get("affected_devices") or [rec["device_id"]]
        known = [d for d in affected if d in parent or d in children]
        if not known:
            extra = {"affected_devices": affected, "common_component": rec["device_id"], "scope": "Single device (not in topology)",
                     "scope_devices": [rec["device_id"]], "localization_confidence": 0.5}
        else:
            paths = [_path(d, parent) for d in known]
            common = next((n for n in paths[0] if all(n in p for p in paths)), known[0])
            scope = [common] + _descendants(common, children)
            # 0.9 when the fault sits on an affected device itself (unambiguous), 0.75 when inferred as a common ancestor
            conf = 0.9 if common in known else 0.75
            extra = {"affected_devices": affected, "common_component": common,
                     "scope": f"{common} and {len(scope) - 1} downstream device(s)",
                     "scope_devices": scope, "localization_confidence": conf}
        finding = self.make_finding(evidence, rec, extra)
        finding.observations.append(f"Fault scope localized around {extra['common_component']}")
        if not finding.hypotheses:
            finding.confidence = extra["localization_confidence"]
        return finding.model_dump()
