"""세션 생성·복원·프로그램 선택·팝업 확인·입력 저장."""

from sqlalchemy.orm import Session as DbSession

from app.core.db import transactional
from app.core.errors import InvalidInput, ProgramNotAvailable, SessionLocked, SessionNotFound
from app.core.security import sign_url
from app.core.session_lock import session_mutation
from app.crud import blueprint as blueprint_crud
from app.crud import draft as draft_crud
from app.crud import session as session_crud
from app.models import Session as SessionModel
from app.schemas.session import (
    Acknowledged,
    AssetUploadResponse,
    BlueprintItem,
    DioramaInputSchema,
    DraftItem,
    Quota,
    Quotas,
    SessionCreateResponse,
    SessionState,
)
from app.services import catalog_service, pipeline

LOCKED_STATES = {"finalizing", "done"}


def _quotas(sess: SessionModel) -> Quotas:
    return Quotas(
        draft=Quota(used=sess.draft_used, limit=sess.draft_limit),
        blueprint=Quota(used=sess.bp_used, limit=sess.bp_limit),
    )


def _acknowledged(sess: SessionModel) -> Acknowledged:
    return Acknowledged(intro=sess.ack_intro, before_blueprint=sess.ack_before_bp)


@transactional
def create_session(db: DbSession) -> SessionCreateResponse:
    sess = session_crud.create(db)
    return SessionCreateResponse(
        session_id=sess.id,
        expires_at=sess.expires_at.astimezone(),
        quotas=_quotas(sess),
        acknowledged=_acknowledged(sess),
    )


def get_state(db: DbSession, sess: SessionModel) -> SessionState:
    """로고 클릭 후 복귀 시 이 한 번으로 화면 전체를 복원한다(요구사항 4)."""
    row = session_crud.get_input(db, sess.id)
    reference = None
    if row.reference_asset_id:
        from app.services.asset_service import require_owned_asset

        try:
            asset = require_owned_asset(db, sess, row.reference_asset_id)
        except SessionNotFound:
            pass
        else:
            reference = AssetUploadResponse(
                asset_id=asset.id,
                signed_url=sign_url(asset.path),
                width=asset.width,
                height=asset.height,
            )
    drafts = [
        DraftItem(
            draft_id=d.id,
            no=d.no,
            signed_url=sign_url(d.image_path) if d.image_path else "",
            thumb_url=sign_url(d.thumb_path) if d.thumb_path else None,
            selected=d.selected,
            orientation=d.orientation,
            art_style=d.art_style,
        )
        for d in draft_crud.list_by_session(db, sess.id)
    ]
    blueprints = [
        BlueprintItem(
            blueprint_id=b.id,
            draft_id=b.draft_id,
            no=b.no,
            preview_url=sign_url(pipeline.blueprint_preview_path(db, b)),
            sheet_count=b.sheet_count,
        )
        for b in blueprint_crud.list_by_session(db, sess.id)
        if b.preview_path
    ]
    return SessionState(
        session_id=sess.id,
        program=sess.program,
        state=sess.state,
        quotas=_quotas(sess),
        acknowledged=_acknowledged(sess),
        input=DioramaInputSchema(
            reference_asset_id=row.reference_asset_id,
            art_style=row.art_style,
            decoration=row.decoration,
            extra_request=row.extra_request,
            layer_count=row.layer_count,
            orientation=row.orientation,
        ),
        reference_asset=reference,
        drafts=drafts,
        blueprints=blueprints,
        active_job_id=sess.active_job_id,
    )


@session_mutation
@transactional
def select_program(db: DbSession, sess: SessionModel, program: str) -> None:
    if sess.state in LOCKED_STATES:
        raise SessionLocked
    if program not in catalog_service.known_programs():
        raise InvalidInput("알 수 없는 프로그램입니다.", program=program)
    if program not in catalog_service.available_programs():
        raise ProgramNotAvailable(program=program)
    session_crud.set_program(db, sess, program)


@session_mutation
@transactional
def acknowledge(db: DbSession, sess: SessionModel, key: str) -> None:
    if key not in {"intro", "beforeBlueprint"}:
        raise InvalidInput("알 수 없는 팝업 키입니다.", key=key)
    session_crud.acknowledge(db, sess, key)


@session_mutation
@transactional
def save_input(db: DbSession, sess: SessionModel, body: DioramaInputSchema) -> None:
    """오른쪽 패널 전체를 덮어쓴다. 확정 이후면 SESSION_LOCKED."""
    if sess.state in LOCKED_STATES:
        raise SessionLocked

    if body.reference_asset_id:
        from app.services.asset_service import require_owned_asset

        require_owned_asset(db, sess, body.reference_asset_id)

    if body.art_style is not None and body.art_style not in catalog_service.art_style_keys():
        raise InvalidInput("알 수 없는 그림체입니다.", artStyle=body.art_style)
    if body.layer_count not in catalog_service.diorama_options().layer_counts:
        raise InvalidInput("레이어 수는 3·4·5 중 하나입니다.", layerCount=body.layer_count)

    session_crud.save_input(
        db,
        sess.id,
        reference_asset_id=body.reference_asset_id,
        art_style=body.art_style,
        decoration=body.decoration,
        extra_request=body.extra_request,
        layer_count=body.layer_count,
        orientation=(
            body.orientation
            if "orientation" in body.model_fields_set
            else session_crud.get_input(db, sess.id).orientation
        ),
    )


@session_mutation
@transactional
def set_orientation(db: DbSession, sess: SessionModel, orientation: str) -> None:
    if sess.state in LOCKED_STATES:
        raise SessionLocked
    if orientation not in {"landscape", "portrait"}:
        raise InvalidInput("방향은 landscape 또는 portrait입니다.")
    session_crud.save_input(db, sess.id, orientation=orientation)
