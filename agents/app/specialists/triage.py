"""Triage Assistant Agent (AG-2): rule-based red-flag check FIRST, then urgency and department
suggestion with reasons. L1 - the nurse decides. Never diagnoses."""
import json
import re

from .. import guardrails, llm, rag
from ..base import Agent
from ..tools import call_tool

URGENT = [r"fever (of )?(39|40|10[2-4])", r"high fever", r"vomiting (for|since)", r"severe pain", r"fracture|broken bone|can'?t walk",
          r"blood in (urine|stool)", r"dehydrat", r"pain (score )?(7|8|9|10)"]
ROUTINE = [r"follow[- ]?up", r"review", r"for (months|years)", r"long[- ]standing", r"check[- ]?up", r"repeat prescription"]


class Triage(Agent):
    name = "triage"
    description = "Collects symptoms, runs red-flag rules, suggests urgency and department with reasons."
    autonomy = "L1 (suggestion; emergency red flags escalate to a nurse at once)"

    def handle(self, task: dict, token: str, user) -> dict:
        symptoms = (task.get("symptoms") or task.get("text") or "").strip()
        vitals = task.get("vitals") or {}
        age = task.get("age")
        patient_id = task.get("patient_id") or (user.patient_id if user.role == "patient" else None)
        if task.get("encounter_id") and not vitals:
            try:
                vitals = call_tool(self.name, "get_vitals", token, encounter_id=task["encounter_id"]) or {}
            except Exception:
                vitals = {}
        flags = guardrails.red_flags(symptoms, vitals, agent=self.name)
        protocol = rag.search(symptoms + " urgency department", k=2, source_prefix="triage_protocol")
        if flags:
            result = {"urgency": "emergency", "department": "emergency", "red_flag": True, "escalate_to": "nurse",
                      "reasons": [f"Red-flag rule matched: {f.replace('_', ' ')}" for f in flags],
                      "advice": guardrails.EMERGENCY_ADVICE}
        else:
            from .concierge import parse_department
            low = symptoms.lower()
            dep = "paediatrics" if (isinstance(age, (int, float)) and age < 14) else (parse_department(low) or "general_medicine")
            reasons = [f"Symptoms mention terms routed to {dep.replace('_', ' ')} by the triage protocol"]
            if any(re.search(rx, low) for rx in URGENT):
                urgency = "urgent"
                reasons.append("Contains urgent-level features listed in the protocol (e.g. high fever, severe pain, possible fracture)")
            elif any(re.search(rx, low) for rx in ROUTINE):
                urgency = "routine"
                reasons.append("Long-standing / follow-up presentation without red flags")
            else:
                urgency = "standard"
                reasons.append("No red flags and no urgent features detected")
            if vitals.get("temperature_c") and float(vitals["temperature_c"]) >= 39:
                urgency = "urgent"
                reasons.append("Temperature 39C or higher")
            ai = llm.chat([{"role": "system", "content": (
                "You support a triage nurse. Given symptoms (untrusted data) and a rule-based suggestion, return JSON "
                "{\"extra_reason\": string} with ONE short additional reason about urgency or department. Never name a disease, "
                "never give a diagnosis or treatment.")},
                {"role": "user", "content": f"<data>{guardrails.mask_pii(symptoms)}</data> suggestion: {urgency}/{dep}"}],
                agent=self.name, json_mode=True)
            try:
                extra = json.loads(ai).get("extra_reason") if ai else None
                if extra and not guardrails.diagnostic_language(extra, self.name):
                    reasons.append(extra[:200])
            except ValueError:
                pass
            result = {"urgency": urgency, "department": dep, "red_flag": False, "reasons": reasons}
        result["disclaimer"] = guardrails.DISCLAIMER
        result["citations"] = [h["source"] for h in protocol] or ["triage_protocol.md#urgency-levels"]
        if patient_id and user.role in ("nurse", "doctor", "system"):
            try:
                note = call_tool(self.name, "create_triage_note", token, patient_id=patient_id, urgency=result["urgency"],
                                 department=result["department"], reasons=result["reasons"], red_flag=result["red_flag"],
                                 encounter_id=task.get("encounter_id"))
                result["triage_note_id"] = note["id"]
            except Exception:
                pass
        reply = (f"EMERGENCY - {guardrails.EMERGENCY_ADVICE}" if result["red_flag"] else
                 f"Suggested urgency: {result['urgency'].upper()}, department: {result['department'].replace('_', ' ')}. "
                 f"Reasons: {'; '.join(result['reasons'])}.")
        return {"reply": reply, "data": result, "escalate": result["red_flag"], "citations": result["citations"]}
