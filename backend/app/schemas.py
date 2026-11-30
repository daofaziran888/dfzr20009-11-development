"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    # 签字/汇总/开考等动作可以显式给出发生时间，便于按各自发生时的授权留档。
    values: dict[str, Any] = Field(default_factory=dict)
    occurred_at: str | int | float | None = None


class SignPayload(BaseModel):
    """签实操分/平时分：评委编号、分数、发生时间。"""

    judge_no: str = ""
    judge_name: str = ""
    master_name: str = ""
    score: str | int | float | None = None
    occurred_at: str | int | float | None = None
    remark: str | None = None


class CredentialActionPayload(BaseModel):
    """凭据/考位动作：汇总、开考、核验。"""

    action: str = ""
    occurred_at: str | int | float | None = None
    sheet_id: int | None = None
    remark: str | None = None
