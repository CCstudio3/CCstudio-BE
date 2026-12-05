"""실측 보정. AI가 불러준 숫자는 믿지 않는다.

투명도 마스크에서 실제 바운딩 박스를 직접 재고 mm로 환산한다. 한 레이어 안에
떨어져 있는 덩어리들(사람, 왼쪽 야자수, 오른쪽 야자수)은 각각 따로 오려야 하므로
연결 요소로 쪼갠다.

Pillow 말고는 아무것도 import하지 않는다. 인터넷도 DB도 필요 없다.
"""

from dataclasses import dataclass
from pathlib import Path

from app.papercraft.constants import MIN_PIECE_MM, SCENE_WIDTH

ALPHA_THRESHOLD = 16


@dataclass(frozen=True)
class BBox:
    """픽셀 좌표. x, y는 좌상단."""

    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def area(self) -> int:
        return self.width * self.height


@dataclass(frozen=True)
class Mask:
    """알파 2치화 결과. rows[y][x]가 1이면 불투명."""

    rows: list[bytearray]
    width: int
    height: int


def load_mask(path: str, threshold: int = ALPHA_THRESHOLD, max_edge: int = 512) -> Mask:
    """RGBA PNG의 알파 채널을 2치화한다. 긴 변 512px로 줄여 계산을 가볍게 한다.

    연결 요소를 찾는 데에는 이 해상도로 충분하고, 최종 도면은 원본으로 그린다.
    """
    from PIL import Image

    with Image.open(path) as im:
        im = im.convert("RGBA")
        scale = min(1.0, max_edge / max(im.size))
        if scale < 1.0:
            im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))))
        alpha = im.getchannel("A")
        data = alpha.tobytes()
        w, h = im.size

    rows = [bytearray(1 if data[y * w + x] >= threshold else 0 for x in range(w)) for y in range(h)]
    return Mask(rows=rows, width=w, height=h)


def alpha_bbox(mask: Mask) -> BBox | None:
    """마스크 전체의 바운딩 박스. 전부 투명하면 None."""
    top = bottom = left = right = None
    for y, row in enumerate(mask.rows):
        if 1 not in row:
            continue
        xs_left = row.index(1)
        xs_right = len(row) - 1 - row[::-1].index(1)
        top = y if top is None else top
        bottom = y
        left = xs_left if left is None else min(left, xs_left)
        right = xs_right if right is None else max(right, xs_right)
    if top is None:
        return None
    return BBox(x=left, y=top, width=right - left + 1, height=bottom - top + 1)


def components(mask: Mask, min_area: int = 1) -> list[BBox]:
    return _component_data(mask, min_area)[0]


def _component_data(mask: Mask, min_area: int = 1):
    """떨어져 있는 덩어리를 각각의 바운딩 박스로. 4-이웃 2패스 라벨링.

    scipy 없이 순수 파이썬으로 돈다. 512px 마스크면 눈 깜짝할 사이다.
    """
    w, h = mask.width, mask.height
    labels = [[0] * w for _ in range(h)]
    parent: list[int] = [0]

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    nxt = 1
    for y in range(h):
        row = mask.rows[y]
        for x in range(w):
            if not row[x]:
                continue
            up = labels[y - 1][x] if y else 0
            left = labels[y][x - 1] if x else 0
            if up and left:
                labels[y][x] = min(up, left)
                union(up, left)
            elif up or left:
                labels[y][x] = up or left
            else:
                labels[y][x] = nxt
                parent.append(nxt)
                nxt += 1

    boxes: dict[int, list[int]] = {}
    areas: dict[int, int] = {}
    seeds: dict[int, tuple[int, int]] = {}
    for y in range(h):
        for x in range(w):
            lab = labels[y][x]
            if not lab:
                continue
            root = find(lab)
            labels[y][x] = root
            box = boxes.get(root)
            if box is None:
                boxes[root] = [x, y, x, y]
                areas[root] = 1
                seeds[root] = (x, y)
            else:
                box[0] = min(box[0], x)
                box[1] = min(box[1], y)
                box[2] = max(box[2], x)
                box[3] = max(box[3], y)
                areas[root] += 1

    out = {
        BBox(x=b[0], y=b[1], width=b[2] - b[0] + 1, height=b[3] - b[1] + 1): seeds[root]
        for root, b in boxes.items()
        if areas[root] >= min_area
    }
    # 왼쪽에서 오른쪽으로. 손님이 도면 번호를 그림과 맞추기 쉽다.
    return sorted(out, key=lambda b: (b.x, b.y)), out, labels


