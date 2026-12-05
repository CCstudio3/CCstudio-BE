import base64
from pathlib import Path
from types import SimpleNamespace

from app.core.db import SessionLocal
from app.core.queue import _run
from app.crud import blueprint as bc
from app.crud import draft as dc
from app.services import openai_client, pipeline
from tests.test_pipeline_e2e import _start_session
from tests.test_regressions import generate, ready_blueprint


def _revise(client, sid, headers, paused, text, **extra):
    response = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        headers=headers,
        json={"includeExtraRequest": True, "extraRequest": text, **extra},
    )
    assert response.status_code == 202, response.text
    _run(*paused[-1])
    job = client.get(f"/api/v1/jobs/{response.json()['jobId']}", headers=headers).json()
    assert job["status"] == "succeeded", job
    return job["result"]


def test_consecutive_draft_edits_use_the_previous_image_and_keep_prior_requests(
    client, fake_ai, paused
):
    sid, headers = _start_session(client)
    original = generate(client, sid, headers, paused, "drafts")
    first = _revise(client, sid, headers, paused, "Make the dress blue")
    last = _revise(client, sid, headers, paused, "Make the tree larger")
    with SessionLocal() as db:
        before, middle, after = [dc.get(db, item["draftId"]) for item in (original, first, last)]
        assert fake_ai.draft_references[1] == str(pipeline.storage_path(before.image_path))
        assert fake_ai.draft_references[2] == str(pipeline.storage_path(middle.image_path))
        assert dc.get_selected(db, sid).id == after.id
        assert pipeline.loads(after.context_json)["edits"] == [
            "Make the dress blue",
            "Make the tree larger",
        ]
        assert pipeline.loads(before.context_json)["edits"] == []
    assert "1. Make the dress blue" in fake_ai.draft_prompts[-1]
    assert "CURRENT requested change ONLY: Make the tree larger" in fake_ai.draft_prompts[-1]
    repeated = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        headers=headers,
        json={"includeExtraRequest": True, "extraRequest": "Make the tree larger"},
    )
    assert repeated.json()["reused"] is True
    assert repeated.json()["draft"]["draftId"] == last["draftId"]
    assert fake_ai.draft_calls == 3


def test_explicit_base_draft_branches_from_the_chosen_version(client, fake_ai, paused):
    sid, headers = _start_session(client)
    original = generate(client, sid, headers, paused, "drafts")
    _revise(client, sid, headers, paused, "Make the dress blue")
    branch = _revise(
        client, sid, headers, paused, "Make the dress red", baseDraftId=original["draftId"]
    )
    assert "Make the dress blue" not in fake_ai.draft_prompts[-1]
    with SessionLocal() as db:
        assert pipeline.loads(dc.get(db, branch["draftId"]).context_json)["edits"] == [
            "Make the dress red"
        ]


def test_another_sessions_draft_cannot_be_used_for_editing(client, fake_ai, paused):
    sid, headers = _start_session(client)
    original = generate(client, sid, headers, paused, "drafts")
    other, other_headers = _start_session(client)
    response = client.post(
        f"/api/v1/sessions/{other}/diorama/drafts",
        headers=other_headers,
        json={
            "includeExtraRequest": True,
            "extraRequest": "Change colour",
            "baseDraftId": original["draftId"],
        },
    )
    assert response.status_code == 400
    assert fake_ai.draft_calls == 1


def test_a_changed_style_starts_fresh_instead_of_using_an_incompatible_draft(
    client, fake_ai, paused
):
    sid, headers = _start_session(client)
    generate(client, sid, headers, paused, "drafts")
    revised = _revise(client, sid, headers, paused, "Make the tree larger", artStyle="disney")
    assert revised["artStyle"] == "disney"
    assert fake_ai.draft_references[-1] is None
    assert "CURRENT accepted draft to edit" not in fake_ai.draft_prompts[-1]


def test_legacy_images_keep_visible_edits_without_guessing_their_style(client, fake_ai, paused):
    sid, headers = _start_session(client)
    original = generate(client, sid, headers, paused, "drafts")
    with SessionLocal() as db:
        old = dc.get(db, original["draftId"])
        old.context_json, old.art_style, old.input_hash = None, None, "old-prompt-version"
        path = old.image_path
        db.commit()
    revised = _revise(client, sid, headers, paused, "Make the tree larger")
    assert fake_ai.draft_references[-1] == str(pipeline.storage_path(path))
    assert "CURRENT accepted draft to edit" in fake_ai.draft_prompts[-1]
    assert "Studio Ghibli-inspired" not in fake_ai.draft_prompts[-1]
    assert revised["artStyle"] is None


def test_layer_edits_use_the_last_layer_and_keep_history_and_unchanged_layers(
    client, fake_ai, paused
):
    sid, headers, original = ready_blueprint(client, paused)
    previous = original["blueprintId"]
    for number, note in enumerate(("Make the dress blue", "Make the tree larger")):
        response = client.post(
            f"/api/v1/sessions/{sid}/diorama/blueprints",
            headers=headers,
            json={"targetLayer": 0, "layerEditText": note},
        )
        assert response.status_code == 202, response.text
        _run(*paused[-1])
        job = client.get(f"/api/v1/jobs/{response.json()['jobId']}", headers=headers).json()
        assert job["status"] == "succeeded", job
        current = job["result"]["blueprintId"]
        with SessionLocal() as db:
            old, new = bc.layers(db, previous), bc.layers(db, current)
            assert fake_ai.layer_edit_inputs[-1]["source"] == str(
                pipeline.storage_path(old[1].image_path)
            )
            for index in (0, 2, 3):
                assert pipeline.storage_path(old[index].image_path).read_bytes() == (
                    pipeline.storage_path(new[index].image_path).read_bytes()
                )
            edits = pipeline.loads(bc.get(db, current).spec_json)["layerEdits"]["1"]
            assert edits == ["Make the dress blue", "Make the tree larger"][: number + 1]
        previous = current
    assert fake_ai.layer_edit_inputs[-1]["history"] == ["Make the dress blue"]
    assert fake_ai.split_calls == 6
    repeated = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints",
        headers=headers,
        json={"targetLayer": 0, "layerEditText": "Make the tree larger"},
    )
    assert repeated.json()["reused"] is True
    assert fake_ai.split_calls == 6


def test_sdk_receives_current_layer_first_and_source_draft_second(tmp_path, monkeypatch):
    layer, draft = tmp_path / "layer.png", tmp_path / "draft.png"
    layer.write_bytes(b"previous-layer")
    draft.write_bytes(b"original-draft")
    captured = {}

    def edit(**kwargs):
        captured["inputs"] = [Path(file.name).read_bytes() for file in kwargs["image"]]
        captured["prompt"] = kwargs["prompt"]
        return SimpleNamespace(data=[SimpleNamespace(b64_json=base64.b64encode(b"result"))])

    monkeypatch.setattr(
        openai_client, "_client", lambda: SimpleNamespace(images=SimpleNamespace(edit=edit))
    )
    assert (
        openai_client.split_layer(
            str(draft),
            1,
            3,
            "mid",
            "hand-drawn",
            edit_note="Make the tree larger",
            previous_layer_path=str(layer),
            edit_history=["Make the dress blue"],
        )
        == b"result"
    )
    assert captured["inputs"] == [b"previous-layer", b"original-draft"]
    assert "Edit Image 1" in captured["prompt"]
    assert "1. Make the dress blue" in captured["prompt"]
    assert "CURRENT requested change ONLY: Make the tree larger" in captured["prompt"]
