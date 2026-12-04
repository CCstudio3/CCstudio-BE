"""서명된 정적 파일. 명세의 signedUrl이 가리키는 곳.

GET /files/{assetId} 같은 추측 가능한 경로를 쓰지 않기 위해 만료 서명을 검사한다.
"""

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse

from app.core.config import settings
from app.core.errors import InvalidInput, SessionNotFound
from app.core.security import verify_signature

router = APIRouter(prefix="/files")


@router.get("/{key:path}", response_class=FileResponse)
def get_file(key: str, exp: int = Query(...), sig: str = Query(...)):
    if not verify_signature(key, sig, exp):
        raise InvalidInput("만료되었거나 잘못된 링크입니다.")

    root = settings.storage_dir.resolve()
    path = (root / key).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise SessionNotFound("파일을 찾을 수 없습니다.")
    return FileResponse(path)
