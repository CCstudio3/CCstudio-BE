"""A4에 배치한다. 남은 여백에 지지대를 끼운다.

MaxRects로 큰 빈 영역을 보존하며, 구성품을 먼저 놓고 지지대를 여백에 끼운다.
실제 재단 크기와 간격을 유지하면서 불필요한 추가 페이지를 줄인다.
"""

from dataclasses import dataclass

from app.papercraft.constants import CUT_MARGIN, GUTTER, MAX_SHEETS, PRINTABLE


@dataclass(frozen=True)
class Item:
    """배치할 직사각형 하나. 단위 mm."""

    id: str
    width: float
    height: float
    kind: str = "piece"  # piece | support
    label: str = ""
    rotatable: bool = True
    tab_height: float = 20.0
    group: str = ""


@dataclass(frozen=True)
class Placement:
    item_id: str
    sheet: int
    x: float
    y: float
    width: float
    height: float
    rotated: bool = False
    kind: str = "piece"
    label: str = ""
    tab_height: float = 20.0


@dataclass
class _Sheet:
    index: int
    free: list[tuple[float, float, float, float]]  # (x, y, w, h)


def _new_sheet(index: int, bounds=None) -> _Sheet:
    return _Sheet(
        index=index,
        free=[bounds or (CUT_MARGIN, CUT_MARGIN, PRINTABLE[0], PRINTABLE[1])],
    )


def free_rects(sheet: _Sheet) -> list[tuple[float, float, float, float]]:
    """남은 빈 공간. 큰 것부터."""
    return sorted(sheet.free, key=lambda r: r[2] * r[3], reverse=True)


def _occupy(sheet: _Sheet, used: tuple[float, float, float, float]) -> None:
    """겹치는 모든 빈 직사각형을 자르고, 최대 빈 영역을 보존한다(MaxRects)."""
    ux, uy, uw, uh = used
    left, top, right, bottom = ux - GUTTER, uy - GUTTER, ux + uw + GUTTER, uy + uh + GUTTER
    free = []
    for x, y, w, h in sheet.free:
        if right <= x or left >= x + w or bottom <= y or top >= y + h:
            free.append((x, y, w, h))
            continue
        if left > x:
            free.append((x, y, left - x, h))
        if right < x + w:
            free.append((right, y, x + w - right, h))
        if top > y:
            free.append((x, y, w, top - y))
        if bottom < y + h:
            free.append((x, bottom, w, y + h - bottom))
    unique = list(dict.fromkeys(free))
    sheet.free = [
        r
        for r in unique
        if not any(
            r != s
            and r[0] >= s[0]
            and r[1] >= s[1]
            and r[0] + r[2] <= s[0] + s[2] + 1e-7
            and r[1] + r[3] <= s[1] + s[3] + 1e-7
            for s in unique
        )
    ]


def _try_place(sheet: _Sheet, item: Item) -> Placement | None:
    """짧은 쪽의 남는 길이가 가장 작은 빈 공간을 고른다."""
    best: tuple[float, int, bool, tuple] | None = None
    for i, rect in enumerate(sheet.free):
        for rotated in (False, True) if item.rotatable else (False,):
            w, h = (item.height, item.width) if rotated else (item.width, item.height)
            if w <= rect[2] and h <= rect[3]:
                waste = min(rect[2] - w, rect[3] - h)
                if best is None or waste < best[0]:
                    best = (waste, i, rotated, rect)
    if best is None:
        return None

    _, idx, rotated, rect = best
    w, h = (item.height, item.width) if rotated else (item.width, item.height)
    _occupy(sheet, (rect[0], rect[1], w, h))
    return Placement(
        item_id=item.id,
        sheet=sheet.index,
        x=rect[0],
        y=rect[1],
        width=w,
        height=h,
        rotated=rotated,
        kind=item.kind,
        label=item.label,
        tab_height=item.tab_height,
    )


def nest(
    items: list[Item],
    max_sheets: int = MAX_SHEETS,
    *,
    bounds: tuple[float, float, float, float] | None = None,
    preserve_order: bool = False,
) -> tuple[list[Placement], list[str]]:
    """(배치 결과, 못 넣은 항목 id).

    구성품을 전부 먼저 앉히고, 지지대는 그 뒤에 남은 여백으로 들어간다. 명세가
    말한 "남은 여백에 지지대를 끼운다"가 이 순서다. 섞어서 크기순으로만 넣으면
    큰 지지대가 둘째 장의 앞자리를 차지하고 구성품이 셋째 장으로 밀려난다.

    각 묶음 안에서는 큰 것부터 넣는다. 작은 것부터 넣으면 종이를 흩뿌려 놓는다.
    """

    def order(it: Item) -> tuple[int, float]:
        bulk = max(it.width, it.height) * it.width * it.height
        return (1 if it.kind == "support" else 0, -bulk)

    ordered = items if preserve_order else sorted(items, key=order)
    sheets: list[_Sheet] = [_new_sheet(0, bounds)]
    placements: list[Placement] = []
    leftover: list[str] = []

    for item in ordered:
        placed = None
        for sheet in sheets:
            placed = _try_place(sheet, item)
            if placed is not None:
                break
        if placed is None and len(sheets) < max_sheets:
            sheet = _new_sheet(len(sheets), bounds)
            sheets.append(sheet)
            placed = _try_place(sheet, item)
        if placed is None:
            leftover.append(item.id)
        else:
            placements.append(placed)

    return placements, leftover


def sheet_count(placements: list[Placement]) -> int:
    return max((p.sheet for p in placements), default=-1) + 1
