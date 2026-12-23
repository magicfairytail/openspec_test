"""可插拔验证码通知抽象（开发期 ConsoleMockProvider + 生产 Smtp/HttpSms 网关 + 按用途严禁降级检查）。"""

from __future__ import annotations

import hmac
import logging
import secrets
from datetime import timedelta
from typing import Literal, Protocol

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import BadRequestError, ServiceUnavailableError
from app.core.security import hmac_index
from app.db.base import utcnow
from app.models.org_user import VerificationCode

logger = logging.getLogger(__name__)

VerificationChannel = Literal["sms", "email"]
VerificationPurpose = Literal["bind_phone", "bind_email", "reset_pwd"]

CODE_TTL_SECONDS = 300
COOLDOWN_SECONDS = 60


class VerificationProvider(Protocol):
    def send(self, channel: VerificationChannel, target: str, code: str, purpose: VerificationPurpose) -> None:
        ...


class ConsoleMockProvider:
    """开发/测试环境模拟验证码通道，仅打印日志而不真实外发。"""

    def send(self, channel: VerificationChannel, target: str, code: str, purpose: VerificationPurpose) -> None:
        logger.info("[MOCK VERIFICATION] channel=%s purpose=%s code=%s", channel, purpose, code)


def get_verification_provider() -> VerificationProvider:
    settings = get_settings()
    if settings.verification_provider == "mock":
        if settings.app_env == "production":
            raise ServiceUnavailableError(
                "生产环境禁止启用 mock 验证码提供者，请配置真实 SMS/SMTP 凭据",
                code=50300,
            )
        return ConsoleMockProvider()
    # 生产验证码通道：按渠道分别使用真实 SMTP 或 HTTP 短信网关；
    # 严禁对手机换绑/找回密码等验证码做站内信或邮件降级。
    from app.core.notifier import SmtpEmailProvider, HttpSmsProvider

    class _GatewayProvider:
        def send(self, channel: VerificationChannel, target: str, code: str, purpose: VerificationPurpose) -> None:
            if channel == "sms":
                sms = HttpSmsProvider.from_settings()
                if not sms.is_configured:
                    raise ServiceUnavailableError(
                        "短信网关未配置或不可用，无法发送验证码；请先配置可用的短信网关凭据",
                        code=50300,
                    )
                sms.send_code(target, code, purpose)
                return
            email_provider = SmtpEmailProvider.from_settings()
            if not email_provider.is_configured:
                if settings.app_env == "production":
                    raise ServiceUnavailableError("SMTP 邮件网关未配置，无法发送验证码", code=50300)
                logger.warning("[EMAIL GATEWAY UNAVAILABLE] 降级为开发日志输出 purpose=%s", purpose)
                ConsoleMockProvider().send(channel, target, code, purpose)
                return
            email_provider.send_code(target, code, purpose)

    return _GatewayProvider()


def normalize_verification_target(channel: VerificationChannel, target: str) -> str:
    """对手机号与邮箱统一规范化（去空格/邮箱转小写）后计算 HMAC-SHA256 哈希，严禁落库明文。"""
    cleaned = target.strip()
    if not cleaned:
        raise BadRequestError("目标手机号或邮箱不能为空")
    if channel == "email":
        cleaned = cleaned.lower()
    if channel not in ("sms", "email"):
        raise BadRequestError("不支持的验证码通道")
    return hmac_index(cleaned)


def issue_verification_code(
    db: Session,
    *,
    channel: VerificationChannel,
    target: str,
    purpose: VerificationPurpose,
    user_id: int | None = None,
) -> tuple[str, int]:
    """签发 6 位一次性验证码，强制执行 60 秒发送冷却限制。

    注意：先完成通道可用性校验（例如短信网关不可用时绑定新手机号直接拒绝），再写入验证码记录，
    避免通道不可用时留下无效验证码记录。
    """
    settings = get_settings()
    now = utcnow()
    # 先做通道与目标校验（非法通道/空目标返回 40000，不被网关配置异常掩盖）
    stored_target = normalize_verification_target(channel, target)

    # 短信验证码（含手机绑定/换绑与找回密码）严禁降级；网关不可用时直接拒绝，且先于 provider 构造检查
    if channel == "sms":
        from app.core.notifier import is_sms_gateway_available

        if not is_sms_gateway_available():
            raise ServiceUnavailableError(
                "短信网关未配置或不可用，无法发送短信验证码；已保留原绑定信息",
                code=50300,
            )

    # 再解析验证码提供者（生产环境 mock 配置异常按规格映射为 50300）
    provider = get_verification_provider()

    recent = db.scalar(
        select(VerificationCode)
        .where(
            VerificationCode.channel == channel,
            VerificationCode.target == stored_target,
            VerificationCode.purpose == purpose,
        )
        .order_by(desc(VerificationCode.created_at))
        .limit(1)
    )
    if recent is not None and (now - recent.created_at).total_seconds() < COOLDOWN_SECONDS:
        raise BadRequestError("验证码发送过于频繁，请 60 秒后再试")

    code = (
        settings.mock_verification_code
        if settings.verification_provider == "mock" and settings.mock_verification_code
        else f"{secrets.randbelow(1_000_000):06d}"
    )

    # 先确认通道实际可用（失败将抛出 40000/50300，不降级）
    provider.send(channel=channel, target=target, code=code, purpose=purpose)

    record = VerificationCode(
        user_id=user_id,
        channel=channel,
        target=stored_target,
        purpose=purpose,
        code_hash=hmac_index(code),
        expires_at=now + timedelta(seconds=CODE_TTL_SECONDS),
        used_at=None,
    )
    db.add(record)
    db.commit()
    return code, CODE_TTL_SECONDS


def verify_and_consume_code(
    db: Session,
    *,
    channel: VerificationChannel,
    target: str,
    purpose: VerificationPurpose,
    code: str,
) -> VerificationCode:
    """校验并一次性核销验证码，防止重放与过期使用。"""
    now = utcnow()
    stored_target = normalize_verification_target(channel, target)
    record = db.scalar(
        select(VerificationCode)
        .where(
            VerificationCode.channel == channel,
            VerificationCode.target == stored_target,
            VerificationCode.purpose == purpose,
            VerificationCode.used_at.is_(None),
            VerificationCode.expires_at >= now,
        )
        .order_by(desc(VerificationCode.created_at))
        .limit(1)
    )
    if record is None:
        raise BadRequestError("验证码无效或已过期")

    expected_hash = record.code_hash
    actual_hash = hmac_index(code.strip())
    if not hmac.compare_digest(expected_hash, actual_hash):
        raise BadRequestError("验证码无效或已过期")

    record.used_at = now
    db.add(record)
    return record
