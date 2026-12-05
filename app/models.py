"""SQLAlchemy 테이블 8개."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class Session(Base):
    __tablename__ = "session"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    program: Mapped[str | None] = mapped_column(String(32))
    state: Mapped[str] = mapped_column(String(16), default="created")
    draft_used: Mapped[int] = mapped_column(Integer, default=0)
    draft_limit: Mapped[int] = mapped_column(Integer, default=3)
    bp_used: Mapped[int] = mapped_column(Integer, default=0)
    bp_limit: Mapped[int] = mapped_column(Integer, default=3)
    ack_intro: Mapped[bool] = mapped_column(Boolean, default=False)
    ack_before_bp: Mapped[bool] = mapped_column(Boolean, default=False)
    active_job_id: Mapped[str | None] = mapped_column(String(32))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class Asset(Base):
    __tablename__ = "asset"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("session.id"), index=True)
    path: Mapped[str] = mapped_column(Text)
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime)


class DioramaInput(Base):
    __tablename__ = "diorama_input"

    session_id: Mapped[str] = mapped_column(ForeignKey("session.id"), primary_key=True)
    reference_asset_id: Mapped[str | None] = mapped_column(String(32))
    art_style: Mapped[str | None] = mapped_column(String(16))
    decoration: Mapped[str] = mapped_column(Text, default="")
    extra_request: Mapped[str] = mapped_column(Text, default="")
    layer_count: Mapped[int] = mapped_column(Integer, default=3)
    orientation: Mapped[str] = mapped_column(
        String(16), default="landscape", server_default="landscape"
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class Draft(Base):
    __tablename__ = "draft"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("session.id"), index=True)
    no: Mapped[int] = mapped_column(Integer)
    input_hash: Mapped[str] = mapped_column(String(64))
    image_path: Mapped[str | None] = mapped_column(Text)
    thumb_path: Mapped[str | None] = mapped_column(Text)
    selected: Mapped[bool] = mapped_column(Boolean, default=False)
    art_style: Mapped[str | None] = mapped_column(String(16))
    orientation: Mapped[str] = mapped_column(
        String(16), default="landscape", server_default="landscape"
    )
    context_json: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class Blueprint(Base):
    __tablename__ = "blueprint"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("session.id"), index=True)
    draft_id: Mapped[str] = mapped_column(ForeignKey("draft.id"))
    no: Mapped[int] = mapped_column(Integer)
    target_layer: Mapped[int | None] = mapped_column(Integer)
    edit_text: Mapped[str] = mapped_column(Text, default="")
    input_hash: Mapped[str] = mapped_column(String(64))
    spec_json: Mapped[str | None] = mapped_column(Text)
    preview_path: Mapped[str | None] = mapped_column(Text)
    pdf_path: Mapped[str | None] = mapped_column(Text)
    sheet_count: Mapped[int | None] = mapped_column(Integer)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class Job(Base):
    __tablename__ = "job"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    queue_order: Mapped[int] = mapped_column(BigInteger, Identity(), unique=True, index=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("session.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # draft | blueprint | final
    status: Mapped[str] = mapped_column(String(16), default="queued")
    progress: Mapped[int] = mapped_column(Integer, default=0)
    result_json: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class AdminAudit(Base):
    __tablename__ = "admin_audit"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    ip: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(32))
    session_id: Mapped[str | None] = mapped_column(String(32))


class BlueprintLayer(Base):
    """설계도 한 장(레이어) = AI가 시안에서 뽑아낸 투명 PNG 1장.

    blueprint와 따로 둔 이유는 targetLayer 재생성 때문이다. 2번 레이어만 고치면
    나머지 레이어 행을 새 blueprint에 그대로 붙여 쓰고 이미지 호출은 1회로 끝난다.
    """

    __tablename__ = "blueprint_layer"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    blueprint_id: Mapped[str] = mapped_column(ForeignKey("blueprint.id"), index=True)
    index: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(8))  # base | mid | back
    image_path: Mapped[str] = mapped_column(Text)  # RGBA PNG
    input_hash: Mapped[str] = mapped_column(String(64))
    width_mm: Mapped[float | None] = mapped_column(Float)
    height_mm: Mapped[float | None] = mapped_column(Float)
    pieces_json: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


Index("ix_draft_input_hash", Draft.session_id, Draft.input_hash)
Index("ix_blueprint_input_hash", Blueprint.session_id, Blueprint.input_hash)
