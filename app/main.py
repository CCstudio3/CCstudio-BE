"""FastAPI 앱 조립. 라우터 등록, 에러 핸들러, 정적 파일 서빙."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.staticfiles import StaticFiles

from app.api import api_router
from app.core.cleanup import start_scheduler, stop_scheduler
from app.core.config import settings
from app.core.db import init_db
from app.core.errors import register_error_handlers
from app.core.queue import start_workers, stop_workers
from app.core.static import SPAStaticFiles
from app.schemas.error import ErrorResponse
from app.services.job_service import recover_interrupted_jobs


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    settings.storage_dir.mkdir(parents=True, exist_ok=True)
    settings.static_dir.mkdir(parents=True, exist_ok=True)
    settings.output_dir.expanduser().mkdir(parents=True, exist_ok=True)
    recover_interrupted_jobs()
    start_workers()
    start_scheduler()
    yield
    stop_scheduler()
    stop_workers()


app = FastAPI(
    title="CCstudio API",
    version="0.2.0",
    lifespan=lifespan,
    responses={code: {"model": ErrorResponse} for code in (400, 401, 404, 409, 422, 500, 501, 502)},
)

# 개발 중 Vite(5173)만 허용. 배포 시엔 FastAPI가 dist/를 서빙하므로 CORS 자체가 필요 없다.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

register_error_handlers(app)
app.include_router(api_router, prefix="/api/v1")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


app.mount("/static", StaticFiles(directory=settings.static_dir, check_dir=False), name="static")
app.mount(
    "/", SPAStaticFiles(directory=settings.static_dir, html=True, check_dir=False), name="frontend"
)
