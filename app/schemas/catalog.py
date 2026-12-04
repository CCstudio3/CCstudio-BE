from app.schemas.base import CamelModel


class ProgramItem(CamelModel):
    key: str  # paper-diorama | paper-doll | my-song | my-video
    title: str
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
