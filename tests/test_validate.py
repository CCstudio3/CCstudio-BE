"""레이어 규격 검사. 인터넷 없이 도는 테스트.

밑판 자리에 밑판이 왔는지, 뒷판이 한 장으로 왔는지를 원본 그림에서 본다.
measure_layer가 밑판 치수를 21:9로 강제하므로 측정값만으로는 못 잡는다.
"""

import pytest
from PIL import Image, ImageDraw

from app.papercraft import validate
from app.papercraft.constants import BASE_PLATE, LAYER_MAX_HEIGHT, SCENE_WIDTH

W, H = 768, 512


def _layer(tmp_path, name, boxes):
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    for box in boxes:
        d.rectangle(box, fill=(120, 170, 90, 255))
    path = tmp_path / name
    im.save(path)
    return str(path)


def _measured(*sizes):
    return [{"widthMm": w, "heightMm": h, "xMm": 0.0, "yMm": 0.0} for w, h in sizes]


# ---------- inspect ----------


def test_inspect_counts_separate_pieces(tmp_path):
    path = _layer(
        tmp_path, "three.png", [(40, 80, 140, 460), (330, 160, 440, 460), (620, 90, 720, 460)]
    )
    shape = validate.inspect(path)
    assert shape.piece_count == 3
    assert shape.canvas_width > 0


def test_inspect_ignores_dust(tmp_path):
    path = _layer(tmp_path, "dust.png", [(0, 340, W - 1, H - 1), (5, 5, 8, 8)])
    assert validate.inspect(path).piece_count == 1


def test_inspect_reports_an_empty_layer(tmp_path):
    path = _layer(tmp_path, "blank.png", [])
    assert validate.inspect(path).piece_count == 0


# ---------- 밑판 ----------


def test_a_proper_base_passes(tmp_path):
    """가로로 넓고 얕은 한 장. 21:9에서 멀어도 바닥판으로 읽히면 통과."""
    shape = validate.inspect(_layer(tmp_path, "base.png", [(0, 340, W - 1, H - 1)]))
    problems = validate.check_layer("base", _measured((BASE_PLATE[0], BASE_PLATE[1])), shape)
    assert problems == []


def test_a_tree_in_the_base_slot_is_caught(tmp_path):
    """모델이 역할을 못 알아듣고 야자수를 그려 보낸 경우."""
    shape = validate.inspect(_layer(tmp_path, "tree.png", [(330, 60, 430, H - 1)]))
    problems = validate.check_layer("base", _measured((BASE_PLATE[0], BASE_PLATE[1])), shape)
    assert "BASE_NARROW" in validate.codes(problems)


def test_a_base_split_into_patches_is_caught(tmp_path):
    shape = validate.inspect(
        _layer(tmp_path, "patches.png", [(0, 340, 300, H - 1), (420, 340, W - 1, H - 1)])
    )
    problems = validate.check_layer("base", _measured((BASE_PLATE[0], BASE_PLATE[1])), shape)
    assert "BASE_FRAGMENTED" in validate.codes(problems)


def test_a_base_drawn_as_a_tall_wall_is_caught(tmp_path):
    """가로는 넓은데 세로도 깊다. 위에서 본 바닥판이 아니라 벽이다."""
    shape = validate.inspect(_layer(tmp_path, "wall.png", [(0, 0, W - 1, H - 1)]))
    problems = validate.check_layer("base", _measured((BASE_PLATE[0], BASE_PLATE[1])), shape)
    assert "BASE_RATIO" in validate.codes(problems)


# ---------- 뒷판 ----------


def test_a_full_width_backdrop_passes(tmp_path):
    shape = validate.inspect(_layer(tmp_path, "back.png", [(0, 0, W - 1, 330)]))
    assert validate.check_layer("back", _measured((SCENE_WIDTH, 70.0)), shape) == []


def test_a_narrow_backdrop_is_caught(tmp_path):
    shape = validate.inspect(_layer(tmp_path, "narrow.png", [(300, 0, 420, 330)]))
    assert "BACK_NARROW" in validate.codes(
        validate.check_layer("back", _measured((20.0, 70.0)), shape)
    )


