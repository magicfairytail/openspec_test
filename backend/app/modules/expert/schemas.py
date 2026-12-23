"""专家与专家组组长端请求模型。"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictRequest(BaseModel):
    """个人资料类请求禁止夹带本人不可修改或角色禁止采集的字段。"""

    model_config = ConfigDict(extra="forbid")


class ExpertOnboardingRequest(StrictRequest):
    real_name: str = Field(min_length=1, max_length=64)
    organization: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=64)
    major_field: str = Field(min_length=1, max_length=128)
    bank_card: str | None = Field(default=None, min_length=8, max_length=32)
    bank_name: str | None = Field(default=None, min_length=1, max_length=128)
    id_card: str | None = Field(default=None, min_length=8, max_length=32)


class ExpertProfileUpdateRequest(StrictRequest):
    real_name: str | None = Field(default=None, min_length=1, max_length=64)
    organization: str | None = Field(default=None, min_length=1, max_length=128)
    title: str | None = Field(default=None, min_length=1, max_length=64)
    major_field: str | None = Field(default=None, min_length=1, max_length=128)
    bank_card: str | None = Field(default=None, min_length=8, max_length=32)
    bank_name: str | None = Field(default=None, min_length=1, max_length=128)
    id_card: str | None = Field(default=None, min_length=8, max_length=32)


class SendBindCodeRequest(BaseModel):
    channel: Literal["sms", "email"]
    target: str = Field(min_length=1, max_length=254)


class BindContactRequest(BaseModel):
    channel: Literal["sms", "email"]
    target: str = Field(min_length=1, max_length=254)
    code: str = Field(min_length=1, max_length=16)


class ReviewItemScoreInput(BaseModel):
    rubric_item_id: int = Field(gt=0)
    score: Decimal = Field(ge=0)
    remark: str = Field(default="", max_length=500)


class ReviewDraftRequest(BaseModel):
    veto_political: bool = False
    veto_academic: bool = False
    veto_reason: str | None = Field(default=None, max_length=2000)
    comment: str = Field(default="", max_length=5000)
    item_scores: list[ReviewItemScoreInput] = Field(default_factory=list)


class ReviewSubmitRequest(ReviewDraftRequest):
    pass


class DispatchRequest(BaseModel):
    thesis_id: int = Field(gt=0)
    dispatch_mode: Literal["auto", "manual"]
    expert_user_ids: list[int] | None = None
    auto_count: int = Field(default=2, ge=1, le=10)
    due_days: int = Field(default=14, ge=1, le=90)


class SupplementDispatchRequest(BaseModel):
    expert_user_ids: list[int] = Field(min_length=1)
    due_days: int = Field(default=7, ge=1, le=90)


class ReassignRequest(BaseModel):
    new_expert_user_id: int = Field(gt=0)
    reason: str | None = Field(default=None, max_length=255)
    due_days: int = Field(default=7, ge=1, le=90)


class SanitizedExpertOpinion(BaseModel):
    expert_alias: str = Field(min_length=1, max_length=32)
    comment: str = Field(default="", max_length=5000)
    veto_reason: str | None = Field(default=None, max_length=2000)


class LeaderFeedbackRequest(BaseModel):
    expected_round_no: int = Field(ge=1)
    summary_comment: str = Field(min_length=1, max_length=5000)
    sanitized_expert_opinions: list[SanitizedExpertOpinion] | None = None
