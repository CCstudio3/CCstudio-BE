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


def test_the_bottom_tab_is_slit_down_the_middle():
    """절개선이 없으면 밑탭이 한 장으로 이어져 좌우로 꺾이지 않는다.

    두 삼각형을 가운데 능선으로 접었을 때, 각 삼각형의 탭이 서로 반대 방향
    바깥으로 꺾여야 밑판에 붙는다. 그러려면 탭이 가운데에서 갈라져 있어야 한다.
    """
    s = build_support(1, 100.0)
    cuts = s.cut_lines
    assert len(cuts) == 1

    x1, y1, x2, y2 = cuts[0]
    assert x1 == x2 == pytest.approx(s.total_width / 2)  # 가운데
    assert y1 == pytest.approx(s.height)  # 능선 끝에서 시작해
    assert y2 == pytest.approx(s.total_height)  # 탭 끝까지


def test_the_slit_sits_below_the_ridge_fold_not_across_it():
    """절개선과 가운데 접는 선은 한 직선 위에 있지만 겹치지 않는다."""
    s = build_support(1, 100.0)
    ridge = s.fold_lines[0]
    cut = s.cut_lines[0]
    assert ridge[0] == cut[0]  # 같은 x
    assert ridge[3] == pytest.approx(cut[1])  # 접는 선이 끝나는 곳에서 절개선이 시작
