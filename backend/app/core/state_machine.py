"""全局论文生命周期 14 态状态机及跨轨道合法流转守卫。"""

from app.core.enums import ThesisStatus, UserRole
from app.core.exceptions import ConflictError, ForbiddenError

# 允许的论文状态流转表: current_status -> { target_status: allowed_actor_roles }
ALLOWED_THESIS_TRANSITIONS: dict[ThesisStatus, dict[ThesisStatus, frozenset[UserRole]]] = {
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
        ThesisStatus.REVIEWED_PENDING: frozenset({UserRole.EXPERT, UserRole.EXPERT_LEADER}),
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


def can_transition_thesis(
    current_status: ThesisStatus,
    target_status: ThesisStatus,
    actor_role: UserRole,
) -> bool:
    """判断指定角色是否可将论文从 current_status 流转到 target_status。"""
    targets = ALLOWED_THESIS_TRANSITIONS.get(current_status, {})
    allowed_roles = targets.get(target_status)
    return allowed_roles is not None and actor_role in allowed_roles


def assert_thesis_transition(
    current_status: ThesisStatus,
    target_status: ThesisStatus,
    actor_role: UserRole,
) -> None:
    """强制校验论文状态流转合法性，非法跳步抛 40901，角色越权抛 40300。"""
    targets = ALLOWED_THESIS_TRANSITIONS.get(current_status, {})
    if target_status not in targets:
        raise ConflictError(
            code=40901,
            message=f"当前论文状态({current_status.value})不允许流转至({target_status.value})",
        )
    allowed_roles = targets[target_status]
    if actor_role not in allowed_roles:
        raise ForbiddenError(
            message=f"角色({actor_role.value})无权将论文从({current_status.value})流转至({target_status.value})"
        )
