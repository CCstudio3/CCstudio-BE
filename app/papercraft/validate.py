"""AI가 뽑은 레이어가 규격에 맞는지 검사한다.

밑판과 맨 뒤판이 반드시 있어야 한다는 것은 서버가 역할을 지정해서 보장한다.
하지만 "밑판 자리에 밑판이 왔는가"는 지정만으로 보장되지 않는다. 모델이 역할을
못 알아듣고 야자수 한 그루를 밑판 자리에 그려 보낼 수 있다.

측정값만 봐서는 못 잡는다. measure_layer는 밑판을 BASE_PLATE 치수로 강제하므로,
무엇이 그려져 있든 21:9로 기록된다. 그래서 여기서는 원본 알파 마스크를 직접 본다.
치수 기준은 constants에 박혀 있으니 비교할 잣대가 있다. AI의 약속이 아니라 서버
검증으로 보장한다는 원칙 그대로다.

이 모듈도 papercraft다. DB도 FastAPI도 OpenAI도 import하지 않는다.
"""

from dataclasses import dataclass
from math import isfinite

from app.papercraft.constants import (
    BASE_PLATE,
    MIN_PIECE_MM,
    panel_dimensions,
    scene_dimensions,
)
from app.papercraft.measure import components, load_mask

# 밑판은 21:9. 모델이 정확히 맞출 리 없고, 바닥을 납작한 띠로 그리는 것도 흔하다.
# 가로로 긴 판이 아닌 것(나무 한 그루, 세로로 선 배경, 화면을 꽉 채운 벽)만
# 걸러낼 만큼만 좁힌다. 캔버스가 3:2(1.5)이므로 하한을 1.8로 두면 프레임을
# 통째로 칠한 그림은 바닥판이 아니라고 본다.
BASE_RATIO = BASE_PLATE[0] / BASE_PLATE[1]  # 약 2.33
BASE_RATIO_MIN = 1.8
BASE_RATIO_MAX = 6.0

# 밑판과 뒷판은 장면 전체를 가로질러야 한다.
WIDE_MIN_RATIO = 0.6

# 조각이 이보다 많으면 오리다 지친다. 경고만 하고 막지는 않는다.
BUSY_PIECE_COUNT = 12


@dataclass(frozen=True)
class Problem:
    code: str
    message: str  # 모델에게 다시 말해줄 영어 교정 문구


@dataclass(frozen=True)
class Shape:
    """레이어 PNG에 실제로 그려진 것. 픽셀 단위."""

    piece_count: int
    width: int  # 가장 큰 덩어리의 가로
    height: int  # 가장 큰 덩어리의 세로
    canvas_width: int
    fill: float = 1.0  # 가장 큰 덩어리 바운딩 박스 안의 불투명 비율
    touches_edge: bool = False

    @property
    def ratio(self) -> float:
        return self.width / self.height if self.height else 0.0

    @property
    def span(self) -> float:
        """가장 큰 덩어리가 캔버스 가로를 얼마나 덮는가."""
        return self.width / self.canvas_width if self.canvas_width else 0.0


EMPTY = Problem("EMPTY", "The layer came back empty. Draw the requested content.")

PROBLEMS = {
    "CLIPPED_SUBJECT": Problem(
        "CLIPPED_SUBJECT",
        "A standing subject touches the canvas edge and may be cut off. "
        "Reconstruct the complete silhouette, leaving transparent padding on EVERY side.",
    ),
    "PANEL_SHAPE": Problem(
        "PANEL_SHAPE",
        "The panel was not a solid rectangle. Draw ONE filled rectangular panel "
        "with flat sides and a flat bottom, without holes or separate parts.",
    ),
    "TOO_WIDE": Problem(
        "TOO_WIDE",
        "An element was too wide to print. Keep everything inside the frame.",
    ),
    "INVALID_SIZE": Problem(
        "INVALID_SIZE",
        "The piece dimensions were invalid. Draw a solid printable shape.",
    ),
    "BASE_FRAGMENTED": Problem(
        "BASE_FRAGMENTED",
        "The base came back as several separate shapes. Draw ONE unbroken rectangular "
        "ground panel filling the frame.",
    ),
    "BASE_RATIO": Problem(
        "BASE_RATIO",
        "The base panel had the wrong proportions. It must be a wide, shallow rectangle, "
        "roughly 21 units across to 9 deep, seen from above.",
    ),
    "BASE_NARROW": Problem(
        "BASE_NARROW",
        "The base panel was too narrow. It must span the full width of the frame.",
    ),
    "BACK_FRAGMENTED": Problem(
        "BACK_FRAGMENTED",
        "The backdrop came back broken into pieces. Return only ONE continuous farthest "
        "environmental background. Remove foreground and middle-ground objects; "
        "do not join separate standing objects to form a panel.",
    ),
    "BACK_NARROW": Problem(
        "BACK_NARROW",
        "The backdrop was too narrow. It must span the full width of the frame.",
    ),
    "TOO_TALL": Problem(
        "TOO_TALL",
        "An element was too tall to print. Keep everything inside the frame.",
    ),
    "TOO_BUSY": Problem(
        "TOO_BUSY",
        "There were too many separate cut-out pieces. Merge touching elements into "
        "fewer, larger silhouettes.",
    ),
}


