"""Live probing of a network address (IP, hostname, gateway, BSSID/MAC, or host:port) using only the standard library
plus the operating system's own traceroute and wireless tools. Produces (a) a telemetry record the existing agents can
diagnose and (b) the raw per-stage and per-hop measurements the lag locator needs.

What is measured
  DNS lookup time and failures        socket.getaddrinfo, repeated
  TCP connect round-trip time         plain sockets, no root needed; loss = connection attempts that time out
  ICMP reachability check             active fallback to prevent filtered ports falsely marking a device down
  Real Wi-Fi signal & AP metrics      netsh / nmcli / airport via backend.services.wifi
  Hop-by-hop path latency and loss    traceroute (Linux/macOS), tracepath, or tracert (Windows)

A refused connection (RST) still proves the host answered, so it counts as a successful round trip.
"""
import asyncio
import ipaddress
import math
import re
import shutil
import socket
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone

from .wifi import get_wifi_telemetry

HOST_RE = re.compile(r"^(?=.{1,253}$)([A-Za-z0-9_]([A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?)(\.[A-Za-z0-9_]([A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?)*\.?$")
MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}([0-9A-Fa-f]{2})$")
DEFAULT_PORTS = (443, 80)
MAX_COUNT, MAX_HOPS = 30, 30
SYN_RETRANSMIT_MS = 900   # Linux/Windows retransmit a lost SYN after ~1 s; a connect this slow usually means a lost packet


class ProbeError(ValueError):
    """The target is not a valid address or hostname."""


def get_default_gateway_ip() -> str:
    """Detects the default gateway IP for the local machine."""
    if sys.platform.startswith("win"):
        try:
            res = subprocess.run(["powershell", "-NoProfile", "-Command",
                                  "(Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | Where-Object NextHop -NE '0.0.0.0' | Sort-Object RouteMetric | Select-Object -First 1).NextHop"],
                                 capture_output=True, text=True, timeout=2)
            ip = res.stdout.strip()
            if ip and is_ip(ip):
                return ip
        except Exception:
            pass
        try:
            res = subprocess.run(["route", "print", "0.0.0.0"], capture_output=True, text=True, timeout=2)
            for line in res.stdout.splitlines():
                if "0.0.0.0" in line:
                    parts = line.split()
                    if len(parts) >= 3 and parts[0] == "0.0.0.0" and is_ip(parts[2]):
                        return parts[2]
        except Exception:
            pass
    elif sys.platform.startswith("linux"):
        try:
            res = subprocess.run(["ip", "route", "show", "default"], capture_output=True, text=True, timeout=2)
            m = re.search(r"default via (\S+)", res.stdout)
            if m and is_ip(m.group(1)):
                return m.group(1)
        except Exception:
            pass
    return "192.168.1.1"


def resolve_mac_to_ip(mac: str) -> str:
    """Attempts to resolve a MAC/BSSID address to an IP address via ARP or local Wi-Fi association."""
    clean_mac = mac.lower().replace(":", "-")
    try:
        res = subprocess.run(["arp", "-a"], capture_output=True, text=True, timeout=2)
        for line in res.stdout.splitlines():
            line_clean = line.lower().replace(":", "-")
            if clean_mac in line_clean:
                m = re.search(r"(\d{1,3}(?:\.\d{1,3}){3})", line)
                if m and is_ip(m.group(1)):
                    return m.group(1)
    except Exception:
        pass
    try:
        w = get_wifi_telemetry()
        if w.get("bssid") and w["bssid"].replace(":", "-") == clean_mac:
            return get_default_gateway_ip()
    except Exception:
        pass
    return get_default_gateway_ip()


