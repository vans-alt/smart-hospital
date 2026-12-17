"""Events: common envelope, transactional outbox + relay, idempotent consumer with dead-lettering.
Backends: RabbitMQ (topic exchange, quorum queues, DLX) or Azure Service Bus (topic + subscriptions)."""
import json
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Callable

from opentelemetry import trace
from sqlalchemy import func, select

from . import context
from .config import settings
from .db import FailedWork, Outbox, ProcessedEvent, session_scope
from .logging import log
from .metrics import (events_consumed, events_dead, events_latency, events_published, failed_work,
                      outbox_oldest, outbox_pending)
from .privacy import patient_ref
from .telemetry import context_from_traceparent, current_traceparent, tracer

REQUIRED = ("event_id", "event_type", "event_version", "occurred_at", "producer", "data")
Handler = Callable[[object, dict], None]


class PoisonMessage(Exception):
    """Raised by a handler when the event can never be processed (goes straight to dead-letter)."""


def envelope(event_type: str, data: dict, patient_id: str | None = None, version: int = 1) -> dict:
    return {
        "event_id": uuid.uuid4().hex,
        "event_type": event_type,
        "event_version": version,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "producer": settings().service_name,
        "correlation_id": context.correlation_id.get() or uuid.uuid4().hex[:12],
        "traceparent": current_traceparent(),
        "patient_ref": patient_ref(patient_id),
        "data": data,
    }


def emit(session, event_type: str, data: dict, patient_id: str | None = None) -> dict:
    """Write the event to the outbox in the caller's transaction (outbox pattern)."""
    env = envelope(event_type, data, patient_id)
    session.add(Outbox(event_id=env["event_id"], event_type=event_type, payload=env))
    return env


# ---------------------------------------------------------------- backends
class _Rabbit:
    def __init__(self):
        import pika
        self.pika = pika
        self.params = pika.URLParameters(settings().rabbitmq_url)
        self.params.heartbeat = 30
        self.ex = settings().events_exchange
        self.conn = None
        self.ch = None

    def _connect(self):
        if self.conn is None or self.conn.is_closed:
            self.conn = self.pika.BlockingConnection(self.params)
            self.ch = self.conn.channel()
            self.ch.exchange_declare(self.ex, "topic", durable=True)
            self.ch.confirm_delivery()

    def publish(self, env: dict) -> None:
        self._connect()
        self.ch.basic_publish(self.ex, env["event_type"], json.dumps(env).encode(),
                              self.pika.BasicProperties(message_id=env["event_id"], content_type="application/json",
                                                        delivery_mode=2, headers={"event_type": env["event_type"]}),
                              mandatory=False)

    def consume(self, sub: str, types: list[str], on_message) -> None:
        conn = self.pika.BlockingConnection(self.params)
        ch = conn.channel()
        ch.exchange_declare(self.ex, "topic", durable=True)
        dlx = self.ex + ".dlx"
        ch.exchange_declare(dlx, "direct", durable=True)
        ch.queue_declare(f"{sub}.dlq", durable=True, arguments={"x-queue-type": "quorum"})
        ch.queue_bind(f"{sub}.dlq", dlx, routing_key=sub)
        ch.queue_declare(sub, durable=True, arguments={
            "x-queue-type": "quorum", "x-dead-letter-exchange": dlx, "x-dead-letter-routing-key": sub,
            "x-delivery-limit": 5})
        for t in types:
            ch.queue_bind(sub, self.ex, routing_key=t)
        ch.basic_qos(prefetch_count=10)

        def cb(channel, method, props, body):
            count = int((props.headers or {}).get("x-delivery-count", 0) or 0) + 1
            outcome = on_message(body, count)
            if outcome == "ack":
                channel.basic_ack(method.delivery_tag)
            elif outcome == "dead":
                channel.basic_reject(method.delivery_tag, requeue=False)
            else:
                time.sleep(min(2 ** count, 10) * 0.2)  # backoff before redelivery
                channel.basic_nack(method.delivery_tag, requeue=True)

        ch.basic_consume(sub, cb)
        ch.start_consuming()


class _ServiceBus:
    def __init__(self):
        from azure.servicebus import ServiceBusClient, ServiceBusMessage
        self.Msg = ServiceBusMessage
        self.client = ServiceBusClient.from_connection_string(settings().servicebus_conn)
        self.topic = settings().events_exchange
        self.sender = None

    def publish(self, env: dict) -> None:
        if self.sender is None:
            self.sender = self.client.get_topic_sender(self.topic)
        self.sender.send_messages(self.Msg(json.dumps(env), message_id=env["event_id"],
                                           application_properties={"event_type": env["event_type"]}))

    def consume(self, sub: str, types: list[str], on_message) -> None:
        with self.client.get_subscription_receiver(self.topic, sub, max_wait_time=5) as rcv:
            while True:
                for m in rcv.receive_messages(max_message_count=10, max_wait_time=5):
                    outcome = on_message(b"".join(m.body), m.delivery_count + 1)
                    if outcome == "ack":
                        rcv.complete_message(m)
                    elif outcome == "dead":
                        rcv.dead_letter_message(m, reason="EVENT_DEAD_LETTER")
                    else:
                        rcv.abandon_message(m)


def _backend():
    kind = settings().event_bus
    if kind == "rabbitmq":
        return _Rabbit()
    if kind == "servicebus":
        return _ServiceBus()
    return None


