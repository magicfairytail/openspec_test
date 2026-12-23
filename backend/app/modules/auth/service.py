"""认证核心领域服务（多标识登录、72h 临时密码、锁定策略、改密重登、忘记密码重置与强制下线/补发）。"""

from __future__ import annotations

from dataclasses import asdict
from datetime import timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from app.core.audit import record_audit_log
from app.core.deps import CurrentUser, build_current_user
from app.core.enums import UserRole
from app.core.exceptions import AppError, BadRequestError, ForbiddenError, NotFoundError, UnauthorizedError
from app.core.notifier import record_access_log
from app.core.security import (
    assert_password_within_bounds,
    create_access_token,
    create_refresh_token,
    decode_token,
    evaluate_password_strength,
    generate_temp_password,
    hash_password,
    hmac_index,
    password_signature,
    verify_password,
)
from app.core.verification import issue_verification_code, verify_and_consume_code
from app.db.base import utcnow
from app.models.org_user import SysUser
from app.modules.auth.schemas import (
    ChangePasswordRequest,
    ForgotPasswordResetRequest,
    ForgotPasswordSendCodeRequest,
    LoginRequest,
)

MAX_FAILED_ATTEMPTS = 5
LOCK_DURATION_MINUTES = 15
LOGIN_FAILED_MESSAGE = "账号或密码错误"
TEMP_PASSWORD_EXPIRED_MESSAGE = "临时密码已失效，请联系上级管理员重新补发"


def _find_user_by_account(db: Session, account: str) -> SysUser | None:
    cleaned = account.strip()
    phone_digest = hmac_index(cleaned)
    email_digest = hmac_index(cleaned)
    return db.scalar(
        select(SysUser)
        .options(joinedload(SysUser.school), joinedload(SysUser.college), joinedload(SysUser.expert_profile))
        .where(
            or_(
                SysUser.username == cleaned,
                SysUser.email_hash == email_digest,
                SysUser.phone_hash == phone_digest,
            )
        )
    )


def _find_user_by_contact(db: Session, channel: str, target: str) -> SysUser | None:
    cleaned = target.strip()
    if channel == "sms":
        return db.scalar(
            select(SysUser)
            .options(joinedload(SysUser.school), joinedload(SysUser.college), joinedload(SysUser.expert_profile))
            .where(SysUser.phone_hash == hmac_index(cleaned))
        )
    return db.scalar(
        select(SysUser)
        .options(joinedload(SysUser.school), joinedload(SysUser.college), joinedload(SysUser.expert_profile))
        .where(SysUser.email_hash == hmac_index(cleaned.lower()))
    )


def authenticate_user(db: Session, req: LoginRequest, *, ip_address: str | None = None) -> dict:
    user = _find_user_by_account(db, req.account)
    if user is None:
        raise UnauthorizedError(LOGIN_FAILED_MESSAGE)

    if user.status != 1:
        raise ForbiddenError("账号已被禁用，请联系管理员")

    now = utcnow()
    if user.locked_until is not None and user.locked_until > now:
        raise ForbiddenError("账号因连续登录失败已暂时锁定，请 15 分钟后再试")

    if not verify_password(req.password, user.password_hash):
        user.failed_login_count += 1
        if user.failed_login_count >= MAX_FAILED_ATTEMPTS:
            user.locked_until = now + timedelta(minutes=LOCK_DURATION_MINUTES)
        db.add(user)
        db.commit()
        raise UnauthorizedError(LOGIN_FAILED_MESSAGE)

    # 初始/重置临时密码超过 72 小时未修改，拒绝登录
    if (
        user.must_change_password
        and user.initial_password_expires_at is not None
        and user.initial_password_expires_at < now
    ):
        raise ForbiddenError(TEMP_PASSWORD_EXPIRED_MESSAGE)

    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = now
    db.add(user)
    db.commit()
    db.refresh(user)

    pwd_sig = password_signature(user.password_hash)
    access_token, expires_in = create_access_token(user.id, user.role, pwd_sig, token_version=user.token_version)
    refresh_token = create_refresh_token(
        user.id,
        user.role,
        pwd_sig,
        remember_me=req.remember_me,
        token_version=user.token_version,
    )

    # 登录成功写入独立 access_logs（脱敏 ip_hash，不污染 audit_logs）
    record_access_log(
        db,
        user=user,
        event_type="login",
        path="/api/v1/auth/login",
        ip_address=ip_address,
    )

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": expires_in,
        "user": asdict(build_current_user(user)),
    }


def refresh_access_token(db: Session, refresh_token: str) -> dict:
    payload = decode_token(refresh_token, expected_type="refresh")
    user = db.scalar(
        select(SysUser)
        .options(joinedload(SysUser.school), joinedload(SysUser.college), joinedload(SysUser.expert_profile))
        .where(SysUser.id == int(payload["sub"]))
    )
    if user is None:
        raise UnauthorizedError("刷新令牌无效")
    if user.status != 1:
        raise ForbiddenError("账号已被禁用，请联系管理员")
    if payload["pwd_sig"] != password_signature(user.password_hash):
        raise UnauthorizedError("密码已变更，请重新登录")
    if int(payload.get("ver", -1)) != int(user.token_version or 0):
        raise UnauthorizedError("登录状态已失效，请重新登录")

    access_token, expires_in = create_access_token(
        user.id,
        user.role,
        password_signature(user.password_hash),
        token_version=user.token_version,
    )
    return {"access_token": access_token, "expires_in": expires_in}