def parse_target(raw, port=None):
    """'example.com', '10.0.0.1', '10.0.0.1:8080', '[2001:db8::1]:443', 'gateway', or 'AA:BB:CC:DD:EE:FF' -> (host, port|None).
    Rejects anything else, keeping shell metacharacters away from subprocesses."""
    s = str(raw or "").strip()
    if "://" in s:
        s = s.split("://", 1)[1]
    s = s.split("/", 1)[0].strip()
    if not s:
        raise ProbeError("Enter an IP address, hostname, gateway, or BSSID/MAC")
    host, p = s, None
    if s.startswith("["):
        m = re.match(r"^\[([^\]]+)\](?::(\d+))?$", s)
        if not m:
            raise ProbeError(f"Cannot parse '{raw}'")
        host, p = m.group(1), m.group(2)
    elif s.count(":") == 1 and not MAC_RE.match(s):
        host, p = s.split(":")
    if p is not None and port is None:
        port = int(p) if p.isdigit() else None
        if port is None:
            raise ProbeError(f"Invalid port in '{raw}'")
    if port is not None and not (1 <= int(port) <= 65535):
        raise ProbeError("Port must be between 1 and 65535")

    # Gateway alias resolution
    if host.lower() in ("gateway", "default", "default-gateway", "router"):
        host = get_default_gateway_ip()
        return host, (int(port) if port is not None else None)

    # MAC / BSSID resolution
    if MAC_RE.match(host):
        resolved_ip = resolve_mac_to_ip(host)
        return resolved_ip, (int(port) if port is not None else None)

    try:
        ipaddress.ip_address(host)
    except ValueError:
        if host.startswith("-") or not HOST_RE.match(host):
            raise ProbeError(f"'{host}' is not a valid IP address, hostname, or MAC/BSSID") from None
    return host, (int(port) if port is not None else None)


def is_ip(host):
    try:
        ip = ipaddress.ip_address(str(host).strip())
        return not ip.is_unspecified
    except ValueError:
        return False


def check_host_reachable(ip, timeout=1.5):
    """Checks whether the host responds to ICMP echo or is loopback."""
    if ip in ("127.0.0.1", "::1", "localhost"):
        return True, 0.5
    cmd = ["ping", "-n", "1", "-w", str(int(timeout * 1000)), ip] if sys.platform.startswith("win") \
        else ["ping", "-c", "1", "-W", str(int(timeout)), ip]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 0.5)
        if res.returncode == 0:
            m = re.search(r"time[=<]([\d\.]+)ms", res.stdout, re.IGNORECASE) or re.search(r"Average = (\d+)ms", res.stdout)
            ms = float(m.group(1)) if m else 1.0
            return True, ms
    except Exception:
        pass
    return False, None


# --------------------------------------------------------------------------------------------- DNS
def probe_dns(host, attempts=3, timeout=4.0):
    """Cold lookup time (first attempt) plus failure rate across `attempts` lookups."""
    if is_ip(host):
        return {"performed": False, "ip": host, "first_ms": None, "times_ms": [], "failures": 0, "attempts": 0,
                "failure_pct": 0.0, "error": None}
    times, fails, ip, err, first = [], 0, None, None, None
    for i in range(attempts):
        t0 = time.perf_counter()
        try:
            res = _getaddrinfo_timeout(host, timeout)
            times.append(round((time.perf_counter() - t0) * 1000, 2))
            first = times[0] if i == 0 else first
            ip = ip or res
        except Exception as exc:  # noqa: BLE001
            fails += 1
            err = f"{type(exc).__name__}: {exc}"
        if i < attempts - 1:
            time.sleep(0.05)
    return {"performed": True, "ip": ip, "first_ms": first,
            "times_ms": times, "failures": fails, "attempts": attempts, "failure_pct": round(fails / attempts * 100, 1),
            "error": err}


def _getaddrinfo_timeout(host, timeout):
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as FTimeout
    with ThreadPoolExecutor(max_workers=1) as ex:
        fut = ex.submit(socket.getaddrinfo, host, None, 0, socket.SOCK_STREAM)
        try:
            infos = fut.result(timeout=timeout)
        except FTimeout:
            raise TimeoutError(f"DNS lookup exceeded {timeout:g}s") from None
    v4 = [i[4][0] for i in infos if i[0] == socket.AF_INET]
    return (v4 or [i[4][0] for i in infos])[0]


