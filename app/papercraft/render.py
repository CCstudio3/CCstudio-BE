"""도면을 그린다.

좌표계는 mm, 원점은 왼쪽 위(SVG와 같다). PDF로 내보낼 때만 reportlab의 왼쪽 아래
원점으로 뒤집는다.

배치 결과를 먼저 중립적인 도형 목록(Prim)으로 바꾸고, SVG와 PDF가 그 목록을
각자 그린다. 그림 로직이 한 군데에만 있으니 둘이 어긋날 수 없고, cairosvg 없이도
PDF가 나온다. 미리보기는 SVG, 인쇄물은 PDF다.
"""

import base64
import os
from dataclasses import dataclass
from functools import lru_cache
from html import escape
from pathlib import Path

from app.papercraft.backdrop import Backdrop
from app.papercraft.constants import A4, BACK_WING_DEPTH, CUT_MARGIN, PIECE_TAB_HEIGHT
from app.papercraft.contour import outline, simplify, with_tab
from app.papercraft.layout import GROUP_TITLES, SheetPlan
from app.papercraft.measure import load_mask
from app.papercraft.nesting import Placement
from app.papercraft.support import Support

CUT_COLOR = "#111111"
FOLD_COLOR = "#777777"
LABEL_COLOR = "#444444"
CUT_WIDTH = 0.4
FOLD_WIDTH = 0.3
LABEL_SIZE = 3.5
GUIDE_COLOR = "#cec8d7"
GUIDE_WIDTH = 0.12


@dataclass(frozen=True)
class Poly:
    """재단선. 닫힌 외곽선."""

    points: tuple[tuple[float, float], ...]


@dataclass(frozen=True)
class Dashed:
    """접는 선."""

    x1: float
    y1: float
    x2: float
    y2: float


@dataclass(frozen=True)
class Guide:
    """매우 얇은 영역 구분선. 재단선이나 접는 선이 아니다."""

    x1: float
    y1: float
    x2: float
    y2: float


@dataclass(frozen=True)
class Label:
    x: float
    y: float
    text: str
    size: float = LABEL_SIZE


@dataclass(frozen=True)
class Picture:
    """레이어 PNG 한 장. 탭 위쪽 영역에 앉는다."""

    path: str
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True)
class Glue:
    x: float
    y: float
    width: float
    height: float


Prim = Poly | Dashed | Guide | Label | Picture | Glue


def _rect(x: float, y: float, w: float, h: float) -> Poly:
    return Poly(points=((x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)))


def _piece_prims(p: Placement, image_path: str | None, tab_height: float) -> list[Prim]:
    """구성품: 그림 + 아래 탭. 외곽은 실선, 탭 경계는 점선. 밑판은 탭이 없다."""
    if p.kind == "base":
        out: list[Prim] = []
        if image_path:
            out.append(Picture(path=image_path, x=p.x, y=p.y, width=p.width, height=p.height))
        out.append(_rect(p.x, p.y, p.width, p.height))
        out.append(Label(p.x + 2.0, p.y + 5.0, p.label + " 밑판", 2.6))
        return out

    art_h = p.height - tab_height
    out: list[Prim] = []
    if image_path:
        mask = load_mask(image_path, max_edge=1024)
        boundary = outline(mask)
        if not boundary:
            raise ValueError("투명한 조각은 인쇄할 수 없습니다.")
        points = [(x * p.width / mask.width, y * art_h / mask.height) for x, y in boundary]
        cut, (a, b) = with_tab(points, tab_height)
        out.append(Glue(p.x + a[0], p.y + a[1], b[0] - a[0], tab_height))
        out.append(Picture(path=image_path, x=p.x, y=p.y, width=p.width, height=art_h))
        out.append(Poly(tuple((p.x + x, p.y + y) for x, y in simplify(cut))))
        out.append(Dashed(p.x + a[0], p.y + a[1], p.x + b[0], p.y + b[1]))
        out.append(
            Label(
                p.x + a[0] + 0.6,
                p.y + a[1] + tab_height / 2 + 1,
                p.label + " 풀칠",
                size=min(2.2, max(1.6, (b[0] - a[0]) / 4)),
            )
        )
    else:
        out.append(_rect(p.x, p.y, p.width, p.height))
        out.append(Dashed(p.x, p.y + art_h, p.x + p.width, p.y + art_h))
        out.append(Label(p.x + 2.0, p.y + art_h + tab_height / 2 + 1.2, p.label))
    return out


