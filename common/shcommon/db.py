"""Database per service. Each service gets its own Postgres database; tables are created at start-up
(idempotent create_all), plus the shared outbox, processed_events, audit_log and failed_work tables."""
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from sqlalchemy import (JSON, Boolean, DateTime, Integer, String, Text, create_engine, event, func, select,
                        text)
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from .config import settings
from .metrics import db_pool_in_use, db_pool_size, db_query


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8].upper()}"


class Base(DeclarativeBase):
    pass


class Outbox(Base):
    __tablename__ = "outbox"
    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    payload: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProcessedEvent(Base):
    __tablename__ = "processed_events"
    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(64))
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    actor_sub: Mapped[str] = mapped_column(String(64))
    actor_role: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(64))
    resource: Mapped[str] = mapped_column(String(128))
    patient_ref: Mapped[str | None] = mapped_column(String(32), nullable=True)
    purpose: Mapped[str] = mapped_column(String(64), default="care")
    outcome: Mapped[str] = mapped_column(String(16), default="ok")


class FailedWork(Base):
    """Work that needs follow-up (dead-lettered events, failed notifications, expired approvals)."""
    __tablename__ = "failed_work"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(32))
    reference: Mapped[str] = mapped_column(String(128))
    error_code: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


engine = None
SessionLocal: sessionmaker | None = None


def _ensure_database(url: str) -> None:
    u = make_url(url)
    admin = create_engine(u.set(database="postgres"), isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    try:
        with admin.connect() as c:
            exists = c.execute(text("SELECT 1 FROM pg_database WHERE datname=:d"), {"d": u.database}).scalar()
            if not exists:
                c.execute(text(f'CREATE DATABASE "{u.database}"'))
    finally:
        admin.dispose()


def init_db(retries: int = 30) -> None:
    global engine, SessionLocal
    url = settings().database_url
    if not url:
        return
    svc = settings().service_name
    for attempt in range(retries):
        try:
            _ensure_database(url)
            break
        except Exception:
            if attempt == retries - 1:
                raise
            time.sleep(2)
    engine = create_engine(url, pool_size=5, max_overflow=10, pool_pre_ping=True, pool_timeout=5)

    @event.listens_for(engine, "before_cursor_execute")
    def _before(conn, cursor, statement, params, ctx, many):
        conn.info.setdefault("qstart", []).append(time.perf_counter())

    @event.listens_for(engine, "after_cursor_execute")
    def _after(conn, cursor, statement, params, ctx, many):
        start = conn.info["qstart"].pop()
        kind = statement.lstrip().split(" ", 1)[0].upper()[:10]
        db_query.labels(service=svc, statement=kind).observe(time.perf_counter() - start)

    from .telemetry import instrument_engine
    instrument_engine(engine)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    Base.metadata.create_all(engine)


def pool_stats() -> None:
    if engine is not None:
        svc = settings().service_name
        db_pool_in_use.labels(service=svc).set(engine.pool.checkedout())
        db_pool_size.labels(service=svc).set(engine.pool.size())


@contextmanager
def session_scope():
    s = SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def get_session():
    """FastAPI dependency: one transaction per request."""
    with session_scope() as s:
        yield s


def check_db() -> None:
    with engine.connect() as c:
        c.execute(text("SELECT 1"))


__all__ = ["Base", "Outbox", "ProcessedEvent", "AuditLog", "FailedWork", "init_db", "session_scope",
           "get_session", "check_db", "new_id", "utcnow", "select", "func", "Mapped", "mapped_column",
           "String", "Integer", "DateTime", "Boolean", "JSON", "Text"]
