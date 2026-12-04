"""catalog.yaml을 읽어 내려준다. AI 호출도 DB 접근도 없다."""

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.schemas.catalog import ArtStyleItem, DioramaOptions, Notice, ProgramItem

CATALOG_PATH = Path(__file__).resolve().parent.parent / "catalog.yaml"


@lru_cache
def _load() -> dict[str, Any]:
    with CATALOG_PATH.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def list_programs() -> list[ProgramItem]:
    return [ProgramItem(**p) for p in _load()["programs"]]


def available_programs() -> set[str]:
    return {p["key"] for p in _load()["programs"] if p["available"]}


def known_programs() -> set[str]:
    return {p["key"] for p in _load()["programs"]}


def art_style_keys() -> set[str]:
    return {s["key"] for s in _load()["art_styles"]}


def diorama_options() -> DioramaOptions:
    data = _load()
    return DioramaOptions(
        art_styles=[ArtStyleItem(**s) for s in data["art_styles"]],
        layer_counts=data["layer_counts"],
    )


def notices() -> list[Notice]:
    return [Notice(**n) for n in _load()["notices"]]
