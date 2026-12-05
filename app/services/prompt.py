"""프롬프트 조립 + inputHash.

조립 순서는 고정한다: 고정 시스템 지시문 → 그림체 상수 → 번역된 꾸미기 →
번역된 추가 요청 → 레이어 수 힌트. 순서가 흔들리면 같은 입력이 다른 해시를 내고
중복 검사가 통째로 먹지 않는다.

문구 자체는 prompts/diorama.yaml에 있다. 코드 수정 없이 고치기 위해서다.
"""

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.papercraft.constants import PANEL_SIZE_POLICY, PRINT_LAYOUT_POLICY, scene_dimensions
from app.services.scene_plan import PLAN_POLICY

PROMPTS_PATH = Path(__file__).resolve().parent.parent / "prompts" / "diorama.yaml"
STYLE_POLICY = "distinct-rendering-v1"
EDIT_POLICY = "cumulative-image-edits-v1"


def edit_contract(history: list[str], request: str) -> str:
    """Keep prior decisions explicit and give a later change narrow precedence."""
    parts = [
        "EDIT THE EXISTING IMAGE; do not restart or redesign the scene.",
        "Preserve every earlier accepted change, subject identity, pose, clothes, "
        "object inventory, composition, relative scale, visual style, palette and "
        "lighting except the specific attributes explicitly changed below.",
    ]
    if history:
        parts += [
            "Previously accepted requests, in chronological order:",
            *[f"{i}. {note}" for i, note in enumerate(history, 1)],
        ]
    parts += [
        f"CURRENT requested change ONLY: {request}",
        "If requests conflict, the CURRENT request overrides ONLY that conflicting "
        "attribute. Apply the history chronologically: a later accepted request "
        "overrides an earlier request or initial scene description ONLY for the same "
        "attribute. Keep all other previous decisions. Do not undo unrelated changes. "
        "The paper construction and transparency constraints still apply.",
    ]
    return "\n".join(parts)


@lru_cache
def _prompts() -> dict[str, Any]:
    with PROMPTS_PATH.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def system_instruction() -> str:
    return _prompts()["system"].strip()


def project_context() -> str:
    """생성·수정·분석·검사 호출마다 반복하는 공통 제작 목적."""
    return _prompts()["project"].strip()


def craft_brief(orientation: str = "landscape") -> str:
    """종이 디오라마가 무엇이고 어떻게 조립되는지.

    시안 생성과 레이어 분리 양쪽에 똑같이 들어간다. 모델은 호출마다 기억이 없어서,
    분리 호출에 이 설명이 없으면 "그림을 예쁘게 그리는 일"로 알아듣고 오릴 수 없는
    실루엣을 만든다.
    """
    brief = project_context() + "\n\n" + _prompts().get("craft", "").strip()
    width, height, base = scene_dimensions(orientation)
    return brief + (
        f"\n\nPrinted artwork envelope: at most {width:.1f}mm wide by "
        f"{height:.1f}mm tall before the glue tab. "
        f"The horizontal base is {base[0]:.1f} by {base[1]:.1f}mm (21:9)."
        f" The backdrop body is a FIXED {width:.1f} by {height:.1f}mm rectangle, "
        "excluding server-added wings and glue tabs. The base and backdrop have "
        "the same fixed width. The server fits their artwork to these exact print "
        "sizes before sheet layout; keep important background features away from "
        "outer edges so fitting does not remove them."
    )


def style_prompt(art_style: str) -> str:
    return (_prompts().get("art_styles") or {}).get(art_style, "").strip()


def layer_task(role: str, orientation: str = "landscape") -> str:
    """밑판·중간 구성품·뒷판의 서로 다른 생성 지시를 조립한다."""
    width, height, base = scene_dimensions(orientation)
    return (
        _prompts()["layer_tasks"][role]
        .strip()
        .format(width=width, height=height, base_width=base[0], base_height=base[1])
    )


def review_task(role: str) -> str:
    return _prompts()["review_tasks"][role].strip()


