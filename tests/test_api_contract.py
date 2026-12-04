from datetime import datetime, timedelta
from io import BytesIO

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.core.db import SessionLocal
from app.core.security import sign_url
from app.core.static import SPAStaticFiles
from app.crud import job as jc
from app.models import Asset, Job
from tests.test_pipeline_e2e import _start_session
from tests.test_regressions import generate, ready_blueprint


def test_catalog_prices_and_thumbnails_are_available(client):
    programs = client.get("/api/v1/catalog/programs").json()
    assert [item["price"] for item in programs] == [22000, 30000, 18000, 26000]
    for style in client.get("/api/v1/catalog/diorama/options").json()["artStyles"]:
        response = client.get(style["thumbUrl"])
        assert response.status_code == 200
        assert "image/svg+xml" in response.headers["content-type"]


def test_draft_body_is_optional_and_inline_input_is_supported(client, fake_ai, paused):
    sid, headers = _start_session(client)
    url = f"/api/v1/sessions/{sid}/diorama/drafts"
    response = client.post(url, headers=headers)
    assert response.status_code == 202
    from app.core.queue import _run

    _run(*paused[-1])
    response = client.post(url, headers=headers, json={"decoration": "inline", "layerCount": 4})
    assert response.status_code == 202
    with SessionLocal() as db:
        hint = jc.result_hint(db, response.json()["jobId"])
        assert hint["input"]["decoration"] == "inline"
        assert hint["input"]["layerCount"] == 4


def test_generation_requires_intro_and_blueprint_acknowledgements(client, fake_ai, paused):
    sid = client.post("/api/v1/sessions").json()["sessionId"]
    headers = {"X-Session-Id": sid}
    client.put(
        f"/api/v1/sessions/{sid}/diorama/input", headers=headers, json={"artStyle": "ghibli"}
    )
    assert client.post(f"/api/v1/sessions/{sid}/diorama/drafts", headers=headers).status_code == 400
    sid, headers = _start_session(client)
    generate(client, sid, headers, paused, "drafts")
    url = f"/api/v1/sessions/{sid}/diorama/blueprints"
    assert client.post(url, headers=headers, json={"acknowledged": False}).status_code == 400
    assert client.post(url, headers=headers, json={"acknowledged": True}).status_code == 202
    state = client.get(f"/api/v1/sessions/{sid}", headers=headers).json()
    assert state["acknowledged"]["beforeBlueprint"] is True


@pytest.mark.parametrize("body", [{}, {"confirmed": False}])
def test_confirmation_requires_explicit_true(client, fake_ai, paused, body):
    sid, headers, bp = ready_blueprint(client, paused)
    response = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints/{bp['blueprintId']}/confirm",
        headers=headers,
        json=body,
    )
    assert response.status_code == 400
    with SessionLocal() as db:
        assert db.query(Job).filter_by(session_id=sid, kind="final").count() == 0


def test_grant_array_is_atomic_and_rejects_bad_items(client, session):
    sid, headers = session
    token = client.post("/api/v1/admin/auth", json={"password": "1234"}).json()["adminToken"]
    admin = {"Authorization": f"Bearer {token}"}
    url = f"/api/v1/admin/sessions/{sid}/grants"
    response = client.post(
        url,
        headers=admin,
        json=[{"kind": "draft", "amount": 1}, {"kind": "blueprint", "amount": 2}],
    )
    assert response.status_code == 200
    assert response.json()["quotas"] == {
        "draft": {"used": 0, "limit": 4},
        "blueprint": {"used": 0, "limit": 5},
    }
    response = client.post(
        url,
        headers=admin,
        json=[{"kind": "draft", "amount": 1}, {"kind": "blueprint", "amount": -1}],
    )
    assert response.status_code == 400
    assert (
        client.get(f"/api/v1/sessions/{sid}", headers=headers).json()["quotas"]["draft"]["limit"]
        == 4
    )


def test_non_ascii_admin_password_is_an_auth_failure(client):
    assert client.post("/api/v1/admin/auth", json={"password": "틀린 비밀번호"}).status_code == 401


def test_unknown_api_and_missing_files_use_the_error_envelope(client):
    for path in ("/api/v1/missing", "/static/missing.png"):
        response = client.get(path)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "NOT_FOUND"


def test_spa_routes_fall_back_but_missing_assets_do_not(tmp_path):
    (tmp_path / "index.html").write_text("<h1>Frontend</h1>", encoding="utf-8")
    app = FastAPI()
    app.mount("/", SPAStaticFiles(directory=tmp_path, html=True))
    with TestClient(app) as client:
        assert client.get("/diorama/blueprints").text == "<h1>Frontend</h1>"
        assert client.get("/assets/missing.js").status_code == 404
        assert client.get("/api/v1/missing").status_code == 404


def test_image_mime_spoofing_is_rejected(client, session):
    sid, headers = session
    raw = BytesIO()
    Image.new("RGB", (20, 20)).save(raw, "GIF")
    response = client.post(
        f"/api/v1/sessions/{sid}/assets",
        headers=headers,
        files={"file": ("photo.png", raw.getvalue(), "image/png")},
    )
    assert response.status_code == 400


def test_asset_ttl_starts_at_session_expiry(client, session, storage_root):
    from app.core.cleanup import purge_expired_assets
    from app.crud import session as sc

    sid, _ = session
    path = storage_root / sid / "assets" / "photo.png"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"photo")
    with SessionLocal() as db:
        db.add(
            Asset(
                id="ast_old",
                session_id=sid,
                path=str(path.relative_to(storage_root)),
                width=1,
                height=1,
                created_at=datetime.now() - timedelta(hours=30),
            )
        )
        db.commit()
    assert purge_expired_assets() == 0
    assert path.is_file()
    with SessionLocal() as db:
        sc.get(db, sid).expires_at = datetime.now() - timedelta(hours=25)
        db.commit()
    assert purge_expired_assets() == 1
    assert not path.exists()


def test_openapi_exports_error_codes_and_generation_response_types(client):
    schemas = client.get("/openapi.json").json()["components"]["schemas"]
    assert "LAYOUT_FAILED" in schemas["ErrorCode"]["enum"]
    assert "BlueprintCreateResponse" in schemas
    assert "BlueprintConfirmResponse" in schemas


def test_signed_urls_still_work_with_spa_mount(client, storage_root):
    (storage_root / "example.png").write_bytes(b"example")
    assert client.get(sign_url("example.png")).content == b"example"
