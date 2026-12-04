"""도메인 예외의 단일 출처.

라우터마다 try/except를 쓰지 않는다. 서비스가 예외를 던지고 여기 핸들러 한 곳에서
에러 JSON으로 바꾼다. 프론트는 code만 보고 분기한다.
"""

import logging
from enum import Enum
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

log = logging.getLogger(__name__)


class ErrorCode(str, Enum):
    """3.10에서도 돌도록 StrEnum 대신 str 혼합. 프론트 타입의 원본이다."""

    SESSION_NOT_FOUND = "SESSION_NOT_FOUND"
    PROGRAM_NOT_AVAILABLE = "PROGRAM_NOT_AVAILABLE"
    QUOTA_EXCEEDED = "QUOTA_EXCEEDED"
    JOB_IN_PROGRESS = "JOB_IN_PROGRESS"
    INVALID_INPUT = "INVALID_INPUT"
    CONTENT_REJECTED = "CONTENT_REJECTED"
    SESSION_LOCKED = "SESSION_LOCKED"
    ADMIN_UNAUTHORIZED = "ADMIN_UNAUTHORIZED"
    UPSTREAM_FAILED = "UPSTREAM_FAILED"
    LAYOUT_FAILED = "LAYOUT_FAILED"
    JOB_CANCELLED = "JOB_CANCELLED"
    NOT_FOUND = "NOT_FOUND"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class DomainError(Exception):
    code: ErrorCode
    status: int = 400
    message: str = ""

    def __init__(self, message: str | None = None, **detail: Any) -> None:
        self.message = message or self.message
        self.detail = detail or None
        super().__init__(self.message)


class SessionNotFound(DomainError):
    code, status, message = ErrorCode.SESSION_NOT_FOUND, 404, "세션을 찾을 수 없습니다."


class ProgramNotAvailable(DomainError):
    code, status, message = ErrorCode.PROGRAM_NOT_AVAILABLE, 501, "준비 중인 프로그램입니다."


class QuotaExceeded(DomainError):
    code, status, message = ErrorCode.QUOTA_EXCEEDED, 409, "생성 기회를 모두 사용했습니다."


class JobInProgress(DomainError):
    code, status, message = ErrorCode.JOB_IN_PROGRESS, 409, "이전 생성이 아직 끝나지 않았습니다."


class InvalidInput(DomainError):
    code, status, message = ErrorCode.INVALID_INPUT, 400, "입력값이 올바르지 않습니다."


class ContentRejected(DomainError):
    code, status, message = ErrorCode.CONTENT_REJECTED, 422, "사용할 수 없는 내용입니다."


class SessionLocked(DomainError):
    code, status, message = ErrorCode.SESSION_LOCKED, 409, "확정된 세션은 수정할 수 없습니다."


class AdminUnauthorized(DomainError):
    code, status, message = ErrorCode.ADMIN_UNAUTHORIZED, 401, "관리자 인증에 실패했습니다."


class UpstreamFailed(DomainError):
    code, status, message = ErrorCode.UPSTREAM_FAILED, 502, "AI 서비스 오류입니다."


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def _handle_http(request: Request, exc: HTTPException) -> JSONResponse:
        code = ErrorCode.NOT_FOUND if exc.status_code == 404 else ErrorCode.INVALID_INPUT
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": code.value, "message": str(exc.detail)}},
            headers=exc.headers,
        )

    @app.exception_handler(Exception)
    async def _handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        log.exception("request failed: %s", request.url.path, exc_info=exc)
        return JSONResponse(
            status_code=500,
            content={
                "error": {"code": ErrorCode.INTERNAL_ERROR.value, "message": "서버 오류입니다."}
            },
        )

    @app.exception_handler(DomainError)
    async def _handle(request: Request, exc: DomainError) -> JSONResponse:
        body: dict[str, Any] = {"code": exc.code.value, "message": exc.message}
        if exc.detail:
            body["detail"] = exc.detail
        return JSONResponse(status_code=exc.status, content={"error": body})

    @app.exception_handler(RequestValidationError)
    async def _handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        """프론트가 code 하나만 보고 분기하도록 422를 명세 포맷으로 돌려준다."""
        first = exc.errors()[0] if exc.errors() else {}
        return JSONResponse(
            status_code=400,
            content={
                "error": {
                    "code": ErrorCode.INVALID_INPUT.value,
                    "message": "입력값이 올바르지 않습니다.",
                    "detail": {"field": ".".join(str(x) for x in first.get("loc", []))},
                }
            },
        )
