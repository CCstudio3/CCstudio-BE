"""그림 윤곽, 접착 탭, 실물 치수와 불완전한 도면 출력 방지."""

import pytest
from PIL import Image, ImageDraw

from app.papercraft.constants import BASE_PLATE, LAYER_MAX_HEIGHT, SCENE_WIDTH
from app.papercraft.contour import outline
from app.papercraft.layout import LayoutError, Piece, plan
from app.papercraft.measure import Mask
from app.papercraft.nesting import Placement
from app.papercraft.render import Dashed, Picture, Poly, build_drawing, svgs_to_pdf
from app.services.pipeline import measure_layer


def drawing(tmp_path, points):
    image = Image.new("RGBA", (100, 100))
    ImageDraw.Draw(image).polygon(points, fill=(100, 150, 70, 255))
    path = tmp_path / "piece.png"
    image.save(path)
    sheet = plan([Piece(1, 1, 100, 100)])
    return build_drawing(sheet, 0, {"piece-1": str(path)})


def test_triangle_is_cut_along_its_sloping_sides(tmp_path):
    prims = drawing(tmp_path, [(50, 5), (95, 95), (5, 95)])
    cut = next(p for p in prims if isinstance(p, Poly))
    top = min(y for _, y in cut.points)
    top_xs = [x for x, y in cut.points if y == top]
    assert max(top_xs) - min(top_xs) <= 2
    assert cut.points[0] == cut.points[-1]
    fold = next(p for p in prims if isinstance(p, Dashed))
    assert fold.y1 == fold.y2
    assert max(y for _, y in cut.points) == pytest.approx(fold.y1 + 20)


def test_concave_outline_keeps_the_notch(tmp_path):
    prims = drawing(tmp_path, [(5, 5), (35, 5), (35, 65), (95, 65), (95, 95), (5, 95)])
    cut = next(p for p in prims if isinstance(p, Poly))
    picture = next(p for p in prims if isinstance(p, Picture))
    # The concave source corner survives regardless of the section's page position.
    assert any(abs(x - picture.x - 36) < 1 and abs(y - picture.y - 65) < 1 for x, y in cut.points)


def test_narrow_bottom_gets_a_cuttable_tab(tmp_path):
    prims = drawing(tmp_path, [(5, 5), (95, 5), (50, 95)])
    fold = next(p for p in prims if isinstance(p, Dashed))
    assert fold.x2 - fold.x1 >= 8


def test_outline_ignores_inner_holes_and_handles_diagonal_contacts():
    mask = Mask([bytearray([1, 1, 1]), bytearray([1, 0, 1]), bytearray([1, 1, 1])], 3, 3)
    points = outline(mask)
    assert min(x for x, _ in points) == 0
    assert max(x for x, _ in points) == 3
    assert all(x in (0, 3) or y in (0, 3) for x, y in points)
    diagonal = outline(Mask([bytearray([1, 0]), bytearray([0, 1])], 2, 2))
    assert diagonal[0] == diagonal[-1]
    assert len(diagonal) == 5


def test_base_has_fixed_physical_size(storage_root):
    image = Image.new("RGBA", (500, 300))
    ImageDraw.Draw(image).rectangle((20, 200, 480, 290), fill=(150, 100, 80, 255))
    path = storage_root / "base.png"
    image.save(path)
    pieces = measure_layer("base.png", "sess_test", "bp_test", 0, role="base")
    assert len(pieces) == 1
    assert pieces[0]["widthMm"] == BASE_PLATE[0]
    assert pieces[0]["heightMm"] == pytest.approx(BASE_PLATE[1])


def test_tall_layer_is_limited_without_distorting_piece_ratio(storage_root):
    image = Image.new("RGBA", (100, 1000), (100, 150, 70, 255))
    image.save(storage_root / "tall.png")
    piece = measure_layer("tall.png", "sess_test", "bp_test", 1)[0]
    assert piece["heightMm"] <= LAYER_MAX_HEIGHT
    assert piece["widthMm"] / piece["heightMm"] == pytest.approx(0.1, rel=0.02)


def test_oversized_and_empty_plans_never_publish_a_pdf(tmp_path):
    for sheet in (plan([Piece(1, 0, 500, 500)]), plan([])):
        output = tmp_path / "partial.pdf"
        with pytest.raises(LayoutError):
            svgs_to_pdf(sheet, output)
        assert not output.exists()


def test_two_full_size_layers_keep_their_ratio_instead_of_shrinking_for_headers_and_gaps():
    sheet = plan(
        [
            Piece(1, 1, SCENE_WIDTH, LAYER_MAX_HEIGHT),
            Piece(2, 2, SCENE_WIDTH, LAYER_MAX_HEIGHT, role="back"),
        ]
    )
    layers = [p for p in sheet.placements if p.kind in {"piece", "back"}]
    assert len(layers) == 2
    assert {p.sheet for p in layers} == {0, 1}
    assert all(p.height - p.tab_height == pytest.approx(LAYER_MAX_HEIGHT) for p in layers)
    assert SCENE_WIDTH / LAYER_MAX_HEIGHT == pytest.approx(4 / 3)


def test_base_rectangle_has_no_fold_or_support():
    sheet = plan([Piece(1, 0, 200, 86, role="base")])
    prims = build_drawing(sheet, 0)
    assert not any(isinstance(p, Dashed) for p in prims)
    assert not sheet.supports
    assert len(next(p for p in prims if isinstance(p, Poly)).points) == 5


def test_contour_is_translated_to_the_placement_without_changing_dimensions(tmp_path):
    from app.papercraft.render import _piece_prims

    image = Image.new("RGBA", (100, 100), (100, 150, 70, 255))
    path = tmp_path / "square.png"
    image.save(path)
    placement = Placement("piece-1", 0, 30, 40, 50, 70, label="1")
    cut = next(p for p in _piece_prims(placement, str(path), 20) if isinstance(p, Poly))
    assert min(x for x, _ in cut.points) == 30
    assert max(x for x, _ in cut.points) == 80
    assert min(y for _, y in cut.points) == 40
    assert max(y for _, y in cut.points) == 110
