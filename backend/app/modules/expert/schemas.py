"""专家与专家组组长端请求契约。"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictRequest(BaseModel):
    """业务请求默认拒绝未知字段，防止绕过服务端白名单。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ExpertProfileRequest(StrictRequest):
    real_name: str = Field(default="", max_length=64)
    organization: str = Field(default="", max_length=128)
    title: str = Field(default="", max_length=64)
    major_field: str = Field(default="", max_length=128)
    bank_card: str | None = Field(default=None, max_length=64)
    bank_name: str | None = Field(default=None, max_length=128)
    id_card: str | None = Field(default=None, max_length=32)
    # 仅用于显式拦截本人篡改；服务端从不采纳请求值。
    school_id: int | None = None
    is_external: bool | None = None


class SendBindCodeRequest(StrictRequest):
    channel: Literal["sms", "email"]
    target: str = Field(..., min_length=1, max_length=254)


class BindContactRequest(StrictRequest):
    channel: Literal["sms", "email"]
    target: str = Field(..., min_length=1, max_length=254)
    code: str = Field(..., min_length=1, max_length=16)


class ReviewItemScoreInput(StrictRequest):
    rubric_item_id: int = Field(..., ge=1)
    score: Decimal
    remark: str = Field(default="", max_length=500)


class ReviewDraftRequest(StrictRequest):
    veto_political: bool = False
    veto_academic: bool = False
    veto_reason: str | None = Field(default=None, max_length=4000)
    comment: str = Field(default="", max_length=4000)
    item_scores: list[ReviewItemScoreInput] = Field(default_factory=list, max_length=200)
    # 兼容客户端提交的派生字段；服务端始终忽略并权威重算。
    total_score: Decimal | None = None
    grade: str | None = Field(default=None, max_length=16)


class DispatchRequest(StrictRequest):
    thesis_id: int = Field(..., ge=1)
    dispatch_mode: Literal["auto", "manual"]
    expert_user_ids: list[int] = Field(default_factory=list, max_length=100)
    auto_count: int = Field(default=2, ge=1, le=20)
    due_days: int = Field(default=14, ge=1, le=180)


class SupplementDispatchRequest(StrictRequest):
    expert_user_ids: list[int] = Field(..., min_length=1, max_length=100)
    due_days: int = Field(default=7, ge=1, le=180)


class UrgeRequest(StrictRequest):
    pass


class ReassignRequest(StrictRequest):
    new_expert_user_id: int = Field(..., ge=1)
    reason: str | None = Field(default=None, max_length=255)
    due_days: int = Field(default=7, ge=1, le=180)


class SanitizedExpertOpinionInput(StrictRequest):
    expert_alias: str = Field(..., min_length=1, max_length=64)
    comment: str = Field(default="", max_length=4000)
    veto_reason: str | None = Field(default=None, max_length=4000)


class FeedbackRequest(StrictRequest):
    expected_round_no: int = Field(..., ge=1)
    summary_comment: str = Field(..., min_length=1, max_length=8000)
    sanitized_expert_opinions: list[SanitizedExpertOpinionInput] | None = Field(
        default=None, max_length=100
    )