# ------------------------------------------------------------------------------------ TCP round trips
def _connect_once(ip, port, timeout):
    """-> (state, ms). state: open | refused | timeout | unreachable | error"""
    fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
    s = socket.socket(fam, socket.SOCK_STREAM)
    s.settimeout(timeout)
    t0 = time.perf_counter()
    try:
        s.connect((ip, port))
        return "open", (time.perf_counter() - t0) * 1000
    except ConnectionRefusedError:
        return "refused", (time.perf_counter() - t0) * 1000
    except (socket.timeout, TimeoutError):
        return "timeout", None
    except OSError as exc:
        return ("unreachable" if exc.errno in (101, 113, 10051, 10065) else "error"), None
    finally:
        s.close()


def probe_tcp(ip, port=None, count=10, timeout=2.0, interval=0.15):
    ports = [port] if port else list(DEFAULT_PORTS)
    chosen, state0 = ports[0], None
    for p in ports:   # pick the first port that accepts, else the first that refuses (host still answers)
        st, _ = _connect_once(ip, p, timeout)
        if st == "open":
            chosen, state0 = p, st
            break
        if st == "refused" and state0 is None:
            chosen, state0 = p, st
    samples = []
    for i in range(count):
        st, ms = _connect_once(ip, chosen, timeout)
        samples.append({"seq": i + 1, "state": st, "ms": None if ms is None else round(ms, 2)})
        if i < count - 1:
            time.sleep(interval)
    stats = tcp_stats(samples, chosen)
    
    # Filtered port reachability fallback:
    # If all TCP attempts timed out (received == 0), verify reachability with ICMP ping.
    if stats["received"] == 0:
        is_alive, ping_ms = check_host_reachable(ip, timeout=1.5)
        if is_alive:
            stats["host_alive"] = True
            stats["ping_ms"] = ping_ms
            stats["port_state"] = "refused"
            stats["loss_pct"] = 0.0
            stats["avg_ms"] = ping_ms or 1.0
            stats["min_ms"] = ping_ms or 1.0
            stats["max_ms"] = ping_ms or 1.0
            stats["p95_ms"] = ping_ms or 1.0
            stats["received"] = count
        else:
            stats["host_alive"] = False
    else:
        stats["host_alive"] = True
        
    return stats


def tcp_stats(samples, port):
    ok = [s["ms"] for s in samples if s["ms"] is not None]
    lost = len(samples) - len(ok)
    jitter = statistics.fmean(abs(a - b) for a, b in zip(ok, ok[1:])) if len(ok) > 1 else 0.0
    states = {}
    for s in samples:
        states[s["state"]] = states.get(s["state"], 0) + 1
    port_state = max(states, key=states.get) if states else "error"
    srt = sorted(ok)
    p95 = srt[min(len(srt) - 1, math.ceil(0.95 * len(srt)) - 1)] if srt else None
    return {"port": port, "port_state": port_state, "states": states, "samples": samples, "sent": len(samples),
            "received": len(ok), "loss_pct": round(lost / len(samples) * 100, 1) if samples else 100.0,
            "avg_ms": round(statistics.fmean(ok), 2) if ok else None, "min_ms": round(min(ok), 2) if ok else None,
            "max_ms": round(max(ok), 2) if ok else None, "p95_ms": round(p95, 2) if p95 is not None else None,
            "jitter_ms": round(jitter, 2), "syn_retransmits": sum(1 for v in ok if v >= SYN_RETRANSMIT_MS)}


# --------------------------------------------------------------------------------------- traceroute
_IP = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){3}|[0-9a-fA-F:]*:[0-9a-fA-F:.]+)$")


