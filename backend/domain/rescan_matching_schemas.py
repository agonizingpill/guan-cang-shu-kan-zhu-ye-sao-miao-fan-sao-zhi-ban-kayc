from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class ReceiveBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: code
    slot: code
    # 本批交来的新图号清单（图本身没有页号）。
    assets: list[code] = Field(min_length=1)
    # {待返扫页号: {图号: 识别概率}}，只列机台给出的候选与概率。
    candidates: dict[int, dict[str, float]]


class LockMatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: code
    page: int = Field(ge=1)
    asset: code


class Rematch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: code
