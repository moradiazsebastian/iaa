"""Tablas de la base: corridas, sus tópicos, la asignación de cada mensaje y la traza.

Los usuarios viven en Supabase Auth; acá solo se guarda su id y su email.
"""

from datetime import datetime

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

JsonType = JSON().with_variant(JSONB(), "postgresql")


class Base(DeclarativeBase):
    pass


class MonitoringSessionRow(Base):
    __tablename__ = "monitoring_sessions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    owner_id: Mapped[str | None] = mapped_column(Uuid(as_uuid=False))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    state: Mapped[dict] = mapped_column(JsonType)


class AnalysisWorkerRow(Base):
    __tablename__ = "analysis_workers"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    methods: Mapped[list[str]] = mapped_column(JsonType)


class Run(Base):
    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str | None] = mapped_column(Uuid(as_uuid=False), index=True)
    user_email: Mapped[str | None] = mapped_column(String(320))
    status: Mapped[str] = mapped_column(String(16), index=True)  # running/succeeded/...
    theme: Mapped[str] = mapped_column(String(200))
    method: Mapped[str] = mapped_column(String(32))
    llm_model: Mapped[str | None] = mapped_column(String(100))
    params: Mapped[dict] = mapped_column(JsonType)
    keywords: Mapped[list] = mapped_column(JsonType, default=list)
    keyword_plan: Mapped[dict | None] = mapped_column(JsonType)  # ver schemas.KeywordPlan
    stats: Mapped[dict] = mapped_column(JsonType, default=dict)
    metrics: Mapped[dict | None] = mapped_column(JsonType)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TopicRow(Base):
    __tablename__ = "topics"

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    path: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    level: Mapped[int] = mapped_column(Integer)
    n_tweets: Mapped[int] = mapped_column(Integer)
    share_of_parent: Mapped[float] = mapped_column(Float)
    share_of_total: Mapped[float] = mapped_column(Float)
    sample_tweet_ids: Mapped[list] = mapped_column(JsonType, default=list)


class AssignmentRow(Base):
    __tablename__ = "assignments"

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    tweet_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    topic_path: Mapped[str] = mapped_column(String(32))
    text: Mapped[str] = mapped_column(Text)


class SpanRow(Base):
    __tablename__ = "spans"

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    parent_id: Mapped[str | None] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(8))
    error: Mapped[str | None] = mapped_column(Text)
    input: Mapped[dict] = mapped_column(JsonType, default=dict)
    output: Mapped[dict] = mapped_column(JsonType, default=dict)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float | None] = mapped_column(Float)
    cache_hit: Mapped[bool] = mapped_column(default=False)
    attributes: Mapped[dict] = mapped_column(JsonType, default=dict)
