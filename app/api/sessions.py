"""세션·입력 상태. 라우터에는 비즈니스 로직 0줄."""

from fastapi import APIRouter, Depends, File, UploadFile, status
from sqlalchemy.orm import Session as DbSession

from app.api.deps import get_db, get_session
from app.models import Session as SessionModel
from app.schemas.session import (
    AcknowledgementRequest,
    AssetUploadResponse,
    DioramaInputSchema,
    OrientationRequest,
    ProgramSelectRequest,
    SessionCreateResponse,
    SessionState,
)
from app.services import asset_service, session_service

router = APIRouter(prefix="/sessions")


@router.post("", response_model=SessionCreateResponse, status_code=201)
def create_session(db: DbSession = Depends(get_db)):
    """요구사항 2, 3."""
    return session_service.create_session(db)


@router.get("/{sid}", response_model=SessionState)
def get_session_state(
    sid: str,
    db: DbSession = Depends(get_db),
    sess: SessionModel = Depends(get_session),
):
    """요구사항 4. 화면 복원은 이 호출 하나로 끝난다."""
    return session_service.get_state(db, sess)


@router.post("/{sid}/program", status_code=204)
def select_program(
    sid: str,
    body: ProgramSelectRequest,
    db: DbSession = Depends(get_db),
    sess: SessionModel = Depends(get_session),
):
    """요구사항 1. 디오라마 외 3개는 501."""
    session_service.select_program(db, sess, body.program)


@router.post("/{sid}/acknowledgements", status_code=204)
def acknowledge(
    sid: str,
    body: AcknowledgementRequest,
    db: DbSession = Depends(get_db),
    sess: SessionModel = Depends(get_session),
):
    """요구사항 3, 15."""
    session_service.acknowledge(db, sess, body.key)


@router.post("/{sid}/assets", response_model=AssetUploadResponse, status_code=201)
def upload_asset(
    sid: str,
    file: UploadFile = File(...),
    db: DbSession = Depends(get_db),
    sess: SessionModel = Depends(get_session),
):
    """요구사항 7. JPG·PNG, 20MB, 장변 2048px."""
    return asset_service.upload(db, sess, file)


@router.delete("/{sid}/assets/{asset_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_asset(
    sid: str,
    asset_id: str,
    db: DbSession = Depends(get_db),
    sess: SessionModel = Depends(get_session),
):
    asset_service.delete(db, sess, asset_id)


@router.put("/{sid}/diorama/input", status_code=204)
def save_input(
    sid: str,
    body: DioramaInputSchema,
    db: DbSession = Depends(get_db),
    sess: SessionModel = Depends(get_session),
):
    """요구사항 6, 8, 9, 11, 14. 프론트는 디바운스 500ms로 호출."""
    session_service.save_input(db, sess, body)


@router.patch("/{sid}/diorama/orientation", response_model=OrientationRequest)
def select_orientation(
    sid: str,
    body: OrientationRequest,
    db: DbSession = Depends(get_db),
    sess: SessionModel = Depends(get_session),
):
    """다음 시안의 가로형·세로형을 선택한다. 사진과 기존 시안은 회전하지 않는다."""
    session_service.set_orientation(db, sess, body.orientation)
    return body
