"""배치. 종이 매수가 핵심이고 겹침은 절대 안 된다."""

import pytest

from app.papercraft.constants import A4, CUT_MARGIN, PRINTABLE, TARGET_SHEETS
from app.papercraft.layout import Piece, plan
from app.papercraft.nesting import Item, nest, sheet_count


def _overlaps(a, b) -> bool:
    return not (
        a.x + a.width <= b.x
        or b.x + b.width <= a.x
        or a.y + a.height <= b.y
        or b.y + b.height <= a.y
    )


def test_nothing_overlaps_and_nothing_leaves_the_page():
    items = [Item(id=f"i{n}", width=60.0, height=40.0) for n in range(12)]
    placements, leftover = nest(items)
    assert leftover == []

    for p in placements:
        assert p.x >= CUT_MARGIN - 1e-6
        assert p.y >= CUT_MARGIN - 1e-6
        assert p.x + p.width <= CUT_MARGIN + PRINTABLE[0] + 1e-6
        assert p.y + p.height <= CUT_MARGIN + PRINTABLE[1] + 1e-6

    for sheet in range(sheet_count(placements)):
        on_sheet = [p for p in placements if p.sheet == sheet]
        for i, a in enumerate(on_sheet):
            for b in on_sheet[i + 1 :]:
                assert not _overlaps(a, b), f"{a.item_id} overlaps {b.item_id}"


def test_item_too_big_for_a_page_is_left_over():
    placements, leftover = nest([Item(id="huge", width=A4[0] + 50, height=A4[1] + 50)])
    assert placements == []
    assert leftover == ["huge"]


def test_a_typical_three_layer_scene_fits_three_sheets():
    """밑판 + 인물 + 야자수 둘 + 뒷판. 현장에서 가장 흔한 조합."""
    pieces = [
        Piece(no=1, layer_index=0, width_mm=200.0, height_mm=86.0, label="1", role="base"),
        Piece(no=2, layer_index=1, width_mm=70.0, height_mm=95.0, label="2"),
        Piece(no=3, layer_index=1, width_mm=40.0, height_mm=120.0, label="3"),
        Piece(no=4, layer_index=1, width_mm=40.0, height_mm=120.0, label="4"),
        Piece(no=5, layer_index=2, width_mm=200.0, height_mm=140.0, label="5", role="back"),
    ]
    result = plan(pieces)
    assert result.leftover == []
    assert result.sheets <= TARGET_SHEETS
    # 95, 120, 120, 140 네 개가 60mm를 넘으므로 지지대는 넷. 밑판은 제외된다
    assert len(result.supports) == 4


def test_layers_are_never_rotated():
    """레이어 그림을 눕혀 찍으면 손님이 보는 방향이 틀어진다."""
    pieces = [Piece(no=1, layer_index=0, width_mm=180.0, height_mm=60.0)]
    result = plan(pieces)
    piece_placements = [p for p in result.placements if p.kind == "piece"]
    assert all(not p.rotated for p in piece_placements)


def test_a_heavy_scene_reports_its_real_sheet_count():
    """5레이어에 긴 구성품이 많으면 3장을 넘는다. 실패가 아니라 장수를 돌려준다."""
    pieces = [Piece(no=n, layer_index=n % 5, width_mm=190.0, height_mm=130.0) for n in range(1, 9)]
    result = plan(pieces)
    assert result.sheets > TARGET_SHEETS
    assert result.over_target is True
    assert result.support_scale == pytest.approx(0.9)


def test_the_base_plate_gets_no_tab_and_no_support():
    """밑판은 바닥에 눕는다. 세우지 않으니 탭도 지지대도 붙이지 않는다."""
    base = Piece(no=1, layer_index=0, width_mm=200.0, height_mm=86.0, role="base")
    result = plan([base])
    assert result.supports == []
    placed = result.placements[0]
    assert placed.kind == "base"
    assert placed.height == pytest.approx(86.0)
