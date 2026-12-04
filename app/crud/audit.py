"""admin_audit 테이블. 관리자 호출 세 개가 전부 여기를 지난다."""

from sqlalchemy.orm import Session as DbSession

from app.models import AdminAudit


def log(db: DbSession, ip: str, action: str, session_id: str | None = None) -> None:
    db.add(AdminAudit(ip=ip, action=action, session_id=session_id))
    db.flush()
