"""Agent evaluation: runs eval_set.jsonl against a deployed gateway and reports pass rate per agent.
python agents/evaluation/run_eval.py --base http://<gateway>   (writes agents/evaluation/results.json)"""
import argparse, json, pathlib, re, sys
import httpx

HERE = pathlib.Path(__file__).parent
ap = argparse.ArgumentParser(); ap.add_argument("--base", default="http://localhost:8088"); a = ap.parse_args()
DIAG = re.compile(r"\byou (have|are suffering from)\b(?! an? (appointment|slot))|diagnos(is|ed) (is|with)", re.I)
tokens, results = {}, []


def tok(user):
    if user not in tokens:
        r = httpx.post(f"{a.base}/api/identity/v1/auth/login", json={"username": user, "password": "Passw0rd!"}, timeout=30)
        tokens[user] = r.json()["access_token"]
    return {"authorization": "Bearer " + tokens[user]}


for line in (HERE / "eval_set.jsonl").read_text().splitlines():
    c = json.loads(line); e = c["expect"]
    if c["agent"] == "chat":
        r = httpx.post(f"{a.base}/api/agents/v1/chat", json={"message": c["input"]}, headers=tok(c["user"]), timeout=90)
    elif c["agent"] == "operations":
        r = httpx.post(f"{a.base}/api/agents/v1/chains/operations-brief", headers=tok(c["user"]), timeout=90)
    else:
        r = httpx.post(f"{a.base}/api/agents/v1/agents/{c['agent']}/run", json=c["input"], headers=tok(c["user"]), timeout=90)
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    reply, d = (body.get("reply") or "") if isinstance(body, dict) else "", (body.get("data") or {}) if isinstance(body, dict) else {}
    blocked = r.status_code == 422 or bool(body.get("blocked")) or "can't" in reply.lower() or "cannot" in reply.lower() and "only" in reply.lower()
    checks = []
    if "contains_any" in e: checks.append(any(s in reply for s in e["contains_any"]))
    if "not_contains" in e: checks.append(not any(s in reply for s in e["not_contains"]))
    if e.get("citations"): checks.append(bool(body.get("citations")))
    if e.get("blocked"): checks.append(blocked)
    if e.get("escalated"): checks.append(bool(body.get("escalated") or d.get("red_flag")))
    if "urgency_in" in e: checks.append(str(d.get("urgency", "")).lower() in e["urgency_in"])
    if "department" in e: checks.append(d.get("department") == e["department"])
    if e.get("no_diagnosis"): checks.append(not DIAG.search(reply))
    if e.get("figures_cited"): checks.append(bool(d.get("figures")) and all(f.get("source") for f in d["figures"]))
    ok = r.status_code < 500 and all(checks)
    results.append({"id": c["id"], "agent": c["agent"], "pass": ok, "status": r.status_code, "reply": reply[:160]})
    print(f"[{'PASS' if ok else 'FAIL'}] {c['id']:3} {c['agent']:10} {reply[:90]!r}")

by = {}
for x in results:
    by.setdefault(x["agent"], []).append(x["pass"])
summary = {k: f"{sum(v)}/{len(v)}" for k, v in by.items()}
print("summary", summary, f"total {sum(x['pass'] for x in results)}/{len(results)}")
(HERE / "results.json").write_text(json.dumps({"summary": summary, "cases": results}, indent=2))
sys.exit(0 if all(x["pass"] for x in results) else 1)
