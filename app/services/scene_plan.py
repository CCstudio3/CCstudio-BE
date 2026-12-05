"""시안의 구성품을 한 번만 배정하고 모든 레이어 편집에서 같은 계획을 사용한다."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

PLAN_POLICY = "reference-sized-standing-layers-v5"


class ReferenceBounds(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    width: float = Field(ge=0.001, le=1)
    height: float = Field(ge=0.001, le=1)

    @model_validator(mode="after")
    def inside_canvas(self):
        if self.x + self.width > 1.001 or self.y + self.height > 1.001:
            raise ValueError("구성품 영역이 시안 캔버스를 벗어났습니다.")
        return self


class SceneObject(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    kind: Literal["person", "animal", "object"]
    description: str = Field(min_length=1)
    layer_index: int = Field(ge=1, le=4)
    bounds: ReferenceBounds


class ScenePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ground: str = Field(min_length=1)
    backdrop: str = Field(min_length=1)
    ground_boundary: str = Field(min_length=1)
    ground_boundary_y: float = Field(ge=0.05, le=0.95)
    objects: list[SceneObject] = Field(min_length=1, max_length=48)

    def validate_layers(self, count: int):
        indices = {obj.layer_index for obj in self.objects}
        if indices != set(range(1, count)):
            raise ValueError("모든 중간 레이어에 구성품을 중복 없이 배정해야 합니다.")
        if len({obj.id for obj in self.objects}) != len(self.objects):
            raise ValueError("구성품 ID가 중복됐습니다.")
        return self

    def assigned(self, index: int):
        return [obj for obj in self.objects if obj.layer_index == index]

    def instructions(self, index: int, role: str) -> str:
        lines = [
            "Shared object allocation for ALL layers (do not change assignments):",
            self.model_dump_json(),
            f"Ground/backdrop boundary in the reference: {self.ground_boundary}",
            f"Shared horizontal cut line: y={self.ground_boundary_y:.3f} "
            "of the ORIGINAL canvas height, measured from the top.",
            "Every listed object must appear exactly once in its assigned middle layer.",
        ]
        if role == "mid":
            assigned = self.assigned(index)
            lines += [
                f"THIS layer must contain ALL {len(assigned)} assigned cut-out pieces:",
                *[f"- {obj.id} ({obj.kind}): {obj.description}" for obj in assigned],
                "Do not select just one subject. Include every assigned person and prop.",
                "Each person is ONE connected cut-out with all visible body parts together.",
                "Phones, worn accessories and held items stay on their person. "
                "A plant and its pot form one standing assembly.",
                "Keep distinct cut-outs separated by transparent gaps; "
                "no ground strip joining them.",
                "Preserve their relative sizes and left-to-right order. "
                "Do not enlarge to fill the canvas.",
                "Each object's bounds are fractions of the ORIGINAL draft canvas. "
                "Preserve those positions and proportions; the server uses these "
                "frozen reference bounds to recover the physical print size.",
            ]
        elif role == "base":
            lines += [
                f"Extract ONLY horizontal ground: {self.ground}",
                "Exclude upright walls, sky, mountains, people and standing props.",
                "Keep only the ground BELOW the shared cut line, transparent above it. "
                "Remove all standing subjects and simplify to a flat, quiet ground texture.",
            ]
        else:
            lines += [
                f"Extract ONLY distant/vertical environment: {self.backdrop}",
                "Stop at the ground boundary. Do not include a foreground floor strip.",
                "Keep all artwork ABOVE the shared cut line and leave everything below "
                "transparent. Preserve the original canvas alignment; do not stretch the "
                "wall into the ground area. Remove all mirrors assigned to middle layers.",
            ]
        return "\n".join(lines)


class LayerReview(BaseModel):
    """구성품 이름 수가 아닌 실제 내용과 인물의 연결 상태를 검사한다."""

    model_config = ConfigDict(extra="forbid")

    missing_ids: list[str]
    split_person_ids: list[str]
    merged_person_ids: list[str]
    unexpected_content: list[str]
    resized_ids: list[str]

    def validate_ids(self, plan: ScenePlan, index: int):
        assigned = {obj.id for obj in plan.assigned(index)}
        people = {obj.id for obj in plan.assigned(index) if obj.kind in {"person", "animal"}}
        if (
            not set(self.missing_ids) <= assigned
            or not set(self.resized_ids) <= assigned
            or not (set(self.split_person_ids) | set(self.merged_person_ids)) <= people
        ):
            raise ValueError("배정하지 않은 구성품이 검사 결과에 포함됐습니다.")
        return self

    def correction(self) -> str:
        parts = []
        if self.missing_ids:
            parts.append("Restore all missing assigned objects: " + ", ".join(self.missing_ids))
        if self.split_person_ids:
            parts.append(
                "Keep each subject in ONE connected cut-out: " + ", ".join(self.split_person_ids)
            )
        if self.merged_person_ids:
            parts.append(
                "Separate these subjects from other people/props: "
                + ", ".join(self.merged_person_ids)
            )
        if self.unexpected_content:
            parts.append(
                "Remove unassigned scenery or objects: " + "; ".join(self.unexpected_content)
            )
        return ". ".join(parts)
