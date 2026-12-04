"""관리자 토큰, 서명 URL, 로그인 잠금.

비밀번호는 .env 평문을 서버에서만 비교한다. 프론트에는 절대 두지 않는다.
bcrypt로 올릴 때는 verify_admin_password 안쪽만 바꾸면 된다.
"""

import hashlib
import hmac
import secrets
import time

from app.core.config import settings

MAX_FAILURES = 5
LOCKOUT_SECONDS = 600
ADMIN_TOKEN_TTL = 600

# 매장 PC 한 대에서 도는 단일 프로세스라 메모리에 둔다.
_admin_tokens: dict[str, float] = {}
_failures: dict[str, list[float]] = {}


def verify_admin_password(raw: str) -> bool:
    return secrets.compare_digest(raw.encode("utf-8"), settings.admin_password.encode("utf-8"))


def is_locked_out(ip: str) -> bool:
    now = time.time()
    recent = [t for t in _failures.get(ip, []) if now - t < LOCKOUT_SECONDS]
    _failures[ip] = recent
    return len(recent) >= MAX_FAILURES


def record_failure(ip: str) -> None:
    _failures.setdefault(ip, []).append(time.time())


def clear_failures(ip: str) -> None:
    _failures.pop(ip, None)


def issue_admin_token() -> tuple[str, int]:
    token = "adm_" + secrets.token_urlsafe(24)
    _admin_tokens[token] = time.time() + ADMIN_TOKEN_TTL
    return token, ADMIN_TOKEN_TTL


def verify_admin_token(token: str) -> bool:
    exp = _admin_tokens.get(token)
    if exp is None:
        return False
    if time.time() > exp:
        _admin_tokens.pop(token, None)
        return False
    return True


def _sign(key: str, exp: int) -> str:
    msg = f"{key}:{exp}".encode()
    return hmac.new(settings.secret_key.encode(), msg, hashlib.sha256).hexdigest()[:32]


def sign_url(key: str) -> str:
    """손님 사진이 URL 추측만으로 열리지 않게 만료 서명을 붙인다.

    key는 storage_dir 기준 상대 경로. 예: sess_01/assets/ast_7f2.jpg
    """
    exp = int(time.time()) + settings.signed_url_ttl_minutes * 60
    return f"/api/v1/files/{key}?exp={exp}&sig={_sign(key, exp)}"


def verify_signature(key: str, sig: str, exp: int) -> bool:
    if exp < int(time.time()):
        return False
    return hmac.compare_digest(sig, _sign(key, exp))
