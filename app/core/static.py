"""Vite 빌드 결과와 React Router의 직접 진입을 함께 서빙한다."""

from pathlib import PurePosixPath

from starlette.exceptions import HTTPException
from starlette.staticfiles import StaticFiles


class SPAStaticFiles(StaticFiles):
    async def get_response(self, path, scope):
        normalized = path.replace("\\", "/").lstrip("/")
        try:
            return await super().get_response(path, scope)
        except HTTPException as exc:
            if (
                exc.status_code != 404
                or normalized.split("/", 1)[0] in {"api", "docs", "redoc", "static", "assets"}
                or PurePosixPath(normalized).suffix
            ):
                raise
            return await super().get_response("index.html", scope)
