"""정적 카탈로그. AI 호출 0회, 세션 불필요."""

from fastapi import APIRouter

from app.schemas.catalog import DioramaOptions, Notice, ProgramItem
from app.services import catalog_service

router = APIRouter(prefix="/catalog")


@router.get("/programs", response_model=list[ProgramItem])
def list_programs():
    """요구사항 1. 4개 전부 내려주되 디오라마만 available=True."""
    return catalog_service.list_programs()


@router.get("/diorama/options", response_model=DioramaOptions)
def diorama_options():
    """요구사항 8, 14. 그림체 3종 + 레이어 3·4·5."""
    return catalog_service.diorama_options()


@router.get("/notices", response_model=list[Notice])
def notices():
    """요구사항 3, 15. 팝업 문구를 여기서 내려 코드 수정 없이 고친다."""
    return catalog_service.notices()
