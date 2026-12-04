"""지지대 전개도.

이등변삼각형 두 장이 긴 수직변을 공유하며 좌우 대칭으로 붙는다. 가운데를 산접기 하면
능선이 서고, 양쪽 밑변 탭을 바깥으로 꺾어 밑판에 붙이면 혼자 선다. 능선이 구성품
뒷면을 받친다.

명세의 예: 높이 120mm 야자수 → 지지대 높이 72, 삼각형 밑변 36, 전개도 72 x 84(탭 포함).
"""

from dataclasses import dataclass

from app.papercraft.constants import (
    SUPPORT_BASE_RATIO,
    SUPPORT_HEIGHT_RATIO,
    SUPPORT_TAB,
    SUPPORT_THRESHOLD,
)


@dataclass(frozen=True)
class Support:
    """전개도 하나. 좌표는 전개도 좌상단 기준, 단위 mm."""

    piece_no: int
    height: float  # 능선 길이
    triangle_base: float
    total_width: float  # 삼각형 밑변 x 2
    total_height: float  # 능선 + 밑변 탭
    tab: float

    @property
    def fold_lines(self) -> tuple[tuple[float, float, float, float], ...]:
        """((x1,y1,x2,y2), ...) 점선으로 그릴 선. 가운데 수직선 1개 + 탭 경계 2개."""
        mid = self.total_width / 2
        y = self.height
        return (
            (mid, 0.0, mid, y),
            (0.0, y, mid, y),
            (mid, y, self.total_width, y),
        )

    @property
    def cut_lines(self) -> tuple[tuple[float, float, float, float], ...]:
        """실선으로 자를 절개선. 가운데 아래 탭을 좌우로 가르는 한 줄.

        이게 없으면 두 삼각형을 가운데로 접을 때 밑탭이 한 장으로 이어져 있어
        좌우로 꺾이지 않는다. 탭을 반으로 갈라야 각 삼각형의 탭이 바깥으로
        꺾여 밑판에 붙는다.
        """
        mid = self.total_width / 2
        return ((mid, self.height, mid, self.total_height),)

    @property
    def outline(self) -> tuple[tuple[float, float], ...]:
        """재단선. 좌우 대칭 삼각형 두 장 + 아래 탭 두 장을 한 바퀴 돈다."""
        w, h, t = self.total_width, self.height, self.tab
        mid = w / 2
        return (
            (mid, 0.0),  # 능선 꼭대기
            (w, h),  # 오른쪽 삼각형 밑변 오른쪽 끝
            (w, h + t),  # 오른쪽 탭
            (mid, h + t),
            (0.0, h + t),  # 왼쪽 탭
            (0.0, h),
            (mid, 0.0),
        )

    def label_text(self) -> str:
        """구성품과 같은 번호를 적는다. 손님이 짝을 찾아야 한다."""
        return f"S{self.piece_no}"


def needs_support(piece_height_mm: float) -> bool:
    return piece_height_mm > SUPPORT_THRESHOLD


def build_support(piece_no: int, piece_height_mm: float, scale: float = 1.0) -> Support:
    """scale은 종이 매수가 넘칠 때 줄이는 배율. 1.0이 기본."""
    if piece_height_mm <= 0:
        raise ValueError("구성품 높이가 0 이하입니다.")
    height = piece_height_mm * SUPPORT_HEIGHT_RATIO * scale
    base = height * SUPPORT_BASE_RATIO
    tab = SUPPORT_TAB * scale
    return Support(
        piece_no=piece_no,
        height=height,
        triangle_base=base,
        total_width=base * 2,
        total_height=height + tab,
        tab=tab,
    )
