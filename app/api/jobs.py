"""작업 상태 폴링. 프론트가 2초 간격으로 때린다."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session as DbSession

from app.api.deps import get_db, get_session
from app.core.errors import SessionNotFound
from app.crud import job as job_crud
from app.models import Session as SessionModel
from app.schemas.job import JobError, JobStatus

router = APIRouter(prefix="/jobs")

MESSAGES = {
    "UPSTREAM_FAILED": "잠시 뒤 다시 시도해주세요. 기회는 차감되지 않았어요.",
    "LAYOUT_FAILED": "모든 조각을 용지에 배치할 수 없어요. 설계도를 다시 만들어주세요.",
    "JOB_CANCELLED": "직원이 세션을 초기화하여 작업이 취소되었습니다.",
    "INTERNAL_ERROR": "처리 중 서버 오류가 발생했습니다. 직원에게 알려주세요.",
}


@router.get("/{job_id}", response_model=JobStatus)
def get_job(
    job_id: str,
    db: DbSession = Depends(get_db),
    sess: SessionModel = Depends(get_session),
):
    """요구사항 10, 16, 18. progress 0~100과 queuePosition('앞에 N명')."""
    job = job_crud.get(db, job_id)
    if job is None or job.session_id != sess.id:
        raise SessionNotFound("작업을 찾을 수 없습니다.")

    error = None
    if job.error_code:
        message = job_crud.failure_message(job) or MESSAGES.get(
            job.error_code, "생성에 실패했습니다."
        )
        if (
            job.error_code in {"UPSTREAM_FAILED", "LAYOUT_FAILED"}
            and job.kind in {"draft", "blueprint"}
            and "차감되지" not in message
        ):
            message += " 기회는 차감되지 않았어요."
        error = JobError(
            code=job.error_code,
            message=message,
        )

    return JobStatus(
        job_id=job.id,
        status=job.status,
        progress=job.progress,
        queue_position=job_crud.count_ahead(db, job),
        result=job_crud.result_of(job),
        error=error,
    )
