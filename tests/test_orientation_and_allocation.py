import base64
import json
from io import BytesIO
from types import SimpleNamespace

import pytest

from app.core.db import SessionLocal
from app.core.errors import UpstreamFailed
from app.core.queue import _run
from app.crud import blueprint as bc
from app.crud import draft as dc
from app.crud import session as sc
from app.papercraft.constants import scene_dimensions
from app.services import openai_client, pipeline, prompt
from app.services.scene_plan import LayerReview, ScenePlan
from tests.test_pipeline_e2e import _png, _start_session
from tests.test_regressions import generate, ready_blueprint


def test_orientation_api_preserves_input_and_omitted_orientation(client):
    sid, headers = _start_session(client)
    url = f"/api/v1/sessions/{sid}/diorama/orientation"
    response = client.patch(url, headers=headers, json={"orientation": "portrait"})
    assert response.status_code == 200
    assert response.json() == {"orientation": "portrait"}
    state = client.get(f"/api/v1/sessions/{sid}", headers=headers).json()
    assert state["input"]["orientation"] == "portrait"
    assert state["input"]["artStyle"] == "ghibli"
    client.put(
        f"/api/v1/sessions/{sid}/diorama/input", headers=headers, json={"artStyle": "disney"}
    )
    state = client.get(f"/api/v1/sessions/{sid}", headers=headers).json()
    assert state["input"]["orientation"] == "portrait"
    assert client.patch(url, headers=headers, json={"orientation": "sideways"}).status_code == 400
    assert (
        client.patch(
            url, headers={"X-Session-Id": "other"}, json={"orientation": "landscape"}
        ).status_code
        == 404
    )


def test_orientation_is_frozen_on_queued_draft_and_changes_the_hash(client, fake_ai, paused):
    sid, headers = _start_session(client)
    url = f"/api/v1/sessions/{sid}/diorama/orientation"
    client.patch(url, headers=headers, json={"orientation": "portrait"})
    response = client.post(f"/api/v1/sessions/{sid}/diorama/drafts", headers=headers, json={})
    client.patch(url, headers=headers, json={"orientation": "landscape"})
    _run(*paused[-1])
    result = client.get(f"/api/v1/jobs/{response.json()['jobId']}", headers=headers).json()
    assert result["status"] == "succeeded"
    assert result["result"]["orientation"] == "portrait"
    assert fake_ai.orientations == ["portrait"]
    with SessionLocal() as db:
        assert dc.get_selected(db, sid).orientation == "portrait"
    again = client.post(f"/api/v1/sessions/{sid}/diorama/drafts", headers=headers, json={})
    assert again.json()["reused"] is False


def test_portrait_blueprint_uses_its_draft_orientation_even_after_switching_input(
    client, fake_ai, paused
):
    sid, headers = _start_session(client)
    url = f"/api/v1/sessions/{sid}/diorama/orientation"
    client.patch(url, headers=headers, json={"orientation": "portrait"})
    draft = generate(client, sid, headers, paused, "drafts")
    client.patch(url, headers=headers, json={"orientation": "landscape"})
    blueprint = generate(client, sid, headers, paused, "blueprints")
    assert blueprint["draftId"] == draft["draftId"]
    with SessionLocal() as db:
        layers = pipeline.layer_dicts(db, blueprint["blueprintId"])
        assert layers[0]["orientation"] == "portrait"
        assert layers[0]["pieces"][0]["widthMm"] == scene_dimensions("portrait")[2][0]
        pipeline.pieces_from_layers(layers)
    confirm = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints/{blueprint['blueprintId']}/confirm",
        headers=headers,
        json={"confirmed": True},
    )
    _run(*paused[-1])
    assert (
        client.get(f"/api/v1/jobs/{confirm.json()['jobId']}", headers=headers).json()["status"]
        == "succeeded"
    )
    assert client.patch(url, headers=headers, json={"orientation": "portrait"}).status_code == 409


