"""跨轨道冻结的全局领域枚举、字典与动态等级判定契约。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import StrEnum
from typing import Any

from app.core.exceptions import AppError


class UserRole(StrEnum):
    INSTITUTE_ADMIN = "institute_admin"
    ACADEMIC_AFFAIRS = "academic_affairs"
    COLLEGE = "college"
    EXPERT_LEADER = "expert_leader"
    EXPERT = "expert"


class ThesisStatus(StrEnum):
    DRAFT = "DRAFT"
    PENDING_SCHOOL = "PENDING_SCHOOL"
    RETURNED = "RETURNED"
    SUBMITTED = "SUBMITTED"
    NOT_SAMPLED = "NOT_SAMPLED"
    SAMPLED = "SAMPLED"
    REVIEWING = "REVIEWING"
    REVIEWED_PENDING = "REVIEWED_PENDING"
    PASSED = "PASSED"
    FAILED = "FAILED"
    RECHECK_APPLIED = "RECHECK_APPLIED"
    RECTIFYING = "RECTIFYING"
    RECTIFIED = "RECTIFIED"
    RECTIFIED_CLOSED = "RECTIFIED_CLOSED"


class ReviewType(StrEnum):
    INITIAL = "initial"
    RECHECK = "recheck"


class DispatchMode(StrEnum):
    AUTO = "auto"
    MANUAL = "manual"


class ReviewGrade(StrEnum):
    A = "A"
    B = "B"
    C = "C"
    D = "D"


class FileRole(StrEnum):
    MAIN_THESIS = "main_thesis"
    PLAGIARISM_REPORT = "plagiarism_report"
    RECTIFICATION_THESIS = "rectification_thesis"
    ATTACHMENT = "attachment"
    RECTIFICATION_ATTACHMENT = "rectification_attachment"


SINGLE_SLOT_FILE_ROLES: frozenset[str] = frozenset(
    {
        FileRole.MAIN_THESIS.value,
        FileRole.PLAGIARISM_REPORT.value,
        FileRole.RECTIFICATION_THESIS.value,
    }
)
MULTI_APPEND_FILE_ROLES: frozenset[str] = frozenset(
    {
        FileRole.ATTACHMENT.value,
        FileRole.RECTIFICATION_ATTACHMENT.value,
    }
)


class AssignmentStatus(StrEnum):
    PENDING = "pending"
    DRAFT = "draft"
    SUBMITTED = "submitted"
    CANCELLED = "cancelled"


class RecheckStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class RectificationStatus(StrEnum):
    PENDING = "pending"
    SUBMITTED = "submitted"
    CLOSED = "closed"


class BatchStatus(StrEnum):
    ACTIVE = "active"
    CLOSED = "closed"
    VOIDED = "voided"


class SamplingOutcome(StrEnum):
    SAMPLED = "sampled"
    NOT_SAMPLED = "not_sampled"


USER_ROLE_LABELS: dict[str, str] = {
    UserRole.INSTITUTE_ADMIN: "四川省评估院管理员",
    UserRole.ACADEMIC_AFFAIRS: "学校教务处",
    UserRole.COLLEGE: "学校二级学院",
    UserRole.EXPERT_LEADER: "专家组组长",
    UserRole.EXPERT: "普通评审专家",
}

THESIS_STATUS_LABELS: dict[str, str] = {
    ThesisStatus.DRAFT: "草稿",
    ThesisStatus.PENDING_SCHOOL: "待教务处审核",
    ThesisStatus.RETURNED: "教务处退回修改",
    ThesisStatus.SUBMITTED: "已上报评估院",
    ThesisStatus.NOT_SAMPLED: "未抽中",
    ThesisStatus.SAMPLED: "已抽中待派发",
    ThesisStatus.REVIEWING: "专家评审中",
    ThesisStatus.REVIEWED_PENDING: "评审完成待组长反馈",
    ThesisStatus.PASSED: "已通过",
    ThesisStatus.FAILED: "未通过",
    ThesisStatus.RECHECK_APPLIED: "复审申请中",
    ThesisStatus.RECTIFYING: "学院整改中",
    ThesisStatus.RECTIFIED: "整改已完成",
    ThesisStatus.RECTIFIED_CLOSED: "整改验收已关闭",
}

REVIEW_TYPE_LABELS: dict[str, str] = {
    ReviewType.INITIAL: "初审",
    ReviewType.RECHECK: "复审",
}

DISPATCH_MODE_LABELS: dict[str, str] = {
    DispatchMode.AUTO: "自动推送",
    DispatchMode.MANUAL: "手动推送",
}

REVIEW_GRADE_LABELS: dict[str, str] = {
    ReviewGrade.A: "优秀",
    ReviewGrade.B: "良好",
    ReviewGrade.C: "一般",
    ReviewGrade.D: "不合格",
}

# 四川省 21 个市（州）行政区划代码字典
SICHUAN_CITIES: list[dict[str, str]] = [
    {"value": "510100", "label": "成都市"},
    {"value": "510300", "label": "自贡市"},
    {"value": "510400", "label": "攀枝花市"},
    {"value": "510500", "label": "泸州市"},
    {"value": "510600", "label": "德阳市"},
    {"value": "510700", "label": "绵阳市"},
    {"value": "510800", "label": "广元市"},
    {"value": "510900", "label": "遂宁市"},
    {"value": "511000", "label": "内江市"},
    {"value": "511100", "label": "乐山市"},
    {"value": "511300", "label": "南充市"},
    {"value": "511400", "label": "眉山市"},
    {"value": "511500", "label": "宜宾市"},
    {"value": "511600", "label": "广安市"},
    {"value": "511700", "label": "达州市"},
    {"value": "511800", "label": "雅安市"},
    {"value": "511900", "label": "巴中市"},
    {"value": "512000", "label": "资阳市"},
    {"value": "513200", "label": "阿坝藏族羌族自治州"},
    {"value": "513300", "label": "甘孜藏族自治州"},
    {"value": "513400", "label": "凉山彝族自治州"},
]
SICHUAN_CITY_CODES: frozenset[str] = frozenset(item["value"] for item in SICHUAN_CITIES)

# 标准本科专业学科门类字典（含通用本科类默认值）
DISCIPLINE_CATEGORIES: list[dict[str, str]] = [
    {"value": "通用本科类", "label": "通用本科类"},
    {"value": "哲学", "label": "哲学"},
    {"value": "经济学", "label": "经济学"},
    {"value": "法学", "label": "法学"},
    {"value": "教育学", "label": "教育学"},
    {"value": "文学", "label": "文学"},
    {"value": "历史学", "label": "历史学"},
    {"value": "理学", "label": "理学"},
    {"value": "工学", "label": "工学"},
    {"value": "农学", "label": "农学"},
    {"value": "医学", "label": "医学"},
    {"value": "军事学", "label": "军事学"},
    {"value": "管理学", "label": "管理学"},
    {"value": "艺术学", "label": "艺术学"},
    {"value": "交叉学科", "label": "交叉学科"},
]

# 全项目统一的两套标准等级阈值预置：
# 通用百分制 {"A":90,"B":75,"C":60,"D":0}；临床医学/护理学 {"A":9,"B":8,"C":7,"D":0}
GENERAL_GRADE_THRESHOLDS: dict[str, float] = {"A": 90, "B": 75, "C": 60, "D": 0}
CLINICAL_GRADE_THRESHOLDS: dict[str, float] = {"A": 9, "B": 8, "C": 7, "D": 0}

GRADE_THRESHOLD_KEYS: frozenset[str] = frozenset({"A", "B", "C", "D"})
TWO_PLACES = Decimal("0.01")


def _to_decimal(value: Any, field_name: str) -> Decimal:
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise AppError(
            f"评分字段 {field_name} 必须为合法数值",
            http_status=422,
            code=42200,
        ) from exc


def parse_grade_thresholds(grade_thresholds_json: Any) -> dict[str, Decimal]:
    """解析标准 grade_thresholds_json（支持 JSON 字符串或 dict）。"""
    raw = grade_thresholds_json
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise AppError(
                "grade_thresholds_json 不是合法的 JSON 对象",
                http_status=422,
                code=42200,
            ) from exc
    if not isinstance(raw, Mapping):
        raise AppError(
            "grade_thresholds_json 必须为包含 A/B/C/D 四键的 JSON 对象",
            http_status=422,
            code=42200,
        )
    if set(raw.keys()) != set(GRADE_THRESHOLD_KEYS):
        raise AppError(
            "grade_thresholds_json 必须且仅包含 A/B/C/D 四键",
            http_status=422,
            code=42200,
        )
    return {key: _to_decimal(raw[key], f"grade_thresholds.{key}") for key in ("A", "B", "C", "D")}


def validate_grade_thresholds(
    max_score: Any,
    pass_score: Any,
    grade_thresholds_json: Any,
) -> dict[str, Decimal]:
    """校验模板阈值严格满足 max_score >= A > B > C == pass_score > D == 0，否则返回 42200。"""
    max_dec = _to_decimal(max_score, "max_score")
    pass_dec = _to_decimal(pass_score, "pass_score")
    thresholds = parse_grade_thresholds(grade_thresholds_json)
    a, b, c, d = (thresholds[key] for key in ("A", "B", "C", "D"))
    if not (max_dec >= a > b > c == pass_dec > d == Decimal("0")):
        raise AppError(
            "模板等级阈值必须满足 max_score >= A > B > C == pass_score > D == 0",
            http_status=422,
            code=42200,
        )
    return thresholds


# 便于跨模块调用的语义别名
validate_rubric_grade_config = validate_grade_thresholds
validate_grade_thresholds_json = validate_grade_thresholds
validate_rubric_thresholds = validate_grade_thresholds
validate_rubric_thresholds_json = validate_grade_thresholds


def _get_rubric_attr(rubric: Any, name: str, default: Any = None) -> Any:
    if isinstance(rubric, Mapping):
        return rubric.get(name, default)
    return getattr(rubric, name, default)


def _grade_label(grade_code: str) -> str:
    return REVIEW_GRADE_LABELS.get(grade_code, grade_code)


def evaluate_rubric_grade(
    raw_score: Any,
    rubric: Any,
    veto_triggered: bool = False,
) -> tuple[bool, str, str, Decimal]:
    """按模板 pass_score 与 grade_thresholds_json 动态判定等级。

    处理顺序：一票否决直接归零判 D；否则先按 Decimal ROUND_HALF_UP 舍入至 2 位小数，
    再依据严格校验后的阈值映射合格与等级，返回 (is_passed, grade_code, grade_label, rounded_score)。
    """
    if veto_triggered:
        return (False, ReviewGrade.D.value, _grade_label(ReviewGrade.D.value), Decimal("0.00"))

    pass_score = _get_rubric_attr(rubric, "pass_score", Decimal("60.00"))
    max_score = _get_rubric_attr(rubric, "max_score", Decimal("100.00"))
    thresholds_json = _get_rubric_attr(rubric, "grade_thresholds_json", None)
    pass_dec = _to_decimal(pass_score, "pass_score")
    max_dec = _to_decimal(max_score, "max_score")

    if thresholds_json is None or (isinstance(thresholds_json, str) and not thresholds_json.strip()):
        thresholds_json = {
            "A": min(Decimal("90"), max_dec),
            "B": min(Decimal("75"), max_dec),
            "C": pass_dec,
            "D": 0,
        }
        # 若默认推导不满足严格约束（例如自定义小分制），按 max_score 比例推导兜底
        try:
            thresholds = validate_grade_thresholds(max_dec, pass_dec, thresholds_json)
        except AppError:
            a = max_dec
            b = (max_dec + pass_dec) / 2
            thresholds_json = {"A": a, "B": b, "C": pass_dec, "D": 0}
            thresholds = validate_grade_thresholds(max_dec, pass_dec, thresholds_json)
    else:
        thresholds = validate_grade_thresholds(max_dec, pass_dec, thresholds_json)

    rounded_score = _to_decimal(raw_score, "raw_score").quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

    if rounded_score >= thresholds["A"]:
        grade_code = ReviewGrade.A.value
    elif rounded_score >= thresholds["B"]:
        grade_code = ReviewGrade.B.value
    elif rounded_score >= thresholds["C"]:
        grade_code = ReviewGrade.C.value
    else:
        grade_code = ReviewGrade.D.value

    is_passed = grade_code in (ReviewGrade.A.value, ReviewGrade.B.value, ReviewGrade.C.value)
    return (is_passed, grade_code, _grade_label(grade_code), rounded_score)


def get_frozen_enums_payload() -> dict[str, Any]:
    """返回供前端与第三方契约消费的标准枚举与字典。"""

    def _pack(enum_cls: type[StrEnum], labels: dict[str, str]) -> list[dict[str, str]]:
        return [{"value": item.value, "label": labels[item.value]} for item in enum_cls]

    return {
        "user_roles": _pack(UserRole, USER_ROLE_LABELS),
        "thesis_statuses": _pack(ThesisStatus, THESIS_STATUS_LABELS),
        "review_types": _pack(ReviewType, REVIEW_TYPE_LABELS),
        "dispatch_modes": _pack(DispatchMode, DISPATCH_MODE_LABELS),
        "review_grades": _pack(ReviewGrade, REVIEW_GRADE_LABELS),
        "grade_labels": {grade.value: REVIEW_GRADE_LABELS[grade] for grade in ReviewGrade},
        "grade_threshold_presets": {
            "general": GENERAL_GRADE_THRESHOLDS,
            "clinical": CLINICAL_GRADE_THRESHOLDS,
        },
        "sichuan_cities": SICHUAN_CITIES,
        "discipline_categories": DISCIPLINE_CATEGORIES,
    }
