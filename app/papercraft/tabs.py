"""접착 탭. 구성품 밑변 길이 x 20mm, 접는 선은 점선."""

from dataclasses import dataclass

from app.papercraft.constants import PIECE_TAB_HEIGHT


@dataclass(frozen=True)
class Tab:
    """구성품 아래에 붙는 직사각형. fold_y는 구성품 밑변(= 탭 윗변) 위치."""

    width: float
    height: float
    fold_y: float


def attach_tab(piece_base_width: float, height: float = PIECE_TAB_HEIGHT) -> Tab:
    """가로는 구성품 밑변 그대로, 세로는 20mm."""
    if piece_base_width <= 0:
        raise ValueError("구성품 밑변이 0 이하입니다.")
    return Tab(width=piece_base_width, height=height, fold_y=0.0)


def with_tab(width_mm: float, height_mm: float) -> tuple[float, float]:
    """탭을 붙인 뒤의 전체 크기. 배치는 이 크기로 한다."""
    return width_mm, height_mm + PIECE_TAB_HEIGHT
