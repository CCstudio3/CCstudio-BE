"""OpenAI 호출. 재시도와 UpstreamFailed 변환은 여기서만 한다.

번역은 translate.py, 업로드 검사는 moderation.py가 이 모듈을 사용한다.

| 함수             | 종류   | 언제              | 횟수          |
|------------------|--------|-------------------|---------------|
| `generate_draft` | 이미지 | 시안 생성         | 1             |
| `split_layer`    | 이미지 | 시안 → 레이어 1장 | 레이어 수만큼 |
| `complete`       | 텍스트 | 번역              | 캐시 미스일 때 |
| `moderate_image` | 검사   | 업로드 이미지 검사 | 업로드마다 1회 |
| `plan_scene`     | 비전   | 구성품·바닥 경계 배정 | 전체 설계도당 1회 |
| `review_layer`   | 비전   | 실제 누락·인물 연결 검사 | 중간 레이어 생성마다 |

모델명은 코드에 박지 않고 .env로 뺀다. 가격표도 모델 목록도 수시로 바뀐다.
config의 기본값은 2026년 12월 기준이고, 구현 시점에 단가를 확인해 1인당 재료비를
계산해 두는 것을 권한다.
"""

import base64
import logging
import time
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path

from openai import APIConnectionError, APIStatusError
from pydantic import ValidationError

from app.core.config import settings
from app.core.errors import UpstreamFailed
from app.services.prompt import craft_brief, edit_contract, layer_task, project_context, review_task
from app.services.scene_plan import LayerReview, ScenePlan

log = logging.getLogger(__name__)

RETRIES = 2
BACKOFF_SECONDS = 1.5

# 시안 캔버스. 명세의 21:14.8(A5 가로)에 가장 가까우면서 16의 배수인 값.
DRAFT_SIZE = "1536x1024"


def image_size(orientation: str = "landscape") -> str:
    return "1024x1536" if orientation == "portrait" else DRAFT_SIZE


def _client():
    if not settings.openai_api_key:
        raise UpstreamFailed("OPENAI_API_KEY가 설정되지 않았습니다.")
    from openai import OpenAI

    return OpenAI(api_key=settings.openai_api_key, max_retries=0, timeout=180.0)


def _transient(exc: Exception) -> bool:
    if isinstance(exc, APIConnectionError):
        return True
    return (
        isinstance(exc, APIStatusError)
        and getattr(exc, "code", None) != "insufficient_quota"
        and (exc.status_code in {408, 409, 429} or exc.status_code >= 500)
    )


def _retry(what: str, fn):
    """같은 호출을 최대 3번. 실패하면 UpstreamFailed로 바꿔 던진다.

    여기서 바꿔야 서비스 계층이 기회를 되돌리고 프론트가 '기회는 차감되지
    않았어요'를 띄울 수 있다.
    """
    last: Exception | None = None
    for attempt in range(RETRIES + 1):
        try:
            return fn()
        except (APIConnectionError, APIStatusError) as exc:
            last = exc
            log.warning("%s failed (attempt %s/%s): %s", what, attempt + 1, RETRIES + 1, exc)
            if not _transient(exc):
                break
            if attempt < RETRIES:
                time.sleep(BACKOFF_SECONDS * (attempt + 1))
    raise UpstreamFailed(f"{what} 실패") from last


def _first_image(response) -> bytes:
    data = getattr(response, "data", None)
    if not data:
        raise UpstreamFailed("이미지 응답이 비어 있습니다.")
    return base64.b64decode(data[0].b64_json)


