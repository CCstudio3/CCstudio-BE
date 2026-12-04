"""시안 → 설계도 → 최종본. 생성 계열은 전부 202 + jobId."""

from fastapi import APIRouter, Depends, Header
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session as DbSession

from app.api.deps import get_db, get_session
from app.models import Session as SessionModel
from app.schemas.diorama import (
    BlueprintConfirmRequest,
    BlueprintConfirmResponse,
    BlueprintCreateRequest,
    BlueprintCreateResponse,
    BlueprintResult,
    DraftCreateRequest,
    DraftCreateResponse,
    FinalMeta,
)
from app.schemas.session import DraftItem
from app.services import blueprint_service, draft_service, final_service

router = APIRouter(prefix="/sessions/{sid}/diorama")


@router.post("/drafts", response_model=DraftCreateResponse, status_code=202)
def create_draft(
    sid: str,
    body: DraftCreateRequest = DraftCreateRequest(),
    db: DbSession = Depends(get_db),
    sess: SessionModel = Depends(get_session),
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
):
    """요구사항 10, 12, 13. 같은 Idempotency-Key는 10분간 첫 응답을 돌려준다."""
    return draft_service.request_draft(db, sess, body, idempotency_key)


@router.get("/drafts", response_model=list[DraftItem])
def list_drafts(
    sid: str,
    db: DbSession = Depends(get_db),
    sess: SessionModel = Depends(get_session),
):
    """요구사항 5. 좌측 캐러셀."""
    return draft_service.list_drafts(db, sess)


@router.post("/drafts/{draft_id}/select", status_code=204)
def select_draft(
    sid: str,
    draft_id: str,
    db: DbSession = Depends(get_db),
    sess: SessionModel = Depends(get_session),
):
    """요구사항 15."""
    draft_service.select_draft(db, sess, draft_id)


@router.post("/blueprints", response_model=BlueprintCreateResponse, status_code=202)
def create_blueprint(
    sid: str,
    body: BlueprintCreateRequest,
    db: DbSession = Depends(get_db),
    sess: SessionModel = Depends(get_session),
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
):
    """요구사항 15, 16."""
    return blueprint_service.request_blueprint(db, sess, body, idempotency_key)


@router.get("/blueprints", response_model=list[BlueprintResult])
def list_blueprints(
    sid: str,
    db: DbSession = Depends(get_db),
    sess: SessionModel = Depends(get_session),
):
    return blueprint_service.list_blueprints(db, sess)


@router.post(
    "/blueprints/{bp_id}/confirm", response_model=BlueprintConfirmResponse, status_code=202
)
def confirm_blueprint(
    sid: str,
    bp_id: str,
    body: BlueprintConfirmRequest,
    db: DbSession = Depends(get_db),
    sess: SessionModel = Depends(get_session),
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
):
    """요구사항 17, 18. 이후 state=finalizing, 되돌리기 없음."""
    return final_service.confirm(db, sess, bp_id, idempotency_key, confirmed=body.confirmed)


@router.get("/final", response_model=FinalMeta)
def get_final(
    sid: str,
    db: DbSession = Depends(get_db),
    sess: SessionModel = Depends(get_session),
):
    """요구사항 18. savedPath로 '출력존 PC에 저장됐다'를 안내한다."""
    return final_service.get_final(db, sess)


@router.get("/final/download", response_class=FileResponse)
def download_final(
    sid: str,
    db: DbSession = Depends(get_db),
    sess: SessionModel = Depends(get_session),
):
    """application/pdf, attachment. 파일명에 세션 ID와 날짜가 들어 있어
    출력존 직원이 어느 손님 것인지 바로 구분한다."""
    path = final_service.final_pdf_path(db, sess)
    return FileResponse(path, media_type="application/pdf", filename=path.name)
