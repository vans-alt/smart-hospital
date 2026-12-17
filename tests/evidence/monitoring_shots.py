"""Screenshots of the observability stack with live data (Grafana dashboards, Explore for logs/traces/metrics, alerting).
python tests/evidence/monitoring_shots.py --grafana http://<ip> --password <admin pw> --prefix <name> [--what dashboards,logs,trace,alerts,servicemap]
       [--trace <trace_id>] [--logql '<query>'] [--promql '<query>'] [--dash <uid>] [--from now-1h]
"""
import argparse, json, pathlib, urllib.parse
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[2]
ap = argparse.ArgumentParser()
ap.add_argument("--grafana", required=True); ap.add_argument("--password", required=True)
ap.add_argument("--prefix", default="mon"); ap.add_argument("--what", default="dashboards")
ap.add_argument("--trace"); ap.add_argument("--logql"); ap.add_argument("--promql"); ap.add_argument("--traceql")
ap.add_argument("--dash"); ap.add_argument("--from", dest="frm", default="now-1h"); ap.add_argument("--out", default="evidence/screenshots/monitoring")
a = ap.parse_args()
OUT = ROOT / a.out; OUT.mkdir(parents=True, exist_ok=True)
DASHES = ["sh-platform", "sh-patient-flow", "sh-clinical", "sh-events", "sh-ai", "sh-security"]


def explore(ds, query, extra=None):
    q = {"refId": "A", "datasource": {"uid": ds}, **({"expr": query} if ds in ("prometheus", "loki") else {"query": query, "queryType": "traceql"}), **(extra or {})}
    panes = {"a": {"datasource": ds, "queries": [q], "range": {"from": a.frm, "to": "now"}}}
    return f"{a.grafana}/explore?schemaVersion=1&orgId=1&panes={urllib.parse.quote(json.dumps(panes))}"


def shot(page, url, name, wait=6000, full=True):
    page.goto(url)
    try:
        page.wait_for_load_state("networkidle", timeout=30000)
    except Exception:
        pass
    page.wait_for_timeout(wait)
    path = OUT / f"{a.prefix}_{name}.png"
    page.screenshot(path=str(path), full_page=full)
    print("saved", path.relative_to(ROOT))


with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    ctx = b.new_context(viewport={"width": 1600, "height": 1900}, http_credentials={"username": "admin", "password": a.password})
    page = ctx.new_page()
    page.goto(a.grafana + "/login"); page.wait_for_timeout(1500)
    if page.locator('input[name="user"]').count():
        page.fill('input[name="user"]', "admin"); page.fill('input[name="password"]', a.password); page.keyboard.press("Enter"); page.wait_for_timeout(3000)
    for w in a.what.split(","):
        if w == "dashboards":
            for i, uid in enumerate([a.dash] if a.dash else DASHES, 1):
                shot(page, f"{a.grafana}/d/{uid}?orgId=1&from={a.frm}&to=now&kiosk", f"{i}_{uid}", wait=9000)
        elif w == "list":
            shot(page, f"{a.grafana}/dashboards?tag=smart-hospital", "dashboard_list", wait=4000)
        elif w == "logs":
            shot(page, explore("loki", a.logql or '{namespace="smart-hospital"} | json | level="ERROR"'), "logs", wait=8000)
        elif w == "metric":
            shot(page, explore("prometheus", a.promql), "metric", wait=8000)
        elif w == "trace":
            shot(page, explore("tempo", a.trace), "trace", wait=10000)
        elif w == "traceql":
            shot(page, explore("tempo", a.traceql), "traceql", wait=10000)
        elif w == "servicemap":
            shot(page, explore("tempo", "", {"queryType": "serviceMap"}), "service_map", wait=10000)
        elif w == "alerts":
            shot(page, f"{a.grafana}/alerting/list?view=list&search=datasource:Prometheus", "alert_rules", wait=8000)
        elif w == "firing":
            shot(page, explore("prometheus", 'ALERTS{alertstate="firing",team="citycare"}', {"format": "table", "instant": True, "range": False}), "alerts_firing", wait=8000)
        elif w == "timeline":
            shot(page, explore("prometheus", 'max by (alertname) (ALERTS{alertstate="firing",team="citycare"})'), "alert_timeline", wait=8000)
        elif w == "alertmanager":
            shot(page, f"{a.grafana}/alerting/groups?alertmanager=alertmanager", "alertmanager_groups", wait=8000)
    b.close()