# ---------------------------------------------------------------- relay
def _relay_loop() -> None:
    svc = settings().service_name
    bus = None
    while True:
        try:
            if bus is None:
                bus = _backend()
                if bus is None:
                    return
            with session_scope() as s:
                rows = s.execute(select(Outbox).where(Outbox.status == "pending").order_by(Outbox.created_at)
                                 .limit(50).with_for_update(skip_locked=True)).scalars().all()
                for row in rows:
                    ctx = context_from_traceparent(row.payload.get("traceparent"))
                    with tracer.start_as_current_span("event.publish", context=ctx, kind=trace.SpanKind.PRODUCER,
                                                      attributes={"event_type": row.event_type, "event_id": row.event_id}):
                        bus.publish(row.payload)
                    row.status, row.sent_at = "sent", datetime.now(timezone.utc)
                    events_published.labels(event_type=row.event_type, service=svc).inc()
                    log("event.published", event_type=row.event_type, event_id=row.event_id)
            with session_scope() as s:
                pending, oldest = s.execute(select(func.count(), func.min(Outbox.created_at))
                                            .where(Outbox.status == "pending")).one()
                outbox_pending.labels(service=svc).set(pending)
                outbox_oldest.labels(service=svc).set(
                    (datetime.now(timezone.utc) - oldest).total_seconds() if oldest else 0)
        except Exception as exc:
            log("event.publish_failed", 40, error_code="EVENT_PUBLISH_FAILED", exception=type(exc).__name__)
            bus = None
            time.sleep(3)
        time.sleep(0.5)


# ---------------------------------------------------------------- consumer
def _make_on_message(handlers: dict[str, Handler]):
    svc = settings().service_name

    def on_message(body: bytes, delivery_count: int) -> str:
        try:
            env = json.loads(body)
            if not isinstance(env, dict) or any(k not in env for k in REQUIRED) or not isinstance(env["data"], dict):
                raise PoisonMessage("envelope missing required fields")
        except (ValueError, PoisonMessage):
            events_dead.labels(event_type="malformed", service=svc).inc()
            log("event.dead_lettered", 40, error_code="EVENT_DEAD_LETTER", reason="malformed_envelope")
            _record_failed("dead_letter", "malformed", "EVENT_DEAD_LETTER", {"body": body[:500].decode("utf-8", "replace")})
            return "dead"
        etype, eid = env["event_type"], env["event_id"]
        context.correlation_id.set(env.get("correlation_id") or "")
        ctx = context_from_traceparent(env.get("traceparent"))
        with tracer.start_as_current_span("event.consume", context=ctx, kind=trace.SpanKind.CONSUMER,
                                          attributes={"event_type": etype, "event_id": eid,
                                                      "delivery_count": delivery_count}):
            try:
                occurred = datetime.fromisoformat(env["occurred_at"])
                events_latency.labels(event_type=etype).observe(
                    max(0.0, (datetime.now(timezone.utc) - occurred).total_seconds()))
                handler = handlers.get(etype)
                with session_scope() as s:
                    if s.get(ProcessedEvent, eid):
                        events_consumed.labels(event_type=etype, service=svc, outcome="duplicate").inc()
                        return "ack"
                    if handler:
                        handler(s, env)
                    s.add(ProcessedEvent(event_id=eid, event_type=etype))
                events_consumed.labels(event_type=etype, service=svc, outcome="ok").inc()
                log("event.consumed", event_type=etype, event_id=eid, delivery_count=delivery_count,
                    patient_ref=env.get("patient_ref"))
                return "ack"
            except PoisonMessage as exc:
                return _dead(env, svc, "poison:" + str(exc)[:80])
            except Exception as exc:
                events_consumed.labels(event_type=etype, service=svc, outcome="error").inc()
                log("event.consume_failed", 40, event_type=etype, event_id=eid, delivery_count=delivery_count,
                    error_code="EVENT_CONSUME_FAILED", exception=type(exc).__name__)
                if delivery_count >= 5:
                    return _dead(env, svc, type(exc).__name__)
                return "retry"
    return on_message


def _dead(env: dict, svc: str, reason: str) -> str:
    events_dead.labels(event_type=env["event_type"], service=svc).inc()
    log("event.dead_lettered", 40, event_type=env["event_type"], event_id=env["event_id"],
        error_code="EVENT_DEAD_LETTER", reason=reason)
    _record_failed("dead_letter", env["event_id"], "EVENT_DEAD_LETTER", env)
    return "dead"


def _record_failed(kind: str, ref: str, code: str, payload: dict) -> None:
    try:
        with session_scope() as s:
            s.add(FailedWork(kind=kind, reference=ref, error_code=code, payload=payload))
            n = s.execute(select(func.count()).select_from(FailedWork)
                          .where(FailedWork.kind == kind, FailedWork.resolved.is_(False))).scalar()
            failed_work.labels(service=settings().service_name, kind=kind).set(n)
    except Exception:
        pass


def _consume_loop(handlers: dict[str, Handler]) -> None:
    s = settings()
    types = s.subscribe_to or list(handlers)
    on_message = _make_on_message(handlers)
    while True:
        try:
            bus = _backend()
            if bus is None:
                return
            log("event.consumer_started", operation=f"subscribe {s.subscription}", status=",".join(types))
            bus.consume(s.subscription, types, on_message)
        except Exception as exc:
            log("event.consumer_error", 40, error_code="DEP_UNAVAILABLE", exception=type(exc).__name__)
            time.sleep(3)


def start_event_workers(handlers: dict[str, Handler] | None, produce: bool = True) -> None:
    if settings().event_bus == "none":
        return
    if produce:
        threading.Thread(target=_relay_loop, name="outbox-relay", daemon=True).start()
    if handlers and settings().subscription:
        # create the counter series at 0 so increase() sees the first dead letter (lazy series start at their first value)
        for et in list(handlers) + ["malformed"]:
            events_dead.labels(event_type=et, service=settings().service_name)
        threading.Thread(target=_consume_loop, args=(handlers,), name="event-consumer", daemon=True).start()
