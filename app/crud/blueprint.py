"""blueprint · blueprint_layer 테이블 접근."""

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.core.ids import new_id
from app.models import Blueprint, BlueprintLayer


def list_by_session(db: DbSession, sid: str) -> list[Blueprint]:
    stmt = select(Blueprint).where(Blueprint.session_id == sid).order_by(Blueprint.no)
    return list(db.scalars(stmt))


def get(db: DbSession, bp_id: str) -> Blueprint | None:
    return db.get(Blueprint, bp_id)


def layers(db: DbSession, bp_id: str) -> list[BlueprintLayer]:
    stmt = (
        select(BlueprintLayer)
        .where(BlueprintLayer.blueprint_id == bp_id)
        .order_by(BlueprintLayer.index)
    )
    return list(db.scalars(stmt))


def find_by_hash(db: DbSession, sid: str, input_hash: str) -> Blueprint | None:
    stmt = select(Blueprint).where(
        Blueprint.session_id == sid,
        Blueprint.input_hash == input_hash,
        Blueprint.preview_path.is_not(None),
    )
    return db.scalars(stmt).first()


def next_no(db: DbSession, sid: str) -> int:
    return len(list_by_session(db, sid)) + 1


def create(
    db: DbSession,
    sid: str,
    draft_id: str,
    no: int,
    target_layer: int | None,
    edit_text: str,
    input_hash: str,
) -> Blueprint:
    row = Blueprint(
        id=new_id("bp"),
        session_id=sid,
        draft_id=draft_id,
        no=no,
        target_layer=target_layer,
        edit_text=edit_text,
        input_hash=input_hash,
    )
    db.add(row)
    db.flush()
    return row


def add_layer(
    db: DbSession,
    blueprint_id: str,
    index: int,
    role: str,
    image_path: str,
    input_hash: str,
    width_mm: float | None = None,
    height_mm: float | None = None,
    pieces_json: str | None = None,
) -> BlueprintLayer:
    row = BlueprintLayer(
        id=new_id("lay"),
        blueprint_id=blueprint_id,
        index=index,
        role=role,
        image_path=image_path,
        input_hash=input_hash,
        width_mm=width_mm,
        height_mm=height_mm,
        pieces_json=pieces_json,
    )
    db.add(row)
    db.flush()
    return row


def latest(db: DbSession, sid: str) -> Blueprint | None:
    rows = list_by_session(db, sid)
    return rows[-1] if rows else None


def confirmed(db: DbSession, sid: str) -> Blueprint | None:
    for row in reversed(list_by_session(db, sid)):
        if row.confirmed_at is not None:
            return row
    return None


def finish(
    db: DbSession,
    bp: Blueprint,
    preview_path: str,
    sheet_count: int,
    spec_json: str,
) -> None:
    bp.preview_path = preview_path
    bp.sheet_count = sheet_count
    bp.spec_json = spec_json
    db.flush()
