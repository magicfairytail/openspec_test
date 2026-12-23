"""抽检规则、抽检批次、抽检明细、毕业论文主表及论文附件表模型。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import BatchStatus, ReviewType, SamplingOutcome, ThesisStatus
from app.db.base import Base, FK_BIGINT, MYSQL_TABLE_ARGS, PK_BIGINT, TimestampMixin


class SamplingRule(TimestampMixin, Base):
    __tablename__ = "sampling_rules"
    __table_args__ = (
        Index("ix_sampling_rules_is_active", "is_active"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    rule_name: Mapped[str] = mapped_column(String(128), nullable=False, default="默认抽检规则", comment="规则名称")
    sample_ratio: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, comment="抽取比例(%)，必填")
    region_filter: Mapped[str | None] = mapped_column(String(128), nullable=True, comment="抽取地区(可选)")
    school_filter: Mapped[str | None] = mapped_column(String(128), nullable=True, comment="抽取院校(可选)")
    major_filter: Mapped[str | None] = mapped_column(String(128), nullable=True, comment="抽取专业(可选)")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="是否当前生效规则")
    updated_by: Mapped[int | None] = mapped_column(FK_BIGINT, ForeignKey("sys_users.id"), nullable=True, comment="最近更新人ID")


class SamplingBatch(TimestampMixin, Base):
    __tablename__ = "sampling_batches"
    __table_args__ = (MYSQL_TABLE_ARGS,)

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    batch_code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, comment="抽检批次号")
    rule_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("sampling_rules.id"), nullable=False, comment="关联规则ID")
    sample_ratio: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, comment="执行时抽取比例快照(%)")
    filter_snapshot_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}", comment="规则筛选条件快照JSON")
    total_candidates: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="候选论文总数")
    sampled_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="实际抽中篇数")
    graduation_year: Mapped[int] = mapped_column(
        Integer, nullable=False, default=2026, server_default="2026", comment="毕业届别"
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=BatchStatus.ACTIVE.value, server_default="active", comment="批次状态: active/closed/voided"
    )
    voided_by: Mapped[int | None] = mapped_column(FK_BIGINT, nullable=True, comment="作废操作人ID")
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True, comment="作废时间(UTC)")
    void_reason: Mapped[str | None] = mapped_column(String(500), nullable=True, comment="作废原因")
    closed_by: Mapped[int | None] = mapped_column(FK_BIGINT, nullable=True, comment="结批操作人ID")
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True, comment="结批时间(UTC)")
    created_by: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("sys_users.id"), nullable=False, comment="发起抽检人ID")


class SamplingBatchItem(TimestampMixin, Base):
    """抽检批次不可篡改明细：记录每篇候选论文命中/未命中结果。"""

    __tablename__ = "sampling_batch_items"
    __table_args__ = (
        UniqueConstraint("batch_id", "thesis_id", name="uq_sampling_batch_items_batch_thesis"),
        Index("ix_sampling_batch_items_thesis_id", "thesis_id"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    batch_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("sampling_batches.id"), nullable=False, comment="批次ID")
    thesis_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("theses.id"), nullable=False, comment="论文ID")
    outcome: Mapped[str] = mapped_column(
        String(16), nullable=False, default=SamplingOutcome.SAMPLED.value, comment="抽检结果: sampled/not_sampled"
    )


class Thesis(TimestampMixin, Base):
    __tablename__ = "theses"
    __table_args__ = (
        Index("ix_theses_org_status", "school_id", "college_id", "status"),
        Index("ix_theses_major_status", "major", "status"),
        Index("ix_theses_sampling_batch_id", "sampling_batch_id"),
        Index("ix_theses_graduation_discipline_status", "graduation_year", "discipline_category", "status"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    thesis_code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, comment="论文唯一编号")
    school_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("schools.id"), nullable=False, comment="所属高校ID")
    college_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("colleges.id"), nullable=False, comment="所属二级学院ID")
    uploader_user_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("sys_users.id"), nullable=False, comment="上传人ID")
    title: Mapped[str] = mapped_column(String(255), nullable=False, comment="论文题目")
    department: Mapped[str] = mapped_column(String(128), nullable=False, default="", comment="院系名称")
    major: Mapped[str] = mapped_column(String(128), nullable=False, default="", comment="专业名称")
    class_name: Mapped[str] = mapped_column(String(64), nullable=False, default="", comment="班级")
    student_name: Mapped[str] = mapped_column(String(64), nullable=False, comment="学生姓名")
    student_no: Mapped[str] = mapped_column(String(64), nullable=False, comment="学号")
    abstract: Mapped[str] = mapped_column(Text, nullable=False, default="", comment="论文简介/摘要")
    plagiarism_rate: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True, comment="查重率(%)")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default=ThesisStatus.DRAFT.value, comment="全局论文状态枚举")
    review_type: Mapped[str] = mapped_column(String(16), nullable=False, default=ReviewType.INITIAL.value, comment="评审类型: initial/recheck")
    sampling_batch_id: Mapped[int | None] = mapped_column(FK_BIGINT, ForeignKey("sampling_batches.id"), nullable=True, comment="所属抽检批次ID")
    avg_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True, comment="评审平均分")
    final_grade: Mapped[str | None] = mapped_column(String(16), nullable=True, comment="最终评分等级")
    school_review_comment: Mapped[str | None] = mapped_column(Text, nullable=True, comment="教务处校审意见/退回原因")
    feedback_pushed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="是否已反馈高校(推送后禁用)")
    feedback_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="反馈轮次版本号")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True, comment="教务处上报评估院时间(UTC)")

    # Wave 0.5 foundation-amendment 新增字段
    discipline_category: Mapped[str] = mapped_column(
        String(64), nullable=False, default="通用本科类", server_default="通用本科类", comment="学科门类"
    )
    supervisor: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default="", comment="指导教师"
    )
    graduation_year: Mapped[int] = mapped_column(
        Integer, nullable=False, default=2026, server_default="2026", comment="毕业届别"
    )
    thesis_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="毕业论文", server_default="毕业论文", comment="论文类型"
    )
    blind_confirmed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0", comment="盲审匿名合规确认"
    )
    submission_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0", comment="送审版本号(每次送审递增，跨版本乐观锁)"
    )
    last_submitted_main_file_id: Mapped[int | None] = mapped_column(
        FK_BIGINT, nullable=True, comment="最近一次送审绑定的主文档文件ID锚点"
    )
    last_submitted_plagiarism_file_id: Mapped[int | None] = mapped_column(
        FK_BIGINT, nullable=True, comment="最近一次送审绑定的查重报告文件ID锚点"
    )
    current_round_target_experts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=2, server_default="2", comment="当轮目标评审专家人数"
    )
    recheck_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0", comment="历史复审申请次数"
    )
    is_deleted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0", comment="是否软删除"
    )

    files: Mapped[list[ThesisFile]] = relationship(back_populates="thesis")


class ThesisFile(TimestampMixin, Base):
    __tablename__ = "thesis_files"
    __table_args__ = (
        Index("ix_thesis_files_thesis_role", "thesis_id", "file_role"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    thesis_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("theses.id"), nullable=False, comment="所属论文ID")
    file_role: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        comment="文件角色: main_thesis/plagiarism_report/rectification_thesis/attachment/rectification_attachment",
    )
    original_name: Mapped[str] = mapped_column(String(255), nullable=False, comment="原始安全文件名")
    object_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, comment="存储对象键")
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False, default="application/octet-stream", comment="MIME类型")
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="文件字节大小")
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, comment="SHA-256校验值")
    uploaded_by: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("sys_users.id"), nullable=False, comment="上传人ID")
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1", comment="同角色槽位版本号"
    )
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="1", comment="是否当前生效版本"
    )
    replaced_by_id: Mapped[int | None] = mapped_column(FK_BIGINT, nullable=True, comment="被哪个新版本替换")

    thesis: Mapped[Thesis] = relationship(back_populates="files")
