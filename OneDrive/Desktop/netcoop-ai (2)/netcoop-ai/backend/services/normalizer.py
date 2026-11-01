"""Schema validation, field-name aliasing, unit normalization, missing-data detection."""
import re
from datetime import datetime, timezone

from .knowledge import CORE_METRICS

LEGACY_SCHEMAS = {"0.9"}  # adapted to 1.0 (flat metrics nested under "metrics", latency/jitter in seconds)
SUPPORTED_SCHEMAS = {"1.0"} | LEGACY_SCHEMAS
MAX_AGE_MIN = 60  # telemetry older than this is "outdated"
ALIASES = {
    "latency": "latency_ms", "delay_ms": "latency_ms", "jitter": "jitter_ms",
    "loss_pct": "packet_loss_pct", "packet_loss": "packet_loss_pct",
    "util_pct": "link_utilization_pct", "link_utilization": "link_utilization_pct",
    "cpu": "cpu_utilization_pct", "cpu_pct": "cpu_utilization_pct",
    "mem": "memory_utilization_pct", "memory_pct": "memory_utilization_pct",
    "drops": "queue_drops", "errors": "interface_errors",
    "rssi_dbm": "wifi_signal_dbm", "wifi_signal": "wifi_signal_dbm",
    "retransmissions_pct": "retransmission_pct", "dns_failures": "dns_failures_pct",
    "dhcp_failures": "dhcp_failures_pct",
    # names commonly emitted by telemetry generators / exporters
    "rtt_ms": "latency_ms", "latency_msec": "latency_ms", "jitter_msec": "jitter_ms",
    "packet_loss_percent": "packet_loss_pct", "loss_percent": "packet_loss_pct", "packet_loss_percentage": "packet_loss_pct",
    "utilization_pct": "link_utilization_pct", "link_util_pct": "link_utilization_pct",
    "bandwidth_utilization_pct": "link_utilization_pct", "link_utilization_percent": "link_utilization_pct",
    "cpu_usage_pct": "cpu_utilization_pct", "cpu_percent": "cpu_utilization_pct", "cpu_utilization": "cpu_utilization_pct",
    "memory_usage_pct": "memory_utilization_pct", "memory_percent": "memory_utilization_pct",
    "mem_pct": "memory_utilization_pct", "memory_utilization": "memory_utilization_pct",
    "queue_drop": "queue_drops", "egress_queue_drops": "queue_drops", "queue_drops_count": "queue_drops",
    "if_errors": "interface_errors", "interface_error_count": "interface_errors", "crc_errors": "interface_errors",
    "signal_dbm": "wifi_signal_dbm", "wifi_rssi": "wifi_signal_dbm", "rssi": "wifi_signal_dbm",
    "signal_strength_dbm": "wifi_signal_dbm", "wireless_signal_dbm": "wifi_signal_dbm",
    "retransmissions": "retransmission_pct", "retransmission_rate_pct": "retransmission_pct",
    "dns_failure_pct": "dns_failures_pct", "dhcp_failure_pct": "dhcp_failures_pct",
}
DEVICE_KEYS = {"device_id", "device", "deviceid", "device_name", "hostname", "node", "node_id"}
INCIDENT_KEYS = {"incident_id", "incident", "incidentid", "id"}
STATUS_KEYS = {"device_status", "status", "state", "operational_status"}
TIMESTAMP_KEYS = {"timestamp", "time", "datetime", "ts", "date_time"}
TIME_FIELDS = {"latency_ms", "jitter_ms"}
TIME_UNITS = {"s": 1000.0, "sec": 1000.0, "seconds": 1000.0, "ms": 1.0, "milliseconds": 1.0,
              "us": 0.001, "microseconds": 0.001}
RANGES = {"latency_ms": (0, 1e6), "jitter_ms": (0, 1e6), "packet_loss_pct": (0, 100),
          "link_utilization_pct": (0, 100), "cpu_utilization_pct": (0, 100),
          "memory_utilization_pct": (0, 100), "queue_drops": (0, 1e12), "interface_errors": (0, 1e12),
          "wifi_signal_dbm": (-120, 0), "retransmission_pct": (0, 100), "dns_failures_pct": (0, 100),
          "dhcp_failures_pct": (0, 100), "throughput_mbps": (0, 1e7), "bandwidth_mbps": (0, 1e7)}
PASSTHROUGH = ({"schema_version", "topology", "affected_devices", "unit", "units", "samples",
                "metric_sources", "bssid", "ssid", "channel", "problem_description", "data_origin"}
               | DEVICE_KEYS | INCIDENT_KEYS | STATUS_KEYS | TIMESTAMP_KEYS)
