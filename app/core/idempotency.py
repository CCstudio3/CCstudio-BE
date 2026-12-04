"""Idempotency-Key. 명세의 중복 요청 처리 세 번째 겹.

중복 클릭은 이미 두 겹으로 막는다. 프론트가 버튼을 즉시 비활성화하고, 백엔드가
세션에 진행 중 job이 있으면 JOB_IN_PROGRESS로 막는다. 그래도 뚫리는 경우가 하나
남는다. 요청은 서버에 닿았는데 응답이 오는 길에 네트워크가 끊겨 클라이언트가
재시도하는 경우다. 이때 두 겹은 소용이 없다. 손님은 버튼을 한 번 눌렀는데
기회가 두 번 깎인다.

그래서 같은 키로 들어온 요청은 10분간 첫 응답을 그대로 돌려준다.

매장 PC 한 대에서 uvicorn 하나가 도는 구성이라 메모리에 둔다. 서버를 재시작하면
비지만, TTL이 10분이고 재시작 중에는 어차피 요청이 끊긴다.
"""

import threading
import time
from typing import Any

TTL_SECONDS = 600

_lock = threading.Lock()
_store: dict[tuple[str, str], tuple[float, Any]] = {}


def _purge(now: float) -> None:
    for k in [k for k, (exp, _) in _store.items() if exp < now]:
        _store.pop(k, None)


def recall(scope: str, key: str | None) -> Any | None:
    """같은 키의 첫 응답. 없거나 만료됐으면 None."""
    if not key:
        return None
    now = time.time()
    with _lock:
        _purge(now)
        hit = _store.get((scope, key))
        return hit[1] if hit else None


def remember(scope: str, key: str | None, value: Any) -> Any:
    """응답을 기억하고 그대로 돌려준다. 호출부가 return remember(...)로 쓴다."""
    if key:
        with _lock:
            _store[(scope, key)] = (time.time() + TTL_SECONDS, value)
    return value


def clear() -> None:
    with _lock:
        _store.clear()
