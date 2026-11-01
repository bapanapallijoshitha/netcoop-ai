"""Where does it lag? Turns probe measurements into stage timings, a located lag point and ranked possible cases.

All rules are deterministic and documented here so every conclusion can be traced to a measurement.

Hop rules (traceroute data is noisy: routers often deprioritise ICMP replies addressed to themselves)
  * A latency JUMP is a hop whose average RTT is >= JUMP_MS above the previous answering hop and >= 1.5x it.
  * The jump is REAL (persistent) only if later hops stay elevated, or the jump is on the destination itself.
    If later hops drop back down, the hop is only slow at answering probes, not at forwarding traffic.
  * Packet loss at a hop is REAL only if the hops after it (or the destination) also show loss.
"""
import ipaddress

JUMP_MS = 20.0
DNS_WARN_MS, DNS_CRIT_MS = 100.0, 300.0
LOSS_WARN, LOSS_CRIT = 1.0, 5.0
LATENCY_WARN, LATENCY_CRIT = 80.0, 250.0
JITTER_WARN = 20.0
_CGNAT = ipaddress.ip_network("100.64.0.0/10")

ZONE_LABELS = {
    "dns": "DNS resolver", "local": "Local network / gateway", "internet": "ISP / internet path",
    "destination": "Destination host or its network", "unknown": "Unknown",
}


def zone_of(ip, dest_ip=None):
    if not ip:
        return "unknown"
    if dest_ip and ip == dest_ip:
        return "destination"
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return "unknown"
    return "local" if (a.is_private or a.is_link_local or a in _CGNAT) and not a.is_loopback else "internet"


def _sev(v, warn, crit):
    return "critical" if v >= crit else "warning" if v >= warn else "ok"


def stages(probe):
    out = []
    d = probe["dns"]
    if d["performed"]:
        if d["ip"] is None:
            out.append({"stage": "DNS lookup", "ms": None, "status": "failed", "detail": d["error"]})
        else:
            sev = _sev(d["first_ms"] or 0, DNS_WARN_MS, DNS_CRIT_MS)
            det = f"{d['failures']} of {d['attempts']} lookups failed" if d["failures"] else f"resolved to {d['ip']}"
            out.append({"stage": "DNS lookup", "ms": d["first_ms"], "status": sev, "detail": det})
    t = probe["tcp"]
    if t["received"]:
        sev = max((_sev(t["avg_ms"], LATENCY_WARN, LATENCY_CRIT), "critical" if t["loss_pct"] >= LOSS_CRIT else
                   "warning" if t["loss_pct"] >= LOSS_WARN else "ok"), key=["ok", "warning", "critical"].index)
        out.append({"stage": f"TCP connect to port {t['port']}", "ms": t["avg_ms"], "status": sev,
                    "detail": f"{t['port_state']}; loss {t['loss_pct']}%, jitter {t['jitter_ms']} ms, p95 {t['p95_ms']} ms"})
    else:
        out.append({"stage": f"TCP connect to port {t['port']}", "ms": None, "status": "failed",
                    "detail": "no reply to any attempt (" + ", ".join(f"{k} x{v}" for k, v in t["states"].items()) + ")"})
    return out


def analyze_hops(hops, dest_ip=None, reached=False):
    """-> (annotated hops, findings). Each hop gets delta_ms, zone and flags."""
    answering = [h for h in hops if h["avg_ms"] is not None]
    findings, prev = [], None
    for h in hops:
        h["zone"] = zone_of(h["ip"], dest_ip)
        h["delta_ms"], h["flags"] = None, []
    for idx, h in enumerate(answering):
        base = prev["avg_ms"] if prev else 0.0
        h["delta_ms"] = round(h["avg_ms"] - base, 2)
        later = answering[idx + 1:]
        is_last = idx == len(answering) - 1
        if h["delta_ms"] >= JUMP_MS and h["avg_ms"] >= 1.5 * base:
            persistent = (is_last and (reached or h["ip"] == dest_ip)) or (
                bool(later) and min(x["avg_ms"] for x in later) >= base + 0.6 * h["delta_ms"])
            if is_last and not persistent:
                persistent = True   # nothing after it to contradict; treat the final answering hop as real
            h["flags"].append("latency_jump" if persistent else "icmp_spike")
            findings.append({"kind": "latency_jump" if persistent else "icmp_spike", "hop": h["hop"], "ip": h["ip"],
                             "zone": h["zone"], "delta_ms": h["delta_ms"], "avg_ms": h["avg_ms"],
                             "severity": "warning" if h["avg_ms"] < LATENCY_CRIT else "critical",
                             "message": (f"Latency rises by {h['delta_ms']:.0f} ms at hop {h['hop']} ({h['ip']}) and stays high on later hops: lag is introduced here"
                                         if persistent else
                                         f"Hop {h['hop']} ({h['ip']}) answers {h['delta_ms']:.0f} ms slower but later hops are fast again: probably ICMP rate-limiting, not real lag")})
        prev = h
    # loss: real only if it continues to the end of the path; report only where it starts
    real_loss_seen = False
    for i, h in enumerate(hops):
        if h["loss_pct"] >= 30 and h["ip"] is not None:
            tail = [x for x in hops[i + 1:] if x["ip"] is not None]
            real = bool(tail) and all(x["loss_pct"] >= 15 for x in tail)
            if not tail and reached:
                real = True
            if real and real_loss_seen:
                h["flags"].append("loss_continues")
                continue
            real_loss_seen = real_loss_seen or real
            h["flags"].append("loss" if real else "icmp_loss")
            findings.append({"kind": "loss" if real else "icmp_loss", "hop": h["hop"], "ip": h["ip"], "zone": h["zone"],
                             "loss_pct": h["loss_pct"], "severity": "critical" if real else "info",
                             "message": (f"Packet loss starts at hop {h['hop']} ({h['ip']}) and continues to the destination"
                                         if real else f"Hop {h['hop']} ({h['ip']}) drops {h['loss_pct']:.0f}% of probes but later hops answer: ICMP rate-limiting, not real loss")})
    silent_tail = 0
    for h in reversed(hops):
        if h["ip"] is None:
            silent_tail += 1
        else:
            break
    if hops and not reached and silent_tail >= 3 and answering:
        last = answering[-1]
        findings.append({"kind": "path_ends", "hop": last["hop"], "ip": last["ip"], "zone": last["zone"], "severity": "info",
                         "message": f"Trace stops answering after hop {last['hop']} ({last['ip']}). Either traffic is blocked beyond it or the destination ignores trace probes (common for firewalls)"})
    return hops, findings