def _support_prims(p: Placement, support: Support) -> list[Prim]:
    """지지대: 좌우 대칭 삼각형 전개도. 돌려 놓였으면 좌표를 돌린다."""
    pts = support.outline
    folds = support.fold_lines
    w, h = support.total_width, support.total_height

    def place(x: float, y: float) -> tuple[float, float]:
        if p.rotated:
            # 시계 반대 방향 90도. (x, y) -> (y, w - x)
            return (p.x + y, p.y + (w - x))
        return (p.x + x, p.y + y)

    def tab_box(x1, x2):
        corners = [place(x, y) for x in (x1, x2) for y in (support.height, support.total_height)]
        xs, ys = [p[0] for p in corners], [p[1] for p in corners]
        return Glue(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))

    out: list[Prim] = [
        tab_box(0, w / 2),
        tab_box(w / 2, w),
        Poly(points=tuple(place(x, y) for x, y in pts)),
    ]
    for x1, y1, x2, y2 in support.cut_lines:
        ax, ay = place(x1, y1)
        bx, by = place(x2, y2)
        out.append(Poly(points=((ax, ay), (bx, by))))
    for x1, y1, x2, y2 in folds:
        ax, ay = place(x1, y1)
        bx, by = place(x2, y2)
        out.append(Dashed(ax, ay, bx, by))
    # 번호는 왼쪽 탭 가운데에. 가운데에 두면 절개선이 글자를 관통한다.
    cx, cy = place(w / 4, h - support.tab / 2)
    out.append(Label(cx - 3.0, cy + 1.2, support.label_text()))
    return out


def _back_prims(p: Placement, image_path: str | None) -> list[Prim]:
    back = Backdrop(p.width - 2 * BACK_WING_DEPTH, p.height - PIECE_TAB_HEIGHT)
    out: list[Prim] = []
    for x, width in (
        (0, BACK_WING_DEPTH),
        (BACK_WING_DEPTH, back.width),
        (BACK_WING_DEPTH + back.width, BACK_WING_DEPTH),
    ):
        out.append(Glue(p.x + x, p.y + back.height, width, PIECE_TAB_HEIGHT))
    if image_path:
        out.append(Picture(image_path, p.x + BACK_WING_DEPTH, p.y, back.width, back.height))
    out.append(Poly(tuple((p.x + x, p.y + y) for x, y in back.outline)))
    for x1, y1, x2, y2 in back.cut_lines:
        out.append(Poly(((p.x + x1, p.y + y1), (p.x + x2, p.y + y2))))
    for x1, y1, x2, y2 in back.fold_lines:
        out.append(Dashed(p.x + x1, p.y + y1, p.x + x2, p.y + y2))
    out.append(
        Label(
            p.x + BACK_WING_DEPTH + 2,
            p.y + back.height + PIECE_TAB_HEIGHT / 2,
            p.label + " 뒷판",
            2.6,
        )
    )
    return out


