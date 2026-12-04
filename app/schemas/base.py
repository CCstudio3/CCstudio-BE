"""응답 DTO의 공통 베이스.

파이썬은 snake_case, JSON 응답은 명세대로 camelCase. 손으로 변환하지 않는다.
"""

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class CamelModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        from_attributes=True,
    )
