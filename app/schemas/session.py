from datetime import datetime
from typing import Literal

from pydantic import Field

from app.schemas.base import CamelModel


class Quota(CamelModel):
    used: int
    limit: int


class Quotas(CamelModel):
    draft: Quota
    blueprint: Quota


class Acknowledged(CamelModel):
    intro: bool = False
    before_blueprint: bool = False


class SessionCreateResponse(CamelModel):
    session_id: str
    expires_at: datetime
    quotas: Quotas
    acknowledged: Acknowledged


class DioramaInputSchema(CamelModel):
    reference_asset_id: str | None = None
    art_style: str | None = None  # ghibli | disney | realistic
    decoration: str = Field(default="", max_length=300)
    extra_request: str = Field(default="", max_length=300)
    layer_count: Literal[3, 4, 5] = 3
    orientation: Literal["landscape", "portrait"] = "landscape"


class OrientationRequest(CamelModel):
    orientation: Literal["landscape", "portrait"]


class DraftItem(CamelModel):
    draft_id: str
    no: int
    signed_url: str
    thumb_url: str | None = None
    selected: bool = False
    art_style: str | None = Field(
        default=None, description="이 시안 생성 시의 그림체. 기존 시안은 null"
    )
    orientation: Literal["landscape", "portrait"] = "landscape"


class BlueprintItem(CamelModel):
    blueprint_id: str
    draft_id: str
    no: int
    preview_url: str
    sheet_count: int | None = None


class AssetUploadResponse(CamelModel):
    asset_id: str
    signed_url: str
    width: int
    height: int


class SessionState(CamelModel):
    session_id: str
    program: str | None
    state: Literal["created", "drafting", "blueprinting", "finalizing", "done"]
    quotas: Quotas
    acknowledged: Acknowledged
    input: DioramaInputSchema
    reference_asset: AssetUploadResponse | None = None
    drafts: list[DraftItem]
    blueprints: list[BlueprintItem]
    active_job_id: str | None


class ProgramSelectRequest(CamelModel):
    program: str


class AcknowledgementRequest(CamelModel):
    key: str  # intro | beforeBlueprint