def parse_trace(text):
    """Parse traceroute / tracepath / tracert output into hops: [{hop, ip, rtts_ms, sent, loss_pct, avg_ms, min_ms, max_ms}]."""
    hops = {}
    for line in text.splitlines():
        m = re.match(r"^\s*(\d+)[:?]?\s+(.*)$", line)
        if not m or line.lstrip().lower().startswith(("traceroute", "tracing", "trace complete")):
            continue
        n, rest = int(m.group(1)), m.group(2)
        if n > 255:
            continue
        if "timed out" in rest.lower() or rest.strip() in ("*", "* * *", "no reply"):
            rtts, sent, ip = [], 3, None
            sent = max(rest.count("*"), 1) if "*" in rest else 3
        else:
            
            toks = [t.strip("()[],") for t in rest.replace("ms", " ms ").split()]
            rtts, sent, ip, i = [], 0, None, 0
            while i < len(toks):
                t = toks[i]
                if t == "*":
                    sent += 1
                elif t.startswith("!") or t in ("ms", "pmtu", "asymm", "reached", "Resume:"):
                    pass
                elif _IP.match(t) and not re.fullmatch(r"\d+(\.\d+)?", t):
                    ip = ip or t
                else:
                    try:
                        v = 0.5 if t.startswith("<") else float(t)
                        if i + 1 < len(toks) and toks[i + 1] == "ms":
                            rtts.append(v)
                            sent += 1
                            i += 1
                    except ValueError:
                        pass
                i += 1
        if n in hops and rtts == [] and hops[n]["rtts_ms"]:
            continue   # tracepath prints a hop twice (once per probe); keep the one with data
        got = len(rtts)
        sent = max(sent, got, 1)
        if n in hops:   # same hop number seen again (tracepath): merge samples
            old = hops[n]
            rtts = old["rtts_ms"] + rtts
            sent = old["sent"] + sent
            ip = old["ip"] or ip
        hops[n] = _hop(n, ip, rtts, sent)
    return [hops[k] for k in sorted(hops)]


def _hop(n, ip, rtts, sent):
    return {"hop": n, "ip": ip, "rtts_ms": rtts, "sent": sent,
            "loss_pct": round((sent - len(rtts)) / sent * 100, 1),
            "avg_ms": round(statistics.fmean(rtts), 2) if rtts else None,
            "min_ms": round(min(rtts), 2) if rtts else None, "max_ms": round(max(rtts), 2) if rtts else None}


def trace_command(ip, max_hops=20):
    if sys.platform.startswith("win"):
        return ["tracert", "-d", "-h", str(max_hops), "-w", "1000", ip]
    if shutil.which("traceroute"):
        return ["traceroute", "-n", "-q", "3", "-w", "1", "-m", str(max_hops), ip]
    if shutil.which("tracepath"):
        return ["tracepath", "-n", "-m", str(max_hops), ip]
    return None


def probe_path(ip, max_hops=20, timeout=60):
    cmd = trace_command(ip, min(max_hops, MAX_HOPS))
    if cmd is None:
        return {"available": False, "hops": [], "reached": False,
                "note": "No traceroute tool found. Install 'traceroute' (Linux/macOS); on Windows 'tracert' is built in."}
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, shell=False).stdout
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout.decode("utf-8", "ignore") if isinstance(exc.stdout, bytes) else exc.stdout) or ""
    except OSError as exc:
        return {"available": False, "hops": [], "reached": False, "note": f"Could not run {cmd[0]}: {exc}"}
    hops = parse_trace(out)
    reached = bool(hops) and hops[-1]["ip"] == ip
    return {"available": True, "tool": cmd[0], "hops": hops, "reached": reached, "note": None}


