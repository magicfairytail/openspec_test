"""教务处端的严格请求与对外响应契约。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    field_validator,
    model_validator,
)

from app.core.enums import SICHUAN_CITY_CODES


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _trim(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


class SchoolProfileUpdate(StrictModel):
    school_name: str = Field(min_length=1, max_length=128)
    province: str = "四川省"
    city_code: str
    city_address: str = Field(min_length=1, max_length=255)
    student_count: StrictInt = Field(ge=1, le=2_147_483_647)

    @field_validator(
        "school_name", "province", "city_code", "city_address", mode="before"
    )
    @classmethod
    def strings_trimmed(cls, value: Any) -> Any:
        return _trim(value)

    @field_validator("province")
    @classmethod
    def province_only_sichuan(cls, value: str) -> str:
        if value != "四川省":
            raise ValueError("仅支持四川省")
        return value

    @field_validator("city_code")
    @classmethod
    def city_code_valid(cls, value: str) -> str:
        if value not in SICHUAN_CITY_CODES:
            raise ValueError("无效的四川省市州编码")
        return value


class SchoolProfileOut(StrictModel):
    id: int
    school_code: str
    school_name: str
    province: str
    city_code: str
    city_address: str
    student_count: int
    profile_completed: bool


class CollegeCreate(StrictModel):
    college_code: str = Field(min_length=1, max_length=64)
    college_name: str = Field(min_length=1, max_length=128)
    contact_name: str = Field(default="", max_length=64)
    contact_phone: str = Field(default="", max_length=64)

    @field_validator(
        "college_code", "college_name", "contact_name", "contact_phone", mode="before"
    )
    @classmethod
    def trim_fields(cls, value: Any) -> Any:
        if value is None:
            return ""
        return _trim(value)


class CollegeUpdate(StrictModel):
    college_name: str | None = Field(default=None, min_length=1, max_length=128)
    contact_name: str | None = Field(default=None, max_length=64)
    contact_phone: str | None = Field(default=None, max_length=64)
    status: StrictInt | None = Field(default=None, ge=0, le=1)

    @field_validator("college_name", "contact_name", "contact_phone", mode="before")
    @classmethod
    def trim_update_fields(cls, value: Any) -> Any:
        return _trim(value)

    @model_validator(mode="after")
    def at_least_one_and_no_null(self) -> CollegeUpdate:
        if not self.model_fields_set:
            raise ValueError("至少提交一个可修改字段")
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("更新字段不能为 null")
        return self


class CollegeItem(StrictModel):
    id: int
    school_id: int
    college_code: str
    college_name: str
    contact_name: str
    contact_phone: str
    status: int


class CollegeAccountCreate(StrictModel):
    username: str = Field(min_length=1, max_length=64)
    real_name: str = Field(min_length=1, max_length=64)
    college_id: StrictInt = Field(gt=0)
    phone: str | None = None
    email: str | None = None

    @field_validator("username", "real_name", mode="before")
    @classmethod
    def trim_required_strings(cls, value: Any) -> Any:
        return _trim(value)

    @field_validator("phone", "email", mode="before")
    @classmethod
    def optional_trimmed(cls, value: Any) -> Any:
        if value is None:
            return None
        if not isinstance(value, str):
            raise TypeError("必须是字符串")
        value = value.strip()
        return value or None

    @field_validator("phone")
    @classmethod
    def phone_valid(cls, value: str | None) -> str | None:
        if value is not None:
            import re

            if not re.fullmatch(r"1[3-9]\d{9}", value):
                raise ValueError("手机号格式不正确")
        return value

    @field_validator("email")
    @classmethod
    def email_valid(cls, value: str | None) -> str | None:
        if value is not None:
            import re

            if len(value) > 254 or not re.fullmatch(
                r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+",
                value,
            ):
                raise ValueError("邮箱格式不正确")
            return value.lower()
        return value


class CollegeAccountUpdate(StrictModel):
    real_name: str | None = Field(default=None, min_length=1, max_length=64)
    status: StrictInt | None = Field(default=None, ge=0, le=1)

    @field_validator("real_name", mode="before")
    @classmethod
    def trim_real_name(cls, value: Any) -> Any:
        return _trim(value)

    @model_validator(mode="after")
    def validate_update(self) -> CollegeAccountUpdate:
        if not self.model_fields_set:
            raise ValueError("至少提交一个可修改字段")
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("更新字段不能为 null")
        return self


class CollegeAccountItem(StrictModel):
    id: int
    username: str
    real_name: str
    role: str
    school_id: int | None
    college_id: int | None
    college_name: str | None
    status: int
    must_change_password: bool
    initial_password_expires_at: datetime | None
    phone_masked: str | None
    email_masked: str | None
    last_login_at: datetime | None
    locked_until: datetime | None


class CollegeAccountCreated(CollegeAccountItem):
    temp_password: str
    initial_password_expires_at: datetime


class BatchApproveItem(StrictModel):
    thesis_id: StrictInt = Field(gt=0)
    expected_submission_version: StrictInt = Field(gt=0)


class BatchApproveRequest(StrictModel):
    items: list[BatchApproveItem] = Field(min_length=1)
    anonymity_verified: StrictBool

    @model_validator(mode="after")
    def validate_items(self) -> BatchApproveRequest:
        if self.anonymity_verified is not True:
            raise ValueError("必须先确认匿名合规")
        ids = [item.thesis_id for item in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("批通过清单中论文不能重复")
        return self


class ReasonRequest(StrictModel):
    reason: str = Field(min_length=1)

    @field_validator("reason", mode="before")
    @classmethod
    def trim_reason(cls, value: Any) -> Any:
        return _trim(value)


class RectifyRequest(StrictModel):
    issue_note: str = Field(min_length=1)

    @field_validator("issue_note", mode="before")
    @classmethod
    def trim_note(cls, value: Any) -> Any:
        return _trim(value)


class VerifyRequest(StrictModel):
    decision: Literal["approved", "returned"]
    expected_submit_version: StrictInt = Field(gt=0)
    verify_comment: str = Field(min_length=1)

    @field_validator("verify_comment", mode="before")
    @classmethod
    def trim_comment(cls, value: Any) -> Any:
        return _trim(value)


class ThesisAuditItem(StrictModel):
    thesis_id: int
    thesis_code: str
    title: str
    school_id: int
    college_id: int
    college_name: str
    graduation_year: int
    discipline_category: str
    department: str
    major: str
    student_name: str
    student_no: str
    supervisor: str
    plagiarism_rate: Decimal | float | None
    submission_version: int
    submitted_at: datetime | None
    last_submitted_main_file_id: int | None
    last_submitted_plagiarism_file_id: int | None


class ResultSummary(StrictModel):
    draft_total: int
    submitted_to_school_total: int
    submitted_to_institute_total: int
    sampled_total: int
    not_sampled_total: int
    reviewed_total: int
    rechecking_total: int


class FeedbackSummary(StrictModel):
    round_no: int
    avg_score: Decimal | float | None
    grade: str | None
    grade_label: str | None
    is_passed: bool | None
    published_at: datetime


class AllowedExpertOpinion(StrictModel):
    expert_alias: str | None = None
    total_score: int | float | None = None
    grade: str | None = None
    grade_label: str | None = None
    is_passed: bool | None = None
    veto_triggered: bool | None = None
    veto_reason: str | None = None
    comment: str | None = None


class PublishedFeedback(StrictModel):
    round_no: int
    summary_comment: str
    avg_score: Decimal | float | None
    grade: str | None
    grade_label: str | None
    is_passed: bool | None
    published_at: datetime
    expert_opinions: list[AllowedExpertOpinion]


class SchoolThesisResultItem(StrictModel):
    thesis_id: int
    thesis_code: str
    title: str
    school_id: int
    college_id: int
    college_name: str
    graduation_year: int
    discipline_category: str
    major: str
    student_name: str
    student_no: str
    supervisor: str
    status: str
    review_type: str
    submission_version: int
    submitted_at: datetime | None
    latest_feedback: FeedbackSummary | None


class ThesisFileItem(StrictModel):
    id: int
    file_role: str
    original_name: str
    mime_type: str
    file_size: int
    version: int
    is_current: bool
    created_at: datetime


class RecheckItem(StrictModel):
    id: int
    reason: str
    status: str
    decision_comment: str | None
    decided_at: datetime | None
    created_at: datetime


class RectificationBrief(StrictModel):
    id: int
    status: str
    issue_note: str
    response_note: str | None
    submitted_at: datetime | None
    submit_version: int
    closed_at: datetime | None
    verify_comment: str | None
    created_at: datetime


class SchoolThesisResultDetail(StrictModel):
    thesis_id: int
    thesis_code: str
    title: str
    school_id: int
    college_id: int
    college_name: str
    graduation_year: int
    discipline_category: str
    major: str
    student_name: str
    student_no: str
    supervisor: str
    status: str
    review_type: str
    submission_version: int
    submitted_at: datetime | None
    files: list[ThesisFileItem]
    latest_feedback: PublishedFeedback | None
    published_feedback_history: list[PublishedFeedback]
    recheck_requests: list[RecheckItem]
    rectifications: list[RectificationBrief]


class RectificationItem(StrictModel):
    rectification_id: int
    thesis_id: int
    thesis_code: str
    title: str
    college_id: int
    college_name: str
    graduation_year: int
    student_name: str
    student_no: str
    status: str
    issue_note: str
    response_note: str | None
    submitted_at: datetime | None
    submit_version: int
    verify_comment: str | None
    closed_at: datetime | None
    created_at: datetime


class BatchApproveResponse(StrictModel):
    approved_count: int
    thesis_ids: list[int]


class ThesisStatusResponse(StrictModel):
    thesis_id: int
    status: str


class RecheckCreateResponse(StrictModel):
    recheck_id: int
    thesis_status: str


class RectificationCreateResponse(StrictModel):
    rectification_id: int
    thesis_status: str


class VerifyResponse(StrictModel):
    rectification_id: int
    status: str
    thesis_status: str
    submit_version: int
