from app.schemas.base import CamelModel
from app.schemas.session import Quotas


class AdminAuthRequest(CamelModel):
    password: str


class AdminAuthResponse(CamelModel):
    admin_token: str
    expires_in: int


class GrantRequest(CamelModel):
    kind: str  # draft | blueprint
    amount: int = 1


class GrantResponse(CamelModel):
    quotas: Quotas


class ResetResponse(CamelModel):
    session_id: str
