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
    return width_mm, height_mm + tab_height_for(height_mm)


def tab_height_for(art_height_mm: float) -> float:
    """큰 구성품은 20mm, 작은 구성품은 비례 축소하되 접기 쉬운 8mm를 남긴다."""
    return min(PIECE_TAB_HEIGHT, max(8.0, round(art_height_mm * 0.35, 1)))
