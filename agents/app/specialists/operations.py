"""Operations Agent (AG-7): daily operations brief and surge warnings. Parallel fan-out to metrics and
service APIs; every figure in the brief cites the PromQL query or API it came from. L1 - advisory only."""
from concurrent.futures import ThreadPoolExecutor

from shcommon import context

from .. import llm
from ..base import Agent
from ..tools import call_tool

Q = {
    "error_rate": 'sum(rate(http_server_requests_total{status=~"5.."}[15m])) / clamp_min(sum(rate(http_server_requests_total[15m])), 1e-9)',
    "booking_p95": 'histogram_quantile(0.95, sum by (le) (rate(http_server_request_duration_seconds_bucket{route="/v1/appointments",method="POST"}[30m])))',
    "booked_today": 'sum(increase(sh_appointments_booked_total[24h]))',
    "noshow_today": 'sum(increase(sh_appointments_noshow_total[24h]))',
    "critical_unacked": 'max(sh_lab_critical_unacknowledged)',
    "dead_letters": 'sum(increase(sh_events_dead_lettered_total[24h]))',
    "llm_tokens_today": 'sum(increase(sh_llm_tokens_total[24h]))',
}


def _val(res) -> float | None:
    try:
        v = float(res[0]["value"][1])
        return round(v, 3) if v == v and abs(v) != float("inf") else None
    except Exception:
        return None


class Operations(Agent):
    name = "operations"
    description = "Daily operations brief (occupancy, waits, no-show risk, stock, platform health) and surge warnings."
    autonomy = "L1 (advisory only)"

    def handle(self, task: dict, token: str, user) -> dict:
        auth = context.auth_header.get()

        def run(fn, *a, **kw):
            context.auth_header.set(auth)
            try:
                return fn(*a, **kw)
            except Exception:
                return None
        with ThreadPoolExecutor(max_workers=8) as pool:  # parallel fan-out
            fut_api = {k: pool.submit(run, call_tool, self.name, k, token) for k in
                       ("get_occupancy", "get_waiting_times", "get_stock_alerts", "get_lab_stats")}
            fut_q = {k: pool.submit(run, call_tool, self.name, "query_metrics", token, promql=q) for k, q in Q.items()}
        occ, waits, stock, lab = (fut_api[k].result() for k in ("get_occupancy", "get_waiting_times", "get_stock_alerts", "get_lab_stats"))
        m = {k: _val(f.result()) for k, f in fut_q.items()}
        figures, warnings = [], []
        if occ:
            figures.append({"label": "Bed occupancy", "value": f"{occ['occupancy_ratio'] * 100:.0f}% ({occ['occupied']}/{occ['total_beds']})",
                            "source": occ["source"]})
            for w in occ["wards"]:
                if w["occupancy_ratio"] >= 0.85:
                    warnings.append(f"{w['ward']} at {w['occupancy_ratio'] * 100:.0f}% occupancy - plan discharges / overflow beds "
                                    f"[source: {occ['source']}]")
        if waits:
            deps = waits.get("by_department", {})
            waiting = sum(d.get("checked_in", 0) for d in deps.values())
            figures.append({"label": "Patients waiting (checked in)", "value": waiting, "source": waits["source"]})
            for dep, d in deps.items():
                if d.get("avg_wait_min", 0) > 45 or d.get("checked_in", 0) >= 8:
                    warnings.append(f"{dep.replace('_', ' ')}: {d.get('checked_in', 0)} waiting, average wait {d.get('avg_wait_min')} min "
                                    f"- consider opening an extra consultation room [source: {waits['source']}]")
            booked = sum(sum(v for k, v in d.items() if k not in ("avg_wait_min",)) for d in deps.values())
            noshow = sum(d.get("no_show", 0) for d in deps.values())
            figures.append({"label": "Appointments today", "value": booked, "source": waits["source"]})
            figures.append({"label": "No-shows today", "value": noshow, "source": waits["source"]})
        if stock is not None:
            figures.append({"label": "Drugs at/below reorder level", "value": len(stock), "source": "pharmacy-service /v1/stock?low_only=true"})
            if stock:
                warnings.append("Reorder: " + ", ".join(f"{s['name']} ({s['stock']} left)" for s in stock[:5])
                                + " [source: pharmacy-service /v1/stock]")
        if lab:
            figures.append({"label": "Pending lab orders", "value": lab["pending_orders"], "source": lab["source"]})
            if lab["unacknowledged_critical_alerts"]:
                warnings.append(f"{lab['unacknowledged_critical_alerts']} critical lab alert(s) not yet acknowledged [source: {lab['source']}]")
        labels = {"error_rate": "Platform 5xx error rate (15 min)", "booking_p95": "Booking API p95 latency (s)",
                  "booked_today": "Bookings in last 24 h (metric)", "noshow_today": "No-shows in last 24 h (metric)",
                  "critical_unacked": "Unacknowledged critical alerts (metric)", "dead_letters": "Dead-lettered events (24 h)",
                  "llm_tokens_today": "LLM tokens used (24 h)"}
        for k, v in m.items():
            if v is not None:
                figures.append({"label": labels[k], "value": v, "source": f"PromQL: {Q[k]}"})
        if (m.get("error_rate") or 0) > 0.05:
            warnings.append(f"Platform error rate {m['error_rate'] * 100:.1f}% - check dashboard 1 [source: PromQL error_rate]")
        surge = bool(warnings) and any("occupancy" in w or "waiting" in w for w in warnings)
        brief = "Daily operations brief. " + " ".join(f"{f['label']}: {f['value']}." for f in figures[:8])
        narrative = llm.chat([{"role": "system", "content": "Write a 3-sentence operations brief for a hospital administrator using "
                               "ONLY the figures given. Do not invent numbers."},
                              {"role": "user", "content": str({"figures": figures[:10], "warnings": warnings})}], agent=self.name)
        return {"reply": (narrative or brief) + (" SURGE WARNING." if surge else ""),
                "data": {"figures": figures, "warnings": warnings, "surge": surge},
                "citations": sorted({f["source"] for f in figures})}
