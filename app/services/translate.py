"""한국어 → 영어. 손님이 직접 입력한 문구만 번역한다.

그림체와 고정 지시문은 처음부터 영문 상수라 번역 호출이 0회다.
번역 결과는 원문 해시를 키로 캐싱한다. "바다", "밤하늘"은 하루에도 수십 번 들어온다.
"""

import hashlib
import re
import threading
import time
from collections import OrderedDict

from app.services import openai_client

MAX_TOKENS = 200
MAX_CACHE_SIZE = 1024
CACHE_TTL_SECONDS = 7 * 24 * 3600
_cache: OrderedDict[str, tuple[float, str]] = OrderedDict()
_lock = threading.Lock()

_ASCII_ONLY = re.compile(r"^[\x00-\x7F]*$")


def _key(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


def to_english(text: str) -> str:
    """빈 문자열과 이미 영어인 문구는 호출하지 않는다."""
    text = (text or "").strip()
    if not text or _ASCII_ONLY.match(text):
        return text

    key = _key(text)
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit is not None and hit[0] > now:
            _cache.move_to_end(key)
            return hit[1]
        _cache.pop(key, None)

    prompt = (
        "Translate the following into concise English suitable for an image "
        "generation prompt. Output the translation only, no quotes, no notes.\n\n"
        f"{text}"
    )
    out = openai_client.complete(prompt, max_tokens=MAX_TOKENS) or text
    with _lock:
        _cache[key] = (time.monotonic() + CACHE_TTL_SECONDS, out)
        _cache.move_to_end(key)
        while len(_cache) > MAX_CACHE_SIZE:
            _cache.popitem(last=False)
    return out


def clear_cache() -> None:
    with _lock:
        _cache.clear()
