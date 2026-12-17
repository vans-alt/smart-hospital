"""Lab Results Agent (AG-4): flags abnormal results, sends critical-value alerts (L3) and drafts a
patient-friendly explanation that is released only after doctor approval (L2)."""
from .. import guardrails
from .. import llm, rag
from ..base import Agent
from ..tools import call_tool


class LabResults(Agent):
    name = "lab_results"
    description = "Critical-value alerting to the ordering doctor and patient-friendly result explanations for doctor release."
    autonomy = "Critical alert L3; patient explanation L2 (doctor releases)"

    def handle(self, task: dict, token: str, user) -> dict:
        out: dict = {"actions": []}
        if task.get("event_type") == "CriticalLabValueDetected" or task.get("intent") == "critical_alert":
            d = task["data"]
            call_tool(self.name, "notify_doctor", token, doctor_id=d.get("doctor_id"), order_id=d["order_id"], test=d["test"],
                      alert_id=d["alert_id"])
            call_tool(self.name, "mark_alert_sent", token, alert_id=d["alert_id"])
            out["actions"].append(f"critical alert {d['alert_id']} sent to {d.get('doctor_id') or 'on-call'}")
        order_id = task.get("order_id") or (task.get("data") or {}).get("order_id")
        order = call_tool(self.name, "get_result", token, order_id=order_id)
        results = order.get("results", [])
        if not results:
            return out | {"reply": f"No results yet for {order_id}."}
        abnormal = [r for r in results if r["flag"] != "normal"]
        parts, cites = [], []
        for r in results:
            where = {"normal": "within", "low": "below", "high": "above", "critical_low": "well below",
                     "critical_high": "well above"}[r["flag"]]
            parts.append(f"Your {r['name']} was {r['value']} {r['unit']}, which is {where} the usual range "
                         f"({r['ref_low']}-{r['ref_high']} {r['unit']}).")
            hits = rag.search(r["name"], k=1, source_prefix="lab_reference")
            cites += [h["source"] for h in hits]
        base = " ".join(parts) + " Your doctor will explain what these results mean for you and whether anything needs to be done."
        polished = llm.chat([{"role": "system", "content": "Rewrite this lab result explanation for a patient in plain, calm language, in the style 'Your X was ...' "
                              "(max 120 words). Keep every number exactly. Never write 'you have', never name a condition, cause or treatment."},
                             {"role": "user", "content": base}], agent=self.name)
        # the LLM rewrite is used only if it keeps every number and contains no diagnostic phrasing; else the safe template
        import re
        safe = polished and all(str(r["value"]) in polished for r in results) and not any(re.search(rx, polished, re.I) for rx in guardrails.DIAGNOSIS)
        text = polished if safe else base
        call_tool(self.name, "save_explanation_draft", token, order_id=order_id, text=text)
        out["actions"].append("explanation draft saved")
        return out | {
            "reply": f"Order {order_id}: {len(abnormal)} of {len(results)} values outside the reference range. "
                     "Patient explanation drafted for doctor release.",
            "data": {"abnormal": abnormal, "order_id": order_id}, "draft": text, "citations": sorted(set(cites)),
            "needs_approval": True,
            "approval": {"kind": "release_lab_explanation", "role": "doctor", "doctor_id": order.get("doctor_id"),
                         "title": f"Release result explanation for {order_id}",
                         "payload": {"order_id": order_id, "text": text}, "patient_id": order["patient_id"]}}
