"""OpenTelemetry trace correlation, fleet metrics, and redacted audit records."""

import logging
from contextlib import contextmanager
from datetime import datetime, timezone
from time import perf_counter

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.metrics.view import ExplicitBucketHistogramAggregation, View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Status, StatusCode

from haulowl.infra.event_bus import InMemoryEventBus
from haulowl.infra.observed import observer_context

log = logging.getLogger(__name__)


class TelemetryObserver:
    def __init__(self, journal, endpoint=None, *, trace_provider=None, metric_reader=None):
        self.journal = journal
        resource = Resource.create({"service.name": "haulowl"})
        self.trace_provider = trace_provider if trace_provider is not None else TracerProvider(resource=resource)
        if endpoint:
            base = endpoint.rstrip("/")
            self.trace_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{base}/v1/traces")))
            metric_reader = PeriodicExportingMetricReader(OTLPMetricExporter(endpoint=f"{base}/v1/metrics"))
        self.metrics = MeterProvider(
            resource=resource, metric_readers=[metric_reader] if metric_reader else [],
            views=[View(instrument_name="haulowl.operation.duration", aggregation=ExplicitBucketHistogramAggregation(
                boundaries=[0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 1.5, 2, 3, 5, 10, 20, 60],
            ))],
        )
        self.tracer = self.trace_provider.get_tracer("haulowl")
        meter = self.metrics.get_meter("haulowl")
        self.duration = meter.create_histogram("haulowl.operation.duration", unit="s")
        self.calls = meter.create_counter("haulowl.operation.calls")
        self.alert_quality = meter.create_counter("haulowl.alert.validation")
        self.booking_outcomes = meter.create_counter("haulowl.booking.outcomes")
        self.audit_failure = meter.create_counter("haulowl.audit.failures")

    @contextmanager
    def activate(self):
        token = observer_context.set(self)
        try:
            yield
        finally:
            observer_context.reset(token)

    @contextmanager
    def operation(self, name, kind, labels=None):
        labels = labels or {}
        start = perf_counter()
        with self.tracer.start_as_current_span(name, record_exception=False, set_status_on_exception=False) as span:
            outcome = "ok"
            try:
                span.set_attributes({"haulowl.kind": kind, **{f"haulowl.{key}": value for key, value in labels.items()}})
                yield span
            except BaseException as exc:
                outcome = type(exc).__name__
                span.set_status(Status(StatusCode.ERROR, outcome))
                raise
            finally:
                context = span.get_span_context()
                attrs = {"operation": name, "kind": kind, "outcome": outcome}
                duration = perf_counter() - start
                self.duration.record(duration, attrs)
                self.calls.add(1, attrs)
                try:
                    self.journal.append({
                        "at": datetime.now(timezone.utc).isoformat(), **attrs,
                        "trace_id": trace.format_trace_id(context.trace_id), "span_id": trace.format_span_id(context.span_id),
                        "duration_ms": round(duration * 1000, 3), "context": labels,
                    })
                except Exception:
                    self.audit_failure.add(1)
                    log.exception("haulowl_audit_append_failed")

    def close(self):
        self.metrics.force_flush()
        self.metrics.shutdown()
        self.trace_provider.shutdown()


class AuditedEventBus(InMemoryEventBus):
    def __init__(self, observer, history_limit=1000):
        super().__init__(history_limit)
        self.observer = observer

    async def publish(self, event, *, raise_on_error=False):
        fields = {"event_id": event.event_id, **{
            key: value for key in ("vehicle_id", "incident_id") if (value := getattr(event, key)) is not None
        }}
        with self.observer.activate(), self.observer.operation(f"event.{event.event_type}", "event", fields):
            await super().publish(event, raise_on_error=raise_on_error)

    async def invoke(self, event, handler):
        operation = getattr(handler, "__qualname__", type(handler).__name__)
        with self.observer.operation(operation, "handoff", {"event_id": event.event_id}):
            await super().invoke(event, handler)
