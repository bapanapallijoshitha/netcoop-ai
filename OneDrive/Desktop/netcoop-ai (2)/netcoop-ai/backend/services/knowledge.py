"""Domain knowledge: metric thresholds, cause labels, remediation actions.

SPEC[metric] = (label, warn, crit, unit, {cause: weight}, reverse)
A metric scores 0 below `warn`, 0.5 at `warn`, 1.0 at `crit` (linear in between).
`weight` is how strongly the metric points at a cause (>= 0.8 means "primary indicator").
"""

CORE_METRICS = ["latency_ms", "jitter_ms", "packet_loss_pct", "link_utilization_pct",
                "cpu_utilization_pct", "memory_utilization_pct", "queue_drops", "interface_errors"]

SPEC = {
    "latency_ms": ("Latency", 80, 250, "ms", {"link_congestion": .5, "weak_wifi": .3, "interface_fault": .3, "device_overload": .3}, False),
    "jitter_ms": ("Jitter", 20, 60, "ms", {"weak_wifi": .5, "link_congestion": .4}, False),
    "packet_loss_pct": ("Packet loss", 1, 6, "%", {"link_congestion": .5, "interface_fault": .6, "weak_wifi": .5}, False),
    "link_utilization_pct": ("Link utilization", 70, 92, "%", {"link_congestion": 1.0}, False),
    "queue_drops": ("Queue drops", 20, 120, "", {"link_congestion": .9, "device_overload": .3}, False),
    "interface_errors": ("Interface errors", 10, 100, "", {"interface_fault": 1.0}, False),
    "cpu_utilization_pct": ("CPU utilization", 70, 95, "%", {"device_overload": 1.0}, False),
    "memory_utilization_pct": ("Memory utilization", 80, 95, "%", {"device_overload": .8}, False),
    "wifi_signal_dbm": ("Wi-Fi signal", -70, -85, "dBm", {"weak_wifi": 1.0}, True),
    "retransmission_pct": ("Retransmissions", 5, 20, "%", {"weak_wifi": .8, "link_congestion": .2}, False),
    "dns_failures_pct": ("DNS failures", 5, 30, "%", {"dns_dhcp_issue": 1.0}, False),
    "dhcp_failures_pct": ("DHCP failures", 5, 30, "%", {"dns_dhcp_issue": 1.0}, False),
}

CAUSES = ["link_congestion", "interface_fault", "weak_wifi", "device_overload", "dns_dhcp_issue", "device_down"]

CAUSE_LABELS = {
    "link_congestion": "link congestion causing egress queue drops",
    "interface_fault": "interface fault (physical or driver-level errors)",
    "weak_wifi": "weak Wi-Fi signal or wireless interference",
    "device_overload": "device resource overload (CPU/memory)",
    "dns_dhcp_issue": "DNS/DHCP service failure",
    "device_down": "device down or degraded",
}

ACTIONS = {
    "link_congestion": ["Inspect upstream link utilization", "Check bandwidth allocation and top talkers",
                        "Review QoS / queue configuration", "Verify traffic distribution across uplinks"],
    "interface_fault": ["Check cabling, optics and port counters (CRC/FCS errors)", "Verify duplex/speed negotiation",
                        "Swap the cable or move to a spare port", "Update interface firmware/driver"],
    "weak_wifi": ["Check AP placement and signal coverage", "Scan for channel interference and switch channels",
                  "Review AP load and client density", "Verify AP uplink health"],
    "device_overload": ["Identify top CPU/memory processes", "Check for control-plane storms or loops",
                        "Plan capacity upgrade or traffic offload"],
    "dns_dhcp_issue": ["Verify DNS/DHCP server reachability and service status", "Check DHCP scope exhaustion",
                       "Review resolver forwarders and relay configuration"],
    "device_down": ["Verify power and management reachability", "Inspect upstream links for the device",
                    "Dispatch a field check if the device stays unreachable"],
    "none": ["No action required; continue routine monitoring"],
}

# Time-series evidence: a metric that rises across samples supports these causes (secondary weights, never primary).
TREND_WEIGHTS = {
    "interface_errors": {"interface_fault": .85},
    "queue_drops": {"link_congestion": .5},
    "link_utilization_pct": {"link_congestion": .5},
    "cpu_utilization_pct": {"device_overload": .5},
}
FLAP_WEIGHTS = {"interface_fault": .85, "device_down": .3}   # repeated up/down transitions = link instability
