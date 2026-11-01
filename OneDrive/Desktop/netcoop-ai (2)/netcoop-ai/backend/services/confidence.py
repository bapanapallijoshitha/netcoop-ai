"""Evidence grading and the documented confidence model.

Confidence = 0.40*EvidenceStrength + 0.30*AgentAgreement + 0.20*Severity + 0.10*DataCompleteness
EvidenceStrength = sum(score*weight)/sum(weight) over *available* metrics that bear on the cause,
so a normal primary metric (e.g. low interface errors) automatically counts as contradicting evidence.
"""
from .knowledge import SPEC

UNVERIFIED_PENALTY = 0.4  # cause whose primary indicator was never measured
PRIMARY = {c for *_, w, _r in SPEC.values() for c, v in w.items() if v >= .8}

W_EVIDENCE, W_AGREEMENT, W_SEVERITY, W_COMPLETENESS = .40, .30, .20, .10
MAX_CONFIDENCE = 0.95   # a single-snapshot, rule-based analysis is never reported as certain
PRIMARY_SHARE = 0.70    # when a cause has a measured primary indicator it carries 70% of evidence strength


def grade(value, warn, crit, reverse=False):
    if reverse:
        value, warn, crit = -value, -warn, -crit
    if value < warn:
        return 0.0
    if value >= crit:
        return 1.0
    return round(0.5 + 0.5 * (value - warn) / (crit - warn), 3)


def level(score):
    return "normal" if score == 0 else "elevated" if score < .75 else "critical"


def _wmean(items, cause):
    total = sum(e["weights"][cause] for e in items)
    return sum(e["score"] * e["weights"][cause] for e in items) / total


def cause_strength(evidence, cause):
    """Return (evidence_strength, severity) for a cause given a list of evidence dicts.

    With a measured primary indicator (weight >= 0.8) strength = 0.7 x primary + 0.3 x secondary, so a critical primary
    indicator is not diluted by unrelated secondary metrics that happen to look normal (e.g. normal latency during
    a DNS outage). Without one, it is the plain weighted mean.
    """
    rel = [e for e in evidence if cause in e["weights"]]
    if not rel:
        return 0.0, 0.0
    primary = [e for e in rel if e["weights"][cause] >= .8]
    secondary = [e for e in rel if e["weights"][cause] < .8]
    if primary and secondary:
        strength = PRIMARY_SHARE * _wmean(primary, cause) + (1 - PRIMARY_SHARE) * _wmean(secondary, cause)
    else:
        strength = _wmean(rel, cause)
    severity = max(e["score"] for e in primary) if primary else max(e["score"] for e in rel)
    if not primary and cause in PRIMARY:  # e.g. "weak Wi-Fi" without any signal reading is only a guess
        strength, severity = strength * UNVERIFIED_PENALTY, severity * UNVERIFIED_PENALTY
    return round(strength, 3), round(severity, 3)


def primary_indicators(evidence, cause, min_score=.75):
    """Metrics that point strongly (weight >= 0.8) at a cause and are clearly abnormal."""
    return [e["metric"] for e in evidence if e["weights"].get(cause, 0) >= .8 and e["score"] >= min_score]


def is_unverified(evidence, cause):
    """True when the cause has primary indicators in the knowledge base but none were measured."""
    return cause in PRIMARY and not any(e["weights"].get(cause, 0) >= .8 for e in evidence)


def combine(strength, agreement, severity, completeness):
    return round(W_EVIDENCE * strength + W_AGREEMENT * agreement + W_SEVERITY * severity
                 + W_COMPLETENESS * completeness, 3)


# ---- Human-readable confidence: bands and a factor-by-factor breakdown -------------------------------------
BANDS = [  # (minimum, label, meaning)
    (0.80, "High", "Several agents agree and the primary indicators are clearly abnormal. Act on it, still verify."),
    (0.60, "Medium", "Likely cause, but evidence is partial, stale or contested. Verify before acting."),
    (0.45, "Low", "Weak or one-sided evidence. Treat as a lead for investigation, not a conclusion."),
    (0.00, "Insufficient", "Below 0.45 no root cause is claimed; the report asks for more data."),
]
FACTOR_BANDS = [(0.75, "High"), (0.5, "Medium-High"), (0.25, "Medium"), (0.0, "Low")]


def band(conf):
    for lo, label, _meaning in BANDS:
        if conf >= lo:
            return label
    return BANDS[-1][1]


def _rate(x):
    for lo, label in FACTOR_BANDS:
        if x >= lo:
            return label
    return "Low"


def _conflict_level(n_contradicting, margin):
    """How much the evidence disagrees with itself (lower is better)."""
    if n_contradicting >= 2 or (margin is not None and margin < .10):
        return "High"
    if n_contradicting == 1 or (margin is not None and margin < .25):
        return "Medium"
    return "Low"


def breakdown(top, completeness, n_contradicting, margin, penalties=()):
    """Explain a confidence value: the four weighted factors, the formula, and any penalties applied afterwards."""
    parts = [
        {"factor": "Evidence strength", "key": "evidence_strength", "value": top["evidence_strength"], "weight": W_EVIDENCE,
         "rating": _rate(top["evidence_strength"]), "meaning": "How abnormal the metrics that bear on this cause are"},
        {"factor": "Agent agreement", "key": "agent_agreement", "value": top["agreement"], "weight": W_AGREEMENT,
         "rating": _rate(top["agreement"]), "meaning": "Share of reporting agents whose evidence supports this cause"},
        {"factor": "Severity", "key": "severity", "value": top["severity"], "weight": W_SEVERITY,
         "rating": _rate(top["severity"]), "meaning": "Strength of the single strongest primary indicator"},
        {"factor": "Data completeness", "key": "data_completeness", "value": completeness, "weight": W_COMPLETENESS,
         "rating": _rate(completeness), "meaning": "Core metrics actually analyzed, out of 8"},
    ]
    for p in parts:
        p["contribution"] = round(p["value"] * p["weight"], 3)
    return {"cause": top["label"], "formula": "0.40 x EvidenceStrength + 0.30 x AgentAgreement + 0.20 x Severity + 0.10 x DataCompleteness",
            "factors": parts, "base_confidence": top["confidence"],
            "conflicting_evidence": _conflict_level(n_contradicting, margin),
            "conflicting_evidence_note": "Contradicting metrics already lower Evidence strength; a close runner-up is flagged as unresolved",
            "penalties": list(penalties), "bands": [{"min": lo, "label": l, "meaning": m} for lo, l, m in BANDS]}
