"""全局论文生命周期 14 态状态机及跨轨道合法流转守卫。"""

from __future__ import annotations

from app.core.enums import ThesisStatus, UserRole
from app.core.exceptions import ConflictError, ForbiddenError

# 系统自动流转行动者标识（如全员 submitted 后 REVIEWING -> REVIEWED_PENDING）
SYSTEM_ACTOR_ROLE = "system"

# 允许的论文状态流转表: current_status -> { target_status: allowed_actor_roles }
ALLOWED_THESIS_TRANSITIONS: dict[ThesisStatus, dict[ThesisStatus, frozenset[UserRole | str]]] = {
    ThesisStatus.DRAFT: {
        ThesisStatus.PENDING_SCHOOL: frozenset({UserRole.COLLEGE}),
    },
    ThesisStatus.PENDING_SCHOOL: {
        ThesisStatus.SUBMITTED: frozenset({UserRole.ACADEMIC_AFFAIRS}),
        ThesisStatus.RETURNED: frozenset({UserRole.ACADEMIC_AFFAIRS}),
    },
    ThesisStatus.RETURNED: {
        # 取消 RETURNED -> DRAFT 歧义双路径，学院只能原地重报回 PENDING_SCHOOL
        ThesisStatus.PENDING_SCHOOL: frozenset({UserRole.COLLEGE}),
    },
    ThesisStatus.SUBMITTED: {
        ThesisStatus.SAMPLED: frozenset({UserRole.INSTITUTE_ADMIN}),
        ThesisStatus.NOT_SAMPLED: frozenset({UserRole.INSTITUTE_ADMIN}),
    },
    ThesisStatus.NOT_SAMPLED: {
        # 未派发批次作废回退
        ThesisStatus.SUBMITTED: frozenset({UserRole.INSTITUTE_ADMIN}),
    },
    ThesisStatus.SAMPLED: {
        ThesisStatus.REVIEWING: frozenset({UserRole.EXPERT_LEADER}),
        # 未派发批次作废回退（服务层额外校验不存在任何历史派发记录）
        ThesisStatus.SUBMITTED: frozenset({UserRole.INSTITUTE_ADMIN}),
    },
    ThesisStatus.REVIEWING: {
        # 设计标注为「系统自动：全员 submitted」；同时保留专家/组长显式触发能力
        ThesisStatus.REVIEWED_PENDING: frozenset(
            {UserRole.EXPERT, UserRole.EXPERT_LEADER, SYSTEM_ACTOR_ROLE}
        ),
    },
    ThesisStatus.REVIEWED_PENDING: {
        ThesisStatus.PASSED: frozenset({UserRole.EXPERT_LEADER}),
        ThesisStatus.FAILED: frozenset({UserRole.EXPERT_LEADER}),
    },
    ThesisStatus.FAILED: {
        ThesisStatus.RECHECK_APPLIED: frozenset({UserRole.ACADEMIC_AFFAIRS}),
        ThesisStatus.RECTIFYING: frozenset({UserRole.ACADEMIC_AFFAIRS}),
    },
    ThesisStatus.RECHECK_APPLIED: {
        ThesisStatus.SAMPLED: frozenset({UserRole.INSTITUTE_ADMIN}),
        ThesisStatus.FAILED: frozenset({UserRole.INSTITUTE_ADMIN}),
    },
    ThesisStatus.RECTIFYING: {
        ThesisStatus.RECTIFIED: frozenset({UserRole.COLLEGE}),
    },
    ThesisStatus.RECTIFIED: {
        ThesisStatus.RECTIFIED_CLOSED: frozenset({UserRole.ACADEMIC_AFFAIRS}),
        ThesisStatus.RECTIFYING: frozenset({UserRole.ACADEMIC_AFFAIRS}),
    },
    ThesisStatus.PASSED: {},
    ThesisStatus.RECTIFIED_CLOSED: {},
}

# 作废未派发批次时允许统一回退至 SUBMITTED 的状态
VOID_ROLLBACK_TARGET_STATUSES: frozenset[ThesisStatus] = frozenset(
    {ThesisStatus.SAMPLED, ThesisStatus.NOT_SAMPLED}
)


def _normalize_actor_role(actor_role: UserRole | str | None) -> str:
    """将行动者角色规范为字符串；None 视为系统行动者，未知字符串保留用于返回 40300 而非 ValueError。"""
    if actor_role is None:
        return SYSTEM_ACTOR_ROLE
    if isinstance(actor_role, UserRole):
        return actor_role.value
    if isinstance(actor_role, str):
        return actor_role
    value = getattr(actor_role, "value", None)
    return str(value if value is not None else actor_role)


def _normalize_status(status: ThesisStatus | str) -> ThesisStatus:
    return status if isinstance(status, ThesisStatus) else ThesisStatus(status)


def can_transition_thesis(
    current_status: ThesisStatus | str,
    target_status: ThesisStatus | str,
    actor_role: UserRole | str | None,
) -> bool:
    """判断指定角色是否可将论文从 current_status 流转到 target_status。"""
    current = _normalize_status(current_status)
    target = _normalize_status(target_status)
    allowed_roles = ALLOWED_THESIS_TRANSITIONS.get(current, {}).get(target)
    if allowed_roles is None:
        return False
    role_value = _normalize_actor_role(actor_role)
    return role_value in {_normalize_actor_role(item) for item in allowed_roles}


def assert_thesis_transition(
    current_status: ThesisStatus | str,
    target_status: ThesisStatus | str,
    actor_role: UserRole | str | None,
) -> None:
    """强制校验论文状态流转合法性，非法跳步抛 40901，角色越权抛 40300。"""
    current = _normalize_status(current_status)
    target = _normalize_status(target_status)
    targets = ALLOWED_THESIS_TRANSITIONS.get(current, {})
    if target not in targets:
        raise ConflictError(
            code=40901,
            message=f"当前论文状态({current.value})不允许流转至({target.value})",
        )
    allowed_roles = {_normalize_actor_role(item) for item in targets[target]}
    role_value = _normalize_actor_role(actor_role)
    if role_value not in allowed_roles:
        raise ForbiddenError(
            message=f"角色({role_value})无权将论文从({current.value})流转至({target.value})"
        )
