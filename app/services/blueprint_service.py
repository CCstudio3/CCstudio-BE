"""설계도 생성. 요구사항 15·16.

AI가 사는 단계는 전부 여기다. 확정(final) 단계에는 AI가 없다.

run_blueprint_job 순서와 progress:
     0  시작
    15  레이어 분리 시작      split_layer x N          (AI, 제일 긴 구간)
    55  레이어 분리 완료
    70  구성품 측정 완료      papercraft.measure       (코드)
    80  실측 보정             papercraft.measure       (코드)
    90  지지대·장수 가계산    papercraft.layout        (코드)
   100  미리보기 합성 완료

targetLayer가 숫자면 그 레이어 1장만 다시 뽑고 나머지는 기준 blueprint의
blueprint_layer 행을 그대로 재사용한다. sourceBlueprintId가 없으면 기존처럼
현재 시안·레이어 수에 맞는 최신 설계도를 사용한다.
"""

import logging
import shutil

from sqlalchemy.orm import Session as DbSession

from app.core.db import transaction
from app.core.errors import (
    InvalidInput,
    JobInProgress,
    QuotaExceeded,
    SessionLocked,
)
from app.core.files import remove_blueprint_storage
from app.core.idempotency import recall, remember
from app.core.queue import enqueue
from app.core.security import sign_url
from app.core.session_lock import session_mutation
from app.crud import blueprint as blueprint_crud
from app.crud import draft as draft_crud
from app.crud import job as job_crud
from app.crud import session as session_crud
from app.models import Session as SessionModel
from app.papercraft import validate
from app.papercraft.constants import PANEL_SIZE_POLICY, PRINT_LAYOUT_POLICY
from app.papercraft.layout import LayoutError, plan
from app.papercraft.support import needs_support
from app.schemas.diorama import (
    BlueprintCreateRequest,
    BlueprintCreateResponse,
    BlueprintResult,
    LayerSpec,
)
from app.schemas.session import Quota
from app.services import job_service, moderation, pipeline, prompt
from app.services.reference_size import REFERENCE_MASK_MIN_MM, scale_pieces
from app.services.scene_plan import PLAN_POLICY, ObservedObject, ScenePlan

log = logging.getLogger(__name__)

# 규격 검사에 걸리면 한 번만 다시 뽑는다. 이미지 호출 한 번이 그대로 돈이다.
VALIDATION_ATTEMPTS = 2

KIND = "blueprint"
LOCKED_STATES = {"finalizing", "done"}


@session_mutation
def request_blueprint(
    db: DbSession,
    sess: SessionModel,
    body: BlueprintCreateRequest,
    idempotency_key: str | None = None,
) -> BlueprintCreateResponse:
    cached = recall(f"blueprint:{sess.id}", idempotency_key)
    if cached is not None:
        return cached

    with transaction(db):
        response = _prepare_blueprint(db, sess, body)
    if response.job_id:
        try:
            enqueue(response.job_id, run_blueprint_job)
        except Exception as exc:
            job_service.fail(db, response.job_id, exc)
            raise
    return remember(f"blueprint:{sess.id}", idempotency_key, response)


