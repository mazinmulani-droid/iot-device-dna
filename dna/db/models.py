"""PostgreSQL schema (report section 5.2): devices, feature_windows, fingerprints, risk_scores, incidents."""
from datetime import datetime, timezone

from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from ..features import RAW_FEATURES

JSONType = JSON().with_variant(JSONB(), "postgresql")


def utcnow():
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Device(Base):
    __tablename__ = "devices"
    device_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    device_type: Mapped[str] = mapped_column(String(32), index=True)
    location: Mapped[str] = mapped_column(String(64))
    criticality: Mapped[float] = mapped_column(Float)
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


def _feature_window_attrs():
    attrs = {
        "__tablename__": "feature_windows",
        "__doc__": "One-minute behavioural window (17 features) built by the collector.",
        "id": mapped_column(Integer, primary_key=True, autoincrement=True),
        "device_id": mapped_column(String(16), ForeignKey("devices.device_id")),
        "ts": mapped_column(DateTime(timezone=True)),
        "sim_t": mapped_column(Integer),            # simulated minute index
        "hour": mapped_column(Float),               # simulated hour of day (hour_sin/cos derive from it)
        "observed_msgs": mapped_column(Integer),    # MQTT publishes actually seen by the collector
        "truth_label": mapped_column(String(32), default="benign"),  # simulator ground truth (evaluation only)
        "__table_args__": (Index("ix_fw_device_ts", "device_id", "ts"),),
    }
    for f in RAW_FEATURES:                          # 15 raw behavioural features
        attrs[f] = mapped_column(Float)
    return attrs


FeatureWindow = type("FeatureWindow", (Base,), _feature_window_attrs())


class Fingerprint(Base):
    """Per-device behavioural baseline (Device DNA)."""
    __tablename__ = "fingerprints"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.device_id"), index=True)
    model_version: Mapped[int] = mapped_column(Integer)
    mu: Mapped[list] = mapped_column(JSONType)          # baseline mean (standardised 17-dim)
    icov: Mapped[list] = mapped_column(JSONType)        # inverse covariance (17x17)
    profile: Mapped[dict] = mapped_column(JSONType)     # median raw features of this device
    n_windows: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(64), default="initial training")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RiskScore(Base):
    __tablename__ = "risk_scores"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    window_id: Mapped[int] = mapped_column(Integer, index=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.device_id"))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    sim_t: Mapped[int] = mapped_column(Integer)
    ensemble_score: Mapped[float] = mapped_column(Float)
    threshold: Mapped[float] = mapped_column(Float)
    score_if: Mapped[float] = mapped_column(Float)
    score_ae: Mapped[float] = mapped_column(Float)
    score_dna: Mapped[float] = mapped_column(Float)
    anomalous: Mapped[bool] = mapped_column(Boolean)    # this window above threshold
    alert: Mapped[bool] = mapped_column(Boolean)        # 2-of-3 rule fired
    p_claimed: Mapped[float] = mapped_column(Float)
    predicted_type: Mapped[str] = mapped_column(String(32))
    mismatch: Mapped[float] = mapped_column(Float)
    risk: Mapped[float] = mapped_column(Float)
    level: Mapped[str] = mapped_column(String(10))
    __table_args__ = (Index("ix_rs_device_ts", "device_id", "ts"),)


class Incident(Base):
    __tablename__ = "incidents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.device_id"), index=True)
    start_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_ts: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    start_sim_t: Mapped[int] = mapped_column(Integer)
    last_sim_t: Mapped[int] = mapped_column(Integer)
    peak_risk: Mapped[float] = mapped_column(Float)
    level: Mapped[str] = mapped_column(String(10))
    top_features: Mapped[list] = mapped_column(JSONType)
    suspected_cause: Mapped[str] = mapped_column(String(128))
    recommendation: Mapped[str] = mapped_column(Text)
    window_count: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)  # open|acknowledged|resolved
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    truth_label: Mapped[str] = mapped_column(String(32), default="benign")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
