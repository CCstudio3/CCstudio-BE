"""TTL 삭제 배치. 업로드 사진 24시간, 생성물 7일, 세션 4시간.

시작 팝업에서 이 기준으로 동의를 받는다. 동의만 받고 안 지우면 거짓말이 되므로
서버가 실제로 지운다. 관리자 초기화는 이 배치를 기다리지 않고 즉시 지운다.

스케줄러는 별도 프로세스 없이 데몬 스레드 하나로 돈다. 매장 PC 한 대에서
uvicorn 하나가 도는 구성이라 이것으로 충분하다.
"""

import logging
import threading
from datetime import datetime, timedelta

from app.core.config import settings
from app.core.files import remove_blueprint_storage, unlink_output, unlink_storage
from app.core.session_lock import session_lock

log = logging.getLogger(__name__)

INTERVAL_SECONDS = 3600
_stop = threading.Event()
_thread: threading.Thread | None = None


def purge_expired_assets() -> int:
    """세션 종료 후 24시간. 손님 얼굴이 들어 있는 파일이라 제일 먼저 지운다."""
    from app.core.db import SessionLocal
    from app.models import Asset
    from app.models import Session as SessionModel

    cutoff = datetime.now() - timedelta(hours=settings.asset_ttl_hours)
    db = SessionLocal()
    count = 0
    try:
        rows = (
            db.query(Asset)
            .join(SessionModel, Asset.session_id == SessionModel.id)
            .filter(SessionModel.expires_at < cutoff, Asset.deleted_at.is_(None))
            .all()
        )
        for row in rows:
            unlink_storage(row.path)
            row.deleted_at = datetime.now()
            count += 1
        db.commit()
    finally:
        db.close()
    if count:
        log.info("purged %s expired assets", count)
    return count


def purge_expired_results() -> int:
    """시안·설계도·레이어는 7일. 손님이 파일을 다시 받고 싶어 할 수 있어 조금 길다."""
    from app.core.db import SessionLocal
    from app.models import Blueprint, BlueprintLayer, Draft

    cutoff = datetime.now() - timedelta(days=settings.result_ttl_days)
    db = SessionLocal()
    count = 0
    try:
        for draft in db.query(Draft).filter(Draft.created_at < cutoff).all():
            unlink_storage(draft.image_path)
            unlink_storage(draft.thumb_path)
            draft.image_path = None
            draft.thumb_path = None
            count += 1
        for bp in db.query(Blueprint).filter(Blueprint.created_at < cutoff).all():
            unlink_storage(bp.preview_path)
            unlink_output(bp.pdf_path)
            bp.preview_path = None
            bp.pdf_path = None
            remove_blueprint_storage(bp.session_id, bp.id)
            count += 1
            for layer in (
                db.query(BlueprintLayer).filter(BlueprintLayer.blueprint_id == bp.id).all()
            ):
                unlink_storage(layer.image_path)
                for piece in _piece_paths(layer.pieces_json):
                    unlink_storage(piece)
        db.commit()
    finally:
        db.close()
    if count:
        log.info("purged %s expired results", count)
    return count


def _piece_paths(pieces_json: str | None) -> list[str]:
    import json

    if not pieces_json:
        return []
    try:
        return [p["cropPath"] for p in json.loads(pieces_json) if p.get("cropPath")]
    except (ValueError, TypeError):
        return []


def purge_expired_sessions() -> int:
    """만료된 세션은 행만 남기고 더 못 쓰게 둔다. 통계와 감사 로그가 붙어 있어
    행 자체를 지우지는 않는다."""
    from app.core.db import SessionLocal
    from app.models import Job
    from app.models import Session as SessionModel

    now = datetime.now()
    db = SessionLocal()
    try:
        rows = (
            db.query(SessionModel)
            .filter(SessionModel.expires_at < now, SessionModel.state != "expired")
            .all()
        )
        for row in rows:
            with session_lock(row.id):
                db.refresh(row)
                row.state = "expired"
                row.active_job_id = None
                for job in db.query(Job).filter(
                    Job.session_id == row.id, Job.status.in_(("queued", "running"))
                ):
                    job.status, job.error_code, job.result_json = "cancelled", "JOB_CANCELLED", None
                db.commit()
        return len(rows)
    finally:
        db.close()


def run_once() -> dict[str, int]:
    return {
        "assets": purge_expired_assets(),
        "results": purge_expired_results(),
        "sessions": purge_expired_sessions(),
    }


def _loop() -> None:
    while not _stop.wait(INTERVAL_SECONDS):
        try:
            run_once()
        except Exception:  # noqa: BLE001 - 배치가 죽어서 서버까지 내리면 안 된다
            log.exception("cleanup pass failed")


def start_scheduler() -> None:
    global _thread
    if _thread is None:
        _stop.clear()
        _thread = threading.Thread(target=_loop, name="cccleanup", daemon=True)
        _thread.start()
        log.info("cleanup scheduler started (every %ss)", INTERVAL_SECONDS)


def stop_scheduler() -> None:
    global _thread
    _stop.set()
    _thread = None