def px_to_mm(value_px: float, image_width_px: int, scene_width_mm: float = SCENE_WIDTH) -> float:
    """가로 전체가 scene_width_mm라고 보고 환산한다."""
    if image_width_px <= 0:
        return 0.0
    return value_px * scene_width_mm / image_width_px


def crop_pieces(
    path: str,
    out_dir: str,
    prefix: str,
    scene_width_mm: float = SCENE_WIDTH,
    min_piece_mm: float = MIN_PIECE_MM,
) -> list[dict]:
    """레이어 PNG → 덩어리별로 잘라낸 PNG + mm 치수.

    도면에는 레이어 전체가 아니라 잘라낸 조각이 들어가야 한다. 레이어째로 앉히면
    투명한 여백까지 재단선 안에 들어와 손님이 빈 종이를 오리게 된다.
    """
    from PIL import Image, ImageChops, ImageFilter

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    measured = measure_pieces(path, scene_width_mm, min_piece_mm)
    mask = load_mask(path)
    _, seeds, labels = _component_data(mask)
    with Image.open(path) as im:
        im = im.convert("RGBA")
        full_w, full_h = im.size
        for i, piece in enumerate(measured, start=1):
            box = piece["bbox_px"]
            sx = full_w / piece["image_width_px"]
            sy = full_h / piece["image_height_px"]
            bx, by = max(0, box.x - 1), max(0, box.y - 1)
            br, bb = min(mask.width, box.right + 1), min(mask.height, box.bottom + 1)
            left, top = int(bx * sx), int(by * sy)
            crop = im.crop(
                (
                    left,
                    top,
                    min(full_w, int(br * sx)),
                    min(full_h, int(bb * sy)),
                )
            )
            # A bounding box can enclose a different object (e.g. a pot between arms).
            # Keep only this connected component, without copying the other object twice.
            alpha = crop.getchannel("A")
            seed_x, seed_y = seeds[box]
            label = labels[seed_y][seed_x]
            membership = bytes(
                255 if labels[y][x] == label else 0 for y in range(by, bb) for x in range(bx, br)
            )
            selected = Image.frombytes("L", (br - bx, bb - by), membership)
            selected = selected.resize(crop.size, Image.Resampling.NEAREST)
            # Keep the full-resolution contour and near-touching parts of one measured
            # assembly; a second full-resolution flood fill could discard its right half.
            radius = max(1, int(max(sx, sy)))
            selected = selected.filter(ImageFilter.MaxFilter(2 * radius + 1))
            crop.putalpha(ImageChops.multiply(alpha, selected))
            tight = crop.getchannel("A").getbbox()
            if tight is None:
                raise ValueError("구성품의 연결 영역을 찾을 수 없습니다.")
            crop = crop.crop(tight)
            ratio = scene_width_mm / full_w
            piece.update(
                width_mm=crop.width * ratio,
                height_mm=crop.height * ratio,
                x_mm=(left + tight[0]) * ratio,
                y_mm=(top + tight[1]) * ratio,
            )
            dest = out / f"{prefix}_{i:02d}.png"
            crop.save(dest)
            piece["crop_path"] = str(dest)
    return measured


def measure_pieces(
    path: str, scene_width_mm: float = SCENE_WIDTH, min_piece_mm: float = MIN_PIECE_MM
) -> list[dict]:
    """레이어 PNG 한 장 → 오릴 덩어리 목록. 각 항목은 mm 단위 bbox.

    기본적으로 MIN_PIECE_MM보다 작은 조각은 버린다. 시안 배율 보정 전에는
    임시 mm 치수로 구성품을 버리지 않도록 호출자가 노이즈 기준을 낮출 수 있다.
    """
    from PIL import Image

    mask = load_mask(path)
    with Image.open(path) as im:
        scene_height_mm = scene_width_mm * im.height / im.width
    min_side_px = max(1, int(min_piece_mm * mask.width / scene_width_mm))
    out = []
    for box in components(mask, min_area=min_side_px * min_side_px):
        width_mm = px_to_mm(box.width, mask.width, scene_width_mm)
        height_mm = box.height * scene_height_mm / mask.height
        if width_mm < min_piece_mm or height_mm < min_piece_mm:
            continue
        out.append(
            {
                "bbox_px": box,
                "x_mm": px_to_mm(box.x, mask.width, scene_width_mm),
                "y_mm": box.y * scene_height_mm / mask.height,
                "width_mm": width_mm,
                "height_mm": height_mm,
                "image_width_px": mask.width,
                "image_height_px": mask.height,
            }
        )
    return out
