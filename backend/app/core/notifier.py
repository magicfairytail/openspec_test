"""站内消息、三通道通知（站内信 + SMTP 邮件 + HTTP 短信）、验证码网关与不合格论文超时扫描底座。"""

from __future__ import annotations

import json
import logging
import smtplib
import urllib.error
import urllib.request
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import BadRequestError, ServiceUnavailableError
from app.core.security import decrypt_sensitive, hmac_index
from app.db.base import utcnow
from app.models.governance import AccessLog, Notification, RecheckRequest, SchoolFeedback
from app.models.org_user import SysUser
from app.models.review import ReviewAssignment
from app.models.thesis import Thesis

logger = logging.getLogger(__name__)

DEFAULT_NOTIFICATION_CHANNELS: tuple[str, ...] = ("in_app", "email", "sms")
ALLOWED_ACCESS_EVENT_TYPES: frozenset[str] = frozenset({"login", "workspace_open", "dashboard_open"})

# 多组长通知路由场景：
# - 广播类：新批次 / 复审获批 -> 通知全体启用组长
# - 轮次类：在途撤单 / 全员交卷 -> 优先通知当轮派发组长；无启用的当轮派发组长时兜底全体启用组长
LEADER_BROADCAST_SCENARIOS: frozenset[str] = frozenset({"new_batch", "recheck_approved"})
LEADER_ROUND_SCENARIOS: frozenset[str] = frozenset({"in_transit_cancel", "all_submitted"})
LEADER_NOTIFICATION_SCENARIOS: frozenset[str] = LEADER_BROADCAST_SCENARIOS | LEADER_ROUND_SCENARIOS


class ConsoleMockProvider:
    """开发/测试环境通道：仅记录日志，不真实外发。"""

    def send_email(self, target: str, subject: str, body: str) -> None:
        logger.info("[MOCK EMAIL] to=%s subject=%s", target, subject)

    def send_sms(self, target: str, content: str) -> None:
        logger.info("[MOCK SMS] to=%s content=%s", target, content)

    def send_code(self, target: str, code: str, purpose: str = "") -> None:
        logger.info("[MOCK CODE] target=%s purpose=%s code=%s", target, purpose, code)


class SmtpEmailProvider:
    """生产级 SMTP 邮件适配器（基于标准库 smtplib，支持 SSL/STARTTLS）。"""

    def __init__(
        self,
        *,
        host: str = "",
        port: int = 465,
        username: str = "",
        password: str = "",
        from_addr: str = "",
        use_tls: bool = True,
        use_ssl: bool = True,
        timeout: int = 10,
    ) -> None:
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.from_addr = from_addr or username
        self.use_tls = use_tls
        self.use_ssl = use_ssl
        self.timeout = timeout

    @classmethod
    def from_settings(cls) -> SmtpEmailProvider:
        settings = get_settings()
        return cls(
            host=settings.smtp_host,
            port=settings.smtp_port,
            username=settings.smtp_username,
            password=settings.smtp_password,
            from_addr=settings.smtp_from or settings.smtp_username,
            use_tls=settings.smtp_use_tls,
            use_ssl=settings.smtp_use_ssl,
        )

    @property
    def is_configured(self) -> bool:
        return bool(self.host and self.from_addr)

    def send_email(self, target: str, subject: str, body: str) -> None:
        if not self.is_configured:
            raise ServiceUnavailableError("SMTP 邮件网关未配置", code=50300)
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = self.from_addr
        msg["To"] = target
        msg.set_content(body)
        if self.use_ssl:
            with smtplib.SMTP_SSL(self.host, self.port, timeout=self.timeout) as server:
                if self.username:
                    server.login(self.username, self.password)
                server.send_message(msg)
            return
        with smtplib.SMTP(self.host, self.port, timeout=self.timeout) as server:
            if self.use_tls:
                server.starttls()
            if self.username:
                server.login(self.username, self.password)
            server.send_message(msg)

    def send_code(self, target: str, code: str, purpose: str = "") -> None:
        purpose_label = {
            "bind_phone": "绑定手机号",
            "bind_email": "绑定邮箱",
            "reset_pwd": "找回密码",
        }.get(purpose, "身份验证")
        self.send_email(target, f"【四川省教育评估院】{purpose_label}验证码", f"您的验证码为：{code}，5 分钟内有效。")


