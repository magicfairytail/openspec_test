"""学校二级学院端 API 的 Pydantic 请求/响应模型。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.enums import DISCIPLINE_CATEGORIES

DISCIPLINE_CATEGORY_VALUES: frozenset[str] = frozenset(
    item["value"] for item in DISCIPLINE_CATEGORIES
)


class ThesisCreateRequest(BaseModel):
    """创建草稿；草稿阶段允许字段暂缺，正式提交时执行 13 项强校验。"""

    graduation_year: int | None = Field(default=None, ge=1900, le=2100)
    thesis_type: str | None = Field(default=None, max_length=32)
    discipline_category: str | None = Field(default=None, max_length=64)
    department: str | None = Field(default=None, max_length=128)
    major: str | None = Field(default=None, max_length=128)
    class_name: str | None = Field(default=None, max_length=64)
    student_name: str | None = Field(default=None, max_length=64)
    student_no: str | None = Field(default=None, max_length=64)
    supervisor: str | None = Field(default=None, max_length=64)
    title: str | None = Field(default=None, max_length=255)
    abstract: str | None = None
    plagiarism_rate: Decimal | None = Field(
        default=None,
        ge=0,
        le=100,
        max_digits=5,
        decimal_places=2,
    )
    blind_confirmed: bool | None = None

    @field_validator("discipline_category")
    @classmethod
    def _validate_discipline_category(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if cleaned and cleaned not in DISCIPLINE_CATEGORY_VALUES:
            raise ValueError("学科门类必须取自系统冻结的学科门类字典")
        return cleaned


class ThesisUpdateRequest(ThesisCreateRequest):
    """草稿/退回论文原地编辑；仅更新请求中显式出现的字段。"""


class ThesisFileItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    thesis_id: int
    file_role: str
    original_name: str
    mime_type: str
    file_size: int
    sha256: str
    uploaded_by: int
    version: int
    is_current: bool
    replaced_by_id: int | None = None
    created_at: datetime


class ExpertOpinionItem(BaseModel):
    """对外匿名专家明细的唯一统一字段集。"""

    expert_alias: str
    total_score: float | None = None
    grade: str | None = None
    grade_label: str | None = None
    is_passed: bool | None = None
    veto_triggered: bool = False
    veto_reason: str | None = None
    comment: str = ""


class PublishedFeedbackItem(BaseModel):
    round_no: int
    summary_comment: str
    avg_score: float | None = None
    grade: str | None = None
    grade_label: str | None = None
    is_passed: bool | None = None
    status_snapshot: str
    expert_opinions: list[ExpertOpinionItem] = Field(default_factory=list)
    pushed_at: datetime


class RectificationItem(BaseModel):
    id: int
    thesis_id: int
    thesis_code: str
    title: str
    student_name: str
    student_no: str
    major: str
    graduation_year: int
    thesis_status: str
    school_id: int
    college_id: int
    issue_note: str
    status: str
    response_note: str | None = None
    submit_version: int
    submitted_by: int | None = None
    submitted_at: datetime | None = None
    closed_by: int | None = None
    closed_at: datetime | None = None
    verify_comment: str | None = None
    created_at: datetime
    updated_at: datetime


class CollegeThesisItem(BaseModel):
    id: int
    thesis_code: str
    title: str
    graduation_year: int
    thesis_type: str
    discipline_category: str
    department: str
    major: str
    class_name: str
    student_name: str
    student_no: str
    supervisor: str
    plagiarism_rate: float | None = None
    status: str
    status_label: str
    review_type: str
    submission_version: int
    avg_score: float | None = None
    grade: str | None = None
    grade_label: str | None = None
    is_passed: bool | None = None
    latest_feedback_round_no: int | None = None
    created_at: datetime
    updated_at: datetime


class CollegeThesisDetail(CollegeThesisItem):
    abstract: str
    blind_confirmed: bool
    school_review_comment: str | None = None
    last_submitted_main_file_id: int | None = None
    last_submitted_plagiarism_file_id: int | None = None
    submitted_at: datetime | None = None
    files: list[ThesisFileItem] = Field(default_factory=list)
    latest_feedback: PublishedFeedbackItem | None = None
    published_feedback_history: list[PublishedFeedbackItem] = Field(
        default_factory=list
    )
    rectifications: list[RectificationItem] = Field(default_factory=list)


class DeleteResponse(BaseModel):
    deleted: bool = True


class SubmissionResponse(BaseModel):
    thesis_id: int
    submission_version: int
    status: str


class CsvFailedRow(BaseModel):
    row_no: int
    reason: str


class CsvImportResponse(BaseModel):
    imported_count: int
    failed_rows: list[CsvFailedRow] = Field(default_factory=list)


class ResultSummary(BaseModel):
    draft_total: int
    submitted_to_school_total: int
    sampled_total: int
    not_sampled_total: int
    reviewed_total: int
    rechecking_total: int
    returned_total: int
    rectifying_total: int


class RectificationRespondResponse(BaseModel):
    rectification_id: int
    submit_version: int
    status: str
    thesis_status: str