def locate(probe):
    """Main entry point. Returns the `lag_analysis` block for the report."""
    d, t, p = probe["dns"], probe["tcp"], probe["path"]
    st = stages(probe)
    hops, hop_findings = analyze_hops(list(p["hops"]), probe["ip"], p.get("reached", False)) if p["hops"] else ([], [])
    cases = []

    def case(key, cause, zone, likelihood, evidence, checks, hop=None, ip=None):
        cases.append({"key": key, "cause": cause, "zone": ZONE_LABELS[zone], "likelihood": round(min(likelihood, 0.95), 2),
                      "evidence": evidence, "next_checks": checks, "hop": hop, "ip": ip})

    # ---- DNS
    if d["performed"] and d["ip"] is None:
        case("dns_failure", "Hostname does not resolve", "dns", 0.95, [d["error"] or "lookup failed"],
             ["Check the spelling of the hostname", "Try another resolver (e.g. 8.8.8.8 or 1.1.1.1) to see if your DNS server is the problem",
              "Check that the device has a DNS server configured (DHCP option 6)"])
    elif d["performed"]:
        if d["failures"]:
            case("dns_flaky", "Intermittent DNS failures", "dns", 0.5 + 0.4 * d["failure_pct"] / 100,
                 [f"{d['failures']} of {d['attempts']} lookups failed"], ["Check the primary DNS server health", "Try a secondary resolver"])
        if (d["first_ms"] or 0) >= DNS_WARN_MS:
            sev = _sev(d["first_ms"], DNS_WARN_MS, DNS_CRIT_MS)
            case("dns_slow", "Slow DNS resolution adds delay before the connection even starts", "dns",
                 0.9 if sev == "critical" else 0.65, [f"First lookup took {d['first_ms']:.0f} ms (warn {DNS_WARN_MS:.0f} ms)"],
                 ["Use a nearer or faster resolver", "Check resolver load and forwarders", "Repeat the test: a cached answer should be much faster"])

    # ---- reachability / service
    if t["received"] == 0 and (d["ip"] or not d["performed"]):
        reached_by_trace = p.get("reached")
        if reached_by_trace:
            case("service_blocked", "Host is reachable but the port is filtered or the service is down", "destination", 0.8,
                 [f"Trace reached {probe['ip']} but TCP port {t['port']} never answered ({', '.join(t['states'])})"],
                 ["Confirm the service is running and listening", "Check host and network firewalls for this port", "Try another port with --port"])
        else:
            last = next((h for h in reversed(hops) if h["ip"]), None)
            case("unreachable", "Destination unreachable or blocking all probes", "internet" if last else "unknown", 0.8,
                 [f"No TCP reply on port {t['port']}" + (f"; trace last answered at hop {last['hop']} ({last['ip']})" if last else "; no hop answered either")],
                 (["Check the next hop after " + last["ip"] + " (routing or an ACL may drop traffic)"] if last else
                  ["Check this device's own link, gateway and default route", "Install traceroute (or run tracert) so the failing hop can be located"])
                 + ["Confirm the host is powered on and the address is right"], hop=last["hop"] if last else None, ip=last["ip"] if last else None)
    elif t["port_state"] == "refused" and t["received"]:
        case("port_closed", "Host answers but the tested port is closed (not a lag problem)", "destination", 0.3,
             [f"Port {t['port']} refused connections; round trip still measured ({t['avg_ms']} ms)"], ["Try the port the service really uses with --port"])

    # ---- latency / loss located on the path
    for f in hop_findings:
        if f["kind"] == "latency_jump":
            local = f["zone"] == "local"
            first = f["hop"] == (hops[0]["hop"] if hops else 1)
            case(f"lag_hop_{f['hop']}", ("Local network / gateway lag" if first or local else "Lag introduced on the upstream path")
                 + f" at hop {f['hop']}", f["zone"] if f["zone"] != "unknown" else "internet",
                 0.55 + min(f["delta_ms"] / 200, 0.35),
                 [f"+{f['delta_ms']:.0f} ms at hop {f['hop']} ({f['ip']}), average {f['avg_ms']:.0f} ms"],
                 (["Check Wi-Fi signal and channel congestion", "Check the gateway/AP CPU and uplink utilization", "Test from a wired port to rule out Wi-Fi"]
                  if first or local else
                  ["Run a traceroute again at a different time: congestion at peering points is often time-dependent",
                   "Report hop " + str(f["hop"]) + " (" + str(f["ip"]) + ") to the ISP with this trace"]), hop=f["hop"], ip=f["ip"])
        elif f["kind"] == "loss":
            case(f"loss_hop_{f['hop']}", f"Packet loss begins at hop {f['hop']}", f["zone"] if f["zone"] != "unknown" else "internet",
                 0.6 + min(f["loss_pct"] / 200, 0.3), [f["message"]],
                 ["Check the interface at this hop for errors/duplex mismatch", "Check for congestion or a failing link after this hop"],
                 hop=f["hop"], ip=f["ip"])

    # ---- end-to-end symptoms without a located hop
    located = any(c["hop"] for c in cases)
    if t["received"] and not located:
        if t["avg_ms"] >= LATENCY_WARN:
            tail = hops[-1] if hops else None
            if hops and p.get("reached") and tail["avg_ms"] is not None and t["avg_ms"] > tail["avg_ms"] + 50:
                case("host_slow", "Network path is fast but connecting to the host is slow (host or service overloaded)", "destination", 0.7,
                     [f"Trace to host {tail['avg_ms']:.0f} ms but TCP connect {t['avg_ms']:.0f} ms"],
                     ["Check CPU, memory and accept-queue backlog on the destination"])
            else:
                case("distance_or_path", "High end-to-end latency with no single bad hop (long path or distributed congestion)",
                     "internet", 0.55 if t["avg_ms"] < LATENCY_CRIT else 0.7,
                     [f"Average connect time {t['avg_ms']:.0f} ms" + ("" if hops else "; no hop data to narrow it down")],
                     ["Compare with a closer server", "Install traceroute (or run the trace as admin) to locate the slow hop"] if not hops else
                     ["Compare with a closer server to separate distance from congestion"])
        if t["loss_pct"] >= LOSS_WARN:
            case("loss_unlocated", "Packet loss measured end to end", "internet", 0.5 + min(t["loss_pct"] / 40, 0.4),
                 [f"{t['loss_pct']}% of connection attempts timed out"], ["Run again; check Wi-Fi/cable first, then the upstream link"])
        if t["jitter_ms"] >= JITTER_WARN:
            case("jitter", "Unstable latency (jitter)", "local" if (hops and hops[0]["zone"] == "local") else "internet",
                 0.5 + min(t["jitter_ms"] / 200, 0.35), [f"Jitter {t['jitter_ms']} ms across {t['sent']} samples"],
                 ["Check for Wi-Fi interference or a busy shared link", "Pause large downloads and re-test"])
    if t["syn_retransmits"]:
        case("syn_retransmit", "Lost packets forced TCP to retransmit (connect took about 1 s or more)", "internet",
             0.5 + 0.1 * min(t["syn_retransmits"], 4), [f"{t['syn_retransmits']} of {t['sent']} connects needed a SYN retransmit"],
             ["Look for loss on the path; see the hop table"])

    cases.sort(key=lambda c: -c["likelihood"])
    healthy = not cases or all(c["key"] == "port_closed" for c in cases)
    primary = None
    if cases and not healthy:
        top = cases[0]
        primary = {"zone": top["zone"], "hop": top["hop"], "ip": top["ip"], "cause": top["cause"]}
    if healthy:
        verdict = "No lag detected: DNS, connection time and every hop are within normal range"
    elif primary and primary["hop"]:
        verdict = f"Lag/fault located at hop {primary['hop']} ({primary['ip']}), zone: {primary['zone']}"
    else:
        verdict = f"Lag/fault located in: {cases[0]['zone']} ({cases[0]['cause']})"
    notes = []
    if not p["available"] and p.get("note"):
        notes.append(p["note"])
    if hops and not p.get("reached"):
        notes.append("Trace did not reach the destination; hop analysis covers the answered part of the path only")
    notes.append("TCP connect time is used as the round-trip measure; it equals ICMP ping plus a small handshake cost")
    return {"verdict": verdict, "primary": primary, "healthy": healthy, "stages": st, "hops": hops, "hop_findings": hop_findings,
            "possible_cases": cases, "notes": notes}