def _prepare_blueprint(db: DbSession, sess: SessionModel, body: BlueprintCreateRequest):

    if sess.state in LOCKED_STATES:
        raise SessionLocked
    if sess.active_job_id:
        raise JobInProgress
    if not (sess.ack_before_bp or body.acknowledged):
        raise InvalidInput("설계도 생성 안내를 먼저 확인해주세요.", field="acknowledged")
    if body.acknowledged:
        sess.ack_before_bp = True

    explicit_source = body.source_blueprint_id is not None
    source = None
    if explicit_source:
        if body.target_layer is None:
            raise InvalidInput("기준 설계도는 부분 수정 시 지정해주세요.", field="targetLayer")
        source = blueprint_crud.get(db, body.source_blueprint_id)
        if source is None or source.session_id != sess.id:
            raise InvalidInput("유효한 기준 설계도를 지정해주세요.", field="sourceBlueprintId")
        selected = draft_crud.get(db, source.draft_id)
        source_layers = blueprint_crud.layers(db, source.id)
        layer_count = sum(layer.role != "base" for layer in source_layers)
        try:
            spec = pipeline.loads(source.spec_json)
            ScenePlan.model_validate(spec.get("scenePlan")).validate_layers(layer_count)
            valid_source = (
                selected is not None
                and selected.session_id == sess.id
                and layer_count in (3, 4, 5)
                and spec.get("panelSizePolicy") == PANEL_SIZE_POLICY
                and pipeline.storage_path(selected.image_path).is_file()
                and bool(source.preview_path)
                and pipeline.storage_path(source.preview_path).is_file()
            )
        except (ValueError, TypeError, AttributeError):
            valid_source = False
        if not valid_source:
            raise InvalidInput("기준 설계도를 다시 생성해주세요.", field="sourceBlueprintId")
    else:
        selected = draft_crud.get_selected(db, sess.id)
        if selected is None:
            raise InvalidInput("먼저 시안을 고르세요.", field="draftId")
        layer_count = session_crud.get_input(db, sess.id).layer_count

    if body.target_layer is not None and not 0 <= body.target_layer < layer_count:
        raise InvalidInput("없는 레이어입니다.", targetLayer=body.target_layer)
    moderation.check_text(body.layer_edit_text)

    previous = None
    reusable = {}
    source_layer = None
    if body.target_layer is not None:
        roles = prompt.roles_for(layer_count)
        candidates = (
            [source] if explicit_source else reversed(blueprint_crud.list_by_session(db, sess.id))
        )
        for candidate in candidates:
            layers = source_layers if explicit_source else blueprint_crud.layers(db, candidate.id)
            if (
                candidate.draft_id == selected.id
                and candidate.preview_path
                and pipeline.loads(candidate.spec_json).get("scenePlan")
                and pipeline.loads(candidate.spec_json).get("scenePlanPolicy") == PLAN_POLICY
                and [layer.index for layer in layers] == list(range(layer_count + 1))
                and [layer.role for layer in layers] == roles
                and all(pipeline.storage_path(layer.image_path).is_file() for layer in layers)
            ):
                previous = candidate
                reusable = reuse_layers(db, candidate.id, body.target_layer + 1)
                source_layer = next(
                    layer for layer in layers if layer.index == body.target_layer + 1
                )
                break
        if previous is None:
            if explicit_source:
                raise InvalidInput("기준 설계도를 다시 생성해주세요.", field="sourceBlueprintId")
            raise InvalidInput("이 시안과 레이어 수로 전체 설계도를 먼저 만들어주세요.")
        if (
            previous.target_layer == body.target_layer + 1
            and previous.edit_text == body.layer_edit_text
            and pipeline.loads(previous.spec_json).get("panelSizePolicy") == PANEL_SIZE_POLICY
        ):
            return BlueprintCreateResponse(
                job_id=None,
                blueprint_no=previous.no,
                reused=True,
                quota=Quota(used=sess.bp_used, limit=sess.bp_limit),
            )

    digest = prompt.blueprint_hash(
        draft_id=selected.id,
        layer_count=layer_count,
        target_layer=body.target_layer,
        edit_text=body.layer_edit_text,
        source_layers=pipeline.dumps(
            {
                "unchanged": {i: layer.input_hash for i, layer in reusable.items()},
                "target": source_layer.input_hash if source_layer else "",
                **({"blueprintId": source.id} if explicit_source else {}),
            }
        ),
    )
    existing = blueprint_crud.find_by_hash(db, sess.id, digest)
    if existing is not None and existing.preview_path:
        log.info("blueprint reused for session %s", sess.id)
        return BlueprintCreateResponse(
            job_id=None,
            blueprint_no=existing.no,
            reused=True,
            quota=Quota(used=sess.bp_used, limit=sess.bp_limit),
        )

    if not session_crud.has_quota(sess, KIND):
        raise QuotaExceeded(
            "설계도 생성 기회를 모두 사용했습니다.",
            kind=KIND,
            used=sess.bp_used,
            limit=sess.bp_limit,
        )

    job = job_service.reserve(
        db,
        sess,
        KIND,
        {
            "targetLayer": body.target_layer + 1 if body.target_layer is not None else None,
            "editText": body.layer_edit_text,
            "inputHash": digest,
            "draftId": selected.id,
            "previousBlueprintId": previous.id if previous else None,
            "targetSource": (
                {
                    "path": source_layer.image_path,
                    "hash": source_layer.input_hash,
                    "pieces": pipeline.loads(source_layer.pieces_json),
                }
                if source_layer
                else None
            ),
            "layerCount": layer_count,
            "artStyle": selected.art_style,
            "orientation": selected.orientation,
        },
    )
    return BlueprintCreateResponse(
        job_id=job.id,
        blueprint_no=blueprint_crud.next_no(db, sess.id),
        reused=False,
        quota=Quota(used=sess.bp_used, limit=sess.bp_limit),
    )