def inspect(
    path: str,
    orientation: str = "landscape",
    role: str | None = None,
    min_piece_mm: float = MIN_PIECE_MM,
) -> Shape:
    """레이어 PNG를 열어 실제로 그려진 덩어리를 센다."""
    mask = load_mask(path)
    width, _height, _base = scene_dimensions(orientation)
    min_side = max(1, int(min_piece_mm * mask.width / width))
    boxes = components(mask, min_area=min_side * min_side)
    boxes = [
        b for b in boxes if b.width >= min_side and b.height >= (1 if role == "base" else min_side)
    ]
    if not boxes:
        return Shape(piece_count=0, width=0, height=0, canvas_width=mask.width)
    biggest = max(boxes, key=lambda b: b.area)
    return Shape(
        piece_count=len(boxes),
        width=biggest.width,
        height=biggest.height,
        canvas_width=mask.width,
        fill=sum(
            sum(row[biggest.x : biggest.right]) for row in mask.rows[biggest.y : biggest.bottom]
        )
        / biggest.area,
        touches_edge=any(
            b.x <= 0 or b.y <= 0 or b.right >= mask.width or b.bottom >= mask.height for b in boxes
        ),
    )


def check_layer(
    role: str, measured: list[dict], shape: Shape | None = None, orientation: str = "landscape"
) -> list[Problem]:
    """빈 리스트면 통과.

    measured는 pipeline.measure_layer의 결과(widthMm, heightMm ...),
    shape는 inspect()가 본 원본 그림이다. shape가 없으면 측정값만으로 본다.
    """
    if not measured or (shape is not None and shape.piece_count == 0):
        return [EMPTY]
    if any(
        not isfinite(m[key]) or m[key] <= 0 for m in measured for key in ("widthMm", "heightMm")
    ):
        return [PROBLEMS["INVALID_SIZE"]]

    found: list[str] = []

    if shape is not None:
        if role == "mid" and shape.touches_edge:
            found.append("CLIPPED_SUBJECT")
        if role in {"base", "back"} and shape.fill < 0.9:
            found.append("PANEL_SHAPE")
        if role == "base":
            if shape.piece_count > 1:
                found.append("BASE_FRAGMENTED")
            if shape.span < WIDE_MIN_RATIO:
                found.append("BASE_NARROW")
            elif not BASE_RATIO_MIN <= shape.ratio <= BASE_RATIO_MAX:
                found.append("BASE_RATIO")
        elif role == "back":
            if shape.piece_count > 1:
                found.append("BACK_FRAGMENTED")
            if shape.span < WIDE_MIN_RATIO:
                found.append("BACK_NARROW")

    width, height, _base = scene_dimensions(orientation)
    if max(m["heightMm"] for m in measured) > height + 0.5:
        found.append("TOO_TALL")
    if max(m["widthMm"] for m in measured) > width + 0.5:
        found.append("TOO_WIDE")
    if len(measured) > BUSY_PIECE_COUNT:
        found.append("TOO_BUSY")

    return [PROBLEMS[code] for code in found]


def blocking(problems: list[Problem]) -> list[Problem]:
    """다시 뽑을 값어치가 있는 문제만. 나머지는 기록만 하고 넘어간다.

    이미지 호출 한 번이 그대로 돈이다. 구조가 틀린 것(밑판 자리에 밑판이 없다)만
    다시 부르고, 조각이 좀 많은 정도는 그냥 받는다.
    """
    return [p for p in problems if p.code != "TOO_BUSY"]


def correction_text(problems: list[Problem]) -> str:
    return " ".join(p.message for p in problems)


def codes(problems: list[Problem]) -> list[str]:
    return [p.code for p in problems]


def require_layers(layers: list[dict], orientation: str = "landscape") -> None:
    """PDF 전에도 역할 누락과 잘못 저장된 인쇄 치수를 다시 확인한다."""
    from app.papercraft.layout import LayoutError

    ordered = sorted(layers, key=lambda layer: layer["index"])
    count = len(ordered)
    if (
        count not in (4, 5, 6)
        or [layer["index"] for layer in ordered] != list(range(count))
        or [layer["role"] for layer in ordered] != ["base"] + ["mid"] * (count - 2) + ["back"]
    ):
        raise LayoutError("밑판·중간 레이어·맨 뒤판 구성이 올바르지 않습니다.")
    for layer in ordered:
        pieces = layer.get("pieces", [])
        problems = blocking(check_layer(layer["role"], pieces, orientation=orientation))
        if problems:
            raise LayoutError(f"{layer['index'] + 1}번 레이어 인쇄 규격 오류: {codes(problems)}")
        if layer["role"] == "back" and len(pieces) != 1:
            raise LayoutError("맨 뒤판은 날개가 연결된 한 장이어야 합니다.")
        if layer["role"] in {"base", "back"}:
            width, height = panel_dimensions(layer["role"], orientation)
            if (
                len(pieces) != 1
                or abs(pieces[0]["widthMm"] - width) > 0.1
                or abs(pieces[0]["heightMm"] - height) > 0.1
            ):
                name = "밑판" if layer["role"] == "base" else "뒷판"
                raise LayoutError(
                    f"{name}은 고정 규격 {width:.1f} × {height:.1f}mm의 한 장이어야 합니다."
                )