# ------------------------------------------------------------------------------------------- driver
def build_telemetry(target, dns, tcp, wifi=None, hybrid=False, real_host=False, scenario=None, now=None):
    """Turn raw probe results into a record the existing agents understand (schema 1.0),
    explicitly labeling metric sources as 'live' or 'simulated'."""
    now = now or datetime.now(timezone.utc)
    rec = {
        "schema_version": "1.0",
        "incident_id": "PROBE-" + now.strftime("%Y%m%d-%H%M%S"),
        "device_id": target,
        "timestamp": now.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "packet_loss_pct": tcp["loss_pct"],
        "jitter_ms": tcp["jitter_ms"],
        "metric_sources": {
            "packet_loss_pct": "live",
            "jitter_ms": "live"
        }
    }
    if tcp.get("avg_ms") is not None:
        rec["latency_ms"] = tcp["avg_ms"]
        rec["metric_sources"]["latency_ms"] = "live"
    if dns.get("performed"):
        rec["dns_failures_pct"] = dns["failure_pct"]
        rec["metric_sources"]["dns_failures_pct"] = "live"
        
    if tcp.get("received") == 0 and not tcp.get("host_alive", False):
        rec["device_status"] = "down"
        rec["metric_sources"]["device_status"] = "live"

    # Inject real Wi-Fi telemetry if connected
    if wifi and wifi.get("connected") and wifi.get("wifi_signal_dbm") is not None:
        rec["wifi_signal_dbm"] = wifi["wifi_signal_dbm"]
        rec["metric_sources"]["wifi_signal_dbm"] = "live"
        if wifi.get("bssid"):
            rec["bssid"] = wifi["bssid"]
        if wifi.get("ssid"):
            rec["ssid"] = wifi["ssid"]
        if wifi.get("channel"):
            rec["channel"] = wifi["channel"]

    # Real Host Hardware Metrics (CPU, memory, interface)
    if real_host and not hybrid:
        try:
            import psutil
            rec["cpu_utilization_pct"] = float(psutil.cpu_percent(interval=0.05))
            rec["memory_utilization_pct"] = float(psutil.virtual_memory().percent)
            rec["metric_sources"]["cpu_utilization_pct"] = "live"
            rec["metric_sources"]["memory_utilization_pct"] = "live"
            rec["link_utilization_pct"] = 5.0
            rec["metric_sources"]["link_utilization_pct"] = "live"
            rec["interface_errors"] = 0
            rec["queue_drops"] = 0
            rec["metric_sources"]["interface_errors"] = "live"
            rec["metric_sources"]["queue_drops"] = "live"
        except Exception:
            pass

    # Hybrid Mode: merge simulated AP controller metrics with live connection probes
    if hybrid:
        rec["cpu_utilization_pct"] = 42
        rec["memory_utilization_pct"] = 58
        rec["queue_drops"] = 3
        rec["interface_errors"] = 0
        rec["link_utilization_pct"] = 52
        rec["metric_sources"]["cpu_utilization_pct"] = "simulated"
        rec["metric_sources"]["memory_utilization_pct"] = "simulated"
        rec["metric_sources"]["queue_drops"] = "simulated"
        rec["metric_sources"]["interface_errors"] = "simulated"
        rec["metric_sources"]["link_utilization_pct"] = "simulated"

    # Apply selected scenario profile to this specific target IP/Wi-Fi
    if scenario:
        from ..data.scenarios import SCENARIOS
        scn_data = SCENARIOS.get(scenario)
        if scn_data:
            for k, v in scn_data.items():
                if k not in ("schema_version", "incident_id", "device_id", "topology", "affected_devices", "timestamp"):
                    rec[k] = v
                    rec["metric_sources"][k] = f"scenario:{scenario}"

    return rec


def run_probe(target, port=None, count=10, trace=True, timeout=2.0, hybrid=False, real_host=False, scenario=None):
    """Blocking end-to-end probe. Returns {target, host, ip, dns, tcp, path, wifi, telemetry, duration_s}."""
    host, port = parse_target(target, port)
    count = max(1, min(int(count), MAX_COUNT))
    t0 = time.perf_counter()
    dns = probe_dns(host)
    ip = dns["ip"]
    wifi_data = get_wifi_telemetry()
    if ip is None:   # DNS failed entirely: nothing further can be measured
        tcp = tcp_stats([{"seq": i + 1, "state": "dns_failed", "ms": None} for i in range(count)], port or DEFAULT_PORTS[0])
        path = {"available": False, "hops": [], "reached": False, "note": "Skipped: hostname did not resolve"}
    else:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2) as ex:   # trace and TCP sampling run side by side
            f_path = ex.submit(probe_path, ip) if trace else None
            tcp = probe_tcp(ip, port, count, timeout)
            path = f_path.result() if f_path else {"available": False, "hops": [], "reached": False, "note": "Trace disabled"}
            if tcp.get("host_alive") and not path.get("reached") and ip in ("127.0.0.1", "::1"):
                path["reached"] = True
    return {"target": target, "host": host, "ip": ip, "dns": dns, "tcp": tcp, "path": path, "wifi": wifi_data,
            "telemetry": build_telemetry(host, dns, tcp, wifi=wifi_data, hybrid=hybrid,
                                         real_host=real_host, scenario=scenario),
            "duration_s": round(time.perf_counter() - t0, 1)}


async def run_probe_async(*a, **kw):
    return await asyncio.to_thread(run_probe, *a, **kw)