def _result(db: DbSession, bp) -> BlueprintResult:
    layers = blueprint_crud.layers(db, bp.id)
    spec = pipeline.loads(bp.spec_json)
    return BlueprintResult(
        blueprint_id=bp.id,
        no=bp.no,
        layer_count=sum(layer.role != "base" for layer in layers),
        preview_url=sign_url(pipeline.blueprint_preview_path(db, bp)) if bp.preview_path else "",
        draft_id=bp.draft_id,
        layers=[
            LayerSpec(
                index=layer.index - 1,
                role=layer.role,
                width_mm=layer.width_mm or 0.0,
                height_mm=layer.height_mm or 0.0,
                image_url=sign_url(pipeline.layer_preview_path(layer)),
                needs_support=needs_support(layer.height_mm or 0.0)
                and layer.role not in {"base", "back"},
                has_wings=layer.role == "back",
                warnings=spec.get("layerWarnings", {}).get(str(layer.index), []),
            )
            for layer in layers
            if layer.role != "base"
        ],
        base=next(
            (
                LayerSpec(
                    index=-1,
                    role="base",
                    width_mm=layer.width_mm or 0.0,
                    height_mm=layer.height_mm or 0.0,
                    image_url=sign_url(pipeline.layer_preview_path(layer)),
                    warnings=spec.get("layerWarnings", {}).get(str(layer.index), []),
                )
                for layer in layers
                if layer.role == "base"
            ),
            None,
        ),
        sheet_preview_urls=[sign_url(path) for path in spec.get("sheetPreviewPaths", [])],
        assembled_preview_url=sign_url(spec["assemblyPreviewPaths"]["assembled"])
        if spec.get("assemblyPreviewPaths", {}).get("assembled")
        else None,
        exploded_preview_url=sign_url(spec["assemblyPreviewPaths"]["exploded"])
        if spec.get("assemblyPreviewPaths", {}).get("exploded")
        else None,
        supports=spec.get("supports", 0),
        sheet_count=bp.sheet_count or 0,
    )


def list_blueprints(db: DbSession, sess: SessionModel) -> list[BlueprintResult]:
    return [
        _result(db, bp) for bp in blueprint_crud.list_by_session(db, sess.id) if bp.preview_path
    ]


def reuse_layers(
    db: DbSession, prev_blueprint_id: str, except_index: int | None
) -> dict[int, object]:
    """targetLayer 재생성 시 건드리지 않는 레이어를 그대로 끌어온다."""
    if prev_blueprint_id is None:
        return {}
    return {
        layer.index: layer
        for layer in blueprint_crud.layers(db, prev_blueprint_id)
        if layer.index != except_index
    }


