"""관리자. 요구사항 2. 비밀번호 비교는 절대 프론트에서 하지 않는다."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session as DbSession

from app.api.deps import client_ip, get_db, require_admin
from app.schemas.admin import (
    AdminAuthRequest,
    AdminAuthResponse,
    GrantRequest,
    GrantResponse,
    ResetResponse,
)
from app.services import admin_service

router = APIRouter(prefix="/admin")


@router.post("/auth", response_model=AdminAuthResponse)
def authenticate(
    body: AdminAuthRequest,
    db: DbSession = Depends(get_db),
    ip: str = Depends(client_ip),
):
    """10분짜리 토큰. 실패 5회면 해당 IP 10분 잠금."""
    return admin_service.authenticate(db, body.password, ip)


@router.post(
    "/sessions/{sid}/grants",
    response_model=GrantResponse,
    dependencies=[Depends(require_admin)],
)
def grant_quota(
    sid: str,
    body: GrantRequest | list[GrantRequest],
    db: DbSession = Depends(get_db),
    ip: str = Depends(client_ip),
):
    """내용은 유지한 채 limit만 올린다."""
    return admin_service.grant(db, sid, body, ip)


@router.post(
    "/sessions/{sid}/reset",
    response_model=ResetResponse,
    dependencies=[Depends(require_admin)],
)
def reset_session(
    sid: str,
    db: DbSession = Depends(get_db),
    ip: str = Depends(client_ip),
):
    """전체 초기화. 사진도 이 시점에 즉시 삭제한다."""
    return admin_service.reset(db, sid, ip)