def test_overall_preview_is_the_original_draft_on_job_list_and_restore(client, fake_ai, paused):
    sid, headers, result = ready_blueprint(client, paused)
    with SessionLocal() as db:
        bp = bc.get(db, result["blueprintId"])
        expected = pipeline.storage_path(dc.get(db, bp.draft_id).image_path).read_bytes()
        # Simulate an older composite preview. The response must still use the source draft.
        pipeline.storage_path(bp.preview_path).write_bytes(_png([(0, 0, 50, 50)]))
    assert client.get(result["previewUrl"]).content == expected
    listed = client.get(f"/api/v1/sessions/{sid}/diorama/blueprints", headers=headers).json()[0]
    restored = client.get(f"/api/v1/sessions/{sid}", headers=headers).json()["blueprints"][0]
    assert listed["draftId"] == restored["draftId"] == result["draftId"]
    for bp in (listed, restored):
        assert client.get(bp["previewUrl"]).content == expected


@pytest.mark.parametrize("persistent", [False, True])
def test_missing_objects_are_retried_then_failed_without_charging(
    client, fake_ai, paused, monkeypatch, persistent
):
    sid, headers = _start_session(client)
    generate(client, sid, headers, paused, "drafts")
    calls = []

    def split(**kwargs):
        if kwargs["role"] == "mid":
            calls.append(kwargs)
            if persistent or len(calls) == 1:
                return _png([(300, 180, 420, 470), (60, 90, 130, 470)])
        return fake_ai.split_layer(**kwargs)

    monkeypatch.setattr(openai_client, "split_layer", split)

    def review(*args, **kwargs):
        if kwargs.get("role", "mid") != "mid":
            return fake_ai.review_layer(*args, **kwargs)
        return LayerReview(
            missing_ids=["1-2"] if persistent or len(calls) == 1 else [],
            resized_ids=[],
            split_person_ids=[],
            merged_person_ids=[],
            unexpected_content=[],
        )

    monkeypatch.setattr(openai_client, "review_layer", review)
    request = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints", headers=headers, json={"acknowledged": True}
    )
    _run(*paused[-1])
    job = client.get(f"/api/v1/jobs/{request.json()['jobId']}", headers=headers).json()
    assert job["status"] == ("failed" if persistent else "succeeded")
    assert len(calls) == (2 if persistent else 3)
    assert "Restore all missing assigned objects: 1-2" in calls[1]["correction"]
    assert calls[0]["allocation"] == calls[1]["allocation"]
    if persistent:
        assert job["error"]["code"] == "LAYOUT_FAILED"
        assert "구성품이 누락" in job["error"]["message"]
        with SessionLocal() as db:
            assert sc.get(db, sid).bp_used == 0


def test_component_count_difference_alone_does_not_fail_a_complete_layer(
    client, fake_ai, paused, monkeypatch
):
    sid, headers = _start_session(client)
    generate(client, sid, headers, paused, "drafts")

    def split(**kwargs):
        if kwargs["role"] == "mid":
            # Semantic content can include several named parts in one standing assembly.
            return _png([(300, 180, 420, 470), (60, 90, 130, 470)])
        return fake_ai.split_layer(**kwargs)

    monkeypatch.setattr(openai_client, "split_layer", split)
    result = generate(client, sid, headers, paused, "blueprints")
    assert len(result["layers"]) == 3
    assert fake_ai.corrections == []


def test_split_person_is_retried_even_if_total_component_count_matches(
    client, fake_ai, paused, monkeypatch
):
    count = []

    def review(*args, **kwargs):
        if kwargs.get("role", "mid") != "mid":
            return fake_ai.review_layer(*args, **kwargs)
        count.append(1)
        return LayerReview(
            missing_ids=[],
            split_person_ids=["1-0"] if len(count) == 1 else [],
            resized_ids=[],
            merged_person_ids=[],
            unexpected_content=[],
        )

    monkeypatch.setattr(openai_client, "review_layer", review)
    ready_blueprint(client, paused)
    assert len(count) == 3
    assert "ONE connected cut-out: 1-0" in fake_ai.corrections[0]


