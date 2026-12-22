"""高校结果反馈、复审申请、学院整改记录、安全审计、站内通知与访问日志模型。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.enums import RecheckStatus, RectificationStatus
from app.db.base import Base, FK_BIGINT, MYSQL_TABLE_ARGS, PK_BIGINT, TimestampMixin


class SchoolFeedback(TimestampMixin, Base):
    __tablename__ = "school_feedbacks"
    __table_args__ = (
        UniqueConstraint("thesis_id", "round_no", name="uq_school_feedbacks_thesis_round"),
        Index("ix_school_feedbacks_thesis_round", "thesis_id", "round_no"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    thesis_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("theses.id"), nullable=False, comment="论文ID")
    leader_user_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("sys_users.id"), nullable=False, comment="专家组组长ID")
    round_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1, comment="对应评审轮次")
    summary_comment: Mapped[str] = mapped_column(Text, nullable=False, comment="组长总结反馈意见")
    avg_score_snapshot: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True, comment="反馈时平均分快照")
    grade_snapshot: Mapped[str | None] = mapped_column(String(16), nullable=True, comment="反馈时等级快照")
    status_snapshot: Mapped[str] = mapped_column(String(32), nullable=False, comment="反馈时论文状态快照")
    expert_opinions_snapshot_json: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="对外高校详情与PDF统一脱敏匿名专家明细快照JSON"
    )
    pushed_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), nullable=False, comment="推送高校时间(UTC)")


class RecheckRequest(TimestampMixin, Base):
    __tablename__ = "recheck_requests"
    __table_args__ = (
        Index("ix_recheck_requests_thesis_status", "thesis_id", "status"),
        Index("ix_recheck_requests_school_status", "school_id", "status"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    thesis_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("theses.id"), nullable=False, comment="申请复审论文ID")
    school_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("schools.id"), nullable=False, comment="申请高校ID")
    applicant_user_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("sys_users.id"), nullable=False, comment="教务处申请人ID")
    reason: Mapped[str] = mapped_column(Text, nullable=False, comment="复审申请理由")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=RecheckStatus.PENDING.value, comment="审批状态: pending/approved/rejected")
    reviewer_user_id: Mapped[int | None] = mapped_column(FK_BIGINT, ForeignKey("sys_users.id"), nullable=True, comment="评估院审批人ID")
    decision_comment: Mapped[str | None] = mapped_column(Text, nullable=True, comment="评估院审批意见")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True, comment="审批时间(UTC)")


class RectificationRecord(TimestampMixin, Base):
    __tablename__ = "rectification_records"
    __table_args__ = (
        Index("ix_rectification_records_college_status", "college_id", "status"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    thesis_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("theses.id"), nullable=False, comment="论文ID")
    school_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("schools.id"), nullable=False, comment="高校ID")
    college_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("colleges.id"), nullable=False, comment="二级学院ID")
    issued_by: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("sys_users.id"), nullable=False, comment="教务处下发人ID")
    issue_note: Mapped[str] = mapped_column(Text, nullable=False, comment="整改要求说明")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=RectificationStatus.PENDING.value, comment="状态: pending/submitted/closed")
    response_note: Mapped[str | None] = mapped_column(Text, nullable=True, comment="二级学院整改回复")
    submitted_by: Mapped[int | None] = mapped_column(FK_BIGINT, ForeignKey("sys_users.id"), nullable=True, comment="学院提交人ID")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True, comment="提交整改时间(UTC)")
    submit_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0", comment="学院提交整改版本(跨版本乐观锁)"
    )
    closed_by: Mapped[int | None] = mapped_column(FK_BIGINT, ForeignKey("sys_users.id"), nullable=True, comment="验收关闭人ID")
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True, comment="验收关闭时间(UTC)")
    verify_comment: Mapped[str | None] = mapped_column(Text, nullable=True, comment="教务处验收意见")


class AuditLog(TimestampMixin, Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_actor_created", "actor_user_id", "created_at"),
        Index("ix_audit_logs_resource", "resource_type", "resource_id"),
        Index("ix_audit_logs_created_at", "created_at"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    actor_user_id: Mapped[int | None] = mapped_column(FK_BIGINT, ForeignKey("sys_users.id"), nullable=True, comment="操作人ID")
    actor_role: Mapped[str] = mapped_column(String(32), nullable=False, default="anonymous", comment="操作人角色")
    action: Mapped[str] = mapped_column(String(64), nullable=False, comment="操作动作标识")
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False, comment="目标资源类型")
    resource_id: Mapped[str] = mapped_column(String(64), nullable=False, default="", comment="目标资源ID")
    ip_address: Mapped[str] = mapped_column(String(64), nullable=False, default="", comment="客户端IP")
    request_path: Mapped[str] = mapped_column(String(255), nullable=False, default="", comment="请求路径")
    detail_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}", comment="脱敏后操作详情JSON")


class Notification(TimestampMixin, Base):
    """站内消息与多通道投递记录表。"""

    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_recipient_read_created", "recipient_user_id", "is_read", "created_at"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    recipient_user_id: Mapped[int] = mapped_column(
        FK_BIGINT, ForeignKey("sys_users.id"), nullable=False, comment="接收用户ID"
    )
    category: Mapped[str] = mapped_column(String(64), nullable=False, comment="通知分类")
    title: Mapped[str] = mapped_column(String(255), nullable=False, comment="通知标题")
    content: Mapped[str] = mapped_column(Text, nullable=False, default="", comment="通知正文/摘要")
    related_thesis_id: Mapped[int | None] = mapped_column(
        FK_BIGINT, nullable=True, comment="关联论文ID"
    )
    channel_delivery_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="{}", comment="多通道投递结果与去重锚点JSON"
    )
    is_read: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0", comment="是否已读"
    )
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True, comment="已读时间(UTC)")


class AccessLog(TimestampMixin, Base):
    """大屏 PV/UV 独立访问日志表（不污染业务安全审计表 audit_logs）。"""

    __tablename__ = "access_logs"
    __table_args__ = (
        Index("ix_access_logs_created_at", "created_at"),
        Index("ix_access_logs_event_type_created", "event_type", "created_at"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(FK_BIGINT, ForeignKey("sys_users.id"), nullable=True, comment="访问用户ID")
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="anonymous", comment="访问角色")
    event_type: Mapped[str] = mapped_column(String(32), nullable=False, comment="访问事件类型")
    path: Mapped[str] = mapped_column(String(255), nullable=False, default="", comment="访问路径")
    ip_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="", comment="脱敏客户端IP HMAC哈希")
