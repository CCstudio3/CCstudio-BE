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
from pathlib import Path

from openai import APIConnectionError, APIStatusError
from pydantic import ValidationError

from app.core.config import settings
from app.core.errors import UpstreamFailed
from app.papercraft.constants import scene_dimensions
from app.services.prompt import craft_brief, edit_contract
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
    where = {
        "base": "the ground plane the whole scene stands on",
        "mid": "the standing elements in the middle ground",
        "back": "the rearmost environmental background behind every standing object",
    }.get(role, "the middle ground")

    lines = [
        craft_brief(orientation),
        "",
        (
            "Extract the SEPARATE ground base (not counted as a standing layer)."
            if role == "base"
            else f"From the reference image, extract standing layer {layer_index} "
            f"of {layer_count}: {where}."
        ),
        "Output a transparent PNG containing just that layer's artwork.",
        "Hard constraints:",
        "- Keep the exact rendering medium, art style, palette and lighting of the "
        "selected draft. A photographic draft must remain photographic; "
        "a hand-drawn draft must remain hand-drawn.",
        "- Solid, cuttable silhouettes with clean edges. No soft fades, no drop shadows,",
        "  no semi-transparent pixels, no thin strands thinner than 3mm at print size.",
        "- Remove every element that belongs to another layer. Leave those areas transparent.",
        "- One layer can contain MULTIPLE separate cut-out pieces. Never omit assigned objects.",
        "- Each person is ONE complete connected cut-out; do not split head, limbs or clothing.",
        "- Preserve every assigned object and each person's identity, pose, clothes and scale.",
        "- Do not merge different people or glue a person to a prop with a ground strip.",
        "- Keep every subject COMPLETE with transparent padding on all sides. "
        "Never crop a head, foot, tail, plant or mirror at the canvas edge.",
        "- Do not add new objects, text, watermarks or borders.",
        "- Simplify cutting contours and busy decoration, not the rendering medium. "
        "No reflections, reflected people, thin loose leaves, individual hair strands "
        "or complex dappled shadows. Preserve photographic shading and materials "
        "when the draft is photographic; do not repaint it as a cartoon.",
    ]
    width, height, base = scene_dimensions(orientation)
    if allocation:
        lines.append(allocation)
    if role == "back":
        lines.append(
            "- Extract only the actual farthest background: sky, distant landscape, or wall. "
            "Exclude all people, potted plants, furniture, and freestanding foreground "
            "or middle-ground objects. Do not flatten or combine those objects into this panel."
        )
        lines.append(
            "- Complete the backdrop as if nothing had ever stood in front of it. "
            "Fill in what the foreground was hiding."
        )
        lines.append(
            "- It must be ONE wide unbroken panel spanning the full width of the "
            f"frame, printed at a FIXED {width:.1f}mm wide by {height:.1f}mm tall, "
            "with flat vertical sides "
            "and a flat bottom edge. Leave room outside the artwork for server-added wings; "
            "do not include wings or tabs in this image."
        )
    if role == "base":
        lines.append(
            "- Draw ONE single rectangular ground-only strip BELOW the shared cut line, "
            "spanning the frame width, with transparent space above the strip. "
            "Do not move it to the center or draw standing objects. The server crops "
            "this strip into a 21:9 base panel. "
            f"It is printed at {base[0]:.0f} by {base[1]:.0f}mm. "
            "It must be one unbroken rectangle, not several separate patches."
        )
    if role == "mid":
        lines.append(
            "- Each standing element must have a flat bottom edge resting on the "
            "ground line, wide enough to take a server-added glue tab (up to 20mm deep)."
        )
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
        f"Plan a paper diorama with {layer_count} STANDING layers from this exact draft. "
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


def review_layer(
    draft_path: str,
    layer_path: str,
    scene: ScenePlan,
    index: int,
    role: str = "mid",
    edit_requests: list[str] | None = None,
) -> LayerReview:
    """시안과 분리 이미지를 비교한다. 개수 차이만으로 누락을 판정하지 않는다."""
    instruction = (
        f"Image A is the original diorama draft; image B is the generated {role} layer. "
        "Check ONLY the assigned assembly units listed below against B. "
        "Use missing_ids ONLY for assigned content visibly absent from B. "
        "Names and connected pixel component counts need not be equal: a plant and its "
        "pot may form one assembly, held/worn items belong to their person, and tiny "
        "decorative marks are not independent objects. Do not reject solely due to counts. "
        "Use split_person_ids when an assigned human or animal has disconnected body parts "
        "or is cut into multiple independent pieces. Use merged_person_ids when distinct "
        "people/animals or freestanding props have been merged into one cut-out. "
        "A person's held phone, clothes, hair, glasses and accessories MUST stay attached "
        "and are NOT a merged-person defect. Subject identities and anatomical proportions "
        "must match the reference. The server corrects absolute print sizes from frozen "
        "reference bounds; do not reject solely for uniform scale or padding changes. "
        "resized_ids lists ONLY assigned objects explicitly requested to become larger, "
        "smaller, taller, shorter or wider in the CURRENT (last) edit request. "
        "Do not list an object just because the generated pixels changed size. "
        "With no current size request, resized_ids MUST be empty. "
        "unexpected_content lists only visible unassigned objects or "
        "a floor/wall/background strip joining standing subjects. Background is transparent. "
        "Return empty arrays when all assigned content is present and cuttable. "
        "Do not report an issue merely because an object is partly occluded in reference A. "
        "For a base layer, all ID arrays must be empty: inspect ONLY whether "
        "it contains clean simplified horizontal ground below the shared boundary, "
        "without people, mirrors, plants, reflections or wall scenery. "
        "For a back layer, all ID arrays must be empty: inspect whether it "
        "contains ONLY the simplified wall/distant environment above the boundary. "
        "A mirror assigned as an object MUST NOT remain painted into the backdrop. "
        "Report such content in unexpected_content. Do not demand original tiny "
        "reflections, intricate textures or dappled shadows; these must be omitted. "
        "Assigned units: " + scene.instructions(index, role)
    )
    if edit_requests:
        instruction += (
            "\nAuthorized changes in chronological order: "
            + "\n".join(edit_requests)
            + "\nDo not reject intentional size, colour, appearance or pose changes requested "
            "above merely because they differ from Image A. Later requests override earlier "
            "ones only on the affected attribute. Still require every assigned assembly "
            "unit, correct layer allocation, complete silhouettes and no merged subjects."
        )
    content = [{"type": "input_text", "text": instruction}]
    for path in (draft_path, layer_path):
        payload = base64.b64encode(Path(path).read_bytes()).decode("ascii")
        content.append({"type": "input_image", "image_url": f"data:image/png;base64,{payload}"})
    client = _client()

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
                    "schema": LayerReview.model_json_schema(),
                }
            },
            max_output_tokens=1500,
        )

    response = _retry("구성품 누락 검사", call)
    try:
        review = LayerReview.model_validate_json(response.output_text).validate_ids(scene, index)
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
