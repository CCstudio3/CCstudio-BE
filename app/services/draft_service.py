"""임시 최종본(시안) 생성. 요구사항 10·12·13.

규칙이 사는 곳이다. 라우터는 이 함수만 부른다.

  1. 확정 이후면 SESSION_LOCKED
  2. 진행 중 job이 있으면 JOB_IN_PROGRESS
  3. inputHash가 같으면 AI를 부르지 않고 기존 시안을 돌려주며 기회도 안 깎는다
  4. 기회가 없으면 QUOTA_EXCEEDED
  5. 그 외에는 job을 만들어 큐에 넣고 202
  6. 실패로 끝나면 used를 되돌린다

순서가 중요하다. 중복 검사를 기회 검사보다 먼저 해야, 기회를 다 쓴 손님이
같은 입력으로 다시 눌렀을 때 에러가 아니라 기존 시안을 받는다.
"""

import logging

from sqlalchemy.orm import Session as DbSession

from app.core.db import transaction, transactional
from app.core.errors import (
    InvalidInput,
    JobInProgress,
    QuotaExceeded,
    SessionLocked,
    SessionNotFound,
)
from app.core.files import unlink_storage
from app.core.idempotency import recall, remember
from app.core.queue import enqueue
from app.core.security import sign_url
from app.core.session_lock import session_mutation
from app.crud import draft as draft_crud
from app.crud import job as job_crud
from app.crud import session as session_crud
from app.models import Session as SessionModel
from app.schemas.diorama import DraftCreateRequest, DraftCreateResponse
from app.schemas.session import DioramaInputSchema, DraftItem, Quota
from app.services import job_service, moderation, pipeline, prompt, translate

log = logging.getLogger(__name__)

KIND = "draft"
LOCKED_STATES = {"finalizing", "done"}


def _item(row) -> DraftItem:
    return DraftItem(
        draft_id=row.id,
        no=row.no,
        signed_url=sign_url(row.image_path) if row.image_path else "",
        thumb_url=sign_url(row.thumb_path) if row.thumb_path else None,
        selected=row.selected,
        art_style=row.art_style,
        orientation=row.orientation,
    )


def _quota(sess: SessionModel) -> Quota:
    return Quota(used=sess.draft_used, limit=sess.draft_limit)


def _input_snapshot(row) -> dict:
    return {
        "referenceAssetId": row.reference_asset_id,
        "artStyle": row.art_style,
        "decoration": row.decoration,
        "layerCount": row.layer_count,
        "orientation": row.orientation,
    }


def _edit_source(db, sess, row, body):
    if body.base_draft_id and not (body.include_extra_request and row.extra_request.strip()):
        raise InvalidInput("수정할 내용을 추가 요청에 입력해주세요.", field="extraRequest")
    if not body.include_extra_request or not row.extra_request.strip():
        return None
    source = (
        draft_crud.get(db, body.base_draft_id)
        if body.base_draft_id
        else draft_crud.get_selected(db, sess.id)
    )
    if source is None or source.session_id != sess.id:
        if body.base_draft_id:
            raise InvalidInput("수정할 시안을 찾을 수 없습니다.", field="baseDraftId")
        return None
    context = pipeline.loads(source.context_json)
    if context:
        compatible = context.get("input") == _input_snapshot(row)
    else:
        # Legacy images still carry visible accepted edits. Do not silently restart
        # merely because their old text history was not recorded.
        compatible = source.orientation == row.orientation and (
            source.art_style is None or source.art_style == row.art_style
        )
    if not compatible:
        if body.base_draft_id:
            raise InvalidInput("사진·그림체·방향·꾸미기·레이어 수가 다른 시안은 새로 생성해주세요.")
        return None
    if not source.image_path or not pipeline.storage_path(source.image_path).is_file():
        raise InvalidInput("수정할 시안 이미지가 없습니다. 시안을 다시 생성해주세요.")
    return source


