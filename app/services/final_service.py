"""설계도 확정 → 최종 PDF 렌더. 요구사항 17·18.

여기에는 AI가 없다. 확정된 blueprint_layer의 조각 PNG와 측정값만 가지고 코드가
그린다. 손님이 이미 확정을 누른 뒤라 UPSTREAM_FAILED로 실패하면 안 되기 때문이고,
덕분에 화면 4의 게이지는 빠르고 결정적으로 움직인다.

run_final_job 순서와 progress:
     0  시작
    20  접착 탭 부착          papercraft.tabs
    40  지지대 전개도 생성    papercraft.support
    70  배치 + 매수 검사      papercraft.nesting/layout
    90  PDF 합성              papercraft.render
   100  OUTPUT_DIR 저장 완료

확정 즉시 state=finalizing, 앞 단계 수정은 409 SESSION_LOCKED.
"""

import logging
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session as DbSession

from app.core.config import settings
from app.core.errors import InvalidInput, JobInProgress, SessionLocked, SessionNotFound
from app.core.files import unlink_output
from app.core.idempotency import recall, remember
from app.core.queue import enqueue
from app.core.session_lock import session_mutation
from app.crud import blueprint as blueprint_crud
from app.crud import job as job_crud
from app.models import Session as SessionModel
from app.papercraft.layout import plan
from app.papercraft.render import svgs_to_pdf
from app.schemas.diorama import BlueprintConfirmResponse, FinalMeta
from app.services import job_service, pipeline

log = logging.getLogger(__name__)

KIND = "final"


@session_mutation
def confirm(
    db: DbSession,
    sess: SessionModel,
    blueprint_id: str,
    idempotency_key: str | None = None,
    *,
    confirmed: bool = True,
) -> BlueprintConfirmResponse:
    """응답은 최종 렌더 jobId. 기회가 남아 있어도 확정할 수 있다."""
    cached = recall(f"confirm:{sess.id}", idempotency_key)
    if cached is not None:
        return cached
    if not confirmed:
        raise InvalidInput("설계도 확정을 확인해주세요.", field="confirmed")

    if sess.state in {"finalizing", "done"}:
        raise SessionLocked
    if sess.active_job_id:
        raise JobInProgress

    bp = blueprint_crud.get(db, blueprint_id)
    if bp is None or bp.session_id != sess.id:
        raise SessionNotFound("설계도를 찾을 수 없습니다.")
    if not bp.preview_path:
        raise InvalidInput("아직 생성이 끝나지 않은 설계도입니다.", blueprintId=blueprint_id)

    bp.confirmed_at = datetime.now()
    job = job_service.reserve(db, sess, KIND, {"blueprintId": bp.id})
    try:
        enqueue(job.id, run_final_job)
    except Exception as exc:
        job_service.fail(db, job.id, exc)
        raise
    return remember(
        f"confirm:{sess.id}",
        idempotency_key,
        BlueprintConfirmResponse(job_id=job.id, blueprint_id=bp.id),
    )


def _file_name(sess: SessionModel) -> str:
    stamp = datetime.now().strftime("%Y%m%d")
    short = sess.id.replace("sess_", "")
    return f"ccstudio_diorama_{short}_{stamp}.pdf"


def get_final(db: DbSession, sess: SessionModel) -> FinalMeta:
    bp = blueprint_crud.confirmed(db, sess.id)
    if bp is None or not bp.pdf_path:
        return FinalMeta(ready=False)

    path = Path(bp.pdf_path)
    return FinalMeta(
        ready=path.is_file(),
        file_name=path.name,
        sheet_count=bp.sheet_count,
        size_bytes=path.stat().st_size if path.is_file() else None,
        saved_path=str(path),
        download_url=f"/api/v1/sessions/{sess.id}/diorama/final/download",
    )


def final_pdf_path(db: DbSession, sess: SessionModel) -> Path:
    bp = blueprint_crud.confirmed(db, sess.id)
    if bp is None or not bp.pdf_path or not Path(bp.pdf_path).is_file():
        raise SessionNotFound("아직 준비된 PDF가 없습니다.")
    return Path(bp.pdf_path)


def run_final_job(job_id: str) -> None:
    with job_service.worker(job_id) as db:
        with job_service.step(db, job_id):
            bp_id = job_crud.result_hint(db, job_id)["blueprintId"]
            job_crud.set_progress(db, job_id, 20)
        with job_service.step(db, job_id):
            pieces, images = pipeline.pieces_from_layers(pipeline.layer_dicts(db, bp_id))
            sheet_plan = plan(pieces)
            sheet_plan.require_complete()
            job_crud.set_progress(db, job_id, 40)
        with job_service.step(db, job_id) as (_, sess):
            out_dir = settings.output_dir.expanduser().resolve()
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / _file_name(sess)
            job_service.on_failure(db, lambda: unlink_output(str(out_path)))
            temporary = out_path.with_suffix(".pdf.tmp")
            job_crud.set_progress(db, job_id, 70)
        with job_service.step(db, job_id):
            job_crud.set_progress(db, job_id, 90)
        with job_service.step(db, job_id) as (_, sess):
            bp = blueprint_crud.get(db, bp_id)
            try:
                svgs_to_pdf(sheet_plan, temporary, images)
                temporary.replace(out_path)
                bp.pdf_path, bp.sheet_count, sess.state = str(out_path), sheet_plan.sheets, "done"
                job_crud.set_succeeded(
                    db,
                    job_id,
                    {
                        "ready": True,
                        "fileName": out_path.name,
                        "sheetCount": sheet_plan.sheets,
                        "sizeBytes": out_path.stat().st_size,
                        "savedPath": str(out_path),
                        "downloadUrl": f"/api/v1/sessions/{sess.id}/diorama/final/download",
                    },
                )
            finally:
                temporary.unlink(missing_ok=True)