def test_many_quota_grants_do_not_change_scene_allocation(client, fake_ai, paused):
    sid, headers = _start_session(client)
    token = client.post("/api/v1/admin/auth", json={"password": "1234"}).json()["adminToken"]
    for _ in range(5):
        response = client.post(
            f"/api/v1/admin/sessions/{sid}/grants",
            headers={"Authorization": f"Bearer {token}"},
            json=[{"kind": "draft", "amount": 10}, {"kind": "blueprint", "amount": 10}],
        )
        assert response.status_code == 200
    generate(client, sid, headers, paused, "drafts")
    generate(client, sid, headers, paused, "blueprints")
    with SessionLocal() as db:
        sess = sc.get(db, sid)
        assert (sess.draft_limit, sess.bp_limit, sess.bp_used) == (53, 53, 1)
    assert fake_ai.plan_calls == 1


def test_layer_review_compares_reference_and_layer_and_validates_ids(tmp_path, monkeypatch):
    from PIL import Image

    path = tmp_path / "layer.png"
    image = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    image.paste((0, 0, 0, 255), (20, 20, 100, 100))
    image.putpixel((110, 110), (0, 0, 0, 128))
    image.save(path)
    original = path.read_bytes()
    scene = ScenePlan(
        ground="sand",
        backdrop="sky",
        ground_boundary="horizon",
        ground_boundary_y=0.65,
        objects=[
            {
                "id": "p1",
                "kind": "person",
                "description": "person holding phone",
                "layer_index": 1,
                "bounds": {"x": 0.2, "y": 0.1, "width": 0.3, "height": 0.7},
            }
        ],
    )
    calls = []
    data = {
        "missing_ids": [],
        "split_person_ids": [],
        "merged_person_ids": [],
        "unexpected_content": [],
        "resized_ids": [],
        "observed_objects": [
            {"id": "p1", "bounds": {"x": 0.1, "y": 0.1, "width": 0.4, "height": 0.6}}
        ],
    }

    def create(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(output_text=json.dumps(data))

    monkeypatch.setattr(
        openai_client, "_client", lambda: SimpleNamespace(responses=SimpleNamespace(create=create))
    )
    assert openai_client.review_layer(str(path), str(path), scene, 1).correction() == ""
    content = calls[0]["input"][0]["content"]
    assert [part["type"] for part in content] == ["input_text", "input_image", "input_image"]
    assert content[0]["text"].startswith(prompt.project_context())
    assert "observed_objects" in calls[0]["text"]["format"]["schema"]["required"]
    assert "their absence from this artwork is not a defect" in content[0]["text"]
    for part in content[1:]:
        assert part["detail"] == "high"
        payload = base64.b64decode(part["image_url"].split(",", 1)[1])
        with Image.open(BytesIO(payload)) as visible:
            assert visible.mode == "RGB"
            assert visible.getpixel((0, 0)) == (255, 255, 255)
            assert visible.getpixel((30, 30)) == (0, 0, 0)
            assert visible.getpixel((110, 110)) == (127, 127, 127)
    assert path.read_bytes() == original
    data["observed_objects"] = []
    with pytest.raises(UpstreamFailed):
        openai_client.review_layer(str(path), str(path), scene, 1)
    data["observed_objects"] = [
        {"id": "p1", "bounds": {"x": 0.1, "y": 0.1, "width": 0.4, "height": 0.6}}
    ]
    data["missing_ids"] = ["not-assigned"]
    with pytest.raises(UpstreamFailed):
        openai_client.review_layer(str(path), str(path), scene, 1)


def test_partial_regeneration_reuses_the_same_object_plan(client, fake_ai, paused):
    sid, headers, _ = ready_blueprint(client, paused)
    assert fake_ai.plan_calls == 1
    request = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints",
        headers=headers,
        json={"targetLayer": 1, "layerEditText": "blue clothes"},
    )
    _run(*paused[-1])
    assert (
        client.get(f"/api/v1/jobs/{request.json()['jobId']}", headers=headers).json()["status"]
        == "succeeded"
    )
    assert fake_ai.plan_calls == 1
    assert "ALL 3 assigned" in fake_ai.allocations[-1]
    assert "horizon at 65 percent" in fake_ai.allocations[-1]


