"""OpenTelemetry tracing -> OTLP (Grafana Tempo). Metrics are exposed for Prometheus at /metrics."""
import os

from opentelemetry import trace
from opentelemetry.propagate import extract, inject
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from .config import settings

tracer = trace.get_tracer("smarthospital")
_done = False


def setup_telemetry(service_name: str) -> None:
    global _done
    if _done:
        return
    _done = True
    os.environ.setdefault("OTEL_SERVICE_NAME", service_name)
    provider = TracerProvider(resource=Resource.create({
        "service.name": service_name,
        "service.namespace": "smarthospital",
        "deployment.environment": os.environ.get("ENVIRONMENT", "dev"),
    }))
    endpoint = settings().otlp_endpoint
    if endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint.rstrip("/") + "/v1/traces")))
    trace.set_tracer_provider(provider)
    try:
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        HTTPXClientInstrumentor().instrument()
    except Exception:  # pragma: no cover
        pass


def instrument_app(app) -> None:
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    FastAPIInstrumentor.instrument_app(app, excluded_urls="health,ready,metrics")


def instrument_engine(engine) -> None:
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
    SQLAlchemyInstrumentor().instrument(engine=engine, enable_commenter=False)


def current_traceparent() -> str:
    carrier: dict = {}
    inject(carrier)
    return carrier.get("traceparent", "")


def context_from_traceparent(traceparent: str | None):
    return extract({"traceparent": traceparent}) if traceparent else None
