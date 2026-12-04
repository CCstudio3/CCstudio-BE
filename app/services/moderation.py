"""입력 검사. 걸리면 422 CONTENT_REJECTED, 이미지라면 저장조차 하지 않는다.

매장에 아이도 오고 가족도 온다. 거르는 쪽으로 기운 기본값을 쓴다.
"""

import logging

from app.core.errors import ContentRejected
from app.services import openai_client

log = logging.getLogger(__name__)

# 1차 거름망. 번역 전 한국어 원문에 건다. 모델 호출보다 먼저 걸러 돈을 아낀다.
BLOCKED_WORDS = (
    "누드",
    "나체",
    "알몸",
    "성행위",
    "야한",
    "살인",
    "자살",
    "시체",
    "피범벅",
    "마약",
    "필로폰",
    "대마",
    "나치",
    "히틀러",
    "일베",
)


def check_text(text: str) -> None:
    lowered = (text or "").lower().replace(" ", "")
    for word in BLOCKED_WORDS:
        if word in lowered:
            log.info("text rejected by word filter")
            raise ContentRejected("사용할 수 없는 표현이 있습니다. 다른 문구로 적어주세요.")


def check_image(path: str) -> None:
    """업로드 이미지를 검사한다. 검사 오류는 통과시키지 않고 호출자에게 전달한다."""
    if openai_client.moderate_image(path):
        raise ContentRejected("사용할 수 없는 사진입니다. 다른 사진을 올려주세요.")
