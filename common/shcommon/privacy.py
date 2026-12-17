import hashlib
import hmac

from .config import settings


def patient_ref(patient_id: str | None) -> str | None:
    """Keyed hash of a patient id: lets support staff follow a case without seeing identity."""
    if not patient_id:
        return None
    digest = hmac.new(settings().patient_ref_key.encode(), str(patient_id).encode(), hashlib.sha256)
    return "p_" + digest.hexdigest()[:10]


def mask_phone(phone: str | None) -> str | None:
    return None if not phone else "*" * max(0, len(phone) - 3) + phone[-3:]
