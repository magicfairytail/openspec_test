"""认证核心领域服务（多标识登录、锁定策略、改密重登、忘记密码重置）。"""

from __future__ import annotations

from dataclasses import asdict
from datetime import timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from app.core.deps import CurrentUser, build_current_user
from app.core.exceptions import AppError, BadRequestError, ForbiddenError, UnauthorizedError
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    evaluate_password_strength,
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


def _find_user_by_account(db: Session, account: str) -> SysUser | None:
    cleaned = account.strip()
    phone_digest = hmac_index(cleaned)
    return db.scalar(
        select(SysUser)
        .options(joinedload(SysUser.school), joinedload(SysUser.college))
        .where(
            or_(
                SysUser.username == cleaned,
                SysUser.email == cleaned.lower(),
                SysUser.phone_hash == phone_digest,
            )
        )
    )


def _find_user_by_contact(db: Session, channel: str, target: str) -> SysUser | None:
    cleaned = target.strip()
    if channel == "sms":
        return db.scalar(select(SysUser).where(SysUser.phone_hash == hmac_index(cleaned)))
    return db.scalar(select(SysUser).where(SysUser.email == cleaned.lower()))


def authenticate_user(db: Session, req: LoginRequest) -> dict:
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

    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = now
    db.add(user)
    db.commit()
    db.refresh(user)

    pwd_sig = password_signature(user.password_hash)
    access_token, expires_in = create_access_token(user.id, user.role, pwd_sig)
    refresh_token = create_refresh_token(user.id, user.role, pwd_sig, remember_me=req.remember_me)

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": expires_in,
        "user": asdict(build_current_user(user)),
    }


def refresh_access_token(db: Session, refresh_token: str) -> dict:
    payload = decode_token(refresh_token, expected_type="refresh")
    user = db.scalar(select(SysUser).where(SysUser.id == int(payload["sub"])))
    if user is None:
        raise UnauthorizedError("刷新令牌无效")
    if user.status != 1:
        raise ForbiddenError("账号已被禁用，请联系管理员")
    if payload["pwd_sig"] != password_signature(user.password_hash):
        raise UnauthorizedError("密码已变更，请重新登录")

    access_token, expires_in = create_access_token(user.id, user.role, password_signature(user.password_hash))
    return {"access_token": access_token, "expires_in": expires_in}


def _assert_strong_password(new_password: str, confirm_password: str) -> None:
    if new_password != confirm_password:
        raise BadRequestError("两次输入的新密码不一致")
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

    verify_and_consume_code(
        db,
        channel=req.channel,
        target=req.target,
        purpose="reset_pwd",
        code=req.code,
    )

    user.password_hash = hash_password(req.new_password)
    user.failed_login_count = 0
    user.locked_until = None
    db.add(user)
    db.commit()
    return {"reset": True}
