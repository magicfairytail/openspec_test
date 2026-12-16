"""密码哈希与强度分级、JWT 双令牌与 pwd_sig 校验、敏感信息加密与脱敏工具。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

import bcrypt
import jwt
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings
from app.core.exceptions import UnauthorizedError

PasswordLevel = Literal["low", "medium", "high"]
TokenType = Literal["access", "refresh"]


@dataclass(frozen=True)
class PasswordStrengthResult:
    level: PasswordLevel
    passed: bool
    hints: list[str]


def hash_password(plain_password: str) -> str:
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def password_signature(password_hash: str) -> str:
    """生成密码哈希摘要写入 JWT Claim，改密或重置后所有旧 Token 立即失效。"""
    return hashlib.sha256(password_hash.encode("utf-8")).hexdigest()[:12]


def evaluate_password_strength(password: str) -> PasswordStrengthResult:
    """判定密码强度等级（low/medium/high），仅 medium 及以上允许提交。"""
    hints: list[str] = []
    has_lower = bool(re.search(r"[a-z]", password))
    has_upper = bool(re.search(r"[A-Z]", password))
    has_digit = bool(re.search(r"\d", password))
    has_symbol = bool(re.search(r"[^a-zA-Z0-9]", password))
    categories = sum([has_lower, has_upper, has_digit, has_symbol])

    if len(password) < 8:
        hints.append("密码长度不能少于 8 位")
    if categories < 2:
        hints.append("需至少包含大写字母、小写字母、数字、特殊符号中的 2 种")

    if len(password) < 8 or categories <= 1:
        return PasswordStrengthResult(level="low", passed=False, hints=hints)

    if (len(password) >= 10 and categories >= 3) or (len(password) >= 8 and categories == 4):
        return PasswordStrengthResult(level="high", passed=True, hints=[])

    return PasswordStrengthResult(
        level="medium",
        passed=True,
        hints=["建议增加长度至 10 位以上并组合 3 类字符以提升安全性"],
    )


def _get_fernet() -> Fernet:
    raw_key = get_settings().data_encryption_key.encode("utf-8")
    try:
        return Fernet(raw_key)
    except Exception:
        # 兜底：若配置非标准 Fernet key，则基于 SHA-256 派生 32 字节 urlsafe base64 key
        derived = base64.urlsafe_b64encode(hashlib.sha256(raw_key).digest())
        return Fernet(derived)


def encrypt_sensitive(plain_text: str) -> str:
    return _get_fernet().encrypt(plain_text.encode("utf-8")).decode("utf-8")


def decrypt_sensitive(cipher_text: str | None) -> str | None:
    if not cipher_text:
        return None
    try:
        return _get_fernet().decrypt(cipher_text.encode("utf-8")).decode("utf-8")
    except InvalidToken:
        return None


def hmac_index(value: str) -> str:
    """生成带服务端 Pepper 的确定性 HMAC-SHA256 索引（用于手机号/身份证精确检索与唯一约束）。"""
    pepper = get_settings().hash_pepper.encode("utf-8")
    normalized = value.strip().lower().encode("utf-8")
    return hmac.new(pepper, normalized, hashlib.sha256).hexdigest()


def mask_phone(phone: str | None) -> str | None:
    if not phone:
        return None
    s = phone.strip()
    if len(s) < 7:
        return "***"
    return f"{s[:3]}****{s[-4:]}"


def mask_id_card(id_card: str | None) -> str | None:
    if not id_card:
        return None
    s = id_card.strip()
    if len(s) < 8:
        return "****"
    return f"{s[:4]}{'*' * (len(s) - 8)}{s[-4:]}"


def mask_bank_card(bank_card: str | None) -> str | None:
    if not bank_card:
        return None
    s = bank_card.strip()
    if len(s) < 8:
        return "****"
    return f"{s[:4]}{'*' * (len(s) - 8)}{s[-4:]}"


def create_access_token(user_id: int, role: str, pwd_sig: str) -> tuple[str, int]:
    settings = get_settings()
    expires_seconds = settings.jwt_access_expire_minutes * 60
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "role": role,
        "pwd_sig": pwd_sig,
        "typ": "access",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=expires_seconds)).timestamp()),
    }
    token = jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return token, expires_seconds


def create_refresh_token(user_id: int, role: str, pwd_sig: str, remember_me: bool) -> str:
    settings = get_settings()
    ttl = (
        timedelta(days=settings.jwt_remember_refresh_days)
        if remember_me
        else timedelta(hours=settings.jwt_refresh_expire_hours)
    )
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "role": role,
        "pwd_sig": pwd_sig,
        "typ": "refresh",
        "rem": remember_me,
        "iat": int(now.timestamp()),
        "exp": int((now + ttl).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_token(token: str, expected_type: TokenType) -> dict[str, Any]:
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
        )
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("登录凭证无效或已过期") from exc

    if payload.get("typ") != expected_type or not payload.get("sub") or not payload.get("pwd_sig"):
        raise UnauthorizedError("登录凭证类型非法")
    return payload