def build_draft_prompt(
    art_style: str,
    decoration_en: str,
    extra_request_en: str,
    layer_count: int,
    orientation: str = "landscape",
    previous_requests: list[str] | None = None,
    revision: bool = False,
) -> str:
    """시안용. 순서 고정."""
    parts = [
        system_instruction(),
        craft_brief(orientation),
        "Selected visual style (apply to EVERY person, prop and background):\n"
        + style_prompt(art_style),
        (
            "The input image is the CURRENT accepted draft to edit, already in the selected "
            "visual style. Keep its complete scene and previous changes; do not recreate it "
            "from the original photograph."
            if revision
            else "If a reference image is supplied, use it for identity, pose, clothing and scene "
            "content. Redraw the entire scene in the selected visual style; do not retain "
            "a different rendering medium from the reference. Output scene artwork, "
            "not a photograph of an assembled paper model."
        ),
    ]
    ratio = "3:4 portrait" if orientation == "portrait" else "4:3 landscape"
    parts.append(f"Use a {ratio} composition. Do not rotate the reference photograph.")
    parts.append(
        "Preserve every person and every distinct reference object and requested scene object "
        "unless the user explicitly asks to remove or replace that specific entity. "
        "No extra request means preserve the full reference inventory. An additive request "
        "means retain that inventory AND add the requested content. A style, theme, colour "
        "or orientation change is not permission to omit people, animals or objects. "
        "Keep each person's head, torso, arms, clothing and legs together as ONE complete "
        "standing cut-out. Do not remove a person or prop to simplify the layer count. "
        "A layer is a depth group and can contain MULTIPLE independent cut-out pieces. "
        "Keep people separate from other people and from nearby props."
        " Keep held/worn accessories, phones and clothes attached to their person. "
        "Treat each plant and its pot as one standing assembly."
    )
    if decoration_en:
        parts.append(f"Scene details: {decoration_en}")
    if extra_request_en and not revision:
        parts.append(f"Additional request: {extra_request_en}")
    parts.append(
        f"Plan exactly {layer_count} standing layers, EXCLUDING the separate ground base: "
        f"{layer_count - 1} groups of upright middle-ground objects, and one vertical "
        "distant backdrop. Make the ground/backdrop boundary clear. "
        "Keep all scene objects even when several share a depth group, except entities "
        "explicitly removed by an accepted user request."
    )
    if revision:
        parts.append(edit_contract(previous_requests or [], extra_request_en))
    return "\n\n".join(p for p in parts if p)


def input_hash(**parts: object) -> str:
    """정규화 후 SHA-256. 같은 세션에서 같은 해시면 AI를 부르지 않는다.

    키를 정렬하므로 호출부가 인자 순서를 바꿔도 해시는 같다. 값은 문자열로 바꾸고
    양끝 공백만 떼어낸다. 가운데 공백까지 건드리면 "바다 와"와 "바다와"가 같아져
    손님이 고친 것을 서버가 안 고쳤다고 우기게 된다.
    """
    normalized = "|".join(f"{k}={str(v).strip()}" for k, v in sorted(parts.items()))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _craft_hash() -> str:
    """공통 제작 설명이 바뀌면 이전 프롬프트 결과를 재사용하지 않는다."""
    return input_hash(
        project=project_context(),
        craft=_prompts().get("craft", ""),
        system=system_instruction(),
        layer_tasks=_prompts().get("layer_tasks", {}),
        review_tasks=_prompts().get("review_tasks", {}),
    )


def draft_hash(
    reference_asset_id: str | None,
    art_style: str | None,
    decoration: str,
    extra_request: str,
    layer_count: int,
    include_extra_request: bool,
    orientation: str = "landscape",
    source_draft_id: str | None = None,
    edit_history: str = "",
) -> str:
    """요구사항 13번. 1차/2차 구분이 해시에 들어가야 한다.

    includeExtraRequest가 false면 추가 요청 문구는 해시에서 아예 빠진다. 저장은
    되어 있지만 프롬프트에 안 들어가므로, 그 값이 바뀌었다고 중복이 깨지면 안 된다.
    """
    revision_parts = (
        {"edit_policy": EDIT_POLICY, "source_draft": source_draft_id, "edit_history": edit_history}
        if source_draft_id
        else {}
    )
    return input_hash(
        kind="draft",
        craft_policy=_craft_hash(),
        policy=PLAN_POLICY,
        style_policy=STYLE_POLICY,
        orientation=orientation,
        asset=reference_asset_id or "",
        style=art_style or "",
        rendering=style_prompt(art_style or ""),
        decoration=decoration,
        extra=extra_request if include_extra_request else "",
        layers=layer_count,
        **revision_parts,
    )


def blueprint_hash(
    draft_id: str,
    layer_count: int,
    target_layer: int | None,
    edit_text: str,
    source_layers: str = "",
) -> str:
    return input_hash(
        kind="blueprint",
        print_layout_policy=PRINT_LAYOUT_POLICY,
        craft_policy=_craft_hash(),
        backdrop_policy=PLAN_POLICY,
        style_policy=STYLE_POLICY,
        edit_policy=EDIT_POLICY,
        panel_policy=PANEL_SIZE_POLICY,
        draft=draft_id,
        layers=layer_count,
        target="all" if target_layer is None else target_layer,
        edit=edit_text,
        source=source_layers,
    )


def layer_hash(
    draft_id: str, layer_index: int, role: str, edit_text: str, source_hash: str = ""
) -> str:
    """레이어 한 장의 키. targetLayer 재생성 때 나머지를 그대로 쓰기 위해 쓴다."""
    return input_hash(
        kind="layer",
        craft_policy=_craft_hash(),
        backdrop_policy=PLAN_POLICY,
        style_policy=STYLE_POLICY,
        edit_policy=EDIT_POLICY,
        panel_policy=PANEL_SIZE_POLICY,
        source=source_hash,
        draft=draft_id,
        index=layer_index,
        role=role,
        edit=edit_text,
    )


def roles_for(layer_count: int) -> list[str]:
    """선택 개수는 서 있는 레이어 수다. 밑판 한 장은 별도로 추가한다."""
    return ["base"] + ["mid"] * (layer_count - 1) + ["back"]
