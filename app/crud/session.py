"""session · diorama_input 테이블 접근. DB 쿼리만 두고 규칙은 services로."""

from datetime import datetime, timedelta

from sqlalchemy.orm import Session as DbSession

from app.core.config import settings
from app.core.ids import new_id
from app.models import DioramaInput
from app.models import Session as SessionModel


def create(db: DbSession) -> SessionModel:
    sess = SessionModel(
        id=new_id("sess"),
        state="created",
        draft_used=0,
        draft_limit=settings.draft_quota,
        bp_used=0,
        bp_limit=settings.blueprint_quota,
        expires_at=datetime.now() + timedelta(hours=settings.session_ttl_hours),
    )
    db.add(sess)
    # ORM 관계를 선언하지 않았으므로 부모를 먼저 INSERT한다. 커밋은 서비스에서 한다.
    db.flush()
    db.add(DioramaInput(session_id=sess.id))
    db.flush()
    return sess


def get(db: DbSession, sid: str) -> SessionModel | None:
    return db.get(SessionModel, sid)


def get_input(db: DbSession, sid: str) -> DioramaInput:
    row = db.get(DioramaInput, sid)
    if row is None:
        raise ValueError("세션 입력 데이터가 없습니다.")
    return row


def save_input(db: DbSession, sid: str, **fields) -> DioramaInput:
    row = get_input(db, sid)
    for k, v in fields.items():
        setattr(row, k, v)
    row.updated_at = datetime.now()
    db.flush()
    return row


def set_program(db: DbSession, sess: SessionModel, program: str) -> None:
    sess.program = program
    if sess.state == "created":
        sess.state = "drafting"
    db.flush()


def acknowledge(db: DbSession, sess: SessionModel, key: str) -> None:
    if key == "intro":
        sess.ack_intro = True
    else:
        sess.ack_before_bp = True
    db.flush()


def add_quota(db: DbSession, sess: SessionModel, kind: str, amount: int) -> None:
    if kind == "draft":
        sess.draft_limit += amount
    else:
        sess.bp_limit += amount
    db.flush()


def has_quota(sess: SessionModel, kind: str) -> bool:
    if kind == "draft":
        return sess.draft_used < sess.draft_limit
    return sess.bp_used < sess.bp_limit
