"""프롬프트에 무엇이 들어가고 무엇이 안 들어가는지.

모델은 호출마다 기억이 없다. 시안 호출에 설명했다고 분리 호출이 아는 게 아니다.
"""

from app.services import prompt
from app.services.openai_client import build_split_prompt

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


def test_the_split_prompt_carries_the_same_craft_brief():
    """2번 항목. 분리 호출에도 종이 디오라마가 뭔지 그대로 들어가야 한다."""
    assert prompt.craft_brief() in _split()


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
    assert f"{BASE_PLATE[0]:.0f}" in text
    assert f"{BASE_PLATE[1]:.0f}" in text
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
