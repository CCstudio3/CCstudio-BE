"""지지대 치수. 인터넷 없이 도는 테스트."""

import pytest

from app.papercraft.constants import SUPPORT_TAB
from app.papercraft.support import build_support, needs_support


def test_threshold():
    assert needs_support(61.0) is True
    assert needs_support(59.0) is False
    assert needs_support(60.0) is False


def test_palm_tree_120mm():
    """명세의 예시: 높이 120 → 지지대 72, 삼각형 밑변 36, 전개도 72 x 84."""
    s = build_support(piece_no=1, piece_height_mm=120.0)
    assert s.height == pytest.approx(72.0)
    assert s.triangle_base == pytest.approx(36.0)
    assert s.total_width == pytest.approx(72.0)
    assert s.total_height == pytest.approx(84.0)
    assert s.tab == pytest.approx(SUPPORT_TAB)


def test_shrink_scales_everything():
    full = build_support(1, 120.0)
    small = build_support(1, 120.0, scale=0.9)
    assert small.height == pytest.approx(full.height * 0.9)
    assert small.total_width == pytest.approx(full.total_width * 0.9)
    assert small.tab == pytest.approx(full.tab * 0.9)


def test_three_fold_lines_centre_and_two_tabs():
    s = build_support(2, 100.0)
    folds = s.fold_lines
    assert len(folds) == 3
    centre = folds[0]
    assert centre[0] == centre[2] == pytest.approx(s.total_width / 2)
    assert centre[1] == 0.0 and centre[3] == pytest.approx(s.height)


def test_outline_is_closed():
    s = build_support(3, 90.0)
    pts = s.outline
    assert pts[0] == pts[-1]
    assert max(y for _, y in pts) == pytest.approx(s.total_height)


def test_zero_height_is_rejected():
    with pytest.raises(ValueError):
        build_support(1, 0.0)
