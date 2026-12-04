"""입력 검사. 걸리면 422 CONTENT_REJECTED, 이미지라면 저장조차 하지 않는다.

매장에 아이도 오고 가족도 온다. 거르는 쪽으로 기운 기본값을 쓴다.
"""

import logging

from app.core.config import settings
from app.core.errors import ContentRejected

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
    """업로드 즉시 돈다. 키가 없으면 통과시킨다.

    매장 운영을 막지 않기 위해서다. 키 없이 돌릴 일은 개발 중뿐이고, 그때는
    손님 사진도 없다.
    """
    if not settings.openai_api_key:
        return
    # TODO: 모더레이션 엔드포인트 연결. 지금은 업로드를 막지 않는다.
    return
