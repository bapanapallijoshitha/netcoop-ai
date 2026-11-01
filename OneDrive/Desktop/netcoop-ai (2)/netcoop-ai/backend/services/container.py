"""NetCoop AI: Dependency Injection Container & Service Protocols.

Provides runtime protocol interfaces and thread-safe DI container for:
- TelemetrySource (Live telemetry from real host vs replay of sample scenarios)
- TimeSeriesStore (Rolling window metrics, p95, trends, range queries)
- IncidentMemory (Episodic memory search across historical incidents)
- RemediationExecutor (Simulated remediation plans & re-diagnosis)
- Clock (Monotonic & UTC wall clock)
"""
import glob
import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Protocol, Type, TypeVar, runtime_checkable

T = TypeVar("T")


# =====================================================================
# Protocol Definitions
# =====================================================================

@runtime_checkable
class Clock(Protocol):
    """Provides consistent time across the platform."""

    def now_utc(self) -> datetime:
        """Current datetime with UTC timezone."""
        ...

    def monotonic(self) -> float:
        """Monotonic clock in seconds."""
        ...

    def now_iso(self) -> str:
        """ISO 8601 formatted UTC timestamp string."""
        ...


@runtime_checkable
class TelemetrySource(Protocol):
    """Abstraction for telemetry data providers (live hardware or replay)."""

    name: str

    async def fetch_snapshot(self) -> Dict[str, Any]:
        """Fetches a single normalized telemetry snapshot."""
        ...

    async def fetch_timeseries(self, samples_count: int = 5) -> Dict[str, Any]:
        """Fetches a sequence of telemetry snapshots as a time-series envelope."""
        ...

    def get_status(self) -> Dict[str, Any]:
        """Returns metadata about the source driver."""
        ...


