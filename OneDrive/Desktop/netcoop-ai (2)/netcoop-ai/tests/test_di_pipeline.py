"""Tests for Phase 1: Async Telemetry Pipeline and Dependency Injection Container."""
import asyncio
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.services.container import (
    Clock,
    DIContainer,
    LiveTelemetrySource,
    ReplayTelemetrySource,
    SystemClock,
    TelemetrySource,
    TimeSeriesStore,
)
from backend.services.ingest import AsyncTelemetryPipeline
from backend.services.timeseries import InMemoryTimeSeriesStore


def test_async_pipeline_drop_newest():
    """When buffer is full in drop_newest mode, subsequent enqueues are dropped immediately."""
    async def _test():
        pipe = AsyncTelemetryPipeline(maxsize=5, backpressure="drop_newest")
        # Enqueue 5 items to fill queue
        for i in range(5):
            ok = await pipe.enqueue({"idx": i, "val": i * 10})
            assert ok is True

        # 6th through 10th should be dropped
        for i in range(5, 10):
            ok = await pipe.enqueue({"idx": i, "val": i * 10})
            assert ok is False

        metrics = pipe.get_metrics()
        assert metrics["queue_depth"] == 5
        assert metrics["capacity"] == 5
        assert metrics["saturation_pct"] == 100.0
        assert metrics["dropped_count"] == 5
        assert metrics["enqueued_count"] == 5

    asyncio.run(_test())


def test_async_pipeline_drop_oldest():
    """When buffer is full in drop_oldest mode, head item is evicted to make room for newest."""
    async def _test():
        pipe = AsyncTelemetryPipeline(maxsize=5, backpressure="drop_oldest")
        for i in range(10):
            ok = await pipe.enqueue({"idx": i, "val": i * 10})
            assert ok is True

        metrics = pipe.get_metrics()
        assert metrics["queue_depth"] == 5
        assert metrics["dropped_count"] == 5
        assert metrics["enqueued_count"] == 10

        # Draining queue should reveal the latest 5 items (idx 5, 6, 7, 8, 9)
        items = []
        while not pipe._queue.empty():
            _, item = pipe._queue.get_nowait()
            items.append(item["idx"])
        assert items == [5, 6, 7, 8, 9]

    asyncio.run(_test())


def test_async_pipeline_worker_consumption_and_metrics():
    """Background worker continuously consumes and calculates latency metrics."""
    async def _test():
        processed = []

        async def consumer(item):
            processed.append(item)
            await asyncio.sleep(0.005)

        pipe = AsyncTelemetryPipeline(maxsize=50, backpressure="block", consumer_fn=consumer)
        pipe.start()

        for i in range(10):
            await pipe.enqueue({"idx": i, "device_id": "TEST_DEV", "latency_ms": 20 + i})

        await pipe.flush(timeout=2.0)
        await pipe.graceful_shutdown(timeout=2.0)

        assert len(processed) == 10
        metrics = pipe.get_metrics()
        assert metrics["dequeued_count"] == 10
        assert metrics["queue_depth"] == 0
        assert metrics["saturation_pct"] == 0.0
        assert metrics["avg_latency_ms"] >= 0.0

    asyncio.run(_test())


def test_time_series_store_rolling_window_and_eviction():
    """InMemoryTimeSeriesStore preserves max 1000 items and computes accurate statistics."""
    store = InMemoryTimeSeriesStore(max_samples_per_device=100)
    device = "EDGE_ROUTER_01"

    # Add 150 samples with increasing latency
    for i in range(150):
        store.add_sample(device, {
            "device_id": device,
            "latency_ms": float(i + 1),
            "timestamp": f"2026-11-01T10:{i % 60:02d}:00Z"
        })

    window = store.get_window(device, limit=200)
    # Must be bounded by max_samples (100)
    assert len(window) == 100
    # Oldest 50 were evicted, earliest in window is latency_ms 51
    assert window[0]["latency_ms"] == 51.0
    assert window[-1]["latency_ms"] == 150.0

    stats = store.summary_stats(device, "latency_ms")
    assert stats["count"] == 100
    assert stats["min"] == 51.0
    assert stats["max"] == 150.0
    assert stats["mean"] == pytest.approx(100.5, 0.1)
    assert stats["p95"] == pytest.approx(145.0, 1.0)
    assert stats["trend"] in ("rising", "stable")


def test_time_series_store_query_projection():
    """Querying time series store supports time ranges and metric projection."""
    store = InMemoryTimeSeriesStore(max_samples_per_device=50)
    dev = "CORE_SW_01"
    store.add_sample(dev, {"timestamp": "2026-11-01T12:00:00Z", "latency_ms": 20.0, "queue_drops": 5, "extra": "omit"})
    store.add_sample(dev, {"timestamp": "2026-11-01T12:05:00Z", "latency_ms": 30.0, "queue_drops": 10, "extra": "omit"})

    res = store.query(dev, metrics=["latency_ms", "queue_drops"])
    assert len(res) == 2
    assert "latency_ms" in res[0]
    assert "queue_drops" in res[0]
    assert "extra" not in res[0]


def test_di_container_and_source_switching():
    """DIContainer enables runtime switching between Live and Replay drivers without server restart."""
    async def _test():
        container = DIContainer()
        assert isinstance(container.resolve(Clock), SystemClock)
        assert isinstance(container.resolve(TelemetrySource), LiveTelemetrySource)

        # Switch to Replay source
        source = container.switch_telemetry_source("replay", sample_file="samples/link_congestion.json")
        assert isinstance(source, ReplayTelemetrySource)
        assert container.resolve(TelemetrySource) is source

        snap = await source.fetch_snapshot()
        assert snap.get("data_origin") == "replay_simulator"
        assert "timestamp" in snap
        assert snap.get("device_status") is not None

        status = container.get_source_info()
        assert status["source_type"] == "replay"
        assert status["is_live"] is False

        # Switch back to live
        live = container.switch_telemetry_source("live")
        assert isinstance(live, LiveTelemetrySource)
        assert container.get_source_info()["source_type"] == "live"

    asyncio.run(_test())


def test_api_config_source_endpoints():
    """FastAPI endpoints GET/POST /api/config/source and GET /api/ingest/metrics."""
    client = TestClient(app)

    # 1. Inspect current source
    resp = client.get("/api/config/source")
    assert resp.status_code == 200
    data = resp.json()
    assert "source_type" in data

    # 2. Switch to replay via API
    resp_post = client.post("/api/config/source", json={
        "source": "replay",
        "sample_file": "samples/link_congestion.json",
        "loop": True,
        "interval_sec": 0.5
    })
    assert resp_post.status_code == 200
    res_data = resp_post.json()
    assert res_data["status"] == "updated"
    assert res_data["active_source"]["source_type"] == "replay"

    # 3. Switch back to live
    resp_live = client.post("/api/config/source", json={"source": "live"})
    assert resp_live.status_code == 200
    assert resp_live.json()["active_source"]["source_type"] == "live"

    # 4. Check ingestion metrics endpoint
    resp_metrics = client.get("/api/ingest/metrics")
    assert resp_metrics.status_code == 200
    m_data = resp_metrics.json()
    assert "queue_depth" in m_data
    assert "saturation_pct" in m_data
    assert "backpressure_mode" in m_data
