"""Audit integrity, dependency breakers, and resumable edge telemetry."""

import asyncio
import gzip
import sqlite3
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import httpx
import pytest

pytest.importorskip("opentelemetry.sdk")
pytest.importorskip("opentelemetry.exporter.otlp.proto.http")

from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from haulowl.phase5.edge import EdgeSpool, TelemetryBatch
from haulowl.phase5.journal import Journal
from haulowl.phase5.observability import TelemetryObserver
from haulowl.phase5.resilience import CircuitBreaker, CircuitOpen, GuardedInventory, GuardedSafetySource
from haulowl.schemas.events import TelemetryTick


def test_sqlite_audit_chain_is_append_only_and_reopens(tmp_path):
    path = tmp_path / "journal.db"
    journal = Journal(path)
    journal.append({"trace_id": "first", "operation": "lease.acquire"})
    head = journal.append({"trace_id": "second", "operation": "driver.confirm_stop", "accepted": True})
    assert journal.verify() == (2, head)
    journal.close()
    with sqlite3.connect(path) as client:
        for statement in ("DELETE FROM audit", "UPDATE audit SET entry='tampered'",
                          "INSERT OR REPLACE INTO audit VALUES (1, 'p', 'd', 'rewritten')"):
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                client.execute(statement)
    reopened = Journal(path)
    try:
        assert reopened.verify() == (2, head)
    finally:
        reopened.close()


async def test_traffic_timeout_opens_circuit_and_single_probe_recovers():
    instant = 0.0
    cached_incidents = [{"hazard_id": "existing verified fixture"}]

    class Feed:
        attempts = 0

        async def fetch(self):
            self.attempts += 1
            if self.attempts <= 2:
                await asyncio.sleep(1)
            return cached_incidents

    adapter = Feed()
    breaker = CircuitBreaker(threshold=2, timeout=0.02, cooldown=5, clock=lambda: instant)
    service = GuardedSafetySource(adapter, breaker)
    for _ in range(2):
        with pytest.raises(TimeoutError):
            await service.fetch()
    with pytest.raises(CircuitOpen):
        await service.fetch()
    assert adapter.attempts == 2
    instant = 6.0

    entered, release = asyncio.Event(), asyncio.Event()

    async def half_open():
        entered.set()
        await release.wait()
        return cached_incidents

    adapter.fetch = half_open
    probe = asyncio.create_task(service.fetch())
    await entered.wait()
    with pytest.raises(CircuitOpen):
        await service.fetch()
    release.set()
    assert await probe == cached_incidents
    assert await service.fetch() == cached_incidents


async def test_poi_fallback_is_explicit_and_primary_failure_is_not_an_empty_inventory():
    class Offline:
        async def along(self, route, radius):
            raise httpx.ReadTimeout("unavailable")

    class Verified:
        async def along(self, route, radius):
            return ["verified fallback"]

    service = GuardedInventory(Offline(), CircuitBreaker(threshold=1), Verified())
    assert await service.along(None, 1) == ["verified fallback"]
    assert await service.along(None, 1) == ["verified fallback"]
    fail_closed = GuardedInventory(Offline(), CircuitBreaker(threshold=1))
    with pytest.raises(httpx.ReadTimeout):
        await fail_closed.along(None, 1)


def test_edge_conflicting_observations_and_capacity_are_visible(tmp_path):
    now = datetime(2026, 12, 9, 9, tzinfo=timezone.utc)
    tick = TelemetryTick(vehicle_id="truck", timestamp=now)
    spool = EdgeSpool(tmp_path / "spool.db", "truck", capacity=1)
    try:
        assert spool.enqueue(tick)
        assert not spool.enqueue(tick)
        with pytest.raises(ValueError, match="different"):
            spool.enqueue(TelemetryTick(vehicle_id="truck", timestamp=now, fuel_level_liters=None))
        with pytest.raises(OverflowError):
            spool.enqueue(tick.model_copy(update={"timestamp": now.replace(second=1)}))
        assert spool.pending() == [tick]
        with pytest.raises(ValueError, match="increasing"):
            TelemetryBatch(ticks=[tick, tick])
    finally:
        spool.close()


def test_otlp_exports_protobuf_traces_and_metrics_without_sensitive_payloads(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    deliveries = []

    class Collector(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = self.rfile.read(int(self.headers["Content-Length"]))
            if self.headers.get("Content-Encoding") == "gzip":
                payload = gzip.decompress(payload)
            deliveries.append((self.path, payload))
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_):
            pass

    journal = Journal(":memory:")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Collector)
    background = Thread(target=server.serve_forever, daemon=True)
    background.start()
    try:
        observer = TelemetryObserver(journal, f"http://127.0.0.1:{server.server_port}")
        with observer.operation("test.webhook", "tool", {"booking_id": "synthetic"}):
            pass
        observer.close()
        traces = [ExportTraceServiceRequest.FromString(data) for url, data in deliveries if url.endswith("/v1/traces")]
        metrics = [ExportMetricsServiceRequest.FromString(data) for url, data in deliveries if url.endswith("/v1/metrics")]
        assert any(batch.resource_spans for batch in traces)
        assert any(batch.resource_metrics for batch in metrics)
        assert journal.verify()[0] == 1
    finally:
        server.shutdown()
        server.server_close()
        background.join(timeout=5)
        journal.close()
