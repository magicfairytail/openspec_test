"""跨轨道冻结的 FastAPI 鉴权、五角色 RBAC、首次登录守卫与三级组织数据范围依赖。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.enums import UserRole
from app.core.exceptions import ForbiddenError, OnboardingRequiredError, UnauthorizedError
from app.core.security import decode_token, decrypt_sensitive, mask_email, mask_phone, password_signature
from app.db.session import get_db
from app.models.org_user import SysUser

OnboardingRequiredType = Literal["change_password", "school_profile", "expert_onboarding"] | None

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class CurrentUser:
    id: int
    username: str
    real_name: str
    role: UserRole
    school_id: int | None
    school_name: str | None
    college_id: int | None
    college_name: str | None
    phone_masked: str | None
    email_masked: str | None
    is_first_login: bool
    must_change_password: bool
    onboarding_required_type: OnboardingRequiredType


def resolve_onboarding_type(user: SysUser) -> OnboardingRequiredType:
    """两级解耦守卫：① 任意角色 must_change_password 优先拦截改密；② 再按角色校验档案完善。"""
    if user.must_change_password:
        return "change_password"
    if user.role == UserRole.ACADEMIC_AFFAIRS.value:
        if user.school is None or not user.school.profile_completed:
            return "school_profile"
        return None
    if user.role in (UserRole.EXPERT.value, UserRole.EXPERT_LEADER.value):
        profile = user.expert_profile
        if profile is None or not profile.profile_completed:
            return "expert_onboarding"
        return None
    return None


def build_current_user(user: SysUser) -> CurrentUser:
    phone_plain = decrypt_sensitive(user.phone_enc)
    email_plain = decrypt_sensitive(user.email_enc)
    return CurrentUser(
        id=user.id,
        username=user.username,
        real_name=user.real_name,
        role=UserRole(user.role),
        school_id=user.school_id,
        school_name=user.school.school_name if user.school else None,
        college_id=user.college_id,
        college_name=user.college.college_name if user.college else None,
        phone_masked=mask_phone(phone_plain),
        email_masked=mask_email(email_plain),
        is_first_login=bool(user.is_first_login),
        must_change_password=bool(user.must_change_password),
        onboarding_required_type=resolve_onboarding_type(user),
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> CurrentUser:
    """校验 Bearer JWT、账号启用状态、pwd_sig 与 token_version（允许首次登录态用于 /me、退出及初始化提交）。"""
    if credentials is None or not credentials.credentials:
        raise UnauthorizedError("请先登录")

    payload = decode_token(credentials.credentials, expected_type="access")
    user_id = int(payload["sub"])

    user = db.scalar(
        select(SysUser)
        .options(
            joinedload(SysUser.school),
            joinedload(SysUser.college),
            joinedload(SysUser.expert_profile),
        )
        .where(SysUser.id == user_id)
    )
    if user is None:
        raise UnauthorizedError("用户不存在或登录凭证无效")
    if user.status != 1:
        raise ForbiddenError("账号已被禁用，请联系管理员")
    if payload["pwd_sig"] != password_signature(user.password_hash):
        raise UnauthorizedError("密码已变更，请重新登录")
    if int(payload.get("ver", -1)) != int(user.token_version or 0):
        raise UnauthorizedError("登录状态已失效，请重新登录")

    return build_current_user(user)


def require_initialized_user(current_user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    """拦截未完成首次登录初始化（改密或档案完善）的任意角色用户（返回 40301）。"""
    onboarding = current_user.onboarding_required_type
    if onboarding == "change_password":
        raise OnboardingRequiredError(
            "请先修改初始密码",
            data={"onboarding_required_type": "change_password"},
        )
    if onboarding == "school_profile":
        raise OnboardingRequiredError(
            "请先完善学校基本信息",
            data={"onboarding_required_type": "school_profile"},
        )
    if onboarding == "expert_onboarding":
        raise OnboardingRequiredError(
            "请先完善专家基本信息",
            data={"onboarding_required_type": "expert_onboarding"},
        )
    return current_user


def require_roles(
    *roles: UserRole,
    allow_first_login: bool = False,
) -> Callable[..., CurrentUser]:
    """五角色 RBAC 依赖工厂，默认同时启用首次登录强制初始化守卫。"""
    allowed = frozenset(roles)
    base_dep = get_current_user if allow_first_login else require_initialized_user

    def _checker(current_user: CurrentUser = Depends(base_dep)) -> CurrentUser:
        if current_user.role not in allowed:
            raise ForbiddenError("当前角色无权执行该操作")
        return current_user

    return _checker


def assert_school_scope(user: CurrentUser, target_school_id: int) -> None:
    """校验省级/校级组织数据范围：评估院全省放行，教务处与二级学院仅限本校。"""
    if user.role == UserRole.INSTITUTE_ADMIN:
        return
    if user.role in (UserRole.ACADEMIC_AFFAIRS, UserRole.COLLEGE):
        if user.school_id is not None and user.school_id == target_school_id:
            return
    raise ForbiddenError("无权访问其他高校的数据资源")


def assert_college_scope(user: CurrentUser, target_school_id: int, target_college_id: int) -> None:
    """校验省-校-院三级数据范围：评估院全省放行，教务处限本校，二级学院严格限本院。"""
    if user.role == UserRole.INSTITUTE_ADMIN:
        return
    if user.role == UserRole.ACADEMIC_AFFAIRS:
        if user.school_id is not None and user.school_id == target_school_id:
            return
        raise ForbiddenError("无权访问其他高校的数据资源")
    if user.role == UserRole.COLLEGE:
        if (
            user.school_id is not None
            and user.college_id is not None
            and user.school_id == target_school_id
            and user.college_id == target_college_id
        ):
            return
        raise ForbiddenError("无权访问其他二级学院的数据资源")
    raise ForbiddenError("当前角色无权访问该学院数据资源")