def _assert_strong_password(new_password: str, confirm_password: str) -> None:
    if new_password != confirm_password:
        raise BadRequestError("两次输入的新密码不一致")
    # 先执行字符数 8~64 与 UTF-8 字节数 <= 72 的硬边界校验（42200）
    assert_password_within_bounds(new_password)
    strength = evaluate_password_strength(new_password)
    if not strength.passed:
        raise AppError(
            "密码强度为低，需包含字母、数字或符号组合且达到中及以上强度",
            http_status=422,
            code=42200,
            data={"level": strength.level, "hints": strength.hints},
        )


def change_user_password(db: Session, current_user: CurrentUser, req: ChangePasswordRequest) -> dict:
    user = db.scalar(select(SysUser).where(SysUser.id == current_user.id))
    if user is None:
        raise UnauthorizedError("用户不存在")
    if not verify_password(req.old_password, user.password_hash):
        raise BadRequestError("原密码错误")

    _assert_strong_password(req.new_password, req.confirm_password)

    user.password_hash = hash_password(req.new_password)
    user.must_change_password = False
    user.initial_password_expires_at = None
    user.token_version = int(user.token_version or 0) + 1
    user.failed_login_count = 0
    user.locked_until = None
    db.add(user)
    db.commit()
    return {"relogin_required": True}


def send_forgot_password_code(db: Session, req: ForgotPasswordSendCodeRequest) -> dict:
    user = _find_user_by_contact(db, req.channel, req.target)
    if user is None:
        raise BadRequestError("未找到绑定该手机号或邮箱的账号")
    if user.status != 1:
        raise ForbiddenError("账号已被禁用，请联系管理员")

    _code, ttl = issue_verification_code(
        db,
        channel=req.channel,
        target=req.target,
        purpose="reset_pwd",
        user_id=user.id,
    )
    return {"sent": True, "ttl_seconds": ttl}


def reset_forgot_password(db: Session, req: ForgotPasswordResetRequest) -> dict:
    _assert_strong_password(req.new_password, req.confirm_password)
    user = _find_user_by_contact(db, req.channel, req.target)
    if user is None:
        raise BadRequestError("未找到绑定该手机号或邮箱的账号")
    if user.status != 1:
        raise ForbiddenError("账号已被禁用，请联系管理员")

    verify_and_consume_code(
        db,
        channel=req.channel,
        target=req.target,
        purpose="reset_pwd",
        code=req.code,
    )

    user.password_hash = hash_password(req.new_password)
    user.must_change_password = False
    user.initial_password_expires_at = None
    user.token_version = int(user.token_version or 0) + 1
    user.failed_login_count = 0
    user.locked_until = None
    db.add(user)
    db.commit()
    return {"reset": True}


def _assert_operator_can_manage(operator: CurrentUser, target: SysUser) -> None:
    """强制下线/重置密码权限边界与禁止自锁校验。"""
    if operator.id == target.id:
        raise BadRequestError("禁止对自己执行强制下线或重置密码操作")
    if operator.role == UserRole.INSTITUTE_ADMIN:
        return
    if operator.role == UserRole.ACADEMIC_AFFAIRS:
        if target.role == UserRole.COLLEGE.value and target.school_id == operator.school_id:
            return
        raise ForbiddenError("教务处仅可对本校二级学院账号执行强制下线或重置密码")
    raise ForbiddenError("当前角色无权执行账号强制下线或重置密码操作")


def _load_target_user(db: Session, target_user_id: int) -> SysUser:
    target = db.scalar(select(SysUser).where(SysUser.id == target_user_id))
    if target is None:
        raise NotFoundError("目标账号不存在")
    return target


def force_logout_user(db: Session, operator: CurrentUser, target_user_id: int) -> dict:
    """强制下线：仅自增 token_version 并写审计日志，不改密码与档案标记。"""
    target = _load_target_user(db, target_user_id)
    _assert_operator_can_manage(operator, target)
    target.token_version = int(target.token_version or 0) + 1
    db.add(target)
    record_audit_log(
        db,
        actor_user_id=operator.id,
        actor_role=operator.role.value,
        action="force_logout",
        resource_type="sys_user",
        resource_id=str(target.id),
        detail={"token_version": target.token_version},
    )
    db.commit()
    return {"user_id": target.id, "token_version": target.token_version}


def reset_user_temp_password(db: Session, operator: CurrentUser, target_user_id: int, ttl_hours: int = 72) -> dict:
    """重置/补发临时密码：刷新 72h 随机密码 + 自增 token_version + 解锁 + 置 must_change_password，不改 profile_completed。"""
    target = _load_target_user(db, target_user_id)
    _assert_operator_can_manage(operator, target)
    temp = generate_temp_password(ttl_hours=ttl_hours)
    target.password_hash = hash_password(temp.password)
    target.must_change_password = True
    target.initial_password_expires_at = temp.expires_at
    target.token_version = int(target.token_version or 0) + 1
    target.failed_login_count = 0
    target.locked_until = None
    db.add(target)
    record_audit_log(
        db,
        actor_user_id=operator.id,
        actor_role=operator.role.value,
        action="reset_temp_password",
        resource_type="sys_user",
        resource_id=str(target.id),
        detail={"token_version": target.token_version, "expires_at": temp.expires_at.isoformat()},
    )
    db.commit()
    return {
        "user_id": target.id,
        "temp_password": temp.password,
        "expires_at": temp.expires_at.isoformat(),
        "token_version": target.token_version,
    }