@session_mutation
def request_draft(
    db: DbSession,
    sess: SessionModel,
    body: DraftCreateRequest,
    idempotency_key: str | None = None,
) -> DraftCreateResponse:
    # 네트워크가 끊겨 클라이언트가 재시도한 경우. 첫 응답을 그대로 돌려준다.
    cached = recall(f"draft:{sess.id}", idempotency_key)
    if cached is not None:
        return cached

    with transaction(db):
        response = _prepare_draft(db, sess, body)
    if response.job_id:
        try:
            enqueue(response.job_id, run_draft_job)
        except Exception as exc:
            job_service.fail(db, response.job_id, exc)
            raise
    return remember(f"draft:{sess.id}", idempotency_key, response)


def _prepare_draft(db: DbSession, sess: SessionModel, body: DraftCreateRequest):

    if sess.state in LOCKED_STATES:
        raise SessionLocked
    if sess.active_job_id:
        raise JobInProgress
    if sess.program != "paper-diorama" or not sess.ack_intro:
        raise InvalidInput("프로그램을 선택하고 시작 안내를 확인해주세요.")

    row = session_crud.get_input(db, sess.id)
    inline = body.model_dump(exclude_unset=True, exclude={"include_extra_request", "base_draft_id"})
    if inline:
        from app.services import session_service

        merged = DioramaInputSchema.model_validate(row).model_dump() | inline
        session_service.save_input(db, sess, DioramaInputSchema(**merged))
        row = session_crud.get_input(db, sess.id)
    if not row.art_style:
        raise InvalidInput("그림체를 먼저 골라주세요.", field="artStyle")

    moderation.check_text(row.decoration)
    if body.include_extra_request:
        moderation.check_text(row.extra_request)

    source = _edit_source(db, sess, row, body)
    context = pipeline.loads(source.context_json) if source else {}
    previous_edits = context.get("edits", [])
    if source and previous_edits and previous_edits[-1] == row.extra_request:
        draft_crud.set_selected(db, sess.id, source.id)
        return DraftCreateResponse(
            job_id=None, draft_no=source.no, reused=True, quota=_quota(sess), draft=_item(source)
        )
    edits = previous_edits + (
        [row.extra_request] if body.include_extra_request and row.extra_request else []
    )
    digest = prompt.draft_hash(
        reference_asset_id=row.reference_asset_id,
        art_style=row.art_style,
        decoration=row.decoration,
        extra_request=row.extra_request,
        layer_count=row.layer_count,
        include_extra_request=body.include_extra_request,
        orientation=row.orientation,
        source_draft_id=source.id if source else None,
        edit_history=pipeline.dumps(edits) if source else "",
    )

    existing = draft_crud.find_by_hash(db, sess.id, digest)
    if existing is not None:
        sess.state = "drafting"
        if source:
            draft_crud.set_selected(db, sess.id, existing.id)
        log.info("draft reused for session %s", sess.id)
        return DraftCreateResponse(
            job_id=None,
            draft_no=existing.no,
            reused=True,
            quota=_quota(sess),
            draft=_item(existing),
        )

    if not session_crud.has_quota(sess, KIND):
        raise QuotaExceeded(
            "임시 최종본 생성 기회를 모두 사용했습니다.",
            kind=KIND,
            used=sess.draft_used,
            limit=sess.draft_limit,
        )

    if row.reference_asset_id:
        from app.services.asset_service import require_owned_asset

        require_owned_asset(db, sess, row.reference_asset_id)
    job = job_service.reserve(
        db,
        sess,
        KIND,
        {
            "includeExtraRequest": body.include_extra_request,
            "inputHash": digest,
            "baseDraftId": source.id if source else None,
            "baseArtStyle": source.art_style if source else row.art_style,
            "context": {"input": _input_snapshot(row), "edits": edits},
            "input": {
                "referenceAssetId": row.reference_asset_id,
                "artStyle": row.art_style,
                "decoration": row.decoration,
                "extraRequest": row.extra_request,
                "layerCount": row.layer_count,
                "orientation": row.orientation,
            },
        },
    )
    return DraftCreateResponse(
        job_id=job.id,
        draft_no=draft_crud.next_no(db, sess.id),
        reused=False,
        quota=_quota(sess),
    )


def list_drafts(db: DbSession, sess: SessionModel) -> list[DraftItem]:
    """좌측 캐러셀용. 생성 순서대로, 선택 표시까지."""
    return [_item(d) for d in draft_crud.list_by_session(db, sess.id)]


