import pytest
from fastapi.testclient import TestClient

from app.core.db import SessionLocal
from app.crud import session as sc
from app.main import app
from app.models import Job
from app.services import job_service
from tests.test_regressions import generate


@pytest.mark.parametrize("status", ["queued", "running"])
@pytest.mark.parametrize("kind", ["draft", "blueprint", "final"])
def test_startup_unlocks_interrupted_jobs_and_refunds_only_once(status, kind):
    with SessionLocal() as db:
        sess = sc.create(db)
        sess.program, sess.ack_intro, sess.ack_before_bp = "paper-diorama", True, True
        sc.get_input(db, sess.id).art_style = "ghibli"
        db.commit()
        job = job_service.reserve(db, sess, kind, {})
        job.status = status
        job_id, sid = job.id, sess.id
        db.commit()
    headers = {"X-Session-Id": sid}
    with TestClient(app) as client:
        state = client.get(f"/api/v1/sessions/{sid}", headers=headers).json()
        assert state["activeJobId"] is None
        assert state["state"] != "finalizing"
        assert state["quotas"]["draft"]["used"] == 0
        assert state["quotas"]["blueprint"]["used"] == 0
        result = client.get(f"/api/v1/jobs/{job_id}", headers=headers).json()
        assert result["status"] == "failed"
        assert result["error"]["code"] == "INTERNAL_ERROR"
        assert "재시작" in result["error"]["message"]
        assert job_service.recover_interrupted_jobs() == 0
        with SessionLocal() as db:
            sess = sc.get(db, sid)
            retry = job_service.reserve(db, sess, kind, {})
            assert retry is not None  # the same session can make another request
            job_service.fail(db, retry.id, RuntimeError("test cleanup"))
        restored = client.get(f"/api/v1/sessions/{sid}", headers=headers).json()
        assert restored["quotas"]["draft"]["used"] == 0
        assert restored["quotas"]["blueprint"]["used"] == 0


def test_recovery_preserves_completed_results_and_their_charged_quota(client, fake_ai, paused):
    from tests.test_pipeline_e2e import _start_session

    sid, headers = _start_session(client)
    draft = generate(client, sid, headers, paused, "drafts")
    blueprint = generate(client, sid, headers, paused, "blueprints")
    assert job_service.recover_interrupted_jobs() == 0
    state = client.get(f"/api/v1/sessions/{sid}", headers=headers).json()
    assert state["drafts"][0]["draftId"] == draft["draftId"]
    assert state["blueprints"][0]["blueprintId"] == blueprint["blueprintId"]
    assert state["quotas"]["draft"]["used"] == 1
    assert state["quotas"]["blueprint"]["used"] == 1
    with SessionLocal() as db:
        assert all(job.status == "succeeded" for job in db.query(Job).all())
