"""Build the event catalogue from real traffic: drains the 'evidence-tap' queue (bound to hospital-events '#'),
keeps one example per event type, infers a JSON Schema for each and writes events/README.md.
python tools/export_events.py <rabbit-password>"""
import json, pathlib, subprocess, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
out = subprocess.run(["kubectl", "-n", "smart-hospital", "exec", "deploy/rabbitmq", "--", "rabbitmqadmin", "-u", "sh", "-p", sys.argv[1],
                      "-f", "raw_json", "get", "queue=evidence-tap", "count=2000", "ackmode=ack_requeue_true"], capture_output=True, text=True, check=True).stdout
examples = {}
for m in json.loads(out):
    try:
        ev = json.loads(m["payload"])
    except Exception:
        continue
    examples.setdefault(ev.get("event_type", "?"), ev)


def schema(v):
    if isinstance(v, bool): return {"type": "boolean"}
    if isinstance(v, int): return {"type": "integer"}
    if isinstance(v, float): return {"type": "number"}
    if isinstance(v, str): return {"type": "string"}
    if v is None: return {"type": ["string", "null"]}
    if isinstance(v, list): return {"type": "array", "items": schema(v[0]) if v else {}}
    return {"type": "object", "properties": {k: schema(x) for k, x in v.items()}, "required": sorted(v)}


ENV_DOC = {"event_id": "uuid hex, idempotency key", "event_type": "routing key", "event_version": "schema version",
           "occurred_at": "UTC ISO-8601", "producer": "service name", "correlation_id": "joins logs across services",
           "traceparent": "W3C trace context, continues the trace in the consumer", "patient_ref": "HMAC pseudonym, never the patient id", "data": "type-specific payload"}
(ROOT / "events" / "schemas").mkdir(parents=True, exist_ok=True); (ROOT / "events" / "examples").mkdir(exist_ok=True)
rows = []
for t, ev in sorted(examples.items()):
    sch = {"$schema": "https://json-schema.org/draft/2020-12/schema", "title": t, **schema(ev)}
    sch["properties"]["event_type"] = {"const": t}
    (ROOT / "events" / "schemas" / f"{t}.schema.json").write_text(json.dumps(sch, indent=1))
    (ROOT / "events" / "examples" / f"{t}.json").write_text(json.dumps(ev, indent=1))
    rows.append(f"| `{t}` | {ev.get('producer')} | v{ev.get('event_version')} | {', '.join(sorted(ev.get('data', {})))} |")
doc = ("# Event catalogue\n\nAll events go to the RabbitMQ topic exchange `hospital-events` with the event type as routing key, written first to the "
       "producer's transactional **outbox**. Each subscriber has a quorum queue (`x-delivery-limit=5`) and a dead-letter queue `<subscriber>.dlq`. "
       "Consumers validate the envelope and skip already-processed `event_id`s.\n\n## Envelope\n\n| Field | Meaning |\n|---|---|\n" +
       "\n".join(f"| `{k}` | {v} |" for k, v in ENV_DOC.items()) +
       "\n\n## Events (examples captured from the deployed platform)\n\n| Event | Producer | Version | data fields |\n|---|---|---|---|\n" + "\n".join(rows) +
       "\n\nSchemas: `schemas/<Event>.schema.json` · examples: `examples/<Event>.json`. Versioning rule: add optional fields only; "
       "breaking changes get a new `event_version` and consumers accept both during migration.\n")
(ROOT / "events" / "README.md").write_text(doc)
print(f"{len(examples)} event types: {sorted(examples)}")
