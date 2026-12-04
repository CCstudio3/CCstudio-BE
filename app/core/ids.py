"""sess_ / ast_ / drf_ / bp_ / job_ 접두사 ID."""

import uuid


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"
