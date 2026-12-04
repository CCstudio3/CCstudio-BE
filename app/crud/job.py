"""job 테이블 접근. 폴링이 2초마다 때리므로 조회는 가볍게 둔다."""

import json
from datetime import datetime

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session as DbSession

from app.core.ids import new_id
from app.models import Job
from app.models import Session as SessionModel

ACTIVE = ("queued", "running")


def reserve(db: DbSession, sid: str, kind: str, hint: dict) -> Job | None:
    """기회 차감·active_job 선점·job 저장을 한 트랜잭션으로 처리한다."""
    job_id = new_id("job")
    stmt = update(SessionModel).where(
        SessionModel.id == sid,
        SessionModel.active_job_id.is_(None),
        SessionModel.state.not_in(("finalizing", "done", "expired")),
        or_(SessionModel.expires_at.is_(None), SessionModel.expires_at > datetime.now()),
    )
    values = {"active_job_id": job_id}
    if kind == "draft":
        stmt = stmt.where(SessionModel.draft_used < SessionModel.draft_limit)
        values.update(draft_used=SessionModel.draft_used + 1, state="drafting")
    elif kind == "blueprint":
        stmt = stmt.where(SessionModel.bp_used < SessionModel.bp_limit)
        values.update(bp_used=SessionModel.bp_used + 1, state="blueprinting")
    else:
        values["state"] = "finalizing"
    changed = db.execute(stmt.values(**values).execution_options(synchronize_session=False))
    if changed.rowcount != 1:
        return None
    job = Job(
        id=job_id,
        session_id=sid,
        kind=kind,
        status="queued",
        progress=0,
        result_json=json.dumps(hint, ensure_ascii=False),
    )
    db.add(job)
    db.flush()
    return job


def create(db: DbSession, sid: str, kind: str) -> Job:
    job = Job(id=new_id("job"), session_id=sid, kind=kind, status="queued", progress=0)
    db.add(job)
    db.flush()
    return job


def get(db: DbSession, job_id: str) -> Job | None:
    return db.get(Job, job_id)


def set_running(db: DbSession, job_id: str) -> bool:
    changed = db.execute(
        update(Job).where(Job.id == job_id, Job.status == "queued").values(status="running")
    )
    db.flush()
    return changed.rowcount == 1


def set_progress(db: DbSession, job_id: str, progress: int) -> None:
    job = db.get(Job, job_id)
    if job is not None:
        job.progress = max(0, min(100, progress))
        db.flush()


def set_succeeded(db: DbSession, job_id: str, result: dict) -> None:
    job = db.get(Job, job_id)
    if job is None:
        return
    job.status = "succeeded"
    job.progress = 100
    job.result_json = json.dumps(result, ensure_ascii=False)
    _clear_active(db, job)
    db.flush()


def set_failed(db: DbSession, job_id: str, error_code: str, message: str | None = None) -> None:
    job = db.get(Job, job_id)
    if job is None:
        return
    job.status = "failed"
    job.error_code = error_code
    job.result_json = json.dumps({"failureMessage": message}, ensure_ascii=False)
    _clear_active(db, job)
    db.flush()


def _clear_active(db: DbSession, job: Job) -> None:
    sess = db.get(SessionModel, job.session_id)
    if sess is not None and sess.active_job_id == job.id:
        sess.active_job_id = None


def count_ahead(db: DbSession, job: Job) -> int:
    """'앞에 N명'. 나보다 먼저 들어와 아직 안 끝난 job 수."""
    if job.status not in ACTIVE:
        return 0
    stmt = (
        select(func.count())
        .select_from(Job)
        .where(Job.status.in_(ACTIVE), Job.queue_order < job.queue_order)
    )
    return db.scalar(stmt) or 0


def result_of(job: Job) -> dict | None:
    """성공한 job만 result를 내보낸다. 진행 중에는 내부 힌트가 들어 있다."""
    if job.status != "succeeded" or not job.result_json:
        return None
    return json.loads(job.result_json)


def result_hint(db: DbSession, job_id: str) -> dict:
    job = db.get(Job, job_id)
    if job is None or not job.result_json:
        return {}
    return json.loads(job.result_json)


def failure_message(job: Job) -> str | None:
    if job.status != "failed" or not job.result_json:
        return None
    data = json.loads(job.result_json)
    value = data.get("failureMessage") if isinstance(data, dict) else None
    return value if isinstance(value, str) else None
