"""프롬프트에 무엇이 들어가고 무엇이 안 들어가는지.

모델은 호출마다 기억이 없다. 시안 호출에 설명했다고 분리 호출이 아는 게 아니다.
"""

import pytest

from app.services import prompt
from app.services.openai_client import build_review_prompt, build_split_prompt
from tests.test_reference_size import _scene

ASSEMBLY_WORDS = ("glue tab", "base panel", "standing", "scissors", "paper")


def _draft(**kwargs) -> str:
    args = {
        "art_style": "ghibli",
        "decoration_en": "sea and sandy beach",
        "extra_request_en": "",
        "layer_count": 3,
    }
    args.update(kwargs)
    return prompt.build_draft_prompt(**args)


def _split(role="mid", **kwargs) -> str:
    args = {
        "layer_index": 1,
        "layer_count": 3,
        "role": role,
        "style_prompt": "Hand-painted storybook style.",
    }
    args.update(kwargs)
    return build_split_prompt(**args)


def test_the_craft_brief_exists_and_explains_assembly():
    brief = prompt.craft_brief().lower()
    assert brief
    for word in ASSEMBLY_WORDS:
        assert word in brief, word


def test_the_draft_prompt_carries_the_craft_brief():
    assert prompt.craft_brief() in _draft()


@pytest.mark.parametrize("style", ["ghibli", "disney", "realistic"])
@pytest.mark.parametrize("orientation", ["landscape", "portrait"])
def test_reference_inventory_is_kept_by_default_and_edits_have_narrow_scope(style, orientation):
    initial = _draft(art_style=style, orientation=orientation, decoration_en="")
    additive = _draft(art_style=style, orientation=orientation, extra_request_en="Add a vase")
    revision = _draft(
        art_style=style,
        orientation=orientation,
        revision=True,
        previous_requests=["Remove the vase"],
        extra_request_en="Make the wall blue",
    )
    for text in (initial, additive, revision):
        assert "No extra request means preserve the full reference inventory" in text
        assert "retain that inventory AND add the requested content" in text
        assert "unless the user explicitly asks to remove or replace that specific entity" in text
        assert "including small, peripheral and" in text
        assert "never solve crowding or a different aspect ratio by dropping an entity" in text
    assert "Additional request: Add a vase" in additive
    assert "1. Remove the vase" in revision
    assert "CURRENT requested change ONLY: Make the wall blue" in revision
    assert "do not restore a deliberately" in revision


def test_the_split_prompt_carries_the_same_craft_brief():
    """2번 항목. 분리 호출에도 종이 디오라마가 뭔지 그대로 들어가야 한다."""
    assert prompt.craft_brief() in _split()


@pytest.mark.parametrize("orientation", ["landscape", "portrait"])
def test_project_context_survives_every_image_generation_edit_and_retry(orientation):
    context = prompt.project_context()
    texts = [
        _draft(orientation=orientation),
        _draft(
            orientation=orientation,
            revision=True,
            extra_request_en="Make the dress blue",
            previous_requests=["Make the cat white"],
        ),
    ]
    for role in ("base", "mid", "back"):
        texts += [
            _split(role, orientation=orientation),
            _split(
                role,
                orientation=orientation,
                existing_layer=True,
                edit_note="Make the wall blue",
                correction="Restore the assigned objects",
                edit_history=["Keep the window"],
            ),
        ]
    for text in texts:
        assert text.count(context) == 1
        assert "physical layered paper diorama" in text
        assert "not all parts in every image" in text


def test_changed_project_context_invalidates_all_generation_caches(monkeypatch):
    def hashes():
        return (
            prompt.draft_hash(None, "ghibli", "", "", 3, False),
            prompt.blueprint_hash("draft", 3, None, ""),
            prompt.layer_hash("draft", 1, "mid", ""),
        )

    original = hashes()
    monkeypatch.setattr(prompt, "project_context", lambda: "Updated diorama assembly context")
    assert all(old != new for old, new in zip(original, hashes(), strict=True))


def test_both_prompts_mention_the_20mm_tab_and_the_brace():
    for text in (_draft(), _split()):
        assert "20mm" in text
        assert "brace" in text.lower()


def test_both_prompts_ask_for_few_large_pieces():
    """6번 항목. 매수는 서버가 계산하고, AI에는 제작 조건만 말한다."""
    for text in (_draft(), _split()):
        lowered = text.lower()
        assert "number of separate cut-out pieces small" in lowered


def test_no_prompt_mentions_a_sheet_limit():
    """종이 몇 장인지는 그림의 내용을 바꾸지 않는다. 배치 단계에서 코드가 판단한다."""
    for text in (_draft(), _split(), _split("base"), _split("back")):
        lowered = text.lower()
        assert "3 sheets" not in lowered
        assert "three sheets" not in lowered
        assert "a4" not in lowered


