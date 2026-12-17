"""Incident drill: publish malformed and unknown-schema events to prove validation -> dead-letter queue, alerting and replay.
Run with a port-forward:  kubectl -n smart-hospital port-forward svc/rabbitmq 5672:5672
  python tests/drills/poison_event.py --url amqp://sh:<password>@localhost:5672/ --count 3
Expected: sh_events_dead_lettered_total rises, EventsDeadLettered fires, messages land in lab.dlq / billing.dlq.
Replay after fixing: python tests/drills/poison_event.py --replay lab
"""
import argparse, json, uuid, datetime as dt
import pika

ap = argparse.ArgumentParser()
ap.add_argument("--url", default="amqp://guest:guest@localhost:5672/")
ap.add_argument("--count", type=int, default=3)
ap.add_argument("--replay", help="subscriber whose DLQ to move back to the main exchange")
a = ap.parse_args()
ch = pika.BlockingConnection(pika.URLParameters(a.url)).channel()

if a.replay:
    n = 0
    while True:
        m, props, body = ch.basic_get(f"{a.replay}.dlq")
        if not m:
            break
        ev = json.loads(body)
        ch.basic_publish("hospital-events", ev.get("event_type", "unknown"), body, pika.BasicProperties(content_type="application/json", delivery_mode=2))
        ch.basic_ack(m.delivery_tag); n += 1
    print(f"replayed {n} messages from {a.replay}.dlq")
else:
    for i in range(a.count):
        bad = [b"{not json", json.dumps({"event_type": "LabOrdered", "event_id": str(uuid.uuid4())}).encode(),  # missing data/version
               json.dumps({"event_id": str(uuid.uuid4()), "event_type": "LabResultReady", "version": 1, "occurred_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                           "source": "drill", "correlation_id": "drill", "data": {"order_id": None}}).encode()][i % 3]
        rk = ["LabOrdered", "LabOrdered", "LabResultReady"][i % 3]
        ch.basic_publish("hospital-events", rk, bad, pika.BasicProperties(content_type="application/json", delivery_mode=2))
    print(f"published {a.count} poison messages")