def run_blueprint_job(job_id: str) -> None:
    from app.services import openai_client

    with job_service.worker(job_id) as db:
        with job_service.step(db, job_id) as (_, sess):
            hint = job_crud.result_hint(db, job_id)
            draft = draft_crud.get(db, hint["draftId"])
            reusable = reuse_layers(db, hint["previousBlueprintId"], hint["targetLayer"])
            # 초기화 이후 오래된 ORM 행을 참조하지 않도록 값만 복사한다.
            reusable = {
                i: (layer.image_path, layer.input_hash, pipeline.loads(layer.pieces_json))
                for i, layer in reusable.items()
            }
            previous = blueprint_crud.get(db, hint["previousBlueprintId"]) if reusable else None
            saved_spec = pipeline.loads(previous.spec_json) if previous else {}
            saved_plan = saved_spec.get("scenePlan")
            layer_edits = saved_spec.get("layerEdits", {})
            if previous and previous.target_layer is not None and previous.edit_text:
                layer_edits.setdefault(str(previous.target_layer), [previous.edit_text])
            bp = blueprint_crud.create(
                db,
                sess.id,
                draft.id,
                blueprint_crud.next_no(db, sess.id),
                hint["targetLayer"],
                hint["editText"],
                hint["inputHash"],
            )
            bp_id, session_id, draft_rel = bp.id, sess.id, draft.image_path
            job_service.on_failure(db, lambda: remove_blueprint_storage(session_id, bp_id))
            job_crud.set_progress(db, job_id, 15)
        target = hint.get("targetLayer")
        edit_text = hint.get("editText", "")
        roles = prompt.roles_for(hint["layerCount"])
        draft_path = str(pipeline.storage_path(draft_rel))
        from PIL import Image

        with Image.open(draft_path) as reference:
            draft_canvas = reference.size
        style = prompt.style_prompt(hint["artStyle"] or "")
        orientation = hint.get("orientation", "landscape")
        if saved_plan:
            scene = ScenePlan.model_validate(saved_plan).validate_layers(hint["layerCount"])
        else:
            scene = openai_client.plan_scene(draft_path, hint["layerCount"])
        with job_service.step(db, job_id):
            blueprint_crud.get(db, bp_id).spec_json = pipeline.dumps(
                {"scenePlan": scene.model_dump(), "scenePlanPolicy": PLAN_POLICY}
            )

        layer_warnings: dict[str, list[str]] = {}

        for index, role in enumerate(roles):
            with job_service.step(db, job_id):
                pass
            reused = reusable.get(index)
            rel = f"{session_id}/blueprints/{bp_id}/L{index}.png"
            note = edit_text if (target is None or target == index) else ""
            edit_history = layer_edits.get(str(index), [])
            source_layer = hint.get("targetSource") if target == index else None
            previous_layer_path = (
                str(pipeline.storage_path(source_layer["path"])) if source_layer else None
            )
            previous_sizes = source_layer["pieces"] if source_layer else reused[2] if reused else []
            png = None
            digest = ""
            if reused is None:
                png = openai_client.split_layer(
                    draft_path=draft_path,
                    layer_index=index,
                    layer_count=hint["layerCount"],
                    role=role,
                    style_prompt=style,
                    edit_note=note,
                    allocation=scene.instructions(index, role),
                    orientation=orientation,
                    previous_layer_path=previous_layer_path,
                    edit_history=edit_history,
                )
                digest = prompt.layer_hash(
                    hint["draftId"],
                    index,
                    role,
                    note,
                    source_hash=source_layer["hash"] if source_layer else "",
                )

            # 저장 → 실측 → 규격 검사. 구조가 틀렸으면 한 번만 다시 부른다.
            # 역할을 지정했다고 모델이 밑판 자리에 밑판을 그려 보낸다는 보장은 없다.
            measured: list[dict] = []
            problems: list[validate.Problem] = []
            for attempt in range(VALIDATION_ATTEMPTS):
                with job_service.step(db, job_id):
                    if reused is not None:
                        source_rel, digest, _previous_sizes = reused
                        dest = pipeline.storage_path(rel)
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(pipeline.storage_path(source_rel), dest)
                    else:
                        pipeline.save_png(png, rel)
                        pipeline.trim_surface(rel, role, scene.ground_boundary_y)
                    measured = pipeline.measure_layer(
                        rel,
                        session_id,
                        bp_id,
                        index,
                        role=role,
                        orientation=orientation,
                        **({"min_piece_mm": REFERENCE_MASK_MIN_MM} if role == "mid" else {}),
                    )
                    # 밑판은 measure가 치수를 21:9로 강제하므로 원본 그림을 따로 본다.
                    shape = validate.inspect(
                        str(pipeline.storage_path(rel)),
                        orientation=orientation,
                        role=role,
                        **({"min_piece_mm": REFERENCE_MASK_MIN_MM} if role == "mid" else {}),
                    )

                correction, resized_ids, observed_objects = "", [], []
                if measured and reused is None:
                    review = openai_client.review_layer(
                        draft_path,
                        str(pipeline.storage_path(rel)),
                        scene,
                        index,
                        role=role,
                        edit_requests=edit_history + ([note] if note else []),
                    )
                    correction = review.correction()
                    resized_ids = review.resized_ids
                    observed_objects = review.observed_objects
                if reused and role == "mid":
                    observed_objects = [
                        ObservedObject(id=p["objectId"], bounds=p["sourceBounds"])
                        for p in previous_sizes
                        if p.get("objectId") and p.get("sourceBounds")
                    ]
                if measured and role == "mid" and not correction:
                    try:
                        measured = scale_pieces(
                            measured,
                            scene,
                            index,
                            draft_canvas,
                            orientation,
                            previous=previous_sizes,
                            resized_ids=resized_ids,
                            observed_objects=observed_objects,
                        )
                    except LayoutError as exc:
                        correction = str(exc)
                problems = validate.check_layer(role, measured, shape, orientation=orientation)
                if role == "base":
                    problems = [p for p in problems if p.code != "BASE_RATIO"]
                if correction:
                    problems.append(validate.Problem("SCENE_CONTENT", correction))

                must_fix = validate.blocking(problems)
                last_try = attempt == VALIDATION_ATTEMPTS - 1
                if reused is not None or not must_fix or last_try:
                    break

                log.info(
                    "레이어 %s(%s) 규격 미달, 다시 뽑는다: %s",
                    index,
                    role,
                    [(problem.code, problem.message) for problem in must_fix],
                )
                with job_service.step(db, job_id):
                    pass
                png = openai_client.split_layer(
                    draft_path=draft_path,
                    layer_index=index,
                    layer_count=hint["layerCount"],
                    role=role,
                    style_prompt=style,
                    edit_note=note,
                    correction=validate.correction_text(must_fix),
                    allocation=scene.instructions(index, role),
                    orientation=orientation,
                    previous_layer_path=previous_layer_path or str(pipeline.storage_path(rel)),
                    edit_history=edit_history,
                )

            if not measured:
                raise LayoutError(f"{index + 1}번 레이어에 오릴 수 있는 조각이 없습니다.")
            if role in {"base", "back"} and validate.blocking(problems):
                name = "밑판" if role == "base" else "맨 뒤 배경 판"
                detail = validate.correction_text(validate.blocking(problems))
                raise LayoutError(
                    f"{name}을 다시 생성해주세요: {validate.codes(problems)} {detail}"
                )
            if any(p.code in {"SCENE_CONTENT", "CLIPPED_SUBJECT"} for p in problems):
                detail = validate.correction_text(
                    [p for p in problems if p.code in {"SCENE_CONTENT", "CLIPPED_SUBJECT"}]
                )
                raise LayoutError(
                    f"{index + 1}번 레이어의 구성품이 누락되거나 분리됐습니다. {detail}"
                )
            if problems:
                # 두 번째도 어긋났다. 실패시키지는 않는다. 손님은 그림을 받아야 하고,
                # 어긋난 레이어는 화면 3에서 지목해 다시 뽑을 수 있다.
                layer_warnings[str(index)] = validate.codes(problems)
                log.warning("레이어 %s(%s) 규격 경고: %s", index, role, validate.codes(problems))

            with job_service.step(db, job_id):
                if note and reused is None:
                    layer_edits[str(index)] = edit_history + [note]
                blueprint_crud.add_layer(
                    db,
                    bp_id,
                    index=index,
                    role=role,
                    image_path=rel,
                    input_hash=digest,
                    width_mm=max((m["widthMm"] for m in measured), default=0.0),
                    height_mm=max((m["heightMm"] for m in measured), default=0.0),
                    pieces_json=pipeline.dumps(measured),
                )
                job_crud.set_progress(db, job_id, 15 + int(40 * (index + 1) / len(roles)))

        with job_service.step(db, job_id):
            job_crud.set_progress(db, job_id, 70)
        with job_service.step(db, job_id):
            job_crud.set_progress(db, job_id, 80)
            pieces, images = pipeline.pieces_from_layers(pipeline.layer_dicts(db, bp_id))
            sheet_plan = plan(pieces)
            sheet_plan.require_complete()
            job_crud.set_progress(db, job_id, 90)
            preview_rel = f"{session_id}/blueprints/{bp_id}/preview.png"
            preview_path = pipeline.storage_path(preview_rel)
            preview_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(draft_path, preview_path)
            sheet_previews = pipeline.save_sheet_previews(sheet_plan, images, session_id, bp_id)
            assembly_previews = pipeline.save_assembly_previews(
                pipeline.layer_dicts(db, bp_id), session_id, bp_id
            )
            bp = blueprint_crud.get(db, bp_id)
            blueprint_crud.finish(
                db,
                bp,
                preview_path=preview_rel,
                sheet_count=sheet_plan.sheets,
                spec_json=pipeline.dumps(
                    {
                        "supports": len(sheet_plan.supports),
                        "supportScale": sheet_plan.support_scale,
                        "pieceCount": len(pieces),
                        "layerWarnings": layer_warnings,
                        "scenePlan": scene.model_dump(),
                        "scenePlanPolicy": PLAN_POLICY,
                        "sheetPreviewPaths": sheet_previews,
                        "assemblyPreviewPaths": assembly_previews,
                        "layerEdits": layer_edits,
                        "panelSizePolicy": PANEL_SIZE_POLICY,
                        "printLayoutPolicy": PRINT_LAYOUT_POLICY,
                    }
                ),
            )
            job_crud.set_succeeded(db, job_id, _result(db, bp).model_dump(by_alias=True))
