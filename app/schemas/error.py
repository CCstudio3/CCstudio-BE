from typing import Any

from app.core.errors import ErrorCode
from app.schemas.base import CamelModel


class ErrorBody(CamelModel):
    code: ErrorCode
    message: str
    detail: dict[str, Any] | None = None


class ErrorResponse(CamelModel):
    error: ErrorBody