STATUS_ALIASES = {"ok": "up", "online": "up", "offline": "down"}
_SUFFIX = re.compile(r"^(?P<base>.+?)_(?P<u>s|sec|us)$")


def _empty_norm(detected):
    return {"schema": {"detected": detected, "target": "1.0", "adapted": False, "assumed": False, "structural_changes": []},
            "transformations": [], "derived": [], "ignored_fields": [], "missing_fields": [], "stale_minutes": None,
            "inconsistencies": []}


def _key(key):
    """Canonical spelling of a raw field name: 'Latency (ms)' -> 'latency_ms', 'Packet-Loss %' -> 'packet_loss'."""
    k = re.sub(r"[^a-z0-9]+", "_", str(key).strip().lower().replace("%", " pct ")).strip("_")
    return re.sub(r"_+", "_", k)


def _find(raw, names):
    for k, v in raw.items():
        if _key(k) in names and v not in (None, ""):
            return v
    return None


def parse_ts(value):
    ts = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def _canon(key):
    unit = None
    m = _SUFFIX.match(key)
    if m and m["base"] in ALIASES:
        key, unit = m["base"], m["u"]
    return ALIASES.get(key, key), unit


def _num(v):
    if isinstance(v, bool) or v is None:
        raise ValueError
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        return float(v.strip().rstrip("%"))
    raise ValueError


def _unit_of(field):
    for suffix, unit in (("_ms", "ms"), ("_pct", "%"), ("_dbm", "dBm"), ("_mbps", "Mbps")):
        if field.endswith(suffix):
            return unit
    return ""


def _adapt_legacy(raw, notes, struct):
    out = {k: v for k, v in raw.items() if k != "metrics"}
    if raw.get("metrics"):
        struct.append("metrics{...} -> flattened to top-level fields")
    out.update(raw.get("metrics") or {})
    if "device" in out and "device_id" not in out:
        out["device_id"] = out.pop("device")
        struct.append("device -> device_id")
    if "id" in out and "incident_id" not in out:
        out["incident_id"] = out.pop("id")
        struct.append("id -> incident_id")
    struct.append("latency/jitter assumed to be in seconds (legacy convention)")
    out["units"] = {"latency_ms": "s", "jitter_ms": "s", **(out.get("units") or {})}
    out["schema_version"] = "1.0"
    notes.append("Adapted legacy schema 0.9 -> 1.0 (flattened 'metrics', latency/jitter read as seconds)")
    return out


