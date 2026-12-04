"""Depends 모음. Spring의 @Autowired 자리."""

from datetime import datetime

from fastapi import Depends, Header, Request
from sqlalchemy.orm import Session as DbSession

from app.core.db import get_db
from app.core.errors import AdminUnauthorized, SessionNotFound
from app.core.security import verify_admin_token
from app.crud import session as session_crud
from app.models import Session as SessionModel

__all__ = ["get_db", "get_session", "require_admin", "client_ip"]


def get_session(
    request: Request,
    x_session_id: str | None = Header(None, alias="X-Session-Id"),
    db: DbSession = Depends(get_db),
) -> SessionModel:
    """쿠키가 아니라 헤더로 받는다. 새로고침·새 창에서도 같은 세션을 이어받기 위해서.

    경로의 {sid}와 헤더가 어긋나면 없는 세션으로 본다. 태블릿 두 대가 섞이는 사고를 막는다.
    """
    if not x_session_id:
        raise SessionNotFound("X-Session-Id 헤더가 없습니다.")

    sid = request.path_params.get("sid")
    if sid is not None and sid != x_session_id:
        raise SessionNotFound

    sess = session_crud.get(db, x_session_id)
    if sess is None:
        raise SessionNotFound
    if sess.state == "expired" or (
        sess.expires_at is not None and sess.expires_at < datetime.now()
    ):
        raise SessionNotFound("세션이 만료되었습니다.")
    return sess


def require_admin(
    authorization: str | None = Header(None, alias="Authorization"),
) -> None:
    """Authorization: Bearer adm_..."""
    if not authorization:
        raise AdminUnauthorized
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not verify_admin_token(token):
        raise AdminUnauthorized


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"
