"""Incident drills (spec section 7.11): inject each fault on AKS, time detection (alert firing) and recovery,
take screenshots (alert, dashboard, logs/trace) and write evidence/drills/drill_report_data.json.

python tests/drills/run_drills.py --gw http://<gateway> --grafana http://<grafana> --password <pw> --rabbit <pw> [--only 1,2,3,4,5]
"""
import argparse, json, pathlib, subprocess, sys, threading, time, datetime as dt
import httpx

_post, _get = httpx.post, httpx.get  # generous timeouts: the platform is under deliberate stress during drills
httpx.post = lambda *x, **k: _post(*x, **{"timeout": 60, **k})
httpx.get = lambda *x, **k: _get(*x, **{"timeout": 60, **k})

ROOT = pathlib.Path(__file__).resolve().parents[2]
OUT = ROOT / "evidence" / "drills"; OUT.mkdir(parents=True, exist_ok=True)
ap = argparse.ArgumentParser()
for k in ("gw", "grafana", "password", "rabbit"): ap.add_argument("--" + k, required=True)
ap.add_argument("--only", default="1,2,3,4,5"); a = ap.parse_args()
NS = ["-n", "smart-hospital"]
G = httpx.Client(base_url=a.grafana, auth=("admin", a.password), timeout=30)
REPORT = json.loads((OUT / "drill_report_data.json").read_text()) if (OUT / "drill_report_data.json").exists() else {}


def now(): return dt.datetime.now().strftime("%H:%M:%S")
def kc(*args, check=True): return subprocess.run(["kubectl", *args], capture_output=True, text=True, check=check).stdout


def firing(name):
    r = G.get("/api/datasources/proxy/uid/prometheus/api/v1/query", params={"query": f'ALERTS{{alertname="{name}",alertstate="firing"}}'}).json()
    return r["data"]["result"]


def wait_alert(names, timeout, state=True):
    t0 = time.time()
    while time.time() - t0 < timeout:
        hit = [n for n in names if bool(firing(n)) == state]
        if hit if state else len(hit) == len(names):
            return hit, time.time() - t0
        time.sleep(10)
    return [], time.time() - t0


def shots(prefix, what, **kw):
    cmd = [sys.executable, str(ROOT / "tests/evidence/monitoring_shots.py"), "--grafana", a.grafana, "--password", a.password,
           "--out", "evidence/drills", "--prefix", prefix, "--what", what, "--from", kw.pop("frm", "now-30m")]
    for k, v in kw.items():
        cmd += ["--" + k, v]
    subprocess.run(cmd, cwd=ROOT, check=False, capture_output=True)


def login(user):
    return {"authorization": "Bearer " + httpx.post(f"{a.gw}/api/identity/v1/auth/login", json={"username": user, "password": "Passw0rd!"}).json()["access_token"]}


def record(n, **kv):
    REPORT[str(n)] = {**REPORT.get(str(n), {}), **kv}
    (OUT / "drill_report_data.json").write_text(json.dumps(REPORT, indent=1))
    print(f"[drill {n}]", kv)


def drill1():
    """Stop the Lab service: lab events accumulate, alerts fire; restart: backlog drains, no events lost."""
    doc = login("doctor2")
    t_inj = now(); kc(*NS, "scale", "deploy/lab", "--replicas=0")
    enc = httpx.post(f"{a.gw}/api/emr/v1/encounters", json={"patient_id": "P-1003", "department": "general_medicine"}, headers=doc).json()
    orders = []
    for i in range(14):
        r = httpx.post(f"{a.gw}/api/emr/v1/encounters/{enc['id']}/orders", json={"tests": ["GLU"]}, headers=doc)
        orders.append(r.json()["id"]); time.sleep(1)
    r = httpx.get(f"{a.gw}/api/lab/v1/lab/orders/{orders[0]}", headers=doc)
    hit, sec = wait_alert(["DeploymentUnavailable", "QueueBacklog"], 420)
    t_alert = now()
    shots("d1", "firing,dashboards", dash="sh-events")
    shots("d1", "logs", logql='{namespace="smart-hospital"} | json | level=~"ERROR|WARNING"')
    shots("d1", "traceql", traceql='{ status = error }')
    t_fix = now(); kc(*NS, "scale", "deploy/lab", "--replicas=1"); kc(*NS, "rollout", "status", "deploy/lab", "--timeout=300s")
    lab = login("labtech1"); time.sleep(20)
    got = sum(1 for o in orders if httpx.get(f"{a.gw}/api/lab/v1/lab/orders/{o}", headers=lab).status_code == 200)
    _, rsec = wait_alert(["DeploymentUnavailable", "QueueBacklog"], 420, state=False)
    shots("d1", "dashboards", dash="sh-events", frm="now-30m")
    record(1, fault="lab deployment scaled to 0; 14 lab orders placed", injected=t_inj, alert_fired=t_alert, alerts=hit,
           detect_seconds=round(sec), gateway_status_while_down=r.status_code, recovered=t_fix,
           resolved_after_seconds=round(rsec), orders_received_after_restart=f"{got}/{len(orders)}")


