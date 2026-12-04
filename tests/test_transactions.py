import pytest
from sqlalchemy import event

from app.core.db import SessionLocal
from app.core.queue import _run
from app.crud import audit
from app.crud import job as jc
from app.crud import session as sc
from app.models import Draft, Job
from tests.test_pipeline_e2e import _start_session
from tests.test_regressions import ready_blueprint


def test_job_reservation_rolls_back_quota_and_job_together(client, monkeypatch, paused):
    sid, headers = _start_session(client)
    original = jc.reserve

    def broken(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("reservation interrupted")

    monkeypatch.setattr(jc, "reserve", broken)
    with pytest.raises(RuntimeError, match="interrupted"):
        client.post(f"/api/v1/sessions/{sid}/diorama/drafts", headers=headers, json={})
    with SessionLocal() as db:
        assert sc.get(db, sid).draft_used == 0
        assert sc.get(db, sid).active_job_id is None
        assert db.query(Job).filter_by(session_id=sid).count() == 0
    assert paused == []


def test_grant_and_audit_roll_back_together(client, session, monkeypatch):
    sid, _ = session
    token = client.post("/api/v1/admin/auth", json={"password": "1234"}).json()["adminToken"]

    def broken(*args, **kwargs):
        raise RuntimeError("audit interrupted")

    monkeypatch.setattr(audit, "log", broken)
    with pytest.raises(RuntimeError, match="interrupted"):
        client.post(
            f"/api/v1/admin/sessions/{sid}/grants",
            headers={"Authorization": f"Bearer {token}"},
            json={"kind": "draft", "amount": 2},
        )
    with SessionLocal() as db:
        assert sc.get(db, sid).draft_limit == 3


@pytest.mark.parametrize("kind", ["draft", "final"])
def test_failed_result_commit_does_not_leave_a_success_or_files(
    client, fake_ai, paused, storage_root, output_root, kind
):
    if kind == "draft":
        sid, headers = _start_session(client)
        response = client.post(f"/api/v1/sessions/{sid}/diorama/drafts", headers=headers, json={})
    else:
        sid, headers, bp = ready_blueprint(client, paused)
        response = client.post(
            f"/api/v1/sessions/{sid}/diorama/blueprints/{bp['blueprintId']}/confirm",
            headers=headers,
            json={"confirmed": True},
        )
    assert response.status_code == 202
    failed = []

    def interrupt(db):
        if not failed and any(
            isinstance(item, Job) and item.kind == kind and item.status == "succeeded"
            for item in db.identity_map.values()
        ):
            failed.append(True)
            raise RuntimeError("commit interrupted")

    event.listen(SessionLocal.class_, "before_commit", interrupt)
    try:
        _run(*paused[-1])
    finally:
        event.remove(SessionLocal.class_, "before_commit", interrupt)
    assert failed
    with SessionLocal() as db:
        assert jc.get(db, response.json()["jobId"]).status == "failed"
        assert jc.get(db, response.json()["jobId"]).error_code == "INTERNAL_ERROR"
        assert sc.get(db, sid).active_job_id is None
        if kind == "draft":
            assert sc.get(db, sid).draft_used == 0
            assert db.query(Draft).filter_by(session_id=sid).count() == 0
    if kind == "draft":
        assert not list((storage_root / sid).rglob("*.png"))
    else:
        assert not list(output_root.glob("*.pdf*"))
        assert (
            client.get(f"/api/v1/sessions/{sid}/diorama/final", headers=headers).json()["ready"]
            is False
        )
