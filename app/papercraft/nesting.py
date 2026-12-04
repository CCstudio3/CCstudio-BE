"""A4에 배치한다. 남은 여백에 지지대를 끼운다.

직사각형 빈 공간을 큰 것부터 찾아 넣는 단순한 그리디(free-rect best-fit)로 충분하다.
최적화할 일이 아니다. 손님은 종이 3장 안에 들어가기만 하면 된다.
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


@dataclass
class _Sheet:
    index: int
    free: list[tuple[float, float, float, float]]  # (x, y, w, h)


def _new_sheet(index: int) -> _Sheet:
    return _Sheet(index=index, free=[(CUT_MARGIN, CUT_MARGIN, PRINTABLE[0], PRINTABLE[1])])


def free_rects(sheet: _Sheet) -> list[tuple[float, float, float, float]]:
    """남은 빈 공간. 큰 것부터."""
    return sorted(sheet.free, key=lambda r: r[2] * r[3], reverse=True)


def _split(rect: tuple[float, float, float, float], w: float, h: float) -> list[tuple]:
    """쓴 만큼 떼어내고 오른쪽·아래 두 조각을 남긴다. 사이에 GUTTER를 둔다."""
    rx, ry, rw, rh = rect
    out = []
    right_w = rw - w - GUTTER
    if right_w > 0:
        out.append((rx + w + GUTTER, ry, right_w, h))
    bottom_h = rh - h - GUTTER
    if bottom_h > 0:
        out.append((rx, ry + h + GUTTER, rw, bottom_h))
    return out


def _try_place(sheet: _Sheet, item: Item) -> Placement | None:
    """가장 알뜰하게 맞는 빈 공간을 고른다(남는 면적 최소)."""
    best: tuple[float, int, bool, tuple] | None = None
    for i, rect in enumerate(sheet.free):
        for rotated in (False, True) if item.rotatable else (False,):
            w, h = (item.height, item.width) if rotated else (item.width, item.height)
            if w <= rect[2] and h <= rect[3]:
                waste = rect[2] * rect[3] - w * h
                if best is None or waste < best[0]:
                    best = (waste, i, rotated, rect)
    if best is None:
        return None

    _, idx, rotated, rect = best
    w, h = (item.height, item.width) if rotated else (item.width, item.height)
    sheet.free.pop(idx)
    sheet.free.extend(_split(rect, w, h))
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
    )


def nest(items: list[Item], max_sheets: int = MAX_SHEETS) -> tuple[list[Placement], list[str]]:
    """(배치 결과, 못 넣은 항목 id).

    구성품을 전부 먼저 앉히고, 지지대는 그 뒤에 남은 여백으로 들어간다. 명세가
    말한 "남은 여백에 지지대를 끼운다"가 이 순서다. 섞어서 크기순으로만 넣으면
    큰 지지대가 둘째 장의 앞자리를 차지하고 구성품이 셋째 장으로 밀려난다.

    각 묶음 안에서는 큰 것부터 넣는다. 작은 것부터 넣으면 종이를 흩뿌려 놓는다.
    """

    def order(it: Item) -> tuple[int, float]:
        bulk = max(it.width, it.height) * it.width * it.height
        return (1 if it.kind == "support" else 0, -bulk)

    ordered = sorted(items, key=order)
    sheets: list[_Sheet] = [_new_sheet(0)]
    placements: list[Placement] = []
    leftover: list[str] = []

    for item in ordered:
        placed = None
        for sheet in sheets:
            placed = _try_place(sheet, item)
            if placed is not None:
                break
        if placed is None and len(sheets) < max_sheets:
            sheet = _new_sheet(len(sheets))
            sheets.append(sheet)
            placed = _try_place(sheet, item)
        if placed is None:
            leftover.append(item.id)
        else:
            placements.append(placed)

    return placements, leftover


def sheet_count(placements: list[Placement]) -> int:
    return max((p.sheet for p in placements), default=-1) + 1