@session_mutation
@transactional
def select_draft(db: DbSession, sess: SessionModel, draft_id: str) -> None:
    """설계도의 기준이 될 시안을 고정한다. 이전 선택은 자동 해제된다."""
    if sess.state in LOCKED_STATES:
        raise SessionLocked
    row = draft_crud.get(db, draft_id)
    if row is None or row.session_id != sess.id:
        raise SessionNotFound("시안을 찾을 수 없습니다.")
    draft_crud.set_selected(db, sess.id, draft_id)


def run_draft_job(job_id: str) -> None:
    """워커가 호출. 번역 → 프롬프트 조립 → 이미지 생성 → 썸네일 → job.result."""
    from app.services import openai_client

    with job_service.worker(job_id) as db:
        with job_service.step(db, job_id):
            hint = job_crud.result_hint(db, job_id)
            row = hint["input"]
            job_crud.set_progress(db, job_id, 10)
        include_extra = bool(hint.get("includeExtraRequest"))
        digest = hint.get("inputHash", "")
        decoration_en = translate.to_english(row["decoration"])
        extra_en = translate.to_english(row["extraRequest"]) if include_extra else ""
        text = prompt.build_draft_prompt(
            art_style=(hint.get("baseArtStyle") or "")
            if hint.get("baseDraftId")
            else row["artStyle"],
            decoration_en=decoration_en,
            extra_request_en=extra_en,
            layer_count=row["layerCount"],
            orientation=row.get("orientation", "landscape"),
            previous_requests=[
                translate.to_english(note) for note in hint.get("context", {}).get("edits", [])[:-1]
            ]
            if hint.get("baseDraftId")
            else [],
            revision=bool(hint.get("baseDraftId")),
        )

        reference = None
        with job_service.step(db, job_id) as (_, sess):
            if hint.get("baseDraftId"):
                source = draft_crud.get(db, hint["baseDraftId"])
                if source is None or source.session_id != sess.id or not source.image_path:
                    raise InvalidInput("수정할 시안을 찾을 수 없습니다.")
                reference = str(pipeline.storage_path(source.image_path))
            elif row["referenceAssetId"]:
                from app.services.asset_service import require_owned_asset

                asset = require_owned_asset(db, sess, row["referenceAssetId"])
                reference = str(pipeline.storage_path(asset.path))
            job_crud.set_progress(db, job_id, 30)

        orientation = row.get("orientation", "landscape")
        png = openai_client.generate_draft(text, reference, orientation=orientation)
        with job_service.step(db, job_id) as (_, sess):
            job_crud.set_progress(db, job_id, 80)
            no = draft_crud.next_no(db, sess.id)
            image_rel, thumb_rel = (
                f"{sess.id}/drafts/{no:02d}.png",
                f"{sess.id}/drafts/{no:02d}_thumb.png",
            )
            job_service.on_failure(db, lambda: unlink_storage(image_rel))
            job_service.on_failure(db, lambda: unlink_storage(thumb_rel))
            image_rel = pipeline.save_png(png, f"{sess.id}/drafts/{no:02d}.png")
            thumb_rel = pipeline.save_thumb(image_rel, f"{sess.id}/drafts/{no:02d}_thumb.png")
            draft = draft_crud.create(
                db,
                sess.id,
                no,
                digest,
                image_rel,
                thumb_rel,
                orientation=orientation,
                art_style=hint.get("baseArtStyle") if hint.get("baseDraftId") else row["artStyle"],
                context_json=pipeline.dumps(hint.get("context", {})),
            )
            if no == 1 or hint.get("baseDraftId"):
                draft_crud.set_selected(db, sess.id, draft.id)
            job_crud.set_succeeded(
                db,
                job_id,
                {
                    "draftId": draft.id,
                    "no": draft.no,
                    "signedUrl": sign_url(image_rel),
                    "thumbUrl": sign_url(thumb_rel),
                    "createdAt": draft.created_at.astimezone().isoformat(),
                    "orientation": orientation,
                    "artStyle": draft.art_style,
                },
            )