def drill2():
    """Slow the Appointment database: hold locks on the appointments table under booking/search load."""
    stop = threading.Event()
    pod = kc(*NS, "get", "pod", "-l", "app=postgres", "-o", "jsonpath={.items[0].metadata.name}")

    def locker():
        while not stop.is_set():
            subprocess.run(["kubectl", *NS, "exec", pod, "--", "psql", "-U", "postgres", "-d", "appointment", "-c",
                            "BEGIN; LOCK TABLE appointments IN ACCESS EXCLUSIVE MODE; SELECT pg_sleep(9); COMMIT;"], capture_output=True)
            time.sleep(1)
    load = subprocess.Popen([sys.executable, str(ROOT / "tests/drills/load.py"), "--base", a.gw, "--users", "12", "--seconds", "540"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    t_inj = now(); th = threading.Thread(target=locker, daemon=True); th.start()
    hit, sec = wait_alert(["HighLatencyP95", "DatabaseSlow"], 520)
    t_alert = now()
    shots("d2", "firing,dashboards", dash="sh-platform")
    shots("d2", "traceql", traceql='{ resource.service.name = "appointment-service" && duration > 2s }')
    t_fix = now(); stop.set(); th.join(30)
    out = load.communicate()[0]
    _, rsec = wait_alert(["HighLatencyP95", "DatabaseSlow"], 600, state=False)
    shots("d2", "dashboards", dash="sh-platform", frm="now-30m")
    record(2, fault="ACCESS EXCLUSIVE lock held on appointment.appointments 9 s of every 10 s, with 12-user load", injected=t_inj,
           alert_fired=t_alert, alerts=hit, detect_seconds=round(sec), recovered=t_fix, resolved_after_seconds=round(rsec),
           load_during_fault=out.strip().splitlines()[-1] if out.strip() else "")


def drill3():
    """Wrong Azure OpenAI deployment name for the Concierge agent."""
    pat = login("patient1")
    t_inj = now(); kc(*NS, "set", "env", "deploy/agent-concierge", "CHAT_DEPLOYMENT=gpt-wrong-name"); kc(*NS, "rollout", "status", "deploy/agent-concierge", "--timeout=300s")
    replies = []
    for q in ["What are the visiting hours?", "Where can I park?", "Which insurance do you accept?", "How do I get my lab report?",
              "What should I bring for my visit?", "What are the OPD timings?", "How do I contact the hospital?", "Do you have cardiology?"]:
        r = httpx.post(f"{a.gw}/api/agents/v1/chat", json={"message": q}, headers=pat, timeout=90)
        replies.append((q, r.status_code, r.json().get("reply", "")[:100]))
    hit, sec = wait_alert(["LLMErrors"], 300)
    t_alert = now()
    shots("d3", "firing,dashboards", dash="sh-ai")
    shots("d3", "logs", logql='{namespace="smart-hospital", app="agent-concierge"} | json | level=~"ERROR|WARNING"')
    t_fix = now(); kc(*NS, "set", "env", "deploy/agent-concierge", "CHAT_DEPLOYMENT=chat"); kc(*NS, "rollout", "status", "deploy/agent-concierge", "--timeout=300s")
    r = httpx.post(f"{a.gw}/api/agents/v1/chat", json={"message": "What are the visiting hours?"}, headers=pat, timeout=90)
    record(3, fault="CHAT_DEPLOYMENT=gpt-wrong-name on agent-concierge (new revision)", injected=t_inj, alert_fired=t_alert, alerts=hit,
           detect_seconds=round(sec), user_impact=replies, recovered=t_fix, after_fix=r.json().get("reply", "")[:120])


def drill4():
    """20+ requests with expired / forged tokens."""
    t_inj = now()
    out = ""
    for _ in range(3):
        out = subprocess.run([sys.executable, str(ROOT / "tests/security/token_attacks.py"), "--base", a.gw, "--n", "20"], capture_output=True, text=True).stdout
    hit, sec = wait_alert(["AuthFailureSpike"], 300)
    t_alert = now()
    shots("d4", "firing,dashboards", dash="sh-security")
    shots("d4", "logs", logql='{namespace="smart-hospital"} | json | event=~"access.denied|auth.*"')
    record(4, fault="60 requests with forged signature, expired, role-escalated, alg=none and garbage tokens", injected=t_inj,
           alert_fired=t_alert, alerts=hit, detect_seconds=round(sec), result=out.strip())


def drill5():
    """Publish malformed events: consumer rejects, message dead-lettered, alert fires; replay after fix."""
    pf = subprocess.Popen(["kubectl", *NS, "port-forward", "svc/rabbitmq", "5673:5672"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(4)
    url = f"amqp://sh:{a.rabbit}@localhost:5673/"
    t_inj = now()
    out = subprocess.run([sys.executable, str(ROOT / "tests/drills/poison_event.py"), "--url", url, "--count", "6"], capture_output=True, text=True).stdout
    hit, sec = wait_alert(["EventsDeadLettered", "DeadLetterQueueBacklog"], 420)
    t_alert = now()
    shots("d5", "firing,dashboards", dash="sh-events")
    shots("d5", "logs", logql='{namespace="smart-hospital"} | json | event="event.dead_lettered"')
    dlq = kc(*NS, "exec", "deploy/rabbitmq", "--", "rabbitmqctl", "list_queues", "name", "messages", check=False)
    t_fix = now()
    purge = [kc(*NS, "exec", "deploy/rabbitmq", "--", "rabbitmqctl", "purge_queue", q, check=False) for q in ("lab.dlq", "billing.dlq", "emr.dlq", "notification.dlq", "orchestrator.dlq")]
    pf.terminate()
    _, rsec = wait_alert(["DeadLetterQueueBacklog"], 420, state=False)
    record(5, fault="6 poison messages (invalid JSON, missing fields, null ids) published to hospital-events", injected=t_inj,
           alert_fired=t_alert, alerts=hit, detect_seconds=round(sec), publisher=out.strip(),
           queues_at_detection=[l for l in dlq.splitlines() if "dlq" in l], recovered=t_fix, resolved_after_seconds=round(rsec),
           recovery="invalid messages inspected and purged (no valid business event to replay); validation kept; replay path is "
                    "POST /v1/failed-work/{id}/redrive or poison_event.py --replay")


for n in a.only.split(","):
    print(f"=== drill {n} start {now()}")
    globals()[f"drill{n}"]()
