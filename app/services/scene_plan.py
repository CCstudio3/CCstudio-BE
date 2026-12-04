"""시안의 구성품을 한 번만 배정하고 모든 레이어 편집에서 같은 계획을 사용한다."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SceneObject(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    kind: Literal["person", "object"]
    description: str = Field(min_length=1)
    layer_index: int = Field(ge=1, le=3)


class ScenePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ground: str = Field(min_length=1)
    backdrop: str = Field(min_length=1)
    ground_boundary: str = Field(min_length=1)
    objects: list[SceneObject] = Field(min_length=1, max_length=48)

    def validate_layers(self, count: int):
        indices = {obj.layer_index for obj in self.objects}
        if indices != set(range(1, count - 1)):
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
            "Every listed object must appear exactly once in its assigned middle layer.",
        ]
        if role == "mid":
            assigned = self.assigned(index)
            lines += [
                f"THIS layer must contain ALL {len(assigned)} assigned cut-out pieces:",
                *[f"- {obj.id} ({obj.kind}): {obj.description}" for obj in assigned],
                "Do not select just one subject. Include every assigned person and prop.",
                "Each person is ONE connected cut-out with all visible body parts together.",
                "Keep distinct cut-outs separated by transparent gaps; "
                "no ground strip joining them.",
                "Preserve their relative sizes and left-to-right order. "
                "Do not enlarge to fill the canvas.",
            ]
        elif role == "base":
            lines += [
                f"Extract ONLY horizontal ground: {self.ground}",
                "Exclude upright walls, sky, mountains, people and standing props.",
            ]
        else:
            lines += [
                f"Extract ONLY distant/vertical environment: {self.backdrop}",
                "Stop at the ground boundary. Do not include a foreground floor strip.",
            ]
        return "\n".join(lines)
