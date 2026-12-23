"""评估院端请求/响应契约 Schema（登记、指标模板、抽检规则与批次、复审审批、数据大屏）。"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.enums import UserRole

MAX_EMAIL_LENGTH = 254


class EmptyBody(BaseModel):
    model_config = ConfigDict(extra="ignore")


class AccountCreateRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    real_name: str = Field(..., min_length=1, max_length=64)
    role: UserRole
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=MAX_EMAIL_LENGTH)
    school_code: str | None = Field(default=None, max_length=64)
    school_name: str | None = Field(default=None, max_length=128)
    city_code: str | None = Field(default=None, max_length=32)
    school_id: int | None = None
    is_external: bool = False
    major_field: str | None = Field(default=None, max_length=128)


class AccountUpdateRequest(BaseModel):
    real_name: str | None = Field(default=None, min_length=1, max_length=64)
    role: UserRole | None = None
    status: int | None = Field(default=None, ge=0, le=1)
    school_id: int | None = None
    is_external: bool | None = None
    major_field: str | None = Field(default=None, max_length=128)


class RubricItemInput(BaseModel):
    level1_name: str = Field(..., min_length=1, max_length=64)
    level1_weight: Decimal
    level2_name: str = Field(..., min_length=1, max_length=128)
    level2_description: str = Field(default="", max_length=2000)
    max_score: Decimal
    sort_order: int | None = None


class RubricCreateRequest(BaseModel):
    rubric_name: str = Field(..., min_length=1, max_length=128)
    discipline_category: str = Field(..., min_length=1, max_length=64)
    max_score: Decimal
    pass_score: Decimal
    grade_thresholds_json: dict[str, Any] | str
    is_default: bool = False
    items: list[RubricItemInput] = Field(..., min_length=1)


class RubricUpdateRequest(RubricCreateRequest):
    status: int | None = Field(default=None, ge=0, le=1)


class SamplingRuleUpdateRequest(BaseModel):
    rule_name: str | None = Field(default=None, max_length=128)
    sample_ratio: Decimal = Field(..., ge=1, le=100)
    region_filter: str | None = Field(default=None, max_length=128)
    school_filter: str | None = Field(default=None, max_length=128)
    major_filter: str | None = Field(default=None, max_length=128)


class SamplingBatchGenerateRequest(BaseModel):
    graduation_year: int = Field(..., ge=1900, le=2200)
    rule_id: int | None = None


class SamplingBatchVoidRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=500)


class RecheckDecideRequest(BaseModel):
    decision: Literal["approved", "rejected"]
    decision_comment: str = Field(default="", max_length=2000)
