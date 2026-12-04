"""레퍼런스 사진 업로드·삭제. 요구사항 7.

장변 2048px로 줄여 저장한다. 원본을 그대로 들고 있을 이유가 없고, 모델에 보낼
때도 이 크기면 충분하다. 저장 경로는 storage/{sessionId}/assets/{assetId}.png.
"""

import logging
from io import BytesIO

from fastapi import UploadFile
from sqlalchemy.orm import Session as DbSession

from app.core.config import settings
from app.core.db import transactional
from app.core.errors import InvalidInput, SessionLocked, SessionNotFound
from app.core.ids import new_id
from app.core.security import sign_url
from app.core.session_lock import session_mutation
from app.crud import asset as asset_crud
from app.crud import session as session_crud
from app.models import Session as SessionModel
from app.schemas.session import AssetUploadResponse
from app.services import moderation

log = logging.getLogger(__name__)

ALLOWED_TYPES = {"image/jpeg", "image/png"}  # 컴퓨터 웹 업로드. HEIC는 받지 않는다
MAX_BYTES = 20 * 1024 * 1024
MAX_EDGE_PX = 2048
LOCKED_STATES = {"finalizing", "done"}


def require_owned_asset(db: DbSession, sess: SessionModel, asset_id: str):
    row = asset_crud.get(db, asset_id)
    if row is None or row.session_id != sess.id or row.deleted_at is not None:
        raise SessionNotFound("사진을 찾을 수 없습니다.")
    if not (settings.storage_dir / row.path).is_file():
        raise SessionNotFound("사진 파일이 없습니다. 다시 올려주세요.")
    return row


def upload(db: DbSession, sess: SessionModel, file: UploadFile) -> AssetUploadResponse:
    asset_id, rel, width, height = _prepare_upload(db, sess, file)
    dest = settings.storage_dir / rel
    try:
        # External inspection must not block staff reset.
        moderation.check_image(str(dest))
        return _record_upload(db, sess, asset_id, rel, width, height)
    except FileNotFoundError as exc:
        raise SessionNotFound("사진 파일이 삭제되었습니다. 다시 올려주세요.") from exc
    except Exception:
        dest.unlink(missing_ok=True)
        raise


@session_mutation
def _prepare_upload(db: DbSession, sess: SessionModel, file: UploadFile):
    if sess.state in LOCKED_STATES:
        raise SessionLocked

    if file.content_type not in ALLOWED_TYPES:
        raise InvalidInput("JPG 또는 PNG만 올릴 수 있습니다.", contentType=file.content_type)

    raw = file.file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise InvalidInput("파일이 20MB를 넘습니다.", maxBytes=MAX_BYTES)
    if not raw:
        raise InvalidInput("빈 파일입니다.")

    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        with Image.open(BytesIO(raw)) as im:
            if im.format not in {"JPEG", "PNG"}:
                raise InvalidInput("JPG 또는 PNG 파일만 올릴 수 있습니다.")
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((MAX_EDGE_PX, MAX_EDGE_PX))
            width, height = im.size
            asset_id = new_id("ast")
            rel = f"{sess.id}/assets/{asset_id}.png"
            dest = settings.storage_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            im.save(dest, format="PNG")
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise InvalidInput("이미지를 읽을 수 없습니다.") from exc

    return asset_id, rel, width, height


@session_mutation
@transactional
def _record_upload(db: DbSession, sess: SessionModel, asset_id, rel, width, height):
    if sess.state in LOCKED_STATES:
        raise SessionLocked
    if not (settings.storage_dir / rel).is_file():
        raise SessionNotFound("사진 파일이 삭제되었습니다. 다시 올려주세요.")
    asset_crud.create(db, asset_id, sess.id, rel, width, height)
    return AssetUploadResponse(
        asset_id=asset_id, signed_url=sign_url(rel), width=width, height=height
    )


@session_mutation
@transactional
def delete(db: DbSession, sess: SessionModel, asset_id: str) -> None:
    if sess.state in LOCKED_STATES:
        raise SessionLocked

    row = asset_crud.get(db, asset_id)
    if row is None or row.session_id != sess.id or row.deleted_at is not None:
        raise SessionNotFound("사진을 찾을 수 없습니다.")

    (settings.storage_dir / row.path).unlink(missing_ok=True)
    asset_crud.soft_delete(db, row)

    # 지운 사진이 입력에 걸려 있으면 같이 떼어낸다
    current = session_crud.get_input(db, sess.id)
    if current.reference_asset_id == asset_id:
        session_crud.save_input(db, sess.id, reference_asset_id=None)
