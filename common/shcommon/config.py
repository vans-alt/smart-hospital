import os
from functools import lru_cache


class Settings:
    def __init__(self) -> None:
        e = os.environ.get
        self.service_name = e("SERVICE_NAME", "unknown-service")
        self.log_level = e("LOG_LEVEL", "INFO")
        self.database_url = e("DATABASE_URL", "")
        self.event_bus = e("EVENT_BUS", "rabbitmq")  # rabbitmq | servicebus | none
        self.rabbitmq_url = e("RABBITMQ_URL", "amqp://guest:guest@rabbitmq:5672/")
        self.servicebus_conn = e("SERVICEBUS_CONNECTION_STRING", "")
        self.events_exchange = e("EVENTS_EXCHANGE", "hospital-events")
        self.subscription = e("SUBSCRIPTION_NAME", "")
        self.subscribe_to = [s for s in e("SUBSCRIBE_TO", "").split(",") if s]
        self.identity_url = e("IDENTITY_URL", "http://identity:8000")
        self.jwt_issuer = e("JWT_ISSUER", "smarthospital-identity")
        self.jwt_audience = e("JWT_AUDIENCE", "smarthospital")
        self.jwt_public_key = e("JWT_PUBLIC_KEY", "")
        self.patient_ref_key = e("PATIENT_REF_HMAC_KEY", "dev-only-hmac-key")
        self.otlp_endpoint = e("OTEL_EXPORTER_OTLP_ENDPOINT", "")
        self.service_user = e("SERVICE_USER", "")
        self.service_password = e("SERVICE_PASSWORD", "")


@lru_cache
def settings() -> Settings:
    return Settings()


def svc_url(name: str) -> str:
    """Internal URL of another service, e.g. svc_url('patient') -> http://patient:8000"""
    key = f"{name.upper().replace('-', '_')}_URL"
    return os.environ.get(key, f"http://{name.replace('_', '-')}:8000")
