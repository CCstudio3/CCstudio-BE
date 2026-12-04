"""동시 요청, 생성 입력 고정, 직원 초기화와 파일 수명의 회귀 테스트."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.core.db import SessionLocal
from app.core.queue import _run
from app.crud import blueprint as bc
from app.crud import draft as dc
from app.crud import job as jc
from app.crud import session as sc
from app.models import Job
from app.services import blueprint_service, openai_client
from tests.test_pipeline_e2e import _png, _start_session


def generate(client, sid, headers, paused, kind):
    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/{kind}", headers=headers, json={"acknowledged": True}
    )
    assert r.status_code == 202, r.text
    _run(*paused[-1])
    job = client.get(f"/api/v1/jobs/{r.json()['jobId']}", headers=headers).json()
    assert job["status"] == "succeeded", job
    return job["result"]


def ready_blueprint(client, paused):
    sid, headers = _start_session(client)
    generate(client, sid, headers, paused, "drafts")
    bp = generate(client, sid, headers, paused, "blueprints")
    return sid, headers, bp


def reset(client, sid):
    token = client.post("/api/v1/admin/auth", json={"password": "1234"}).json()["adminToken"]
    r = client.post(
        f"/api/v1/admin/sessions/{sid}/reset", headers={"Authorization": f"Bearer {token}"}
    )
    assert r.status_code == 200, r.text
    return r.json()["sessionId"]


def test_reference_must_exist_belong_to_session_and_not_be_deleted(client, session):
    owner, own_headers = session
    other, headers = _start_session(client)
    upload = client.post(
        f"/api/v1/sessions/{owner}/assets",
        headers=own_headers,
        files={"file": ("photo.png", _png([(0, 0, 100, 100)]), "image/png")},
    )
    assert upload.status_code == 201
    asset = upload.json()["assetId"]
    body = {"artStyle": "ghibli", "referenceAssetId": asset, "layerCount": 3}
    assert (
        client.put(
            f"/api/v1/sessions/{other}/diorama/input", headers=headers, json=body
        ).status_code
        == 404
    )
    assert (
        client.put(
            f"/api/v1/sessions/{owner}/diorama/input", headers=own_headers, json=body
        ).status_code
        == 204
    )
    client.delete(f"/api/v1/sessions/{owner}/assets/{asset}", headers=own_headers)
    assert (
        client.put(
            f"/api/v1/sessions/{owner}/diorama/input", headers=own_headers, json=body
        ).status_code
        == 404
    )
    body["referenceAssetId"] = "ast_missing"
    assert (
        client.put(
            f"/api/v1/sessions/{other}/diorama/input", headers=headers, json=body
        ).status_code
        == 404
    )


@pytest.mark.parametrize("same_key", [False, True])
def test_parallel_requests_reserve_one_job_and_one_chance(client, paused, same_key):
    sid, headers = _start_session(client)
    if same_key:
        headers["Idempotency-Key"] = "simultaneous"
    barrier = threading.Barrier(2)

    def request():
        barrier.wait(timeout=5)
        return client.post(
            f"/api/v1/sessions/{sid}/diorama/drafts", headers=headers, json={"acknowledged": True}
        )

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: request(), range(2)))
    assert sorted(r.status_code for r in responses) == ([202, 202] if same_key else [202, 409])
    if same_key:
        assert responses[0].json() == responses[1].json()
    with SessionLocal() as db:
        assert db.query(Job).filter(Job.session_id == sid).count() == 1
        assert sc.get(db, sid).draft_used == 1
    assert len(paused) == 1


def test_database_reservation_rejects_a_stale_session_snapshot(client, session):
    sid, _ = session
    with SessionLocal() as a, SessionLocal() as b:
        sc.get(a, sid)
        sc.get(b, sid)
        first = jc.reserve(a, sid, "draft", {})
        a.commit()
        assert first is not None
        assert jc.reserve(b, sid, "draft", {}) is None
        assert sc.get(b, sid).draft_used == 1


def test_queued_draft_keeps_original_input(client, fake_ai, paused, monkeypatch):
    sid, headers = _start_session(client)
    url = f"/api/v1/sessions/{sid}/diorama/input"
    client.put(
        url, headers=headers, json={"artStyle": "ghibli", "decoration": "original", "layerCount": 3}
    )
    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts", headers=headers, json={"acknowledged": True}
    )
    assert r.status_code == 202
    client.put(
        url, headers=headers, json={"artStyle": "disney", "decoration": "changed", "layerCount": 5}
    )
    prompts = []

    def record(text, reference=None, orientation="landscape"):
        prompts.append(text)
        return fake_ai.generate_draft(text, reference, orientation=orientation)

    monkeypatch.setattr(openai_client, "generate_draft", record)
    _run(*paused[-1])
    assert "Scene details: original" in prompts[0]
    assert "changed" not in prompts[0]
    assert "exactly 3 standing layers" in prompts[0]


def test_queued_blueprint_keeps_selected_draft_and_layer_count(client, fake_ai, paused):
    sid, headers = _start_session(client)
    draft = generate(client, sid, headers, paused, "drafts")
    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints", headers=headers, json={"acknowledged": True}
    )
    assert r.status_code == 202
    with SessionLocal() as db:
        original = dc.get(db, draft["draftId"])
        other = dc.create(db, sid, 2, "other", original.image_path, original.thumb_path)
        dc.set_selected(db, sid, other.id)
        db.commit()
    client.put(
        f"/api/v1/sessions/{sid}/diorama/input",
        headers=headers,
        json={"artStyle": "disney", "layerCount": 5},
    )
    _run(*paused[-1])
    with SessionLocal() as db:
        bp = bc.latest(db, sid)
        assert bp.draft_id == draft["draftId"]
        assert len(bc.layers(db, bp.id)) == 4


@pytest.mark.parametrize("change", ["draft", "layer_count"])
def test_partial_regeneration_requires_a_compatible_blueprint(client, fake_ai, paused, change):
    sid, headers, _ = ready_blueprint(client, paused)
    if change == "draft":
        with SessionLocal() as db:
            original = dc.get_selected(db, sid)
            other = dc.create(db, sid, 2, "other", original.image_path, None)
            dc.set_selected(db, sid, other.id)
            db.commit()
    else:
        client.put(
            f"/api/v1/sessions/{sid}/diorama/input",
            headers=headers,
            json={"artStyle": "ghibli", "layerCount": 5},
        )
    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints",
        headers=headers,
        json={"targetLayer": 1, "layerEditText": "edit"},
    )
    assert r.status_code == 400
    with SessionLocal() as db:
        assert sc.get(db, sid).bp_used == 1


def test_reused_layers_survive_expiration_of_the_source_blueprint(
    client, fake_ai, paused, storage_root
):
    from app.core.cleanup import purge_expired_results

    sid, headers, original = ready_blueprint(client, paused)
    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints",
        headers=headers,
        json={"targetLayer": 1, "layerEditText": "edit"},
    )
    assert r.status_code == 202
    _run(*paused[-1])
    assert fake_ai.split_calls == 5
    with SessionLocal() as db:
        old = bc.layers(db, original["blueprintId"])[0]
        new = bc.layers(db, bc.latest(db, sid).id)[0]
        assert old.image_path != new.image_path
        assert (storage_root / old.image_path).read_bytes() == (
            storage_root / new.image_path
        ).read_bytes()
        new_path = storage_root / new.image_path
        bc.get(db, original["blueprintId"]).created_at = datetime.now() - timedelta(days=8)
        db.commit()
    purge_expired_results()
    assert new_path.is_file()


def test_reset_during_ai_call_does_not_recreate_files(
    client, fake_ai, paused, monkeypatch, storage_root
):
    sid, headers = _start_session(client)
    entered, release = threading.Event(), threading.Event()

    def slow(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return fake_ai.generate_draft(*args, **kwargs)

    monkeypatch.setattr(openai_client, "generate_draft", slow)
    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts", headers=headers, json={"acknowledged": True}
    )
    assert r.status_code == 202
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(_run, *paused[-1])
        try:
            assert entered.wait(5)
            fresh = reset(client, sid)
        finally:
            release.set()
        future.result(timeout=10)
    assert not (storage_root / sid).exists()
    assert client.get(f"/api/v1/sessions/{sid}", headers=headers).status_code == 404
    assert (
        client.get(f"/api/v1/sessions/{fresh}", headers={"X-Session-Id": fresh}).status_code == 200
    )
    with SessionLocal() as db:
        assert jc.get(db, r.json()["jobId"]).status == "cancelled"
        assert sc.get(db, sid).active_job_id is None
        assert sc.get_input(db, sid).decoration == ""


def test_reset_removes_pdf_pieces_and_queued_final(client, fake_ai, paused, storage_root):
    sid, headers, bp = ready_blueprint(client, paused)
    url = f"/api/v1/sessions/{sid}/diorama/blueprints/{bp['blueprintId']}/confirm"
    r = client.post(url, headers=headers, json={"confirmed": True})
    assert r.status_code == 202
    _run(*paused[-1])
    pdf = Path(
        client.get(f"/api/v1/sessions/{sid}/diorama/final", headers=headers).json()["savedPath"]
    )
    assert pdf.is_file()
    reset(client, sid)
    assert not pdf.exists()
    assert not (storage_root / sid).exists()
    _run(*paused[-1])
    assert not pdf.exists()


def test_reset_cancels_a_queued_final_before_it_runs(client, fake_ai, paused, output_root):
    sid, headers, bp = ready_blueprint(client, paused)
    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints/{bp['blueprintId']}/confirm",
        headers=headers,
        json={"confirmed": True},
    )
    assert r.status_code == 202
    reset(client, sid)
    _run(*paused[-1])
    assert not list(output_root.glob("*.pdf"))
    with SessionLocal() as db:
        assert jc.get(db, r.json()["jobId"]).status == "cancelled"


def test_reset_during_layer_generation_cannot_restore_blueprint(
    client, fake_ai, paused, monkeypatch, storage_root
):
    sid, headers = _start_session(client)
    generate(client, sid, headers, paused, "drafts")
    entered, release = threading.Event(), threading.Event()

    def slow(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return fake_ai.split_layer(*args, **kwargs)

    monkeypatch.setattr(openai_client, "split_layer", slow)
    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints", headers=headers, json={"acknowledged": True}
    )
    assert r.status_code == 202
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(_run, *paused[-1])
        try:
            assert entered.wait(5)
            reset(client, sid)
        finally:
            release.set()
        future.result(timeout=10)
    assert not (storage_root / sid).exists()
    with SessionLocal() as db:
        assert bc.latest(db, sid) is None
        assert jc.get(db, r.json()["jobId"]).status == "cancelled"


def test_deletion_helpers_reject_paths_outside_their_roots(tmp_path):
    from app.core.files import remove_session_storage, unlink_output, unlink_storage

    unrelated = tmp_path / "unrelated.pdf"
    unrelated.write_bytes(b"keep")
    unlink_output(str(unrelated))
    unlink_storage(str(unrelated))
    assert unrelated.read_bytes() == b"keep"
    with pytest.raises(ValueError):
        remove_session_storage("..")


def test_empty_layer_fails_and_refunds_the_blueprint(client, fake_ai, paused, monkeypatch):
    sid, headers = _start_session(client)
    generate(client, sid, headers, paused, "drafts")
    monkeypatch.setattr(openai_client, "split_layer", lambda **_: _png([]))
    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints", headers=headers, json={"acknowledged": True}
    )
    _run(*paused[-1])
    with SessionLocal() as db:
        assert jc.get(db, r.json()["jobId"]).error_code == "LAYOUT_FAILED"
        assert sc.get(db, sid).bp_used == 0


def test_queued_job_does_not_call_ai_after_session_expiry(client, fake_ai, paused):
    sid, headers = _start_session(client)
    r = client.post(f"/api/v1/sessions/{sid}/diorama/drafts", headers=headers, json={})
    assert r.status_code == 202
    with SessionLocal() as db:
        sc.get(db, sid).expires_at = datetime.now() - timedelta(seconds=1)
        db.commit()
    _run(*paused[-1])
    assert fake_ai.draft_calls == 0
    with SessionLocal() as db:
        assert jc.get(db, r.json()["jobId"]).status == "cancelled"
        assert sc.get(db, sid).state == "expired"
        assert sc.get(db, sid).active_job_id is None


def test_result_ttl_removes_output_pdf(client, fake_ai, paused):
    from app.core.cleanup import purge_expired_results

    sid, headers, bp = ready_blueprint(client, paused)
    client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints/{bp['blueprintId']}/confirm",
        headers=headers,
        json={"confirmed": True},
    )
    _run(*paused[-1])
    with SessionLocal() as db:
        row = bc.get(db, bp["blueprintId"])
        pdf = Path(row.pdf_path)
        row.created_at = datetime.now() - timedelta(days=8)
        db.commit()
    purge_expired_results()
    assert not pdf.exists()
    with SessionLocal() as db:
        assert bc.get(db, bp["blueprintId"]).pdf_path is None


def test_missing_piece_fails_final_without_publishing_pdf(client, fake_ai, paused, output_root):
    sid, headers, bp = ready_blueprint(client, paused)
    with SessionLocal() as db:
        layer = bc.layers(db, bp["blueprintId"])[1]
        pieces = json.loads(layer.pieces_json)
        pieces[0]["widthMm"] = 500
        layer.pieces_json = json.dumps(pieces)
        db.commit()
    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints/{bp['blueprintId']}/confirm",
        headers=headers,
        json={"confirmed": True},
    )
    assert r.status_code == 202
    _run(*paused[-1])
    job = client.get(f"/api/v1/jobs/{r.json()['jobId']}", headers=headers).json()
    assert job["status"] == "failed"
    assert job["error"]["code"] == "LAYOUT_FAILED"
    assert not list(output_root.glob("*.pdf"))
    state = client.get(f"/api/v1/sessions/{sid}", headers=headers).json()
    assert state["state"] == "blueprinting"
    assert state["activeJobId"] is None


def test_layout_failure_refunds_blueprint_quota(client, fake_ai, paused, monkeypatch):
    from app.papercraft.layout import SheetPlan

    sid, headers = _start_session(client)
    generate(client, sid, headers, paused, "drafts")
    monkeypatch.setattr(blueprint_service, "plan", lambda _: SheetPlan(1, [], leftover=["piece-1"]))
    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints", headers=headers, json={"acknowledged": True}
    )
    _run(*paused[-1])
    with SessionLocal() as db:
        assert jc.get(db, r.json()["jobId"]).error_code == "LAYOUT_FAILED"
        assert sc.get(db, sid).bp_used == 0
        assert sc.get(db, sid).active_job_id is None
