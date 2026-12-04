import base64
import threading
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from types import SimpleNamespace

import httpx2
import pytest
from PIL import Image

from app.core.db import SessionLocal
from app.core.errors import UpstreamFailed
from app.crud import blueprint as bc
from app.crud import session as sc
from app.models import Asset
from app.services import openai_client
from app.services.openai_client import moderate_image as real_moderate_image
from tests.test_regressions import ready_blueprint, reset


def photo():
    data = BytesIO()
    Image.new("RGB", (50, 30), "blue").save(data, format="PNG")
    return data.getvalue()


def upload(client, sid, headers):
    return client.post(
        f"/api/v1/sessions/{sid}/assets",
        headers=headers,
        files={"file": ("photo.png", photo(), "image/png")},
    )


@pytest.fixture
def moderation_api(monkeypatch):
    calls = []
    outcome = SimpleNamespace(results=[SimpleNamespace(flagged=False)])

    def create(**kwargs):
        calls.append(kwargs)
        if isinstance(outcome.result, Exception):
            raise outcome.result
        return outcome.result

    outcome.result = outcome
    client = SimpleNamespace(moderations=SimpleNamespace(create=create))
    client.with_options = lambda **kwargs: client
    monkeypatch.setattr(openai_client, "_client", lambda: client)
    monkeypatch.setattr(openai_client, "moderate_image", real_moderate_image)
    return calls, outcome


def test_restored_photo_gets_a_fresh_downloadable_url(client, session, monkeypatch):
    from app.core import security

    now = [security.time.time()]
    monkeypatch.setattr(security.time, "time", lambda: now[0])
    sid, headers = session
    asset = upload(client, sid, headers).json()
    client.put(
        f"/api/v1/sessions/{sid}/diorama/input",
        headers=headers,
        json={"referenceAssetId": asset["assetId"]},
    )
    now[0] += 3600
    restored = client.get(f"/api/v1/sessions/{sid}", headers=headers).json()["referenceAsset"]
    assert restored["assetId"] == asset["assetId"]
    assert (restored["width"], restored["height"]) == (50, 30)
    assert restored["signedUrl"] != asset["signedUrl"]
    assert client.get(asset["signedUrl"]).status_code == 400
    assert client.get(restored["signedUrl"]).status_code == 200


@pytest.mark.parametrize("damage", ["foreign", "deleted", "missing_file"])
def test_restore_does_not_expose_an_unavailable_or_foreign_photo(
    client, session, storage_root, damage
):
    sid, headers = session
    asset = upload(client, sid, headers).json()
    client.put(
        f"/api/v1/sessions/{sid}/diorama/input",
        headers=headers,
        json={"referenceAssetId": asset["assetId"]},
    )
    other = client.post("/api/v1/sessions").json()["sessionId"]
    with SessionLocal() as db:
        record = db.get(Asset, asset["assetId"])
        if damage == "foreign":
            record.session_id = other
        elif damage == "deleted":
            from datetime import datetime

            record.deleted_at = datetime.now()
        else:
            (storage_root / record.path).unlink()
        db.commit()
    response = client.get(f"/api/v1/sessions/{sid}", headers=headers)
    assert response.status_code == 200
    assert response.json()["referenceAsset"] is None


def test_unfinished_blueprints_are_hidden_from_session_restore(client, fake_ai, paused):
    sid, headers, result = ready_blueprint(client, paused)
    with SessionLocal() as db:
        good = bc.get(db, result["blueprintId"])
        bc.create(db, sid, good.draft_id, 2, None, "", "incomplete")
        db.commit()
    restored = client.get(f"/api/v1/sessions/{sid}", headers=headers).json()
    assert [bp["blueprintId"] for bp in restored["blueprints"]] == [result["blueprintId"]]


@pytest.mark.parametrize("flagged", [False, True])
def test_image_moderation_controls_upload_and_cleans_rejected_files(
    client, session, storage_root, moderation_api, flagged
):
    calls, outcome = moderation_api
    outcome.results[0].flagged = flagged
    sid, headers = session
    response = upload(client, sid, headers)
    assert response.status_code == (422 if flagged else 201)
    if flagged:
        assert response.json()["error"]["code"] == "CONTENT_REJECTED"
    assert calls[0]["model"] == "omni-moderation-latest"
    payload = calls[0]["input"][0]["image_url"]["url"]
    assert payload.startswith("data:image/png;base64,")
    assert base64.b64decode(payload.split(",", 1)[1]).startswith(b"\x89PNG")
    with SessionLocal() as db:
        assert db.query(Asset).count() == (0 if flagged else 1)
    assert len(list(storage_root.rglob("*.png"))) == (0 if flagged else 1)


def test_moderation_failure_rejects_upload_and_removes_file(
    client, session, storage_root, moderation_api
):
    calls, outcome = moderation_api
    from openai import APIStatusError

    outcome.result = APIStatusError(
        "denied",
        response=httpx2.Response(401, request=httpx2.Request("POST", "https://example.invalid")),
        body={},
    )
    sid, headers = session
    response = upload(client, sid, headers)
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "UPSTREAM_FAILED"
    assert len(calls) == 1
    assert not list(storage_root.rglob("*.png"))
    with SessionLocal() as db:
        assert db.query(Asset).count() == 0
        assert sc.get_input(db, sid).reference_asset_id is None


@pytest.mark.parametrize("results", [[], [SimpleNamespace(flagged="false")], [SimpleNamespace()]])
def test_malformed_moderation_responses_do_not_pass(tmp_path, moderation_api, results):
    _, outcome = moderation_api
    outcome.result = SimpleNamespace(results=results)
    path = tmp_path / "photo.png"
    path.write_bytes(photo())
    with pytest.raises(UpstreamFailed):
        real_moderate_image(str(path))


def test_staff_reset_during_moderation_does_not_restore_the_old_photo(
    client, session, storage_root, monkeypatch
):
    entered = threading.Event()
    release = threading.Event()

    def inspect(path):
        entered.set()
        assert release.wait(timeout=10)
        return False

    monkeypatch.setattr(openai_client, "moderate_image", inspect)
    sid, headers = session
    with ThreadPoolExecutor(2) as pool:
        pending = pool.submit(upload, client, sid, headers)
        try:
            assert entered.wait(timeout=5)
            pool.submit(reset, client, sid).result(timeout=5)
        finally:
            release.set()
        assert pending.result(timeout=5).status_code == 404
    assert not (storage_root / sid).exists()
    with SessionLocal() as db:
        assert db.query(Asset).filter(Asset.session_id == sid).count() == 0