def test_scene_planner_uses_vision_and_rejects_incomplete_allocation(tmp_path, monkeypatch):
    path = tmp_path / "draft.png"
    path.write_bytes(_png([(0, 0, 100, 100)]))
    calls = []
    data = {
        "ground": "sand",
        "backdrop": "sky",
        "ground_boundary": "horizon at 60%",
        "ground_boundary_y": 0.6,
        "objects": [
            {
                "id": "person-1",
                "kind": "person",
                "description": "woman in red",
                "layer_index": 1,
                "bounds": {"x": 0.2, "y": 0.1, "width": 0.3, "height": 0.7},
            },
            {
                "id": "plant-1",
                "kind": "object",
                "description": "potted plant",
                "layer_index": 2,
                "bounds": {"x": 0.6, "y": 0.3, "width": 0.2, "height": 0.5},
            },
        ],
    }

    def create(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(output_text=json.dumps(data))

    monkeypatch.setattr(
        openai_client, "_client", lambda: SimpleNamespace(responses=SimpleNamespace(create=create))
    )
    plan = openai_client.plan_scene(str(path), 3)
    assert plan.assigned(1)[0].kind == "person"
    assert calls[0]["input"][0]["content"][1]["image_url"].startswith("data:image/png;base64,")
    assert calls[0]["text"]["format"]["strict"] is True
    schema = calls[0]["text"]["format"]["schema"]
    assert schema["$defs"]["SceneObject"]["properties"]["layer_index"]["maximum"] == 2
    instructions = calls[0]["input"][0]["content"][0]["text"]
    assert instructions.startswith(prompt.project_context())
    assert "return a JSON assembly plan" in instructions
    assert "NEVER assign held items their own entry" in instructions
    assert "Mirrors MUST be their own" in instructions
    with pytest.raises(UpstreamFailed):
        openai_client.plan_scene(str(path), 4)
    data["objects"] *= 2
    with pytest.raises(UpstreamFailed):
        openai_client.plan_scene(str(path), 3)


def test_portrait_prompts_keep_whole_people_and_allow_multiple_objects():
    text = prompt.build_draft_prompt("ghibli", "", "", 3, orientation="portrait")
    assert "3:4 portrait" in text
    assert "MULTIPLE independent cut-out pieces" in text
    assert "ONE complete" in text
    assert "4:3 landscape" not in text
    assert openai_client.image_size("portrait") == "1024x1536"
    assert openai_client.image_size("landscape") == "1536x1024"
    with pytest.raises(ValueError):
        ScenePlan(ground="a", backdrop="b", ground_boundary="c", objects=[])


def test_cutout_crops_do_not_duplicate_a_prop_inside_another_bounding_box(tmp_path):
    from PIL import Image, ImageDraw

    from app.papercraft.measure import crop_pieces

    image = Image.new("RGBA", (100, 100))
    pen = ImageDraw.Draw(image)
    # One connected person-like arch, and an independent pot inside its bounding box.
    pen.rectangle((5, 5, 90, 15), fill="red")
    pen.rectangle((5, 5, 15, 90), fill="red")
    pen.rectangle((80, 5, 90, 90), fill="red")
    pen.rectangle((35, 40, 60, 70), fill="blue")
    source = tmp_path / "layer.png"
    image.save(source)
    pieces = crop_pieces(str(source), str(tmp_path / "pieces"), "L1")
    assert len(pieces) == 2
    with Image.open(pieces[0]["crop_path"]) as outer:
        assert outer.getpixel((40, 45))[3] == 0
        assert outer.getpixel((0, 0))[3] == 255
    with Image.open(pieces[1]["crop_path"]) as inner:
        assert inner.getpixel((0, 0)) == (0, 0, 255, 255)
