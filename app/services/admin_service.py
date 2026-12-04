"""관리자 인증·기회 추가·전체 초기화. 요구사항 2.

세 호출 모두 admin_audit에 시각·IP·작업종류·대상 세션을 남긴다. 나중에
"기회를 몇 번이나 더 줬는가"를 세면 월별 원가 검증에 그대로 쓰인다.
"""

from datetime import datetime

from sqlalchemy.orm import Session as DbSession

from app.core.db import transaction
from app.core.errors import AdminUnauthorized, InvalidInput, SessionNotFound
from app.core.files import remove_session_storage, unlink_output
from app.core.security import (
    clear_failures,
    is_locked_out,
    issue_admin_token,
    record_failure,
    verify_admin_password,
)
from app.core.session_lock import session_lock
from app.crud import asset as asset_crud
from app.crud import audit as audit_crud
from app.crud import session as session_crud
from app.models import Blueprint, BlueprintLayer, Draft, Job
from app.schemas.admin import AdminAuthResponse, GrantRequest, GrantResponse, ResetResponse
from app.schemas.session import Quota, Quotas

KINDS = {"draft", "blueprint"}
MAX_GRANT = 10


def authenticate(db: DbSession, password: str, ip: str) -> AdminAuthResponse:
    """10분짜리 토큰. 실패 5회면 해당 IP를 10분간 잠근다."""
    if is_locked_out(ip):
        with transaction(db):
            audit_crud.log(db, ip, "auth_locked")
        raise AdminUnauthorized("시도가 너무 많습니다. 10분 뒤에 다시 시도해주세요.")

    if not verify_admin_password(password):
        record_failure(ip)
        with transaction(db):
            audit_crud.log(db, ip, "auth_failed")
        raise AdminUnauthorized

    clear_failures(ip)
    token, ttl = issue_admin_token()
    with transaction(db):
        audit_crud.log(db, ip, "auth_ok")
    return AdminAuthResponse(admin_token=token, expires_in=ttl)


def _quotas(sess) -> Quotas:
    return Quotas(
        draft=Quota(used=sess.draft_used, limit=sess.draft_limit),
        blueprint=Quota(used=sess.bp_used, limit=sess.bp_limit),
    )


def grant(
    db: DbSession, session_id: str, body: GrantRequest | list[GrantRequest], ip: str
) -> GrantResponse:
    """limit만 올린다. 입력 내용은 건드리지 않아 '내용을 유지한 채 기회 추가'가 된다."""
    grants = body if isinstance(body, list) else [body]
    if not grants or len(grants) > 2 or len({item.kind for item in grants}) != len(grants):
        raise InvalidInput("종류별로 한 번씩, 최대 두 종류의 기회를 추가할 수 있습니다.")
    for item in grants:
        if item.kind not in KINDS:
            raise InvalidInput("kind는 draft 또는 blueprint입니다.", kind=item.kind)
        if not 1 <= item.amount <= MAX_GRANT:
            raise InvalidInput(f"한 번에 1~{MAX_GRANT}회까지만 줄 수 있습니다.", amount=item.amount)
    with session_lock(session_id), transaction(db):
        db.expire_all()
        sess = session_crud.get(db, session_id)
        if sess is None or sess.state == "expired" or sess.expires_at <= datetime.now():
            raise SessionNotFound
        for item in grants:
            session_crud.add_quota(db, sess, item.kind, item.amount)
            audit_crud.log(db, ip, f"grant_{item.kind}_{item.amount}", session_id)
        return GrantResponse(quotas=_quotas(sess))


def reset(db: DbSession, session_id: str, ip: str) -> ResetResponse:
    """전체 초기화. 다음 손님을 받기 전에 누르는 버튼이므로 사진도 지금 즉시 지운다.

    24시간 TTL 배치를 기다리지 않는다.
    """
    with session_lock(session_id):
        db.expire_all()
        sess = session_crud.get(db, session_id)
        if sess is None:
            raise SessionNotFound
        sess.state, sess.expires_at, sess.active_job_id = "expired", datetime.now(), None
        for job in db.query(Job).filter(Job.session_id == session_id).all():
            if job.status in {"queued", "running"}:
                job.status, job.error_code = "cancelled", "JOB_CANCELLED"
            job.result_json = None
        # 파일 삭제가 실패해도 이전 세션과 워커를 먼저 무효화한다.
        db.commit()

        remove_session_storage(session_id)
        blueprints = db.query(Blueprint).filter(Blueprint.session_id == session_id).all()
        for bp in blueprints:
            unlink_output(bp.pdf_path)
            for layer in db.query(BlueprintLayer).filter(BlueprintLayer.blueprint_id == bp.id):
                db.delete(layer)
            db.flush()
            db.delete(bp)
        db.flush()
        for draft in db.query(Draft).filter(Draft.session_id == session_id):
            db.delete(draft)
        for asset in asset_crud.list_by_session(db, session_id):
            asset.deleted_at = datetime.now()
        row = session_crud.get_input(db, session_id)
        row.reference_asset_id, row.art_style = None, None
        row.decoration, row.extra_request = "", ""
        fresh = session_crud.create(db)
        audit_crud.log(db, ip, "reset", session_id)
        db.commit()
        return ResetResponse(session_id=fresh.id)