def build_drawing(
    plan: SheetPlan,
    sheet_index: int,
    images: dict[str, str] | None = None,
    tab_height: float | None = None,
) -> list[Prim]:
    """A4 한 장분의 도형 목록."""
    images = images or {}
    by_id = {f"support-{s.piece_no}": s for s in plan.supports}
    prims: list[Prim] = []
    sections = [section for section in plan.sections if section.sheet == sheet_index]
    if sections:
        prims += [
            Label(
                CUT_MARGIN,
                CUT_MARGIN + 3.2,
                f"종이 디오라마 · 도면 {sheet_index + 1} / {plan.sheets}",
                3.2,
            ),
            Label(
                CUT_MARGIN,
                CUT_MARGIN + 8.0,
                "실선: 자르기  |  점선: 접기  |  사선무늬: 풀칠  |  옅은 선: 영역 구분",
                2.2,
            ),
            Label(
                CUT_MARGIN,
                CUT_MARGIN + 13.0,
                "오리기 → 접착면 접기 → 밑판에 세우기 · "
                "지지대 S번호를 같은 번호의 구성품과 짝지어요.",
                2.2,
            ),
            Guide(CUT_MARGIN, CUT_MARGIN + 17, A4[0] - CUT_MARGIN, CUT_MARGIN + 17),
        ]
        for section in sections:
            prims.extend(
                [
                    Label(section.x, section.y + 3.8, GROUP_TITLES[section.group], 2.8),
                    Guide(section.x, section.y + 5.5, section.x + section.width, section.y + 5.5),
                ]
            )
    for p in plan.placements:
        if p.sheet != sheet_index:
            continue
        if p.kind == "support":
            prims.extend(_support_prims(p, by_id[p.item_id]))
        elif p.kind == "back":
            prims.extend(_back_prims(p, images.get(p.item_id)))
        else:
            prims.extend(
                _piece_prims(
                    p, images.get(p.item_id), p.tab_height if tab_height is None else tab_height
                )
            )
    return prims


def to_svg(prims: list[Prim], size: tuple[float, float] = A4) -> str:
    """미리보기용. 브라우저가 그대로 띄운다."""
    w, h = size
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'width="{w}mm" height="{h}mm" viewBox="0 0 {w} {h}">',
        f'<rect width="{w}" height="{h}" fill="#ffffff"/>',
        '<defs><pattern id="glue" width="3" height="3" patternUnits="userSpaceOnUse">'
        '<rect width="3" height="3" fill="#f5f5f5"/>'
        '<path d="M0 3 L3 0" stroke="#bbbbbb" stroke-width="0.12"/>'
        "</pattern></defs>",
    ]
    for prim in prims:
        if isinstance(prim, Poly):
            pts = " ".join(f"{x:.2f},{y:.2f}" for x, y in prim.points)
            parts.append(
                f'<polyline points="{pts}" fill="none" '
                f'stroke="{CUT_COLOR}" stroke-width="{CUT_WIDTH}"/>'
            )
        elif isinstance(prim, Dashed):
            parts.append(
                f'<line x1="{prim.x1:.2f}" y1="{prim.y1:.2f}" '
                f'x2="{prim.x2:.2f}" y2="{prim.y2:.2f}" '
                f'stroke="{FOLD_COLOR}" stroke-width="{FOLD_WIDTH}" stroke-dasharray="2 2"/>'
            )
        elif isinstance(prim, Guide):
            parts.append(
                f'<line class="layout-guide" x1="{prim.x1:.2f}" y1="{prim.y1:.2f}" '
                f'x2="{prim.x2:.2f}" y2="{prim.y2:.2f}" '
                f'stroke="{GUIDE_COLOR}" stroke-width="{GUIDE_WIDTH}"/>'
            )
        elif isinstance(prim, Label):
            parts.append(
                f'<text x="{prim.x:.2f}" y="{prim.y:.2f}" '
                f'font-family="sans-serif" font-size="{prim.size}" '
                f'fill="{LABEL_COLOR}">{escape(prim.text)}</text>'
            )
        elif isinstance(prim, Picture):
            payload = base64.b64encode(Path(prim.path).read_bytes()).decode("ascii")
            parts.append(
                f'<image xlink:href="data:image/png;base64,{payload}" '
                f'x="{prim.x:.2f}" y="{prim.y:.2f}" '
                f'width="{prim.width:.2f}" height="{prim.height:.2f}"/>'
            )
        elif isinstance(prim, Glue):
            parts.append(
                f'<rect x="{prim.x:.2f}" y="{prim.y:.2f}" '
                f'width="{prim.width:.2f}" height="{prim.height:.2f}" fill="url(#glue)"/>'
            )
    parts.append("</svg>")
    return "\n".join(parts)


