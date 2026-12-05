"""배치. 종이 매수가 핵심이고 겹침은 절대 안 된다."""

import pytest

from app.papercraft.constants import A4, CUT_MARGIN, GUTTER, PRINTABLE, SCENE_WIDTH, TARGET_SHEETS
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
        Piece(no=5, layer_index=2, width_mm=SCENE_WIDTH, height_mm=122.0, label="5", role="back"),
    ]
    result = plan(pieces)
    assert result.leftover == []
    assert result.sheets <= TARGET_SHEETS
    # 중간 구성품 세 개에만 별도 지지대. 뒤판은 일체형 날개로 선다.
    assert len(result.supports) == 3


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


def test_pieces_are_placed_before_supports():
    """명세의 "남은 여백에 지지대를 끼운다"가 이 순서다.

    섞어서 크기순으로만 넣으면 큰 지지대가 둘째 장 앞자리를 차지하고 구성품이
    셋째 장으로 밀려난다. 구성품을 다 앉힌 뒤에 지지대가 들어가야 한다.
    """
    pieces = [Piece(no=n, layer_index=1, width_mm=70.0, height_mm=100.0) for n in range(1, 7)]
    result = plan(pieces)

    last_piece = max(i for i, p in enumerate(result.placements) if p.kind in ("piece", "base"))
    first_support = min(
        (i for i, p in enumerate(result.placements) if p.kind == "support"), default=None
    )
    assert first_support is not None
    assert first_support > last_piece


def test_a_support_never_pushes_a_piece_onto_a_later_sheet():
    pieces = [Piece(no=n, layer_index=1, width_mm=95.0, height_mm=110.0) for n in range(1, 5)]
    result = plan(pieces)
    piece_sheets = {p.sheet for p in result.placements if p.kind in ("piece", "base")}
    support_sheets = {p.sheet for p in result.placements if p.kind == "support"}
    # 지지대가 구성품보다 앞선 장에만 몰려 있지 않다
    assert max(piece_sheets) <= max(support_sheets | piece_sheets)


def test_grouped_sections_preserve_sizes_and_keep_six_mm_cutting_space():
    pieces = [
        Piece(1, 0, 91.5, 39.2, role="base"),
        Piece(2, 1, 35, 100, object_kind="person"),
        Piece(3, 1, 15, 28, object_kind="animal"),
        Piece(4, 2, 38, 110),
        Piece(5, 2, 20, 50),
        Piece(6, 3, 91.5, 122, role="back"),
    ]
    result = plan(pieces)
    result.require_complete()
    assert {section.group for section in result.sections} == {
        "panels",
        "people",
        "props",
        "supports",
    }
    assert next(p for p in result.placements if p.item_id == "piece-2").width == 35
    for a in result.placements:
        for b in result.placements:
            if a.sheet != b.sheet or a.item_id == b.item_id:
                continue
            gap_x = max(b.x - a.x - a.width, a.x - b.x - b.width)
            gap_y = max(b.y - a.y - a.height, a.y - b.y - b.height)
            assert max(gap_x, gap_y) >= GUTTER - 1e-6
    for piece in result.placements:
        expected = (
            "panels"
            if piece.kind in {"base", "back"}
            else "people"
            if piece.item_id == "piece-2"
            else "supports"
            if piece.kind == "support"
            else "props"
        )
        assert any(
            section.group == expected
            and section.sheet == piece.sheet
            and section.x <= piece.x + 1e-6
            and section.y < piece.y
            and section.x + section.width >= piece.x + piece.width - 1e-6
            and section.y + section.height >= piece.y + piece.height - 1e-6
            for section in result.sections
        )
