"""Clinical Documentation Agent (AG-3): drafts encounter and discharge summaries ONLY from recorded
data; every statement carries a source reference. L2 - saved as a draft, the doctor edits and approves."""
from ..base import Agent
from ..tools import call_tool


class ClinicalDocs(Agent):
    name = "clinical_docs"
    description = "Drafts encounter and discharge summaries from recorded EMR and lab data, with source references."
    autonomy = "L2 (draft; doctor edits and approves)"

    def handle(self, task: dict, token: str, user) -> dict:
        eid = task["encounter_id"]
        kind = task.get("kind", "encounter")
        e = call_tool(self.name, "get_encounter", token, encounter_id=eid)
        src = f"EMR:{eid}"
        lines = [f"{'DISCHARGE' if kind == 'discharge' else 'ENCOUNTER'} SUMMARY (AI draft - requires doctor approval)",
                 f"Patient: {e['patient_id']} | Department: {(e.get('department') or '-').replace('_', ' ')} | "
                 f"Opened: {str(e['created_at'])[:16]} [{src}]"]
        if e.get("allergies"):
            lines.append("ALLERGIES: " + "; ".join(f"{a['substance']} ({a['severity']}, {a['reaction']})" for a in e["allergies"])
                         + f" [{src}/allergies]")
        else:
            lines.append(f"Allergies: none recorded [{src}/allergies]")
        if e.get("complaints"):
            lines.append(f"Presenting complaints: {e['complaints']} [{src}/complaints]")
        v = {k: x for k, x in (e.get("vitals") or {}).items() if k != "recorded_at"}
        if v:
            lines.append("Vitals: " + ", ".join(f"{k.replace('_', ' ')} {x}" for k, x in v.items()) + f" [{src}/vitals]")
        for t in e.get("triage") or []:
            lines.append(f"Triage: {t['urgency']} -> {t['department']} ({t['source']}) [EMR:triage/{t['id']}]")
        if e.get("diagnosis"):
            lines.append(f"Clinician-recorded assessment: {e['diagnosis']} [{src}/diagnosis]")
        for o in e.get("lab_orders") or []:
            try:
                r = call_tool(self.name, "get_results", token, order_id=o["id"])
                res = ", ".join(f"{x['name']} {x['value']} {x['unit']} ({x['flag']})" for x in r.get("results", []))
                lines.append(f"Lab {o['id']}: {res or 'pending'} [LAB:{o['id']}]")
            except Exception:
                lines.append(f"Lab {o['id']}: {', '.join(o['tests'])} - status {o['status']} [EMR:lab_orders/{o['id']}]")
        for p in e.get("prescriptions") or []:
            meds = "; ".join(f"{i['name']} {i['dose']} x{i['frequency_per_day']}/day for {i['days']} days" for i in p["items"])
            lines.append(f"Medicines ({p['status']}): {meds} [EMR:prescriptions/{p['id']}]")
        if e.get("plan"):
            lines.append(f"Plan recorded by clinician: {e['plan']} [{src}/plan]")
        if kind == "discharge":
            lines.append("Follow-up and discharge instructions: to be completed by the treating doctor.")
        draft = "\n".join(lines)
        call_tool(self.name, "save_summary_draft", token, encounter_id=eid, kind=kind, text=draft)
        return {"reply": f"Draft {kind} summary saved on {eid} and sent to the doctor's approval queue.",
                "draft": draft, "needs_approval": True,
                "approval": {"kind": "approve_summary", "role": "doctor", "title": f"{kind.title()} summary for {eid}",
                             "payload": {"encounter_id": eid, "kind": kind, "text": draft}, "patient_id": e["patient_id"]}}
