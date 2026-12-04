"""설정된 저장소 밖으로 나가지 않는 파일 삭제."""

import shutil
from pathlib import Path

from app.core.config import settings


def unlink_storage(key: str | None) -> None:
    if not key:
        return
    root = settings.storage_dir.resolve()
    path = (root / key).resolve()
    if path.is_relative_to(root) and path.is_file():
        path.unlink()


def unlink_output(path_value: str | None) -> None:
    if not path_value:
        return
    root = settings.output_dir.expanduser().resolve()
    path = Path(path_value).resolve()
    if path.is_relative_to(root) and path.is_file():
        path.unlink()


def remove_session_storage(session_id: str) -> None:
    root = settings.storage_dir.resolve()
    path = (root / session_id).resolve()
    if path.parent != root or path == root:
        raise ValueError("저장소 밖의 세션 폴더는 삭제할 수 없습니다.")
    if path.is_dir():
        shutil.rmtree(path)


def remove_blueprint_storage(session_id: str, blueprint_id: str) -> None:
    root = settings.storage_dir.resolve()
    parent = (root / session_id / "blueprints").resolve()
    path = (parent / blueprint_id).resolve()
    if not parent.is_relative_to(root) or path.parent != parent:
        raise ValueError("저장소 밖의 설계도 폴더는 삭제할 수 없습니다.")
    if path.is_dir():
        shutil.rmtree(path)
