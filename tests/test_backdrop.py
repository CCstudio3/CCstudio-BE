import pytest

from app.papercraft.backdrop import Backdrop
from app.papercraft.constants import (
    BACK_WING_DEPTH,
    LAYER_MAX_HEIGHT,
    PIECE_TAB_HEIGHT,
    PRINTABLE,
    SCENE_WIDTH,
)
from app.papercraft.layout import Piece, plan
from app.papercraft.render import Dashed, Picture, Poly, build_drawing, to_svg


def test_full_size_backdrop_including_wings_and_tabs_fits_a4():
    back = Backdrop(SCENE_WIDTH, LAYER_MAX_HEIGHT)
    assert back.total_width == pytest.approx(SCENE_WIDTH + 2 * BACK_WING_DEPTH)
    assert back.total_width <= PRINTABLE[0]
    assert back.total_height == LAYER_MAX_HEIGHT + PIECE_TAB_HEIGHT
    points = back.outline
    assert points[0] == points[-1]
    assert max(x for x, _ in points) == back.total_width
    assert max(y for _, y in points) == back.total_height


def test_wing_tabs_have_independent_slits_at_the_panel_sides():
    back = Backdrop(140, 100)
    assert len(back.cut_lines) == 2
    for cut, fold in zip(back.cut_lines, back.fold_lines[:2], strict=True):
        assert cut[0] == cut[2] == fold[0] == fold[2]
        assert cut[1] == fold[3] == back.height
        assert cut[3] - cut[1] == PIECE_TAB_HEIGHT


def test_backdrop_needs_no_separate_support_and_art_keeps_its_size(tmp_path):
    from PIL import Image

    image = tmp_path / "back.png"
    Image.new("RGB", (400, 300), "skyblue").save(image)
    result = plan([Piece(1, 2, 140, 105, role="back")])
    assert result.leftover == []
    assert result.supports == []
    placed = result.placements[0]
    assert placed.kind == "back"
    assert not placed.rotated
    prims = build_drawing(result, placed.sheet, {"piece-1": str(image)})
    picture = next(p for p in prims if isinstance(p, Picture))
    assert picture.width == 140
    assert picture.height == 105
    assert picture.x == placed.x + BACK_WING_DEPTH
    assert len([p for p in prims if isinstance(p, Dashed)]) == 5
    cuts = [p for p in prims if isinstance(p, Poly) and len(p.points) == 2]
    assert len(cuts) == 2
    assert all(cut.points[1][1] - cut.points[0][1] == PIECE_TAB_HEIGHT for cut in cuts)
    svg = to_svg(prims)
    assert 'stroke-dasharray="2 2"' in svg


def test_full_size_backdrop_and_mid_layer_keep_sizes_when_spacing_requires_two_sheets():
    result = plan(
        [
            Piece(1, 1, SCENE_WIDTH, LAYER_MAX_HEIGHT),
            Piece(2, 2, SCENE_WIDTH, LAYER_MAX_HEIGHT, role="back"),
        ]
    )
    result.require_complete()
    artwork = [p for p in result.placements if p.kind in {"piece", "back"}]
    assert len(artwork) == 2
    assert {p.sheet for p in artwork} == {0, 1}
    assert all(p.height == LAYER_MAX_HEIGHT + PIECE_TAB_HEIGHT for p in artwork)


def test_fragmented_background_stays_separate_and_cannot_receive_wings(storage_root):
    from PIL import Image, ImageDraw

    from app.papercraft import validate
    from app.papercraft.layout import LayoutError
    from app.services.pipeline import measure_layer, pieces_from_layers

    image = Image.new("RGBA", (800, 600))
    pen = ImageDraw.Draw(image)
    pen.rectangle((0, 0, 300, 500), fill="green")
    pen.rectangle((400, 0, 799, 500), fill="blue")
    path = storage_root / "back.png"
    image.save(path)
    pieces = measure_layer("back.png", "sess_test", "bp_test", 2, role="back")
    assert len(pieces) == 2
    problems = validate.check_layer("back", pieces, validate.inspect(str(path)))
    assert "BACK_FRAGMENTED" in validate.codes(problems)
    with pytest.raises(LayoutError):
        pieces_from_layers(
            [
                {
                    "index": 0,
                    "role": "base",
                    "pieces": [{"widthMm": SCENE_WIDTH, "heightMm": SCENE_WIDTH * 9 / 21}],
                },
                {"index": 1, "role": "mid", "pieces": [{"widthMm": 40, "heightMm": 80}]},
                {"index": 2, "role": "back", "pieces": pieces},
            ]
        )


def test_an_old_merged_backdrop_is_rejected_before_printing(storage_root):
    from PIL import Image, ImageDraw

    from app.papercraft.constants import BASE_PLATE
    from app.papercraft.layout import LayoutError
    from app.services.pipeline import pieces_from_layers

    image = Image.new("RGBA", (800, 600))
    pen = ImageDraw.Draw(image)
    pen.rectangle((0, 0, 300, 500), fill="green")
    pen.rectangle((400, 0, 799, 500), fill="blue")
    image.save(storage_root / "old_merged.png")
    layers = [
        {
            "index": 0,
            "role": "base",
            "pieces": [
                {"widthMm": BASE_PLATE[0], "heightMm": BASE_PLATE[1], "cropPath": "unused.png"}
            ],
        },
        {
            "index": 1,
            "role": "mid",
            "pieces": [{"widthMm": 40, "heightMm": 80, "cropPath": "unused.png"}],
        },
        {
            "index": 2,
            "role": "mid",
            "pieces": [{"widthMm": 35, "heightMm": 70, "cropPath": "unused.png"}],
        },
        {
            "index": 3,
            "role": "back",
            "imagePath": "old_merged.png",
            "pieces": [
                {"widthMm": SCENE_WIDTH, "heightMm": LAYER_MAX_HEIGHT, "cropPath": "old_merged.png"}
            ],
        },
    ]
    with pytest.raises(LayoutError, match="BACK_FRAGMENTED"):
        pieces_from_layers(layers)


def test_a_noise_speck_cannot_become_a_backdrop(storage_root):
    from PIL import Image, ImageDraw

    from app.services.pipeline import measure_layer

    image = Image.new("RGBA", (800, 600))
    ImageDraw.Draw(image).rectangle((100, 100, 102, 102), fill="green")
    image.save(storage_root / "speck.png")
    assert measure_layer("speck.png", "sess_test", "bp_test", 2, role="back") == []
