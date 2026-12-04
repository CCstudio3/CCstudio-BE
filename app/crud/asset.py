"""asset 테이블 접근."""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.models import Asset


def create(db: DbSession, asset_id: str, sid: str, path: str, width: int, height: int) -> Asset:
    row = Asset(id=asset_id, session_id=sid, path=path, width=width, height=height)
    db.add(row)
    db.flush()
    return row


def get(db: DbSession, asset_id: str) -> Asset | None:
    return db.get(Asset, asset_id)


def list_by_session(db: DbSession, sid: str) -> list[Asset]:
    stmt = select(Asset).where(Asset.session_id == sid, Asset.deleted_at.is_(None))
    return list(db.scalars(stmt))


def soft_delete(db: DbSession, row: Asset) -> None:
    row.deleted_at = datetime.now()
    db.flush()