def test_the_base_prompt_states_the_real_printed_size():
    """1번에서 정한 축소 치수를 모델에게도 그대로 말해준다."""
    from app.papercraft.constants import BASE_PLATE

    text = _split("base")
    assert f"{BASE_PLATE[0]:.1f}" in text
    assert f"{BASE_PLATE[1]:.1f}" in text
    assert "21:9" in text


def test_the_back_prompt_asks_for_one_unbroken_panel():
    text = _split("back").lower()
    assert "one wide unbroken panel" in text
    assert "nothing had ever stood in front" in text
    assert "actual farthest background" in text
    assert "exclude all people, potted plants, furniture" in text
    assert "do not flatten or combine those objects" in text


def test_tabs_and_wings_are_drawn_by_the_server_not_the_image_model():
    text = _split("back").lower()
    assert "server adds two triangular folding side wings" in text
    assert "do not include wings or tabs in this image" in text
    assert "artwork only" in text
    assert "transparent space above the strip" in _split("base")


def test_a_correction_is_appended_only_when_given():
    assert "rejected" not in _split().lower()
    retried = _split(correction="The base panel was too narrow.")
    assert "previous attempt was rejected" in retried.lower()
    assert "too narrow" in retried.lower()


def test_the_edit_note_survives_a_correction():
    text = _split(edit_note="make the tree bigger", correction="Draw ONE panel.")
    assert "make the tree bigger" in text
    assert "Draw ONE panel." in text


def test_roles_always_start_with_base_and_end_with_back():
    for count in (3, 4, 5):
        roles = prompt.roles_for(count)
        assert len(roles) == count + 1
        assert roles[0] == "base"
        assert roles[-1] == "back"
        assert set(roles[1:-1]) <= {"mid"}


@pytest.mark.parametrize("role", ["base", "back"])
def test_surfaces_are_reconstructed_instead_of_cutting_subject_shaped_holes(role):
    text = _split(role)
    assert "RECONSTRUCT:" in text
    assert "opaque" in text
    assert "Leave those areas transparent" not in text
    assert "Keep every subject COMPLETE with transparent padding on all sides" not in text


def test_backdrop_generation_removes_baseboard_and_continues_the_wall_to_the_cut():
    text = _split("back")
    assert "At the lower edge continue the SAME wall colour and texture" in text
    assert "Do not paint any horizontal floor" in text
    assert "dark bottom stripe" in text
    assert "Trees seen THROUGH a window" in text


def test_middle_layer_keeps_all_assemblies_without_a_joining_floor_strip():
    text = _split("mid")
    assert "ALL and ONLY the assemblies assigned" in text
    assert "Each person is ONE complete connected cut-out" in text
    assert "Do not enlarge subjects to fill the canvas" in text
    assert "never join them with floor, a pedestal or a bar" in text
    assert "fully transparent alpha outside" in text
    assert "blurred halo" in text.lower()
    assert "assigned output cell" in text
    assert "mirror face is a blank blue-grey material swatch" in text


def test_layer_allocation_lists_only_assigned_descriptions_and_explicit_exclusions():
    scene = _scene()
    assigned = scene.assigned(1)
    other = [obj for obj in scene.objects if obj.layer_index != 1]
    instruction = scene.instructions(1, "mid")
    for obj in assigned:
        assert f"KEEP: {obj.model_dump_json()}" in instruction
    for obj in other:
        assert f"{obj.id} ({obj.kind})" in instruction
        assert f"KEEP: {obj.model_dump_json()}" not in instruction
    assert "DELETE COMPLETELY" in instruction
    assert "never clip or merge pieces to retain coordinates" in instruction
    assert instruction.count("CELL ") == len(assigned)
    assert "ONE assigned assembly inside each cell" in instruction


def test_surface_review_checks_only_that_surface_and_distinguishes_wall_trim_from_floor():
    scene = _scene()
    back = " ".join(build_review_prompt(scene, 3, "back").split())
    assert "All ID arrays must be empty" in back
    assert "vertical wall trim from a horizontal floor plane" in back
    assert "require visible ground texture or a floor plane" in back
    assert "Trees seen THROUGH" not in prompt.review_task("base")
    assert "painted trees seen THROUGH a window" in back
    assert "a floor/wall/background strip joining standing subjects" not in back
    base = " ".join(build_review_prompt(scene, 0, "base").split())
    assert "Ordinary broad plank seams" in base
    assert "All ID arrays must be empty" in base


@pytest.mark.parametrize("section", ["layer_tasks", "review_tasks"])
def test_role_instruction_changes_invalidate_blueprint_cache(monkeypatch, section):
    from copy import deepcopy

    original = prompt.blueprint_hash("draft", 3, None, "")
    updated = deepcopy(prompt._prompts())
    updated[section]["back"] += "\nUpdated surface contract."
    monkeypatch.setattr(prompt, "_prompts", lambda: updated)
    assert prompt.blueprint_hash("draft", 3, None, "") != original