@lru_cache(maxsize=1)
def _label_font() -> str:
    """Embed the local Korean font; use ReportLab's Korean CID font on other hosts."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfbase.ttfonts import TTFont

    font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "malgun.ttf"
    if font_path.is_file():
        pdfmetrics.registerFont(TTFont("CCStudioLabel", str(font_path)))
        return "CCStudioLabel"
    name = "HYSMyeongJo-Medium"
    pdfmetrics.registerFont(UnicodeCIDFont(name))
    return name


def to_pdf(sheets: list[list[Prim]], out_path: Path, size: tuple[float, float] = A4) -> Path:
    """인쇄물. reportlab으로 직접 그린다. cairosvg도 GTK DLL도 필요 없다."""
    from reportlab.lib.colors import HexColor
    from reportlab.lib.units import mm as MM
    from reportlab.pdfgen import canvas

    page_w, page_h = size[0] * MM, size[1] * MM
    out_path.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(out_path), pagesize=(page_w, page_h))

    def flip(y: float) -> float:
        """왼쪽 위 원점을 reportlab의 왼쪽 아래 원점으로."""
        return (size[1] - y) * MM

    for prims in sheets:
        for prim in prims:
            if isinstance(prim, Poly):
                c.setStrokeColor(HexColor(CUT_COLOR))
                c.setLineWidth(CUT_WIDTH * MM)
                c.setDash()
                path = c.beginPath()
                first = True
                for x, y in prim.points:
                    if first:
                        path.moveTo(x * MM, flip(y))
                        first = False
                    else:
                        path.lineTo(x * MM, flip(y))
                c.drawPath(path)
            elif isinstance(prim, Dashed):
                c.setStrokeColor(HexColor(FOLD_COLOR))
                c.setLineWidth(FOLD_WIDTH * MM)
                c.setDash(2 * MM, 2 * MM)
                c.line(prim.x1 * MM, flip(prim.y1), prim.x2 * MM, flip(prim.y2))
                c.setDash()
            elif isinstance(prim, Guide):
                c.setStrokeColor(HexColor(GUIDE_COLOR))
                c.setLineWidth(GUIDE_WIDTH * MM)
                c.setDash()
                c.line(prim.x1 * MM, flip(prim.y1), prim.x2 * MM, flip(prim.y2))
            elif isinstance(prim, Label):
                c.setFillColor(HexColor(LABEL_COLOR))
                c.setFont(_label_font(), prim.size * MM)
                c.drawString(prim.x * MM, flip(prim.y), prim.text)
            elif isinstance(prim, Picture):
                c.drawImage(
                    prim.path,
                    prim.x * MM,
                    flip(prim.y + prim.height),
                    width=prim.width * MM,
                    height=prim.height * MM,
                    mask="auto",
                    preserveAspectRatio=False,
                )
            elif isinstance(prim, Glue):
                c.saveState()
                c.setFillColor(HexColor("#f5f5f5"))
                c.rect(
                    prim.x * MM,
                    flip(prim.y + prim.height),
                    prim.width * MM,
                    prim.height * MM,
                    stroke=0,
                    fill=1,
                )
                clip = c.beginPath()
                clip.rect(
                    prim.x * MM, flip(prim.y + prim.height), prim.width * MM, prim.height * MM
                )
                c.clipPath(clip, stroke=0, fill=0)
                c.setStrokeColor(HexColor("#bbbbbb"))
                c.setLineWidth(0.12 * MM)
                c.setDash()
                offset = -prim.height
                while offset < prim.width:
                    c.line(
                        (prim.x + offset) * MM,
                        flip(prim.y + prim.height),
                        (prim.x + offset + prim.height) * MM,
                        flip(prim.y),
                    )
                    offset += 3
                c.restoreState()
        c.showPage()

    c.save()
    return out_path


def render_sheet_svg(
    plan: SheetPlan, sheet_index: int, images: dict[str, str] | None = None
) -> str:
    return to_svg(build_drawing(plan, sheet_index, images))


def svgs_to_pdf(plan: SheetPlan, out_path: Path, images: dict[str, str] | None = None) -> Path:
    plan.require_complete()
    sheets = [build_drawing(plan, i, images) for i in range(plan.sheets)]
    return to_pdf(sheets, out_path)
