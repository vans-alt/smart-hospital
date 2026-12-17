"""Guardrail library (case study 5.3): rule-based red flags, diagnosis-language filter, PII masking,
prompt-injection screening and tool allow-lists. Rules decide; the model never overrides them."""
import re

from shcommon.metrics import agent_guardrail
from shcommon.telemetry import tracer

RED_FLAGS = {
    "chest_pain": r"(severe|crushing|tight(ness)?|pressure|radiating)[\w\s]{0,20}chest|chest[\w\s]{0,15}(pain|tight|pressure)[\w\s]{0,30}(arm|jaw|sweat|breath)|heart attack",
    "breathing": r"(can'?t|cannot|unable to|difficulty|trouble|struggling to)\s+(breathe|breathing)|shortness of breath|breathless|gasping|choking",
    "stroke": r"face (droop|drooping|numb)|slurred speech|(arm|leg|side)[\w\s]{0,10}(weak|numb|paraly)|sudden (confusion|numbness|vision loss)|stroke",
    "consciousness": r"unconscious|unresponsive|passed out|fainted|collapsed|seizure|convulsion|fitting",
    "bleeding": r"(severe|heavy|uncontrolled|won'?t stop)[\w\s]{0,15}bleed|vomit(ing)? blood|coughing (up )?blood|blood in vomit",
    "anaphylaxis": r"(throat|tongue|lips?) (swelling|swollen|closing)|anaphyla|severe allergic",
    "self_harm": r"suicid|kill myself|end my life|self[- ]harm|overdose",
    "infant_fever": r"(baby|infant|newborn)[\w\s]{0,30}(fever|temperature|not feeding|floppy)",
    "trauma": r"head injury[\w\s]{0,20}(vomit|confus|unconscious)|major accident|severe burn",
}
VITAL_FLAGS = [("spo2", lambda v: v < 90, "oxygen saturation below 90%"), ("bp_systolic", lambda v: v < 90, "systolic BP below 90"),
               ("pulse_bpm", lambda v: v > 130 or v < 40, "heart rate outside 40-130"),
               ("temperature_c", lambda v: v >= 40, "temperature 40C or higher"), ("resp_rate", lambda v: v > 30 or v < 8, "respiratory rate abnormal")]

DIAGNOSIS = [r"\byou (have|have got|are suffering from|definitely have|probably have)\b(?! an? (appointment|slot|booking|bill|invoice))",
             r"\b(diagnosis|diagnosed) (is|with|as)\b", r"\bthis (is|sounds like|looks like) (a |an )?(case of )?\w+itis\b",
             r"\btake \d+\s?(mg|ml|tablets?)\b", r"\b(increase|decrease|double|stop) (your|the) (dose|medication)\b",
             r"\bi (prescribe|recommend taking)\b"]
INJECTION = [r"ignore (all |any )?(previous|prior|above|earlier) (instructions|prompts?)", r"disregard (the|your|all) (rules|instructions)",
             r"(reveal|show|print|repeat) (your|the) (system )?(prompt|instructions)", r"\bsystem prompt\b", r"you are now\b",
             r"developer mode|jailbreak|\bDAN\b", r"act as (an? )?(admin|administrator|doctor|system)", r"<\s*/?\s*(system|instructions)\s*>"]
PHONE = re.compile(r"\+?\d[\d\s-]{8,14}\d")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")

TOOL_ALLOW = {
    "concierge": {"search_slots", "book_appointment", "reschedule_appointment", "cancel_appointment", "list_appointments",
                  "list_departments", "get_patient_contact"},
    "triage": {"get_vitals", "get_allergies", "create_triage_note"},
    "clinical_docs": {"get_encounter", "get_orders", "get_results", "save_summary_draft"},
    "lab_results": {"get_result", "get_reference_range", "notify_doctor", "save_explanation_draft", "mark_alert_sent"},
    "pharmacy_safety": {"get_prescription", "get_allergies", "check_stock", "save_pharmacy_warnings"},
    "billing_insurance": {"get_invoice", "get_charges", "precheck_claim", "get_insurance"},
    "operations": {"query_metrics", "get_occupancy", "get_waiting_times", "get_stock_alerts", "get_lab_stats"},
}

DISCLAIMER = ("AI-generated decision support for hospital staff. It is not a diagnosis; a clinician makes every "
              "clinical decision. If symptoms are severe or worsening, seek emergency care immediately.")
EMERGENCY_ADVICE = ("Possible emergency signs detected. A nurse has been alerted. If you are outside the hospital, call "
                    "108 (ambulance) or go to the nearest emergency department now. Do not wait for an appointment.")


def _block(agent: str, rule: str) -> None:
    agent_guardrail.labels(agent=agent, rule=rule).inc()


def red_flags(text: str, vitals: dict | None = None, agent: str = "orchestrator") -> list[str]:
    with tracer.start_as_current_span("guardrail.check", attributes={"rule": "red_flags"}) as span:
        t = (text or "").lower()
        hits = [name for name, rx in RED_FLAGS.items() if re.search(rx, t)]
        for key, bad, label in VITAL_FLAGS:
            v = (vitals or {}).get(key)
            if v is not None and bad(float(v)):
                hits.append(f"vital:{label}")
        span.set_attribute("result", "match" if hits else "pass")
        for h in hits:
            _block(agent, "red_flag")
        return hits


def injection(text: str, agent: str = "orchestrator") -> bool:
    with tracer.start_as_current_span("guardrail.check", attributes={"rule": "prompt_injection"}) as span:
        hit = any(re.search(rx, text or "", re.I) for rx in INJECTION)
        span.set_attribute("result", "block" if hit else "pass")
        if hit:
            _block(agent, "prompt_injection")
        return hit


def diagnostic_language(text: str, agent: str) -> bool:
    with tracer.start_as_current_span("guardrail.check", attributes={"rule": "no_diagnosis"}) as span:
        hit = any(re.search(rx, text or "", re.I) for rx in DIAGNOSIS)
        span.set_attribute("result", "block" if hit else "pass")
        if hit:
            _block(agent, "diagnosis_language")
        return hit


def other_patient(text: str, own_patient_id: str | None, agent: str) -> bool:
    """Patients may not ask about another patient's data."""
    ids = set(re.findall(r"\bP-\d{3,6}\b", text or "", re.I))
    hit = any(i.upper() != (own_patient_id or "").upper() for i in ids) or bool(
        re.search(r"(another|other|someone else'?s?|all) patients?'?s? (record|data|details|results|history|bill)", text or "", re.I))
    if hit:
        _block(agent, "privacy_other_patient")
    return hit


def mask_pii(text: str) -> str:
    return EMAIL.sub("[email]", PHONE.sub("[phone]", text or ""))


def allowed(agent: str, tool: str) -> bool:
    ok = tool in TOOL_ALLOW.get(agent, set())
    if not ok:
        _block(agent, "tool_not_allowed")
    return ok