def test_a_shattered_backdrop_is_caught(tmp_path):
    shape = validate.inspect(
        _layer(tmp_path, "shards.png", [(0, 0, 300, 300), (400, 0, W - 1, 300)])
    )
    assert "BACK_FRAGMENTED" in validate.codes(
        validate.check_layer("back", _measured((80.0, 70.0)), shape)
    )


# ---------- 공통 ----------


def test_an_empty_layer_is_caught(tmp_path):
    shape = validate.inspect(_layer(tmp_path, "void.png", []))
    assert validate.codes(validate.check_layer("mid", [], shape)) == ["EMPTY"]


def test_a_piece_taller_than_the_sheet_is_caught():
    problems = validate.check_layer("mid", _measured((40.0, LAYER_MAX_HEIGHT + 10)))
    assert "TOO_TALL" in validate.codes(problems)


def test_a_middle_layer_is_not_judged_on_width():
    """가운데 레이어는 조각이 흩어져 있는 게 정상이다."""
    assert validate.check_layer("mid", _measured((30.0, 90.0), (25.0, 80.0))) == []


def test_too_many_pieces_warns_but_does_not_force_a_retry():
    """오리다 지칠 양이지만 그림은 멀쩡하다. 돈 들여 다시 부를 일은 아니다."""
    problems = validate.check_layer("mid", _measured(*[(12.0, 20.0)] * 20))
    assert validate.codes(problems) == ["TOO_BUSY"]
    assert validate.blocking(problems) == []


def test_structural_problems_do_force_a_retry(tmp_path):
    shape = validate.inspect(_layer(tmp_path, "tree2.png", [(330, 60, 430, H - 1)]))
    problems = validate.check_layer("base", _measured((BASE_PLATE[0], BASE_PLATE[1])), shape)
    assert validate.blocking(problems)
    assert "base panel" in validate.correction_text(problems).lower()


def test_correction_text_joins_every_problem():
    problems = [validate.PROBLEMS["BASE_NARROW"], validate.PROBLEMS["BASE_RATIO"]]
    text = validate.correction_text(problems)
    assert "too narrow" in text
    assert "proportions" in text


def test_a_wide_triangle_is_not_mistaken_for_a_rectangular_panel(tmp_path):
    image = Image.new("RGBA", (W, H))
    ImageDraw.Draw(image).polygon([(0, H - 1), (W // 2, 100), (W - 1, H - 1)], fill="green")
    path = tmp_path / "triangle.png"
    image.save(path)
    shape = validate.inspect(str(path))
    assert "PANEL_SHAPE" in validate.codes(
        validate.check_layer("back", _measured((SCENE_WIDTH, 90)), shape)
    )


def _layers():
    return [
        {"index": 0, "role": "base", "pieces": _measured(BASE_PLATE)},
        {"index": 1, "role": "mid", "pieces": _measured((40, 90))},
        {"index": 2, "role": "mid", "pieces": _measured((40, 90))},
        {"index": 3, "role": "back", "pieces": _measured((SCENE_WIDTH, LAYER_MAX_HEIGHT))},
    ]


@pytest.mark.parametrize(
    "damage", ["missing", "role", "empty", "width", "nan", "base_size", "back_size", "back_pieces"]
)
def test_incomplete_or_invalid_saved_layers_cannot_be_printed(damage):
    from app.papercraft.layout import LayoutError

    layers = _layers()
    if damage == "missing":
        layers.pop()
    elif damage == "role":
        layers[-1]["role"] = "mid"
    elif damage == "empty":
        layers[-1]["pieces"] = []
    elif damage == "width":
        layers[-1]["pieces"][0]["widthMm"] = 500
    elif damage == "nan":
        layers[1]["pieces"][0]["heightMm"] = float("nan")
    elif damage == "back_pieces":
        layers[-1]["pieces"] = _measured((60, 100), (60, 100))
    elif damage == "back_size":
        layers[-1]["pieces"][0]["heightMm"] = 100
    else:
        layers[0]["pieces"][0]["heightMm"] = 50
    with pytest.raises(LayoutError):
        validate.require_layers(layers)


def test_valid_saved_layers_can_be_printed():
    validate.require_layers(_layers())


@pytest.mark.parametrize("ratio", [BASE_PLATE[0] / BASE_PLATE[1], 2.0, 5.5])
def test_plausible_base_ratios_are_accepted(ratio):
    assert validate.BASE_RATIO_MIN <= ratio <= validate.BASE_RATIO_MAX
