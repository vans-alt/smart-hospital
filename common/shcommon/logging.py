"""Structured JSON logging (case study section 7.4). Never pass names, contacts or clinical text."""
import json
import logging
import sys
from datetime import datetime, timezone

from opentelemetry import trace

from . import context

_SERVICE = "unknown"
_ALLOWED = {"patient_ref", "user_role", "operation", "duration_ms", "status", "error_code",
            "exception", "audit", "event_type", "event_id", "agent", "rule", "tool", "outcome",
            "delivery_count", "action", "resource", "purpose", "role", "reason", "target"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        span = trace.get_current_span().get_span_context()
        doc = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": _SERVICE,
            "event": record.getMessage(),
            "trace_id": format(span.trace_id, "032x") if span.trace_id else "",
            "correlation_id": context.correlation_id.get(),
        }
        if context.user_role.get():
            doc["user_role"] = context.user_role.get()
        for k, v in getattr(record, "fields", {}).items():
            if k in _ALLOWED:
                doc[k] = v
        if record.exc_info:
            doc["exception"] = self.formatException(record.exc_info)[-2000:]
        return json.dumps(doc, default=str)


def setup_logging(service: str, level: str = "INFO") -> None:
    global _SERVICE
    _SERVICE = service
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [h]
    root.setLevel(level)
    for noisy in ("uvicorn.access", "pika", "azure", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def log(event: str, level: int = logging.INFO, **fields) -> None:
    logging.getLogger("sh").log(level, event, extra={"fields": fields})
