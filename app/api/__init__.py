"""라우터 집계. main.py는 이 api_router 하나만 include한다."""

from fastapi import APIRouter

from app.api import admin, catalog, diorama, files, jobs, sessions

api_router = APIRouter()
api_router.include_router(catalog.router, tags=["catalog"])
api_router.include_router(sessions.router, tags=["sessions"])
api_router.include_router(diorama.router, tags=["diorama"])
api_router.include_router(jobs.router, tags=["jobs"])
api_router.include_router(admin.router, tags=["admin"])
api_router.include_router(files.router, tags=["files"])
