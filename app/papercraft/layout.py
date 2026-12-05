"""레이어·구성품·지지대를 A4에 앉힌다. 종이 매수 검사까지가 여기 일이다.

3장을 넘으면 지지대를 10% 줄여 한 번 재배치한다. 그래도 넘으면 실제 장수를 그대로
돌려준다. 생성을 실패 처리하지는 않는다. 5레이어에 긴 구성품이 많은 작품은 원래
3장으로 안 끝난다. 프론트가 "종이 4장이 필요해요"를 띄우면 된다.
"""

from dataclasses import dataclass, field, replace

from app.papercraft.backdrop import Backdrop
from app.papercraft.constants import CUT_MARGIN, PRINTABLE, SUPPORT_SHRINK, TARGET_SHEETS
from app.papercraft.nesting import Item, Placement, nest, sheet_count
from app.papercraft.support import Support, build_support, needs_support
from app.papercraft.tabs import tab_height_for, with_tab


class LayoutError(ValueError):
    """조각이 없거나 일부 조각/지지대를 배치하지 못했다."""


@dataclass(frozen=True)
class Piece:
    """오릴 덩어리 하나. 탭을 붙이기 전의 순수 크기."""

    no: int
    layer_index: int
    width_mm: float
    height_mm: float
    label: str = ""
    role: str = "mid"  # base | mid | back
    object_kind: str = "object"

    @property
    def is_flat(self) -> bool:
        """밑판은 바닥에 눕는다. 세우지 않으므로 탭도 지지대도 없다."""
        return self.role == "base"


PAGE_HEADER = 20.0
SECTION_HEADER = 8.0
GROUP_TITLES = {
    "panels": "밑판 · 뒷판",
    "people": "인물",
    "props": "장식 · 구성품",
    "supports": "지지대",
}


@dataclass(frozen=True)
class Section:
    group: str
    sheet: int
    x: float
    y: float
    width: float
    height: float


@dataclass
class SheetPlan:
    sheets: int
    placements: list[Placement]
    supports: list[Support] = field(default_factory=list)
    support_scale: float = 1.0
    leftover: list[str] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)

    @property
    def over_target(self) -> bool:
        return self.sheets > TARGET_SHEETS

    def require_complete(self) -> None:
        if self.leftover or not self.placements:
            raise LayoutError(f"배치할 수 없는 조각: {self.leftover or ['empty']}")


def _items(pieces: list[Piece], supports: list[Support]) -> list[Item]:
    out: list[Item] = []
    for p in pieces:
        if p.role == "back":
            back = Backdrop(p.width_mm, p.height_mm)
            w, h = back.total_width, back.total_height
        else:
            w, h = (p.width_mm, p.height_mm) if p.is_flat else with_tab(p.width_mm, p.height_mm)
        out.append(
            Item(
                id=f"piece-{p.no}",
                width=w,
                height=h,
                kind=p.role if p.role in {"base", "back"} else "piece",
                label=p.label or str(p.no),
                # 레이어 그림은 돌려 찍으면 안 된다. 손님이 보는 방향이 있다.
                rotatable=False,
                tab_height=20.0 if p.role == "back" else tab_height_for(p.height_mm),
                group="panels"
                if p.role in {"base", "back"}
                else "people"
                if p.object_kind == "person"
                else "props",
            )
        )
    for s in supports:
        out.append(
            Item(
                id=f"support-{s.piece_no}",
                width=s.total_width,
                height=s.total_height,
                kind="support",
                label=str(s.piece_no),
                rotatable=True,
                group="supports",
            )
        )
    return out


def _grouped_layout(items: list[Item]) -> tuple[list[Placement], list[str], list[Section]]:
    """Pack each category first, then pack its labelled blocks onto the sheets."""
    blocks, contents, missing = [], {}, []
    available_height = PRINTABLE[1] - PAGE_HEADER
    for group in GROUP_TITLES:
        members = [item for item in items if item.group == group]
        if not members:
            continue
        minimum = max(min(i.width, i.height) if i.rotatable else i.width for i in members)
        widths = sorted({max(minimum, w) for w in (45, 70, 95, 120, 150, PRINTABLE[0])})
        best = None
        for width in widths:
            if width > PRINTABLE[0]:
                continue
            placed, leftover = nest(
                members, bounds=(0.0, 0.0, width, available_height - SECTION_HEADER)
            )
            chunks = []
            for page in range(sheet_count(placed)):
                chunk = [p for p in placed if p.sheet == page]
                w = max(45.0, max(p.x + p.width for p in chunk))
                h = max(p.y + p.height for p in chunk) + SECTION_HEADER
                chunks.append((w, h, chunk))
            score = (len(leftover), len(chunks), sum(w * h for w, h, _chunk in chunks))
            if best is None or score < best[0]:
                best = score, chunks, leftover
        if best is None:
            missing.extend(item.id for item in members)
            continue
        _score, chunks, leftover = best
        missing.extend(leftover)
        for index, (width, height, chunk) in enumerate(chunks):
            block_id = f"{group}-{index}"
            blocks.append(Item(block_id, width, height, kind="section", rotatable=False))
            contents[block_id] = group, chunk
    placed_blocks, leftover_blocks = nest(
        blocks,
        bounds=(CUT_MARGIN, CUT_MARGIN + PAGE_HEADER, PRINTABLE[0], available_height),
        preserve_order=True,
    )
    placements, sections = [], []
    for block in placed_blocks:
        group, chunk = contents[block.item_id]
        sections.append(Section(group, block.sheet, block.x, block.y, block.width, block.height))
        placements.extend(
            replace(p, sheet=block.sheet, x=block.x + p.x, y=block.y + SECTION_HEADER + p.y)
            for p in chunk
        )
    for block_id in leftover_blocks:
        missing.extend(p.item_id for p in contents[block_id][1])
    return placements, missing, sections


def build_supports(pieces: list[Piece], scale: float = 1.0) -> list[Support]:
    """높이 60mm를 넘는 구성품에만 붙인다."""
    return [
        build_support(p.no, p.height_mm, scale=scale)
        for p in pieces
        if p.role not in {"base", "back"} and needs_support(p.height_mm)
    ]


def plan(pieces: list[Piece]) -> SheetPlan:
    """배치 한 번, 넘치면 지지대를 줄여 한 번 더. 두 번이면 끝낸다."""
    for scale in (1.0, SUPPORT_SHRINK):
        supports = build_supports(pieces, scale=scale)
        placements, leftover, sections = _grouped_layout(_items(pieces, supports))
        sheets = sheet_count(placements)
        result = SheetPlan(
            sheets=sheets,
            placements=placements,
            supports=supports,
            support_scale=scale,
            leftover=leftover,
            sections=sections,
        )
        if sheets <= TARGET_SHEETS and not leftover:
            return result
    return result
