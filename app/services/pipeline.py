"""생성 파이프라인의 공통 부품.

저장 경로 규칙, 썸네일, 레이어 합성, 측정 결과 ↔ papercraft 자료형 변환.
서비스 세 개가 같은 일을 세 번 적지 않도록 여기에 모았다.

이 모듈은 OpenAI를 import하지 않는다. AI 호출은 openai_client에만 있다.
"""

import json
from pathlib import Path

from app.core.config import settings
from app.papercraft import validate
from app.papercraft.constants import scene_dimensions
from app.papercraft.layout import LayoutError, Piece
from app.papercraft.measure import crop_pieces
from app.papercraft.validate import require_layers

THUMB_EDGE = 480


def storage_path(rel: str) -> Path:
    return settings.storage_dir / rel


def save_png(data: bytes, rel: str) -> str:
    """바이트를 storage 아래에 쓰고 상대 경로를 돌려준다. 서명 URL의 key가 된다."""
    dest = storage_path(rel)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return rel


def save_thumb(src_rel: str, rel: str) -> str:
    """캐러셀 썸네일. 원본을 그대로 네 장 띄우면 태블릿이 버벅인다."""
    from PIL import Image

    dest = storage_path(rel)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(storage_path(src_rel)) as im:
        im = im.convert("RGBA")
        im.thumbnail((THUMB_EDGE, THUMB_EDGE))
        im.save(dest, format="PNG")
    return rel


def trim_surface(rel: str, role: str, boundary: float) -> None:
    """같은 기준선에서 밑판·뒷판을 자른다. 서 있는 구성품에는 적용하지 않는다."""
    if role not in {"base", "back"}:
        return
    from PIL import Image

    path = storage_path(rel)
    with Image.open(path) as source:
        image = source.convert("RGBA")
        cut = max(1, min(image.height - 1, round(image.height * boundary)))
        alpha = image.getchannel("A")
        box = (0, 0, image.width, cut) if role == "base" else (0, cut, image.width, image.height)
        alpha.paste(0, box)
        image.putalpha(alpha)
        image.save(path)


def save_sheet_previews(
    sheet_plan, images: dict[str, str], session_id: str, bp_id: str
) -> list[str]:
    from app.papercraft.render import render_sheet_svg

    paths = []
    for index in range(sheet_plan.sheets):
        rel = f"{session_id}/blueprints/{bp_id}/sheets/{index + 1}.svg"
        dest = storage_path(rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(render_sheet_svg(sheet_plan, index, images), encoding="utf-8")
        paths.append(rel)
    return paths


def measure_layer(
    layer_rel: str,
    session_id: str,
    blueprint_id: str,
    index: int,
    role: str = "mid",
    orientation: str = "landscape",
) -> list[dict]:
    """레이어 PNG → 오릴 조각 목록. 잘라낸 PNG도 같이 쓴다.

    돌려주는 dict는 JSON으로 바로 저장할 수 있게 BBox 객체를 빼고 숫자만 남긴다.
    """
    out_dir = storage_path(f"{session_id}/blueprints/{blueprint_id}/pieces")
    from PIL import Image

    width, height, base = scene_dimensions(orientation)
    with Image.open(storage_path(layer_rel)) as im:
        if role == "base":
            im = im.convert("RGBA")
            bounds = im.getchannel("A").point(lambda a: 255 if a >= 16 else 0).getbbox()
            if bounds is None:
                return []
            out_dir.mkdir(parents=True, exist_ok=True)
            crop = out_dir / f"L{index}_01.png"
            im.crop(bounds).save(crop)
            return [
                {
                    "widthMm": base[0],
                    "heightMm": base[1],
                    "xMm": 0.0,
                    "yMm": 0.0,
                    "cropPath": str(crop.relative_to(settings.storage_dir)),
                }
            ]
        scene_width = min(width, height * im.width / im.height)
    measured = crop_pieces(
        str(storage_path(layer_rel)), str(out_dir), f"L{index}", scene_width_mm=scene_width
    )

    root = settings.storage_dir
    cleaned = []
    for m in measured:
        crop = Path(m["crop_path"])
        cleaned.append(
            {
                "widthMm": round(m["width_mm"], 2),
                "heightMm": round(m["height_mm"], 2),
                "xMm": round(m["x_mm"], 2),
                "yMm": round(m["y_mm"], 2),
                "cropPath": str(crop.relative_to(root)),
            }
        )
    return cleaned


def pieces_from_layers(layers: list[dict]) -> tuple[list[Piece], dict[str, str]]:
    """blueprint_layer 행들 → papercraft가 먹는 Piece 목록과 조각 이미지 경로.

    layers는 [{"index":0,"role":"base","pieces":[...]}, ...] 모양.
    번호는 1부터 레이어 순서대로 붙는다. 도면의 번호와 지지대 번호가 이 값이다.
    """
    orientation = layers[0].get("orientation", "landscape") if layers else "landscape"
    require_layers(layers, orientation=orientation)
    for layer in layers:
        if layer["role"] == "back":
            # 예전에 여러 조각을 한 장으로 합쳐 저장한 결과도 출력 전에 거부한다.
            source = layer.get("imagePath") or layer["pieces"][0]["cropPath"]
            problems = validate.check_layer(
                "back",
                layer["pieces"],
                validate.inspect(str(storage_path(source)), orientation=orientation),
                orientation=orientation,
            )
            if validate.blocking(problems):
                raise LayoutError(f"맨 뒤 배경 판이 올바르지 않습니다: {validate.codes(problems)}")
    pieces: list[Piece] = []
    images: dict[str, str] = {}
    no = 0
    for layer in sorted(layers, key=lambda x: x["index"]):
        for item in layer.get("pieces", []):
            no += 1
            pieces.append(
                Piece(
                    no=no,
                    layer_index=layer["index"],
                    width_mm=item["widthMm"],
                    height_mm=item["heightMm"],
                    label=str(no),
                    role=layer["role"],
                )
            )
            images[f"piece-{no}"] = str(storage_path(item["cropPath"]))
    return pieces, images


def dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def loads(value: str | None) -> dict:
    return json.loads(value) if value else {}


def layer_dicts(db, blueprint_id: str) -> list[dict]:
    """blueprint_layer 행들을 pieces_from_layers가 먹는 모양으로."""
    from app.crud import blueprint as blueprint_crud
    from app.crud import draft as draft_crud

    bp = blueprint_crud.get(db, blueprint_id)
    draft = draft_crud.get(db, bp.draft_id)

    return [
        {
            "index": layer.index,
            "role": layer.role,
            "imagePath": layer.image_path,
            "orientation": draft.orientation,
            "pieces": json.loads(layer.pieces_json or "[]"),
        }
        for layer in blueprint_crud.layers(db, blueprint_id)
    ]


def blueprint_preview_path(db, bp) -> str:
    """'전체'는 설계도의 기준 시안이다. 예전 합성 미리보기도 시안 URL로 교체한다."""
    from app.crud import draft as draft_crud

    draft = draft_crud.get(db, bp.draft_id)
    if draft is not None and draft.image_path and storage_path(draft.image_path).is_file():
        return draft.image_path
    return bp.preview_path
