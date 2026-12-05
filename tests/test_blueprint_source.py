import pytest

from app.core.db import SessionLocal
from app.core.queue import _run
from app.crud import blueprint as bc
from app.crud import draft as dc
from app.crud import job as jc
from app.crud import session as sc
from app.models import Job
from app.services import pipeline, prompt
from tests.test_pipeline_e2e import _start_session
from tests.test_regressions import generate, ready_blueprint


def _request(client, sid, headers, **body):
    return client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints",
        headers=headers,
        json={
            "targetLayer": 0,
            "layerEditText": "Make the dress red",
            "acknowledged": True,
            **body,
        },
    )


def _finish(client, headers, paused, response):
    assert response.status_code == 202, response.text
    assert response.json()["jobId"] is not None
    _run(*paused[-1])
    job = client.get(f"/api/v1/jobs/{response.json()['jobId']}", headers=headers).json()
    assert job["status"] == "succeeded", job
    return job["result"]


def test_explicit_source_branches_from_that_version_and_ignores_current_input(
    client, fake_ai, paused
):
    sid, headers, source = ready_blueprint(client, paused)
    latest = _finish(
        client,
        headers,
        paused,
        _request(client, sid, headers, targetLayer=1, layerEditText="Make the plant blue"),
    )
    client.put(
        f"/api/v1/sessions/{sid}/diorama/input",
        headers=headers,
        json={"artStyle": "disney", "layerCount": 5, "orientation": "portrait"},
    )
    new_draft = generate(client, sid, headers, paused, "drafts")
    selected = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts/{new_draft['draftId']}/select", headers=headers
    )
    assert selected.status_code == 204
    response = _request(client, sid, headers, sourceBlueprintId=source["blueprintId"])
    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        hint = jc.result_hint(db, response.json()["jobId"])
        assert hint["draftId"] == source["draftId"] != new_draft["draftId"]
        assert hint["layerCount"] == 3
        assert hint["previousBlueprintId"] == source["blueprintId"]
        assert hint["orientation"] == "landscape"
        assert hint["artStyle"] == "ghibli"
    result = _finish(client, headers, paused, response)
    assert result["draftId"] == source["draftId"]
    assert result["layerCount"] == 3
    with SessionLocal() as db:
        old = bc.layers(db, source["blueprintId"])
        newest = bc.layers(db, latest["blueprintId"])
        actual = bc.layers(db, result["blueprintId"])
        assert newest[2].input_hash != old[2].input_hash
        for index in (0, 2, 3):
            assert actual[index].input_hash == old[index].input_hash
            assert pipeline.storage_path(actual[index].image_path).read_bytes() == (
                pipeline.storage_path(old[index].image_path).read_bytes()
            )
        assert fake_ai.layer_edit_inputs[-1]["source"] == str(
            pipeline.storage_path(old[1].image_path)
        )
        assert pipeline.loads(bc.get(db, result["blueprintId"]).spec_json)["layerEdits"] == {
            "1": ["Make the dress red"]
        }
        assert dc.get_selected(db, sid).id == new_draft["draftId"]
        assert sc.get_input(db, sid).layer_count == 5
    assert fake_ai.plan_calls == 1
    assert fake_ai.style_prompts[-1] == prompt.style_prompt("ghibli")
    repeated = _request(client, sid, headers, sourceBlueprintId=source["blueprintId"])
    assert repeated.status_code == 202
    assert repeated.json()["reused"] is True
    assert repeated.json()["blueprintNo"] == result["no"]


def test_target_range_uses_source_layer_count_even_without_a_selected_draft(
    client, fake_ai, paused
):
    sid, headers = _start_session(client)
    client.put(
        f"/api/v1/sessions/{sid}/diorama/input",
        headers=headers,
        json={"artStyle": "ghibli", "layerCount": 5},
    )
    generate(client, sid, headers, paused, "drafts")
    source = generate(client, sid, headers, paused, "blueprints")
    client.put(f"/api/v1/sessions/{sid}/diorama/input", headers=headers, json={"layerCount": 3})
    with SessionLocal() as db:
        dc.get(db, source["draftId"]).selected = False
        db.commit()
    response = _request(
        client,
        sid,
        headers,
        sourceBlueprintId=source["blueprintId"],
        targetLayer=4,
        layerEditText="Make the sky blue",
    )
    result = _finish(client, headers, paused, response)
    assert result["layerCount"] == 5
    assert result["draftId"] == source["draftId"]
    assert fake_ai.split_roles[-1] == "back"
    invalid = _request(client, sid, headers, sourceBlueprintId=source["blueprintId"], targetLayer=5)
    assert invalid.status_code == 400
    assert invalid.json()["error"]["code"] == "INVALID_INPUT"


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "foreign",
        "scene_policy",
        "panel_policy",
        "plan",
        "structure",
        "image",
        "unfinished",
    ],
)
def test_invalid_explicit_source_never_falls_back_or_consumes_quota(client, fake_ai, paused, fault):
    sid, headers, source = ready_blueprint(client, paused)
    latest = _finish(
        client,
        headers,
        paused,
        _request(client, sid, headers, layerEditText="Make the dress blue"),
    )
    other, _ = _start_session(client)
    source_id = source["blueprintId"]
    with SessionLocal() as db:
        bp = bc.get(db, source_id)
        spec = pipeline.loads(bp.spec_json)
        if fault == "missing":
            source_id = "bp_missing"
        elif fault == "foreign":
            bp.session_id = other
        elif fault == "scene_policy":
            spec["scenePlanPolicy"] = "outdated"
            bp.spec_json = pipeline.dumps(spec)
        elif fault == "panel_policy":
            spec["panelSizePolicy"] = "outdated"
            bp.spec_json = pipeline.dumps(spec)
        elif fault == "plan":
            bp.spec_json = "not-json"
        elif fault == "structure":
            bc.layers(db, bp.id)[1].role = "back"
        elif fault == "image":
            pipeline.storage_path(bc.layers(db, bp.id)[2].image_path).unlink()
        elif fault == "unfinished":
            bp.preview_path = None
        db.commit()
        assert all(
            pipeline.storage_path(layer.image_path).is_file()
            for layer in bc.layers(db, latest["blueprintId"])
        )
        before = db.query(Job).filter_by(session_id=sid, kind="blueprint").count()
    calls, queued = fake_ai.split_calls, len(paused)
    response = _request(client, sid, headers, sourceBlueprintId=source_id)
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "INVALID_INPUT"
    assert len(paused) == queued
    assert fake_ai.split_calls == calls
    with SessionLocal() as db:
        sess = sc.get(db, sid)
        assert sess.bp_used == 2
        assert sess.active_job_id is None
        assert db.query(Job).filter_by(session_id=sid, kind="blueprint").count() == before


def test_source_id_requires_a_partial_target(client, fake_ai, paused):
    sid, headers = _start_session(client)
    response = _request(client, sid, headers, sourceBlueprintId="bp_missing", targetLayer=None)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_INPUT"
    assert not paused


def test_schema_exposes_optional_camel_case_source_id(client):
    schema = client.get("/openapi.json").json()["components"]["schemas"]["BlueprintCreateRequest"]
    assert "sourceBlueprintId" in schema["properties"]
    assert "sourceBlueprintId" not in schema.get("required", [])