def moderate_image(path: str) -> bool:
    """정규화된 업로드 PNG를 검사하고 flagged 여부를 돌려준다."""
    payload = base64.b64encode(Path(path).read_bytes()).decode("ascii")
    client = _client().with_options(timeout=30.0)

    def call():
        return client.moderations.create(
            model="omni-moderation-latest",
            input=[{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{payload}"}}],
        )

    response = _retry("이미지 검사", call)
    results = getattr(response, "results", None)
    flagged = getattr(results[0], "flagged", None) if results and len(results) == 1 else None
    if not isinstance(flagged, bool):
        raise UpstreamFailed("이미지 검사 응답이 올바르지 않습니다.")
    return flagged


def generate_draft(
    prompt: str, reference_path: str | None = None, orientation: str = "landscape"
) -> bytes:
    """시안 1장. 손님이 화면 2에서 보고 고르는 그림이다.

    레퍼런스 사진이 있으면 edit으로, 없으면 generate로 간다. 프롬프트에는
    레이어 수가 이미 들어 있어서 '정확히 N개의 평면으로 분해되는 장면'을 요구한다.
    여기서 분리가 잘 되게 그려놔야 split_layer가 편해진다.
    """
    client = _client()

    def call():
        if reference_path:
            if not Path(reference_path).is_file():
                raise UpstreamFailed("참고 사진이 삭제되었습니다. 다시 올려주세요.")
            with open(reference_path, "rb") as f:
                return client.images.edit(
                    model=settings.openai_image_model,
                    image=f,
                    prompt=prompt,
                    size=image_size(orientation),
                    output_format="png",
                    quality=settings.openai_draft_quality,
                )
        return client.images.generate(
            model=settings.openai_image_model,
            prompt=prompt,
            size=image_size(orientation),
            output_format="png",
            quality=settings.openai_draft_quality,
        )

    return _first_image(_retry("시안 생성", call))


def split_layer(
    draft_path: str,
    layer_index: int,
    layer_count: int,
    role: str,
    style_prompt: str,
    edit_note: str = "",
    correction: str = "",
    allocation: str = "",
    orientation: str = "landscape",
    previous_layer_path: str | None = None,
    edit_history: list[str] | None = None,
) -> bytes:
    """시안 1장에서 레이어 한 장을 뽑는다. 투명 배경 RGBA PNG.

    레이어 수만큼 따로 호출한다. 한 번에 N장을 요구하면 품질이 무너진다.

    두 가지를 알고 설계했다.

    1. 레이어 간 픽셀 정합은 중요하지 않다. 어차피 각 장을 따로 오려 세우고,
       지면 위 좌표는 papercraft가 알파 마스크에서 다시 잰다. 모델이 조금
       흔들려도 상관없다. 중요한 건 오릴 수 있는 실루엣과 시안과 같은 그림체다.
    2. 뒤쪽 레이어는 앞 구성품에 가려진 부분을 채워 그려야 한다. role이 back이면
       '앞에 아무것도 없었던 것처럼 배경을 완성하라'를 프롬프트에 넣는다.
    """
    client = _client()
    prompt = build_split_prompt(
        layer_index,
        layer_count,
        role,
        style_prompt,
        edit_note,
        correction,
        allocation,
        orientation,
        existing_layer=bool(previous_layer_path),
        edit_history=edit_history,
    )

    def call():
        with ExitStack() as stack:
            paths = [previous_layer_path, draft_path] if previous_layer_path else [draft_path]
            files = [stack.enter_context(open(path, "rb")) for path in paths]
            return client.images.edit(
                model=settings.openai_image_model,
                image=files if previous_layer_path else files[0],
                prompt=prompt,
                background="transparent",
                size=image_size(orientation),
                output_format="png",
                quality=settings.openai_layer_quality,
            )

    return _first_image(_retry(f"레이어 {layer_index} 분리", call))


def build_split_prompt(
    layer_index: int,
    layer_count: int,
    role: str,
    style_prompt: str,
    edit_note: str = "",
    correction: str = "",
    allocation: str = "",
    orientation: str = "landscape",
    existing_layer: bool = False,
    edit_history: list[str] | None = None,
) -> str:
    """분리 프롬프트. 테스트에서 문자열만 따로 확인할 수 있게 밖으로 뺐다."""
    lines = [
        craft_brief(orientation),
        f"CURRENT OUTPUT: {role} artwork, storage layer {layer_index}; "
        f"the complete design has {layer_count} standing layers PLUS a separate base.",
        layer_task(role, orientation),
        "OUTPUT FORMAT: transparent RGBA PNG on the original full canvas. "
        "Opaque artwork inside the requested silhouettes or surface rectangle; "
        "fully transparent alpha outside. No white/black matte, checkerboard, "
        "blurred halo, glow, vignette or soft drop shadow.",
        "STYLE: keep the exact rendering medium, palette, materials and lighting "
        "of the accepted draft. A photographic draft remains photographic; "
        "a hand-drawn draft remains hand-drawn. Simplify only fragile outer contours "
        "and distracting micro-detail; do not restyle or redesign the scene.",
        "Do not add new objects, text, watermarks, cut lines, fold lines or labels.",
    ]
    if allocation:
        lines.append("IMMUTABLE OBJECT ALLOCATION AND SHARED CUT LINE:\n" + allocation)
    if style_prompt:
        lines.append(f"Frozen visual style of the selected draft: {style_prompt}")
    if existing_layer:
        lines.append(
            "Image 1 is the CURRENT layer to edit; Image 2 is the complete source draft "
            "for object identity and allocation ONLY. Edit Image 1, do not extract a "
            "fresh replacement from Image 2. Keep the current layer's previous edits, "
            "object positions, scale, canvas alignment and transparent background. "
            "The shared allocation and surface boundary remain mandatory."
        )
    if edit_note:
        lines.append(f"Requested change for this layer: {edit_note}")
        lines.append(edit_contract(edit_history or [], edit_note))
    if correction:
        # 서버 검사에 걸려 다시 부르는 경우. 무엇이 틀렸는지 구체적으로 말해준다.
        lines.append(f"The previous attempt was rejected. {correction}")
    return "\n".join(lines)


def plan_scene(draft_path: str, layer_count: int) -> ScenePlan:
    """구성품 배정과 원본 시안의 상대 영역을 저장한다. mm 환산은 서버가 한다."""
    payload = base64.b64encode(Path(draft_path).read_bytes()).decode("ascii")
    instruction = (
        project_context()
        + "\n\nTask for THIS call: analyse the draft and return a JSON assembly plan, "
        "not artwork or an assembled-model image. "
        + f"Plan a paper diorama with {layer_count} STANDING layers from this exact draft. "
        "The horizontal ground base is EXTRA and is NOT included in this count. "
        "Inventory EVERY visible person and distinct freestanding object, including small props. "
        "Assign each to exactly one middle layer_index, numbered 1 (nearest) through "
        f"{layer_count - 1} (farthest middle ground). Every middle layer must have objects. "
        "A middle layer is a depth group and may have MANY independent cut-outs; "
        "never remove objects to match layer count. Assign every person their own unique ID "
        "and ONE complete connected cut-out, never body-part entries or a group of people. "
        "Plan physical assembly units, NOT a list of semantic nouns. "
        "A person includes all worn/held items such as their phone, bag and clothes; "
        "NEVER assign held items their own entry. An animal has kind animal, not person. "
        "A potted plant includes its pot, trunk and leaves in ONE entry. "
        "Windows and their frames belong to the backdrop. Mirrors MUST be their own "
        "standing object, with frame and a simple muted reflective face as ONE cut-out. "
        "Include no reflected person or reflected scenery in a mirror. Complete its "
        "hidden lower edge so it stands on the base. Never paint the mirror on the backdrop. "
        "No part may appear in both backdrop and objects. "
        "Describe identity/clothing/pose and relative position and size to preserve them. "
        "For EACH assembly, bounds contains x, y, width, height as fractions of the "
        "ORIGINAL draft canvas (0 to 1), measured from its top-left. Estimate a tight "
        "whole-subject bounding rectangle including head, feet and held items, or the "
        "complete plant and pot. These are reference image proportions, NOT millimetres. "
        "The server converts them to physical sizes using one scene scale tied to the "
        "fixed backdrop; do not make every subject the same size. "
        "Do not combine people with freestanding props or each other. "
        "ground describes ONLY the horizontal floor/table/terrain texture for layer 0. "
        "backdrop describes ONLY the distant/vertical environment for the last layer. "
        "ground_boundary identifies the visible ground/horizon or floor/wall boundary "
        "with a clear description and approximate percentage from the top of the draft. "
        "Use the actual wall-to-floor contact, not feet, pot bottoms, a shadow or wood grain. "
        "If the wall has skirting/baseboard, the floor starts at its LOWER edge; "
        "omit that trim when reconstructing the backdrop and continue the wall instead. "
        "ground_boundary_y is that SAME cut line as a fraction from 0 to 1 of the "
        "original canvas height, immediately below the base of the standing mirror or "
        "other main standing furniture, at the floor/wall contact. This exact line "
        "will separate the back wall ABOVE from the base ground BELOW. "
        "Simplify outer silhouettes into cuttable shapes while preserving the draft's "
        "rendering medium, photographic materials or hand-drawn finish. Do not convert "
        "photographic surfaces to flat illustration. Omit "
        "mirror reflections, reflected subjects, complex dappled shadows and tiny detail. "
        "Neither ground nor backdrop includes people or freestanding props. "
        "If a surface is occluded, describe how to complete it without deleting any object. "
        "Return the complete plan in English using the supplied JSON schema."
    )
    client = _client()
    schema = ScenePlan.model_json_schema()
    schema["$defs"]["SceneObject"]["properties"]["layer_index"]["maximum"] = layer_count - 1

    def call():
        return client.responses.create(
            model=settings.openai_vision_model,
            reasoning={"effort": "none"},
            input=[
                {
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": instruction},
                        {"type": "input_image", "image_url": f"data:image/png;base64,{payload}"},
                    ],
                }
            ],
            text={
                "format": {
                    "type": "json_schema",
                    "name": "diorama_scene_plan",
                    "strict": True,
                    "schema": schema,
                }
            },
            max_output_tokens=6000,
        )

    response = _retry("구성품 배정", call)
    try:
        return ScenePlan.model_validate_json(response.output_text).validate_layers(layer_count)
    except (ValidationError, ValueError, TypeError, AttributeError) as exc:
        raise UpstreamFailed("시안의 구성품 배정이 올바르지 않습니다. 다시 생성해주세요.") from exc


def build_review_prompt(
    scene: ScenePlan,
    index: int,
    role: str = "mid",
    edit_requests: list[str] | None = None,
) -> str:
    lines = [
        project_context(),
        "TASK: inspect artwork, not an assembled model. Image A is the accepted "
        f"source draft; image B is the generated {role} layer. Return JSON only. "
        "Inspect B against this role's content contract, not against the complete scene. "
        "Images are composited on white for inspection: surrounding white space is "
        "the transparent cutting margin, not a white wall or another object.",
        "For a middle layer, observed_objects lists EVERY visibly present assigned "
        "assembly with its exact assigned id and its tight silhouette bounds in IMAGE B "
        "as x, y, width, height fractions of B's full canvas (top-left origin). "
        "Locate the actual matching subject visually; NEVER copy bounds from image A "
        "or from the plan, and never infer identity from the subject's output position "
        "or size. Different people, animals and props may have moved during extraction. "
        "Do not include missing objects or unassigned objects. For base/back, "
        "observed_objects is empty. These observations bind each cut-out to its print size.",
        "Glue tabs, wings and supports are added later by the server; their absence "
        "from this artwork is not a defect. Omit tiny reflections, hair/leaf details "
        "and complex shadows; those are intentional simplifications. "
        "Do not report an issue merely because a subject was partly occluded in A. "
        "Return empty arrays when the requested content is present and usable.",
        review_task(role),
        "SHARED PLAN (only the current role is being checked):\n" + scene.instructions(index, role),
    ]
    if edit_requests:
        lines.append(
            "Authorized changes in chronological order:\n"
            + "\n".join(edit_requests)
            + "\nDo not reject intentional size, colour, appearance or pose changes requested "
            "above merely because they differ from Image A. Later requests override earlier "
            "ones only on the affected attribute. Still require every assigned assembly "
            "unit, correct layer allocation, complete silhouettes and no merged subjects."
        )
    return "\n\n".join(lines)


def _review_image(path: str) -> str:
    """Send visible artwork, excluding hidden RGB beneath transparent pixels."""
    from PIL import Image

    with Image.open(path) as source:
        rgba = source.convert("RGBA")
        visible = Image.new("RGBA", rgba.size, "white")
        visible.alpha_composite(rgba)
        output = BytesIO()
        visible.convert("RGB").save(output, format="PNG")
    return base64.b64encode(output.getvalue()).decode("ascii")


def review_layer(
    draft_path: str,
    layer_path: str,
    scene: ScenePlan,
    index: int,
    role: str = "mid",
    edit_requests: list[str] | None = None,
) -> LayerReview:
    """시안과 분리 이미지를 비교한다. 개수 차이만으로 누락을 판정하지 않는다."""
    instruction = build_review_prompt(scene, index, role, edit_requests)
    content = [{"type": "input_text", "text": instruction}]
    for path in (draft_path, layer_path):
        payload = _review_image(path)
        content.append(
            {
                "type": "input_image",
                "image_url": f"data:image/png;base64,{payload}",
                "detail": "high",
            }
        )
    client = _client()
    schema = LayerReview.model_json_schema()
    schema["required"] = list(schema["properties"])

    def call():
        return client.responses.create(
            model=settings.openai_vision_model,
            reasoning={"effort": "none"},
            input=[{"role": "user", "content": content}],
            text={
                "format": {
                    "type": "json_schema",
                    "name": "diorama_layer_review",
                    "strict": True,
                    "schema": schema,
                }
            },
            max_output_tokens=6000,
        )

    response = _retry("구성품 누락 검사", call)
    try:
        review = LayerReview.model_validate_json(response.output_text).validate_ids(scene, index)
        if role == "mid" and {obj.id for obj in review.observed_objects} != (
            {obj.id for obj in scene.assigned(index)} - set(review.missing_ids)
        ):
            raise ValueError("생성 이미지의 구성품별 위치가 누락됐습니다.")
        if review.resized_ids and not edit_requests:
            raise ValueError("크기 수정 요청 없이 구성품 크기를 변경할 수 없습니다.")
        return review
    except (ValidationError, ValueError, TypeError, AttributeError) as exc:
        raise UpstreamFailed("레이어의 구성품 검사 응답이 올바르지 않습니다.") from exc


def complete(prompt: str, max_tokens: int = 200) -> str:
    """짧은 텍스트 한 번. 번역 전용이라 대화 이력도 시스템 지시문도 없다."""
    client = _client()

    def call():
        return client.responses.create(
            model=settings.openai_text_model,
            input=prompt,
            max_output_tokens=max_tokens,
        )

    return (getattr(_retry("번역", call), "output_text", "") or "").strip()
