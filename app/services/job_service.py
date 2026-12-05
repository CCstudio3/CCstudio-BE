"""작업 예약과 초기화 중인 워커의 결과 저장을 보호한다. AI 대기 중에는 잠그지 않는다."""

import logging
from contextlib import contextmanager, nullcontext
from datetime import datetime

from sqlalchemy import select

from app.core.db import transaction
from app.core.errors import (
    DomainError,
    ErrorCode,
    JobInProgress,
    QuotaExceeded,
    SessionLocked,
    SessionNotFound,
)
from app.core.session_lock import session_lock
from app.crud import job as job_crud
from app.crud import session as session_crud
from app.papercraft.layout import LayoutError

log = logging.getLogger(__name__)


def on_failure(db, cleanup) -> None:
    db.info.setdefault("job_cleanup", []).append(cleanup)


def _cleanup(db, job_id: str) -> None:
    callbacks = db.info.pop("job_cleanup", [])
    if not callbacks:
        return
    job = job_crud.get(db, job_id)
    with session_lock(job.session_id) if job else nullcontext():
        for cleanup in reversed(callbacks):
            try:
                cleanup()
            except OSError:
                log.exception("job %s file cleanup failed", job_id)


class JobCancelled(Exception):
    pass


class _ServerRestarted(DomainError):
    code = ErrorCode.INTERNAL_ERROR


def recover_interrupted_jobs() -> int:
    """단일 프로세스 시작 시 이전 프로세스가 남긴 작업 잠금과 기회를 복구한다.

    워커 시작 전에만 호출한다. 이미지 호출을 자동 재전송하지 않는다.
    """
    from app.core.db import SessionLocal
    from app.models import Job

    with SessionLocal() as db:
        jobs = db.scalars(select(Job).where(Job.status.in_(job_crud.ACTIVE))).all()
        for job in jobs:
            message = "서버가 재시작되어 작업이 중단됐습니다. 다시 시도해주세요."
            if job.kind in {"draft", "blueprint"}:
                message += " 기회는 차감되지 않았어요."
            fail(db, job.id, _ServerRestarted(message))
        if jobs:
            log.warning("recovered %s interrupted jobs after server restart", len(jobs))
        return len(jobs)


def reserve(db, sess, kind: str, hint: dict):
    with transaction(db):
        return _reserve(db, sess, kind, hint)


def _reserve(db, sess, kind: str, hint: dict):
    job = job_crud.reserve(db, sess.id, kind, hint)
    db.refresh(sess)
    if job is not None:
        return job
    if sess.state == "expired" or (
        sess.expires_at is not None and sess.expires_at <= datetime.now()
    ):
        raise SessionNotFound
    if sess.state in {"finalizing", "done"}:
        raise SessionLocked
    if sess.active_job_id:
        raise JobInProgress
    raise QuotaExceeded(kind=kind)


@contextmanager
def step(db, job_id: str):
    """초기화와 파일/DB 쓰기가 교차하지 않도록 짧은 단계만 잠근다."""
    job = job_crud.get(db, job_id)
    if job is None:
        raise JobCancelled
    with session_lock(job.session_id):
        db.expire_all()
        job = job_crud.get(db, job_id)
        sess = session_crud.get(db, job.session_id)
        if (
            sess is None
            or sess.state == "expired"
            or (sess.expires_at is not None and sess.expires_at <= datetime.now())
            or sess.active_job_id != job_id
            or job.status not in job_crud.ACTIVE
        ):
            raise JobCancelled
        with transaction(db):
            yield job, sess


def _cancel(db, job_id: str) -> None:
    job = job_crud.get(db, job_id)
    if job is None:
        return
    with session_lock(job.session_id), transaction(db):
        db.expire_all()
        job = job_crud.get(db, job_id)
        if job.status not in job_crud.ACTIVE:
            return
        job.status, job.error_code, job.result_json = "cancelled", "JOB_CANCELLED", None
        sess = session_crud.get(db, job.session_id)
        if sess is not None and sess.active_job_id == job_id:
            sess.active_job_id = None
            if sess.expires_at is not None and sess.expires_at <= datetime.now():
                sess.state = "expired"


def fail(db, job_id: str, exc: Exception) -> None:
    """같은 실패를 워커와 큐가 처리해도 기회는 한 번만 환불한다."""
    db.rollback()
    job = job_crud.get(db, job_id)
    if job is None:
        return
    with session_lock(job.session_id), transaction(db):
        db.expire_all()
        job = job_crud.get(db, job_id)
        if job.status not in job_crud.ACTIVE:
            return
        sess = session_crud.get(db, job.session_id)
        if sess is not None and sess.active_job_id == job_id and sess.state != "expired":
            if job.kind == "draft":
                sess.draft_used = max(0, sess.draft_used - 1)
            elif job.kind == "blueprint":
                sess.bp_used = max(0, sess.bp_used - 1)
            elif job.kind == "final":
                sess.state = "blueprinting"
        code = exc.code.value if isinstance(exc, DomainError) else "INTERNAL_ERROR"
        message = exc.message if isinstance(exc, DomainError) else None
        if isinstance(exc, LayoutError):
            code = "LAYOUT_FAILED"
            message = str(exc)
        job_crud.set_failed(db, job_id, code, message=message)


@contextmanager
def worker(job_id: str):
    from app.core.db import SessionLocal

    db = SessionLocal()
    try:
        yield db
    except JobCancelled:
        db.rollback()
        _cleanup(db, job_id)
        _cancel(db, job_id)
    except Exception as exc:
        log.exception("job %s failed", job_id)
        db.rollback()
        _cleanup(db, job_id)
        fail(db, job_id, exc)
        raise
    finally:
        db.close()
