"""뒤판과 일체형 삼각 날개. 그림은 가운데 판에만 인쇄한다."""

from dataclasses import dataclass

from app.papercraft.constants import BACK_WING_DEPTH, BACK_WING_HEIGHT_RATIO, PIECE_TAB_HEIGHT


@dataclass(frozen=True)
class Backdrop:
    width: float
    height: float

    @property
    def total_width(self) -> float:
        return self.width + 2 * BACK_WING_DEPTH

    @property
    def total_height(self) -> float:
        return self.height + PIECE_TAB_HEIGHT

    @property
    def outline(self) -> tuple[tuple[float, float], ...]:
        left, right = BACK_WING_DEPTH, BACK_WING_DEPTH + self.width
        top = self.height * (1 - BACK_WING_HEIGHT_RATIO)
        h, bottom, end = self.height, self.total_height, self.total_width
        return (
            (left, 0),
            (right, 0),
            (right, top),
            (end, h),
            (end, bottom),
            (0, bottom),
            (0, h),
            (left, top),
            (left, 0),
        )

    @property
    def fold_lines(self) -> tuple[tuple[float, float, float, float], ...]:
        left, right = BACK_WING_DEPTH, BACK_WING_DEPTH + self.width
        top, h = self.height * (1 - BACK_WING_HEIGHT_RATIO), self.height
        return (
            (left, top, left, h),
            (right, top, right, h),
            (0, h, left, h),
            (left, h, right, h),
            (right, h, self.total_width, h),
        )

    @property
    def cut_lines(self) -> tuple[tuple[float, float, float, float], ...]:
        # 접착면을 세 부분으로 나눠 날개를 접어도 중앙 탭이 당겨지지 않게 한다.
        return tuple(
            (x, self.height, x, self.total_height)
            for x in (BACK_WING_DEPTH, BACK_WING_DEPTH + self.width)
        )
