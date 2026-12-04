from typing import Any, Literal

from app.core.errors import ErrorCode
from app.schemas.base import CamelModel


class JobError(CamelModel):
    code: ErrorCode
    message: str


class JobStatus(CamelModel):
    job_id: str
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    progress: int = 0  # 0~100
    queue_position: int = 0
    result: dict[str, Any] | None = None
    error: JobError | None = None
