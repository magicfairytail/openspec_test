"""跨轨道冻结的全局领域枚举与展示映射。"""

from enum import StrEnum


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
    SAMPLED = "SAMPLED"
    REVIEWING = "REVIEWING"
    REVIEWED_PENDING = "REVIEWED_PENDING"
    PASSED = "PASSED"
    FAILED = "FAILED"
    RECHECK_APPLIED = "RECHECK_APPLIED"
    RECTIFYING = "RECTIFYING"
    RECTIFIED = "RECTIFIED"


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
    ATTACHMENT = "attachment"
    RECTIFICATION = "rectification"


class AssignmentStatus(StrEnum):
    PENDING = "pending"
    DRAFT = "draft"
    SUBMITTED = "submitted"


class RecheckStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class RectificationStatus(StrEnum):
    PENDING = "pending"
    SUBMITTED = "submitted"
    CLOSED = "closed"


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
    ThesisStatus.SAMPLED: "已抽中待派发",
    ThesisStatus.REVIEWING: "专家评审中",
    ThesisStatus.REVIEWED_PENDING: "评审完成待组长反馈",
    ThesisStatus.PASSED: "已通过",
    ThesisStatus.FAILED: "未通过",
    ThesisStatus.RECHECK_APPLIED: "复审申请中",
    ThesisStatus.RECTIFYING: "学院整改中",
    ThesisStatus.RECTIFIED: "整改已完成",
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


def get_frozen_enums_payload() -> dict[str, list[dict[str, str]]]:
    """返回供前端与第三方契约消费的标准枚举字典。"""

    def _pack(enum_cls: type[StrEnum], labels: dict[str, str]) -> list[dict[str, str]]:
        return [{"value": item.value, "label": labels[item.value]} for item in enum_cls]

    return {
        "user_roles": _pack(UserRole, USER_ROLE_LABELS),
        "thesis_statuses": _pack(ThesisStatus, THESIS_STATUS_LABELS),
        "review_types": _pack(ReviewType, REVIEW_TYPE_LABELS),
        "dispatch_modes": _pack(DispatchMode, DISPATCH_MODE_LABELS),
        "review_grades": _pack(ReviewGrade, REVIEW_GRADE_LABELS),
    }
