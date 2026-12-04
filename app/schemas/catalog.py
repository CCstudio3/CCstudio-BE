from app.schemas.base import CamelModel


class ProgramItem(CamelModel):
    key: str  # paper-diorama | paper-doll | my-song | my-video
    title: str
    # 카드에 한 줄로 들어가는 설명. catalog.yaml에 없으면 빈 문자열이다.
    description: str = ""
    price: int
    available: bool


class ArtStyleItem(CamelModel):
    key: str  # ghibli | disney | realistic
    title: str
    thumb_url: str


class DioramaOptions(CamelModel):
    art_styles: list[ArtStyleItem]
    layer_counts: list[int]


class Notice(CamelModel):
    key: str  # intro | beforeBlueprint
    title: str
    body: str