@runtime_checkable
class TimeSeriesStore(Protocol):
    """Rolling-window buffer and query engine for device metrics."""

    def add_sample(self, device_id: str, sample: Dict[str, Any]) -> None:
        """Inserts a sample for the given device into the rolling window."""
        ...

    def get_window(self, device_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        """Retrieves the latest N samples for a device."""
        ...

    def query(
        self,
        device_id: str,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        metrics: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Filters samples by device and time range, projecting specified metrics."""
        ...

    def summary_stats(self, device_id: str, metric: str) -> Dict[str, Any]:
        """Computes summary statistics (count, mean, min, max, p95, trend) for a metric."""
        ...


@runtime_checkable
class IncidentMemory(Protocol):
    """Episodic memory for indexing and searching past incident resolutions."""

    def search_similar(
        self, current_telemetry: Dict[str, Any], top_k: int = 3, min_similarity: float = 0.5
    ) -> List[Dict[str, Any]]:
        """Finds historical incidents similar to the current telemetry."""
        ...

    def index_incident(self, incident: Dict[str, Any]) -> None:
        """Indexes a newly resolved incident into memory."""
        ...


@runtime_checkable
class RemediationExecutor(Protocol):
    """Simulated corrective remediation engine."""

    def plan_remediation(self, cause: str, telemetry: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Generates domain-modeled remediation steps for a diagnosed root cause."""
        ...

    def execute_simulation(self, plan: Dict[str, Any], initial_telemetry: Dict[str, Any]) -> Dict[str, Any]:
        """Simulates post-fix telemetry without executing intrusive shell commands."""
        ...


# =====================================================================
# Default Implementations
# =====================================================================

class SystemClock:
    """Standard system clock implementation."""

    def now_utc(self) -> datetime:
        return datetime.now(timezone.utc)

    def monotonic(self) -> float:
        return time.monotonic()

    def now_iso(self) -> str:
        return datetime.now(timezone.utc).isoformat()


class LiveTelemetrySource:
    """Collects authentic live metrics from host interfaces and gateway."""

    name: str = "live"

    def __init__(self, target_host: Optional[str] = None):
        self.target_host = target_host

    async def fetch_snapshot(self) -> Dict[str, Any]:
        from .real_telemetry import collect_real_telemetry
        return collect_real_telemetry(target_host=self.target_host, ping_count=2, nic_sample_duration=0.2)

    async def fetch_timeseries(self, samples_count: int = 5) -> Dict[str, Any]:
        from .real_telemetry import collect_real_timeseries
        return collect_real_timeseries(samples_count=samples_count, interval_seconds=0.4, target_host=self.target_host)

    def get_status(self) -> Dict[str, Any]:
        return {
            "source_type": "live",
            "name": self.name,
            "target_host": self.target_host or "default_gateway",
            "is_live": True,
            "description": "Authentic host OS & default gateway network measurements via ping/psutil/netsh"
        }


class ReplayTelemetrySource:
    """Replays telemetry from recorded JSON or CSV sample files."""

    name: str = "replay"

    def __init__(
        self,
        sample_file: str = "samples/link_congestion.json",
        samples_dir: str = "samples",
        loop: bool = True,
        interval_sec: float = 1.0,
    ):
        self.sample_file = sample_file
        self.samples_dir = samples_dir
        self.loop = loop
        self.interval_sec = interval_sec
        self._samples_cache: List[Dict[str, Any]] = []
        self._cursor = 0
        self._load_samples()

    def _load_samples(self):
        p = Path(self.sample_file)
        if not p.is_absolute():
            # Try current dir and parent paths
            candidates = [p, Path.cwd() / p, Path(__file__).resolve().parent.parent.parent / p]
            for c in candidates:
                if c.exists():
                    p = c
                    break

        if not p.exists():
            # Fallback to any sample in samples dir
            dir_path = Path(self.samples_dir)
            if not dir_path.is_absolute():
                dir_path = Path(__file__).resolve().parent.parent.parent / self.samples_dir
            sample_files = list(dir_path.glob("*.json"))
            if sample_files:
                p = sample_files[0]
            else:
                self._samples_cache = [{
                    "incident_id": "REPLAY-FALLBACK",
                    "device_id": "REPLAY_DEV_01",
                    "latency_ms": 25.0,
                    "link_utilization_pct": 50.0,
                    "packet_loss_pct": 0.0,
                    "device_status": "up"
                }]
                return

        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                self._samples_cache = data
            elif isinstance(data, dict) and "samples" in data and isinstance(data["samples"], list):
                base = {k: v for k, v in data.items() if k != "samples"}
                self._samples_cache = [{**base, **s} for s in data["samples"]]
            elif isinstance(data, dict):
                self._samples_cache = [data]
        except Exception:
            self._samples_cache = [{
                "incident_id": "REPLAY-ERR",
                "device_id": "REPLAY_DEV_01",
                "latency_ms": 30.0,
                "device_status": "up"
            }]

    async def fetch_snapshot(self) -> Dict[str, Any]:
        if not self._samples_cache:
            self._load_samples()
        if not self._samples_cache:
            return {"incident_id": "EMPTY-REPLAY", "device_id": "DEV-01", "device_status": "up"}

        sample = dict(self._samples_cache[self._cursor])
        # Update timestamp to now and default device status if absent
        sample["timestamp"] = datetime.now(timezone.utc).isoformat()
        sample["data_origin"] = "replay_simulator"
        sample.setdefault("device_status", "up")

        self._cursor += 1
        if self._cursor >= len(self._samples_cache):
            if self.loop:
                self._cursor = 0
            else:
                self._cursor = len(self._samples_cache) - 1

        return sample

    async def fetch_timeseries(self, samples_count: int = 5) -> Dict[str, Any]:
        snaps = [await self.fetch_snapshot() for _ in range(samples_count)]
        dev_id = snaps[0].get("device_id", "REPLAY_DEV")
        inc_id = snaps[0].get("incident_id", "REPLAY-TS")
        return {
            "schema_version": "1.0",
            "incident_id": inc_id,
            "device_id": dev_id,
            "data_origin": "replay_simulator",
            "samples": snaps
        }

    def get_status(self) -> Dict[str, Any]:
        return {
            "source_type": "replay",
            "name": self.name,
            "sample_file": str(self.sample_file),
            "samples_loaded": len(self._samples_cache),
            "cursor": self._cursor,
            "loop": self.loop,
            "interval_sec": self.interval_sec,
            "is_live": False,
            "description": f"Deterministic playback of historical telemetry scenario ({self.sample_file})"
        }


class SimulatedRemediationExecutor:
    """Default implementation wrapping domain remediation rules."""

    def plan_remediation(self, cause: str, telemetry: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        from .remediation import get_remediation_plan
        return get_remediation_plan(cause)

    def execute_simulation(self, plan: Dict[str, Any], initial_telemetry: Dict[str, Any]) -> Dict[str, Any]:
        from .remediation import simulate_remediation
        return simulate_remediation(plan, initial_telemetry)


class FileIncidentMemory:
    """Wraps IncidentMemoryIndex from backend/services/memory.py."""

    def __init__(self, log_dir: str = "logs"):
        self.log_dir = log_dir
        self._index = None

    def _get_index(self):
        if self._index is None:
            from .memory import IncidentMemoryIndex
            self._index = IncidentMemoryIndex(log_dir=self.log_dir)
        return self._index

    def search_similar(
        self, current_telemetry: Dict[str, Any], top_k: int = 3, min_similarity: float = 0.5
    ) -> List[Dict[str, Any]]:
        return self._get_index().search(current_telemetry, top_k=top_k, min_similarity=min_similarity)

    def index_incident(self, incident: Dict[str, Any]) -> None:
        idx = self._get_index()
        idx.index_incident(incident)


# =====================================================================
# Thread-Safe DI Container
# =====================================================================

class DIContainer:
    """Thread-safe dependency injection container for runtime service resolution."""

    def __init__(self):
        self._lock = threading.RLock()
        self._instances: Dict[Any, Any] = {}
        self._factories: Dict[Any, Callable[[], Any]] = {}
        self._register_defaults()

    def _register_defaults(self):
        """Initializes default service implementations."""
        self.register_instance(Clock, SystemClock())
        self.register_instance(TelemetrySource, LiveTelemetrySource())
        self.register_instance(RemediationExecutor, SimulatedRemediationExecutor())
        self.register_instance(IncidentMemory, FileIncidentMemory())

    def register_instance(self, interface: Any, instance: Any) -> None:
        """Registers a singleton instance for an interface or key."""
        with self._lock:
            self._instances[interface] = instance
            if interface in self._factories:
                del self._factories[interface]

    def register_factory(self, interface: Any, factory: Callable[[], Any]) -> None:
        """Registers a factory function for lazy resolution."""
        with self._lock:
            self._factories[interface] = factory
            if interface in self._instances:
                del self._instances[interface]

    def resolve(self, interface: Type[T]) -> T:
        """Resolves an instance by its interface or type key."""
        with self._lock:
            if interface in self._instances:
                return self._instances[interface]
            if interface in self._factories:
                instance = self._factories[interface]()
                self._instances[interface] = instance
                return instance
            raise KeyError(f"No registration found for {interface}")

    def switch_telemetry_source(
        self, source_type: str, sample_file: Optional[str] = None, loop: bool = True, interval_sec: float = 1.0
    ) -> TelemetrySource:
        """Switches the active TelemetrySource at runtime without restarting the server."""
        with self._lock:
            if source_type.lower() == "live":
                source = LiveTelemetrySource()
            elif source_type.lower() == "replay":
                file_path = sample_file or "samples/link_congestion.json"
                source = ReplayTelemetrySource(sample_file=file_path, loop=loop, interval_sec=interval_sec)
            else:
                raise ValueError(f"Unsupported telemetry source type: '{source_type}'. Choose 'live' or 'replay'.")

            self.register_instance(TelemetrySource, source)
            return source

    def get_source_info(self) -> Dict[str, Any]:
        """Returns metadata about the active telemetry driver."""
        with self._lock:
            src = self.resolve(TelemetrySource)
            return src.get_status()


# Global singleton DI container
GLOBAL_CONTAINER = DIContainer()
