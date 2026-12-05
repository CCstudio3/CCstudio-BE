"""draft 테이블 접근."""

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.core.ids import new_id
from app.models import Draft


def list_by_session(db: DbSession, sid: str) -> list[Draft]:
    stmt = select(Draft).where(Draft.session_id == sid).order_by(Draft.no)
    return list(db.scalars(stmt))


def get(db: DbSession, draft_id: str) -> Draft | None:
    return db.get(Draft, draft_id)


def find_by_hash(db: DbSession, sid: str, input_hash: str) -> Draft | None:
    stmt = select(Draft).where(Draft.session_id == sid, Draft.input_hash == input_hash)
    return db.scalars(stmt).first()


def get_selected(db: DbSession, sid: str) -> Draft | None:
    stmt = select(Draft).where(Draft.session_id == sid, Draft.selected.is_(True))
    return db.scalars(stmt).first()


def next_no(db: DbSession, sid: str) -> int:
    return len(list_by_session(db, sid)) + 1


def set_selected(db: DbSession, sid: str, draft_id: str) -> None:
    for d in list_by_session(db, sid):
        d.selected = d.id == draft_id
    db.flush()


def create(
    db: DbSession,
    sid: str,
    no: int,
    input_hash: str,
    image_path: str,
    thumb_path: str,
    orientation: str = "landscape",
    art_style: str | None = None,
    context_json: str | None = None,
) -> Draft:
    row = Draft(
        id=new_id("drf"),
        session_id=sid,
        no=no,
        input_hash=input_hash,
        image_path=image_path,
        thumb_path=thumb_path,
        art_style=art_style,
        context_json=context_json,
        orientation=orientation,
    )
    db.add(row)
    db.flush()
    return row