class HttpSmsProvider:
    """通用 HTTP 短信网关适配器（POST JSON，Bearer 鉴权）。"""

    def __init__(
        self,
        *,
        api_url: str = "",
        api_key: str = "",
        sign_name: str = "四川省教育评估院",
        timeout: int = 10,
    ) -> None:
        self.api_url = api_url
        self.api_key = api_key
        self.sign_name = sign_name
        self.timeout = timeout

    @classmethod
    def from_settings(cls) -> HttpSmsProvider:
        settings = get_settings()
        if settings.sms_provider != "http":
            return cls(api_url="", api_key="", sign_name=settings.sms_sign_name)
        return cls(
            api_url=settings.sms_api_url,
            api_key=settings.sms_api_key,
            sign_name=settings.sms_sign_name,
            timeout=settings.sms_timeout_seconds,
        )

    @property
    def is_configured(self) -> bool:
        return bool(self.api_url and self.api_key)

    def send_sms(self, target: str, content: str) -> None:
        if not self.is_configured:
            raise ServiceUnavailableError("短信网关未配置或不可用", code=50300)
        payload = json.dumps(
            {"phone": target, "content": f"【{self.sign_name}】{content}"},
            ensure_ascii=False,
        ).encode("utf-8")
        request = urllib.request.Request(
            self.api_url,
            data=payload,
            method="POST",
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "Authorization": f"Bearer {self.api_key}",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:  # noqa: S310
                if getattr(resp, "status", 200) >= 400:
                    raise ServiceUnavailableError("短信网关返回异常状态", code=50300)
        except urllib.error.URLError as exc:
            raise ServiceUnavailableError("短信网关请求失败", code=50300) from exc

    def send_code(self, target: str, code: str, purpose: str = "") -> None:
        purpose_label = {
            "bind_phone": "绑定手机号",
            "bind_email": "绑定邮箱",
            "reset_pwd": "找回密码",
        }.get(purpose, "身份验证")
        # 绑定/换绑手机号验证码严禁降级，未配置网关时直接抛 50300
        self.send_sms(target, f"您正在进行{purpose_label}，验证码：{code}，5 分钟内有效。")


def _resolve_sms_delivery() -> tuple[Any | None, str]:
    """返回 (可用短信通道, 状态描述)。仅 mock/http 可用；未配置明确标记 unavailable。"""
    settings = get_settings()
    if settings.sms_provider == "mock":
        if settings.app_env == "production":
            return None, "unavailable"
        return ConsoleMockProvider(), "mock"
    if settings.sms_provider == "http":
        provider = HttpSmsProvider.from_settings()
        if provider.is_configured:
            return provider, "configured"
        return None, "unavailable"
    return None, "unavailable"


def send_verification_code(channel: str, target: str, code: str, purpose: str = "") -> None:
    """发送验证码：短信绑定/换绑与找回密码严禁降级到站内信或邮件，未配置网关直接拒绝。"""
    settings = get_settings()
    if channel == "sms":
        provider, status = _resolve_sms_delivery()
        if status == "unavailable" or provider is None:
            raise ServiceUnavailableError(
                "短信网关未配置或不可用，无法发送验证码；已保留原绑定信息",
                code=50300,
            )
        provider.send_code(target, code, purpose)
        return
    if channel == "email":
        email_provider = SmtpEmailProvider.from_settings()
        if email_provider.is_configured:
            email_provider.send_code(target, code, purpose)
            return
        if settings.app_env == "production":
            raise ServiceUnavailableError("SMTP 邮件网关未配置或不可用，无法发送验证码", code=50300)
        ConsoleMockProvider().send_code(target, code, purpose)
        return
    raise BadRequestError("不支持的验证码通道")


def _deliver_email(user: SysUser, subject: str, body: str) -> dict[str, Any]:
    email_plain = decrypt_sensitive(user.email_enc)
    if not email_plain:
        return {"status": "skipped_no_email_contact"}
    provider = SmtpEmailProvider.from_settings()
    if provider.is_configured:
        try:
            provider.send_email(email_plain, subject, body)
            return {"status": "sent", "channel": "smtp"}
        except Exception as exc:  # 外发失败告警但不阻断站内信
            logger.warning("SMTP 通知外发失败 user_id=%s: %s", user.id, exc)
            return {"status": "failed", "channel": "smtp", "error": type(exc).__name__}
    settings = get_settings()
    if settings.app_env == "production":
        logger.warning("SMTP 未配置，生产通知邮件外发失败 user_id=%s", user.id)
        return {"status": "failed", "channel": "smtp", "error": "not_configured"}
    ConsoleMockProvider().send_email(email_plain, subject, body)
    return {"status": "mock", "channel": "console_mock"}


def _deliver_sms(user: SysUser, content: str) -> dict[str, Any]:
    phone_plain = decrypt_sensitive(user.phone_enc)
    if not phone_plain:
        return {"status": "skipped_no_phone_contact"}
    provider, status = _resolve_sms_delivery()
    if provider is None:
        # 普通业务通知：短信不可用时告警并降级到站内信 + SMTP 邮件
        logger.warning("短信网关未配置，普通业务通知降级为站内信+SMTP邮件 user_id=%s", user.id)
        return {"status": "degraded", "channel": "sms_unavailable"}
    try:
        provider.send_sms(phone_plain, content)
        return {"status": "sent", "channel": status}
    except Exception as exc:
        logger.warning("短信通知外发失败 user_id=%s: %s", user.id, exc)
        return {"status": "failed", "channel": status, "error": type(exc).__name__}


def is_sms_gateway_available() -> bool:
    provider, status = _resolve_sms_delivery()
    return provider is not None and status != "unavailable"


def notify_user(
    db: Session,
    recipient: int | SysUser | None = None,
    category: str = "",
    title: str = "",
    content: str = "",
    *,
    recipient_user_id: int | None = None,
    user: int | SysUser | None = None,
    related_thesis_id: int | None = None,
    channels: Iterable[str] | None = None,
    priority: str = "normal",
    metadata: dict[str, Any] | None = None,
    dedupe_key: str | None = None,
    commit: bool = True,
) -> Notification:
    """三通道通知服务：站内信必发；邮件走 SMTP；短信未配置时普通通知告警并降级为站内信+SMTP。"""
    if recipient is None:
        recipient = recipient_user_id if recipient_user_id is not None else user
    if recipient is None:
        raise BadRequestError("通知接收人不能为空")
    if isinstance(recipient, SysUser):
        target_user = recipient
    else:
        target_user = db.scalar(select(SysUser).where(SysUser.id == int(recipient)))
        if target_user is None:
            raise BadRequestError(f"通知接收用户不存在: {recipient}")
    recipient = target_user

    channel_set = set(channels) if channels is not None else set(DEFAULT_NOTIFICATION_CHANNELS)
    delivery: dict[str, Any] = {
        "in_app": {"status": "created"},
        "priority": priority,
    }
    if metadata:
        for key, value in metadata.items():
            delivery[key] = value
    if dedupe_key:
        delivery["dedupe_key"] = dedupe_key

    email_result: dict[str, Any] | None = None
    if "email" in channel_set:
        email_result = _deliver_email(recipient, title, content)

        delivery["email"] = email_result

    if "sms" in channel_set:
        sms_result = _deliver_sms(recipient, content)
        delivery["sms"] = sms_result
        # 短信不可用时，自动降级为站内信 + SMTP 邮件双通道（若尚未尝试邮件则补发）
        if sms_result.get("status") in ("degraded", "failed"):
            if email_result is None:
                email_result = _deliver_email(recipient, title, content)
                delivery["email"] = email_result
            delivery["sms"]["degraded_to"] = "in_app+smtp_email"

    notification = Notification(
        recipient_user_id=recipient.id,
        category=category,
        title=title,
        content=content,
        related_thesis_id=related_thesis_id,
        channel_delivery_json=json.dumps(delivery, ensure_ascii=False, separators=(",", ":"), default=str),
        is_read=False,
        read_at=None,
    )
    db.add(notification)
    if commit:
        db.commit()
        db.refresh(notification)
    else:
        db.flush()
    return notification


def list_active_expert_leaders(db: Session) -> list[SysUser]:
    """返回全部启用状态的专家组组长（role=expert_leader, status=1）。"""
    return list(
        db.scalars(
            select(SysUser)
            .where(SysUser.role == "expert_leader", SysUser.status == 1)
            .order_by(SysUser.id)
        )
    )


def resolve_round_dispatch_leaders(db: Session, thesis_id: int, round_no: int) -> list[SysUser]:
    """返回指定论文/轮次中参与非 cancelled 派发的启用组长（去重，按用户 ID 排序）。"""
    leader_ids = list(
        db.scalars(
            select(ReviewAssignment.assigned_by)
            .where(
                ReviewAssignment.thesis_id == thesis_id,
                ReviewAssignment.round_no == round_no,
                ReviewAssignment.status != "cancelled",
            )
            .distinct()
        )
    )
    if not leader_ids:
        return []
    return list(
        db.scalars(
            select(SysUser)
            .where(
                SysUser.id.in_(leader_ids),
                SysUser.role == "expert_leader",
                SysUser.status == 1,
            )
            .order_by(SysUser.id)
        )
    )


def resolve_leader_notification_recipients(
    db: Session,
    scenario: str,
    *,
    thesis_id: int | None = None,
    round_no: int | None = None,
) -> list[SysUser]:
    """公共多组长通知路由函数。

    - new_batch / recheck_approved：通知全体启用组长；
    - in_transit_cancel / all_submitted：优先通知当轮派发组长；当轮派发组长均被禁用（或不存在）时兜底全体启用组长。
    """
    if scenario in LEADER_BROADCAST_SCENARIOS:
        return list_active_expert_leaders(db)
    if scenario in LEADER_ROUND_SCENARIOS:
        if thesis_id is None or round_no is None:
            raise BadRequestError("在途撤单/全员交卷通知路由必须提供 thesis_id 与 round_no")
        preferred = resolve_round_dispatch_leaders(db, thesis_id, round_no)
        if preferred:
            return preferred
        return list_active_expert_leaders(db)
    raise BadRequestError(f"不支持的组长通知路由场景: {scenario}")


def notify_expert_leaders(
    db: Session,
    scenario: str,
    *,
    category: str = "",
    title: str = "",
    content: str = "",
    thesis_id: int | None = None,
    round_no: int | None = None,
    channels: Iterable[str] | None = None,
    priority: str = "normal",
    metadata: dict[str, Any] | None = None,
    dedupe_key: str | None = None,
    commit: bool = True,
) -> list[Notification]:
    """按多组长路由场景解析接收人并下发通知（站内消息必发，其余通道沿用 notify_user 契约）。"""
    recipients = resolve_leader_notification_recipients(
        db, scenario, thesis_id=thesis_id, round_no=round_no
    )
    routing_metadata = dict(metadata or {})
    routing_metadata.setdefault("routing_scenario", scenario)
    notifications: list[Notification] = []
    for recipient in recipients:
        notifications.append(
            notify_user(
                db,
                recipient,
                category=category,
                title=title,
                content=content,
                related_thesis_id=thesis_id,
                channels=channels,
                priority=priority,
                metadata=routing_metadata,
                dedupe_key=dedupe_key,
                commit=False,
            )
        )
    if commit and notifications:
        db.commit()
        for item in notifications:
            db.refresh(item)
    return notifications


def record_access_log(
    db: Session,
    user: Any = None,
    event_type: str = "",
    path: str = "",
    ip_address: str | None = None,
    *,
    user_id: int | None = None,
    role: str | None = None,
    commit: bool = True,
) -> AccessLog:
    """大屏/工作台 PV/UV 独立访问打点（脱敏 IP HMAC 哈希，不污染 audit_logs）。"""
    if event_type not in ALLOWED_ACCESS_EVENT_TYPES:
        raise BadRequestError(f"不支持的访问事件类型: {event_type}")
    if user is not None:
        if isinstance(user, dict):
            user_id = user.get("id")
            role = user.get("role") or "anonymous"
        else:
            user_id = getattr(user, "id", None)
            role = getattr(user, "role", "anonymous")
    final_role = role if role is not None else "anonymous"
    if not isinstance(final_role, str):
        final_role = getattr(final_role, "value", str(final_role))
    log = AccessLog(
        user_id=int(user_id) if user_id is not None else None,
        role=final_role,
        event_type=event_type,
        path=(path or "")[:255],
        ip_hash=hmac_index(ip_address) if ip_address else "",
    )
    db.add(log)
    if commit:
        db.commit()
        db.refresh(log)
    else:
        db.flush()
    return log


def _coerce_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _is_business_day(day: date, holidays: set[date]) -> bool:
    return day.weekday() < 5 and day not in holidays


def count_elapsed_business_days(anchor: date, current: date, holidays: set[date] | None = None) -> int:
    """统计 anchor 之后到 current（含）之间经过的工作日数（anchor 当天计第 0 日）。"""
    if current <= anchor:
        return 0
    holiday_set = holidays or set()
    elapsed = 0
    cursor = anchor + timedelta(days=1)
    while cursor <= current:
        if _is_business_day(cursor, holiday_set):
            elapsed += 1
        cursor += timedelta(days=1)
    return elapsed


def scan_overdue_failed_theses(
    db: Session,
    business_days: int = 15,
    holidays: Iterable[Any] | None = None,
    now: datetime | None = None,
) -> list[int]:
    """扫描严格超过 business_days 个工作日（默认满 15 日后第 16 工作日起）未处理的不合格论文并催办教务处。

    - 锚点 = MAX(最新 school_feedbacks.pushed_at, 最新驳回 recheck_requests.decided_at)；
    - 按 (thesis_id, anchor_date) 去重，重复扫描不会重复催办；
    - 返回本次触发催办的论文 ID 列表。
    """
    holiday_set = {_coerce_date(item) for item in (holidays or [])}
    current_dt = now or utcnow()
    today = current_dt.date() if isinstance(current_dt, datetime) else current_dt

    theses = list(
        db.scalars(
            select(Thesis).where(
                Thesis.status == "FAILED",
                Thesis.is_deleted.is_(False),
            )
        )
    )
    triggered: list[int] = []
    for thesis in theses:
        latest_feedback = db.scalar(
            select(func.max(SchoolFeedback.pushed_at)).where(SchoolFeedback.thesis_id == thesis.id)
        )
        latest_rejection = db.scalar(
            select(func.max(RecheckRequest.decided_at)).where(
                RecheckRequest.thesis_id == thesis.id,
                RecheckRequest.status == "rejected",
            )
        )
        candidates = [dt for dt in (latest_feedback, latest_rejection) if dt is not None]
        if not candidates:
            continue
        anchor_dt = max(candidates)
        anchor_date = anchor_dt.date()
        elapsed = count_elapsed_business_days(anchor_date, today, holiday_set)
        if elapsed <= business_days:
            continue

        anchor_str = anchor_date.isoformat()
        dedupe_pattern = f'%"anchor_date":"{anchor_str}"%'
        already = db.scalar(
            select(Notification.id)
            .where(
                Notification.related_thesis_id == thesis.id,
                Notification.category == "overdue_failed",
                Notification.channel_delivery_json.like(dedupe_pattern),
            )
            .limit(1)
        )
        if already is not None:
            continue

        recipients = list(
            db.scalars(
                select(SysUser).where(
                    SysUser.role == "academic_affairs",
                    SysUser.school_id == thesis.school_id,
                    SysUser.status == 1,
                )
            )
        )
        if not recipients:
            continue

        title = "不合格论文超时未处理催办"
        content = (
            f"论文《{thesis.title}》（编号 {thesis.thesis_code}）自 {anchor_str} 起已超过 "
            f"{business_days} 个工作日未申请复审或下发整改，请尽快处理。"
        )
        for recipient in recipients:
            notify_user(
                db,
                recipient,
                category="overdue_failed",
                title=title,
                content=content,
                related_thesis_id=thesis.id,
                channels=("in_app", "email"),
                priority="high",
                metadata={
                    "anchor_date": anchor_str,
                    "business_days": business_days,
                    "elapsed_business_days": elapsed,
                },
                dedupe_key=f"overdue_failed:{thesis.id}:{anchor_str}",
                commit=False,
            )
        triggered.append(thesis.id)

    if triggered:
        db.commit()
    return triggered
