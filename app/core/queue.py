"""작업 큐.

워커를 2~3개로 제한해 OpenAI 분당 요청 제한을 피한다. 태블릿 4대가 같은 순간에
생성을 누르면 전원이 실패할 수 있으므로, 넘치는 요청은 queued로 줄을 세우고
'앞에 N명'을 보여주는 쪽이 전체 실패보다 낫다.

Celery도 Redis도 쓰지 않는다. 하루 30명, 동시 8명이면 스레드 풀로 충분하다.
"""

import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from app.core.config import settings

log = logging.getLogger(__name__)

_executor: ThreadPoolExecutor | None = None
_lock = threading.Lock()


def start_workers() -> None:
    global _executor
    with _lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(
                max_workers=settings.max_workers, thread_name_prefix="ccjob"
            )
            log.info("worker pool started (max_workers=%s)", settings.max_workers)


def stop_workers() -> None:
    global _executor
    with _lock:
        if _executor is not None:
            _executor.shutdown(wait=False, cancel_futures=True)
            _executor = None


def enqueue(job_id: str, fn: Callable[[str], None]) -> None:
    """fn(job_id)만 받는다. 워커 안에서 자기 DB 세션을 새로 연다.

    SQLAlchemy 세션은 스레드 간 공유하지 않는다.
    """
    if _executor is None:
        start_workers()
    assert _executor is not None
    _executor.submit(_run, job_id, fn)


def _run(job_id: str, fn: Callable[[str], None]) -> None:
    from app.core.db import SessionLocal, transaction
    from app.crud import job as job_crud

    db = SessionLocal()
    try:
        with transaction(db):
            if not job_crud.set_running(db, job_id):
                return
    finally:
        db.close()

    try:
        fn(job_id)
    except Exception as exc:
        log.exception("job %s failed", job_id)
        db = SessionLocal()
        try:
            from app.services.job_service import fail

            fail(db, job_id, exc)
        finally:
            db.close()
