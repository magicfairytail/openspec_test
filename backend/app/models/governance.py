"""高校结果反馈、复审申请、学院整改记录与安全审计日志模型。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Index, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.enums import RecheckStatus, RectificationStatus
from app.db.base import Base, FK_BIGINT, MYSQL_TABLE_ARGS, PK_BIGINT, TimestampMixin


class SchoolFeedback(TimestampMixin, Base):
    __tablename__ = "school_feedbacks"
    __table_args__ = (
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


class AuditLog(TimestampMixin, Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_actor_created", "actor_user_id", "created_at"),
        Index("ix_audit_logs_resource", "resource_type", "resource_id"),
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
