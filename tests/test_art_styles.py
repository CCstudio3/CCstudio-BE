import pytest

from app.core.db import SessionLocal
from app.core.queue import _run
from app.crud import draft as draft_crud
from app.services import prompt
from app.services.openai_client import build_split_prompt
from tests.test_pipeline_e2e import _start_session
from tests.test_regressions import generate

STYLES = {
    "ghibli": "Studio Ghibli-inspired hand-drawn 2D animation.",
    "disney": "Classic Disney-inspired hand-drawn 2D cel animation, not modern 3D animation.",
    "realistic": "Photorealistic natural photograph",
}


@pytest.mark.parametrize("style", STYLES)
def test_selected_style_reaches_worker_and_survives_restore_and_reuse(
    client, fake_ai, paused, style
):
    sid, headers = _start_session(client)
    request = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts", headers=headers, json={"artStyle": style}
    )
    assert request.status_code == 202
    _run(*paused[-1])
    job = client.get(f"/api/v1/jobs/{request.json()['jobId']}", headers=headers).json()
    assert job["status"] == "succeeded", job
    result = job["result"]
    assert result["artStyle"] == style
    assert STYLES[style] in fake_ai.draft_prompts[-1]
    assert "Redraw the entire scene in the selected visual style" in fake_ai.draft_prompts[-1]
    listed = client.get(f"/api/v1/sessions/{sid}/diorama/drafts", headers=headers).json()
    restored = client.get(f"/api/v1/sessions/{sid}", headers=headers).json()
    assert listed[0]["artStyle"] == restored["drafts"][0]["artStyle"] == style
    reused = client.post(f"/api/v1/sessions/{sid}/diorama/drafts", headers=headers, json={}).json()
    assert reused["reused"] is True and reused["draft"]["artStyle"] == style
    assert fake_ai.draft_calls == 1


def test_blueprint_uses_selected_draft_style_after_the_input_changes(client, fake_ai, paused):
    sid, headers = _start_session(client)
    draft = generate(client, sid, headers, paused, "drafts")
    client.put(
        f"/api/v1/sessions/{sid}/diorama/input", headers=headers, json={"artStyle": "realistic"}
    )
    blueprint = generate(client, sid, headers, paused, "blueprints")
    assert blueprint["draftId"] == draft["draftId"]
    assert fake_ai.style_prompts == [prompt.style_prompt("ghibli")] * 4


def test_queued_draft_freezes_style_before_worker_and_blueprint_runs(client, fake_ai, paused):
    sid, headers = _start_session(client)
    request = client.post(f"/api/v1/sessions/{sid}/diorama/drafts", headers=headers, json={})
    client.put(
        f"/api/v1/sessions/{sid}/diorama/input", headers=headers, json={"artStyle": "disney"}
    )
    _run(*paused[-1])
    result = client.get(f"/api/v1/jobs/{request.json()['jobId']}", headers=headers).json()
    assert result["result"]["artStyle"] == "ghibli"
    generate(client, sid, headers, paused, "blueprints")
    assert fake_ai.style_prompts == [prompt.style_prompt("ghibli")] * 4


def test_legacy_draft_without_style_preserves_its_own_appearance(client, fake_ai, paused):
    sid, headers = _start_session(client)
    draft = generate(client, sid, headers, paused, "drafts")
    with SessionLocal() as db:
        draft_crud.get(db, draft["draftId"]).art_style = None
        db.commit()
    client.put(
        f"/api/v1/sessions/{sid}/diorama/input", headers=headers, json={"artStyle": "disney"}
    )
    generate(client, sid, headers, paused, "blueprints")
    assert fake_ai.style_prompts == [""] * 4


def test_realism_is_not_overridden_by_the_cutting_brief():
    draft = prompt.build_draft_prompt("realistic", "", "", 3)
    split = build_split_prompt(1, 3, "mid", prompt.style_prompt("realistic"))
    for text in (draft, split):
        assert "Photorealistic natural photograph" in text
        assert "Semi-realistic illustration" not in text
        assert "Simplify the entire scene into large readable colour areas" not in text
        assert "Simplify to large clean colour areas" not in text
        assert "photographic" in text


def test_changed_style_instruction_invalidates_draft_cache(monkeypatch):
    args = dict(
        reference_asset_id=None,
        art_style="realistic",
        decoration="",
        extra_request="",
        layer_count=3,
        include_extra_request=False,
    )
    original = prompt.draft_hash(**args)
    monkeypatch.setattr(prompt, "style_prompt", lambda _: "Updated photographic style")
    assert prompt.draft_hash(**args) != original
