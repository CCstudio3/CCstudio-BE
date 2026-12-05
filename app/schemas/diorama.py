from pydantic import Field

from app.schemas.base import CamelModel
from app.schemas.session import DioramaInputSchema, DraftItem, Quota


class DraftCreateRequest(DioramaInputSchema):
    include_extra_request: bool = False
    base_draft_id: str | None = Field(
        default=None, description="수정할 시안 ID. 추가 요청 수정 시 생략하면 선택한 시안을 사용"
    )


class DraftCreateResponse(CamelModel):
    job_id: str | None
    draft_no: int
    reused: bool = False
    quota: Quota
    draft: DraftItem | None = None  # reused=True일 때 즉시 동봉


class BlueprintCreateRequest(CamelModel):
    target_layer: int | None = None  # None이면 전체 재생성
    source_blueprint_id: str | None = Field(
        default=None,
        description="부분 수정의 기준 설계도 ID",
    )
    layer_edit_text: str = Field(default="", max_length=300)
    acknowledged: bool = False


class LayerSpec(CamelModel):
    index: int = Field(description="서 있는 레이어는 0부터, 별도 밑판은 -1")
    role: str  # base | mid | back
    width_mm: float
    height_mm: float
    image_url: str  # 화면 3의 레이어 탭 미리보기
    needs_support: bool = False
    has_wings: bool = False
    warnings: list[str] = Field(default_factory=list)


class BlueprintResult(CamelModel):
    blueprint_id: str
    draft_id: str
    no: int
    layer_count: int = Field(description="밑판을 제외한 중간 레이어와 맨 뒤판의 개수")
    preview_url: str
    layers: list[LayerSpec]
    base: LayerSpec | None = Field(default=None, description="레이어 수에 포함되지 않는 별도 밑판")
    sheet_preview_urls: list[str] = Field(
        default_factory=list, description="접착면·날개·지지대·재단선을 포함한 A4별 SVG 도면 URL"
    )
    assembled_preview_url: str | None = Field(
        default=None, description="출력 조각 크기와 시안의 좌우 위치를 반영한 사선 조립 미리보기"
    )
    exploded_preview_url: str | None = Field(
        default=None, description="서 있는 레이어 간격을 벌려 구조를 보여주는 사선 미리보기"
    )
    supports: int
    sheet_count: int


class BlueprintConfirmRequest(CamelModel):
    confirmed: bool


class BlueprintCreateResponse(CamelModel):
    job_id: str | None
    blueprint_no: int
    reused: bool = False
    quota: Quota


class BlueprintConfirmResponse(CamelModel):
    job_id: str
    blueprint_id: str


class FinalMeta(CamelModel):
    ready: bool
    file_name: str | None = None
    sheet_count: int | None = None
    size_bytes: int | None = None
    saved_path: str | None = None
    download_url: str | None = None
