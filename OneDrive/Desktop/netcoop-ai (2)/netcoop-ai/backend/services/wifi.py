"""Real Wi-Fi telemetry collector.
Queries the local host operating system for wireless interface details:
- Windows: `netsh wlan show interfaces`
- Linux: `nmcli -t -f active,ssid,bssid,signal,chan,freq dev wifi` or `/proc/net/wireless`
- macOS: airport CLI or system_profiler

Extracts:
  - connected: bool
  - ssid: str | None
  - bssid: str | None (MAC address of connected AP)
  - signal_pct: int (0-100)
  - wifi_signal_dbm: float (e.g. -42.0 to -95.0 dBm)
  - channel: int
  - band: str (e.g. '2.4 GHz', '5 GHz')
  - radio_type: str (e.g. '802.11ax', '802.11ac')
  - tx_rate_mbps: float
  - rx_rate_mbps: float
  - source: 'live' (or 'simulated' when fallback is used)
"""
import re
import shutil
import subprocess
import sys
from typing import Any, Dict


def get_wifi_telemetry() -> Dict[str, Any]:
    """Collects real-time Wi-Fi interface telemetry from the local system."""
    info: Dict[str, Any] = {
        "connected": False,
        "ssid": None,
        "bssid": None,
        "signal_pct": None,
        "wifi_signal_dbm": None,
        "channel": None,
        "band": None,
        "radio_type": None,
        "tx_rate_mbps": None,
        "rx_rate_mbps": None,
        "source": "live",
        "error": None
    }

    if sys.platform.startswith("win"):
        try:
            res = subprocess.run(
                ["netsh", "wlan", "show", "interfaces"],
                capture_output=True, text=True, timeout=3, shell=False
            )
            out = res.stdout or ""
            for line in out.splitlines():
                if ":" not in line:
                    continue
                k, v = line.split(":", 1)
                k, v = k.strip(), v.strip()
                if k == "State":
                    info["connected"] = (v.lower() == "connected")
                elif k == "SSID":
                    info["ssid"] = v
                elif k in ("BSSID", "AP BSSID"):
                    info["bssid"] = v.lower()
                elif k == "Signal":
                    m = re.search(r"(\d+)%", v)
                    if m:
                        info["signal_pct"] = int(m.group(1))
                elif k == "Rssi":
                    try:
                        info["wifi_signal_dbm"] = float(v)
                    except ValueError:
                        pass
                elif k == "Channel":
                    try:
                        info["channel"] = int(v)
                    except ValueError:
                        pass
                elif k == "Band":
                    info["band"] = v
                elif k == "Radio type":
                    info["radio_type"] = v
                elif "Receive rate" in k:
                    try:
                        info["rx_rate_mbps"] = float(v.replace("Mbps", "").strip())
                    except ValueError:
                        pass
                elif "Transmit rate" in k:
                    try:
                        info["tx_rate_mbps"] = float(v.replace("Mbps", "").strip())
                    except ValueError:
                        pass

            # Calculate dBm from signal % if RSSI was not directly reported
            if info["wifi_signal_dbm"] is None and info["signal_pct"] is not None:
                # Standard approximation: 100% ~ -50 dBm, 0% ~ -100 dBm
                info["wifi_signal_dbm"] = round((info["signal_pct"] / 2.0) - 100, 1)

        except Exception as exc:
            info["error"] = str(exc)

    elif sys.platform.startswith("linux"):
        if shutil.which("nmcli"):
            try:
                res = subprocess.run(
                    ["nmcli", "-t", "-f", "active,ssid,bssid,signal,chan,freq", "dev", "wifi"],
                    capture_output=True, text=True, timeout=3
                )
                for line in (res.stdout or "").splitlines():
                    parts = line.split(":")
                    if len(parts) >= 6 and parts[0].strip().lower() == "yes":
                        info["connected"] = True
                        info["ssid"] = parts[1].strip() or None
                        info["bssid"] = parts[2].strip().lower() or None
                        if parts[3].strip().isdigit():
                            info["signal_pct"] = int(parts[3].strip())
                            info["wifi_signal_dbm"] = round((info["signal_pct"] / 2.0) - 100, 1)
                        if parts[4].strip().isdigit():
                            info["channel"] = int(parts[4].strip())
                        freq = parts[5].strip()
                        if "5" in freq:
                            info["band"] = "5 GHz"
                        elif "2" in freq:
                            info["band"] = "2.4 GHz"
                        break
            except Exception as exc:
                info["error"] = str(exc)

    elif sys.platform == "darwin":
        airport_bin = "/System/Library/PrivateFrameworks/Apple80211.framework/Versions/Current/Resources/airport"
        if shutil.which(airport_bin):
            try:
                res = subprocess.run([airport_bin, "-I"], capture_output=True, text=True, timeout=3)
                for line in (res.stdout or "").splitlines():
                    if ":" in line:
                        k, v = line.split(":", 1)
                        k, v = k.strip(), v.strip()
                        if k == "agrCtlRSSI":
                            info["wifi_signal_dbm"] = float(v)
                            info["signal_pct"] = max(0, min(100, int((float(v) + 100) * 2)))
                        elif k == "SSID":
                            info["ssid"] = v
                            info["connected"] = True
                        elif k == "BSSID":
                            info["bssid"] = v.lower()
                        elif k == "channel":
                            info["channel"] = int(v.split(",")[0])
            except Exception as exc:
                info["error"] = str(exc)

    return info