def normalize(raw, check_stale=True):
    """Return {valid, record, errors, missing, notes}."""
    errors, notes = [], []
    if not isinstance(raw, dict):
        return {"valid": False, "record": {}, "errors": ["Payload must be a JSON object"], "missing": [], "notes": [],
                "stale_minutes": None, "normalization": _empty_norm("n/a")}

    version = str(raw.get("schema_version", "1.0"))
    detected, struct, trans, ignored, derived = version, [], [], [], []
    if version not in SUPPORTED_SCHEMAS:
        errors.append(f"Unsupported schema_version '{version}' (supported: {', '.join(sorted(SUPPORTED_SCHEMAS))})")
    if version in LEGACY_SCHEMAS:
        raw = _adapt_legacy(raw, notes, struct)
        version = "1.0"
    rec = {"schema_version": version}
    top_unit, units = raw.get("unit"), raw.get("units") or {}

    for key, val in raw.items():
        lk = _key(key)
        if lk in PASSTHROUGH:
            continue
        canon, unit = _canon(lk)
        if canon not in RANGES:
            notes.append(f"Ignored unknown field '{key}'")
            ignored.append(str(key))
            continue
        actions, raw_unit = [], None
        if canon != lk:
            actions.append("renamed")
        if canon != lk and unit is None:
            notes.append(f"Renamed field '{key}' -> '{canon}'")
        try:
            num = _num(val)
        except ValueError:
            errors.append(f"Field '{key}' must be numeric, got {val!r}")
            continue
        if isinstance(val, str):
            notes.append(f"Coerced '{key}' from string to number")
            actions.append("string_to_number")
        if canon in TIME_FIELDS:
            u = unit or units.get(canon) or units.get(lk) or (top_unit if lk in ("latency", "jitter") else None) or "ms"
            factor = TIME_UNITS.get(str(u).lower())
            if factor is None:
                errors.append(f"Unknown time unit '{u}' for field '{key}'")
                continue
            num = round(num * factor, 6)
            if factor != 1:
                notes.append(f"Converted {key}={val} {u} -> {num:g} ms")
                actions.append("unit_converted")
                raw_unit = str(u)
        lo, hi = RANGES[canon]
        if not lo <= num <= hi:
            errors.append(f"Field '{key}' value {val!r} is outside the valid range [{lo:g}, {hi:g}]")
            continue
        rec[canon] = int(num) if float(num).is_integer() else round(num, 3)
        if actions:
            trans.append({"raw_field": str(key), "raw_value": val, "raw_unit": raw_unit, "field": canon,
                          "value": rec[canon], "unit": _unit_of(canon), "actions": actions})

    # Derive / cross-check utilization from throughput and bandwidth
    thr, bw = rec.get("throughput_mbps"), rec.get("bandwidth_mbps")
    if thr is not None and bw:
        calc = thr / bw * 100
        if calc > 105:
            notes.append(f"Inconsistent: throughput {thr} Mbps exceeds bandwidth {bw} Mbps; utilization not derived")
        elif "link_utilization_pct" not in rec:
            rec["link_utilization_pct"] = round(min(calc, 100), 1)
            notes.append(f"Derived link_utilization_pct={rec['link_utilization_pct']} from throughput/bandwidth")
            derived.append({"field": "link_utilization_pct", "value": rec["link_utilization_pct"], "unit": "%",
                            "from": ["throughput_mbps", "bandwidth_mbps"], "formula": "throughput / bandwidth x 100"})
        elif abs(rec["link_utilization_pct"] - calc) > 25:
            notes.append(f"Inconsistent: link_utilization_pct={rec['link_utilization_pct']} disagrees with throughput/bandwidth ({calc:.0f}%)")

    inc, dev = _find(raw, INCIDENT_KEYS), _find(raw, DEVICE_KEYS)
    rec["incident_id"] = str(inc or "INC-AUTO")
    if dev:
        rec["device_id"] = str(dev)
    else:
        errors.append("Missing required field 'device_id'")
    now, stale_minutes = datetime.now(timezone.utc), None
    rec["timestamp"] = now.isoformat(timespec="seconds")
    raw_ts = _find(raw, TIMESTAMP_KEYS)
    if raw_ts is not None:
        try:
            ts = parse_ts(raw_ts)
            rec["timestamp"] = str(raw_ts)
            age = (now - ts).total_seconds() / 60
            if age > MAX_AGE_MIN and check_stale:
                stale_minutes = int(age)
                notes.append(f"Stale telemetry: timestamp is {stale_minutes} minutes old (limit {MAX_AGE_MIN})")
        except (ValueError, TypeError):
            errors.append(f"Invalid timestamp {raw_ts!r} (expected ISO-8601, e.g. 2026-10-31T10:30:00Z)")

    raw_status = _find(raw, STATUS_KEYS)
    if raw_status is not None:
        s = str(raw_status).lower()
        s = STATUS_ALIASES.get(s, s)
        if s in ("up", "down", "degraded"):
            rec["device_status"] = s
        else:
            errors.append(f"Invalid device_status {raw_status!r} (expected up/down/degraded)")

    topo = raw.get("topology")
    if topo is not None:
        if isinstance(topo, dict) and all(isinstance(v, list) and all(isinstance(c, str) for c in v) for v in topo.values()):
            rec["topology"] = topo
        else:
            errors.append("Invalid topology: expected {parent: [child, ...]} with string device ids")
    aff = raw.get("affected_devices")
    if aff is not None:
        if isinstance(aff, list) and all(isinstance(a, str) for a in aff):
            if aff:
                rec["affected_devices"] = aff
        else:
            errors.append("Invalid affected_devices: expected a list of device id strings")

    if "metric_sources" in raw:
        rec["metric_sources"] = raw["metric_sources"]
    for k in ("bssid", "ssid", "channel", "problem_description"):
        if k in raw:
            rec[k] = raw[k]

    if not errors and not any(m in rec for m in RANGES) and not rec.get("device_status"):
        errors.append("No usable telemetry metrics found")
    missing = [m for m in CORE_METRICS if m not in rec]
    norm = {"schema": {"detected": detected, "target": "1.0", "adapted": detected in LEGACY_SCHEMAS,
                       "assumed": "schema_version" not in raw and detected == "1.0" and not struct,
                       "structural_changes": struct},
            "transformations": trans, "derived": derived, "ignored_fields": ignored,
            "missing_fields": missing, "stale_minutes": stale_minutes,
            "inconsistencies": [n for n in notes if n.startswith("Inconsistent")]}
    return {"valid": not errors, "record": rec, "errors": errors, "missing": missing, "notes": notes,
            "stale_minutes": stale_minutes, "normalization": norm}
