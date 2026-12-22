"""评审指标体系、专家任务指派与评议打分明细模型。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, Numeric, SmallInteger, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import AssignmentStatus, DispatchMode, ReviewType
from app.db.base import Base, FK_BIGINT, MYSQL_TABLE_ARGS, PK_BIGINT, TimestampMixin


class ReviewRubric(TimestampMixin, Base):
    __tablename__ = "review_rubrics"
    __table_args__ = (
        Index("ix_review_rubrics_category_status", "discipline_category", "status"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    rubric_name: Mapped[str] = mapped_column(String(128), nullable=False, comment="评议指标模板名称")
    discipline_category: Mapped[str] = mapped_column(String(64), nullable=False, default="通用本科类", comment="适用学科类别")
    max_score: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("100.00"), comment="总分上限")
    special_grade_rule_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}", comment="兼容旧版学科特殊分值规则JSON")
    pass_score: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, default=Decimal("60.00"), server_default="60.00", comment="及格线（C 等级阈值）"
    )
    grade_thresholds_json: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment='标准等级阈值 JSON 对象: {"A":90,"B":75,"C":60,"D":0}'
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1", comment="模板版本号"
    )
    parent_rubric_id: Mapped[int | None] = mapped_column(
        FK_BIGINT, nullable=True, comment="被引用修改时指向上一版本模板ID"
    )
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="是否默认模板")
    status: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1, comment="状态: 1启用 0停用")
    created_by: Mapped[int | None] = mapped_column(FK_BIGINT, ForeignKey("sys_users.id"), nullable=True, comment="创建人ID")

    items: Mapped[list[ReviewRubricItem]] = relationship(back_populates="rubric")


class ReviewRubricItem(TimestampMixin, Base):
    __tablename__ = "review_rubric_items"
    __table_args__ = (
        Index("ix_review_rubric_items_rubric_sort", "rubric_id", "sort_order"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    rubric_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("review_rubrics.id"), nullable=False, comment="所属模板ID")
    level1_name: Mapped[str] = mapped_column(String(64), nullable=False, comment="一级指标名称")
    level1_weight: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, comment="一级指标权重/分值")
    level2_name: Mapped[str] = mapped_column(String(128), nullable=False, comment="二级指标(评议要素)名称")
    level2_description: Mapped[str] = mapped_column(Text, nullable=False, default="", comment="评议要素说明")
    max_score: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, comment="该二级指标满分")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="排序号")

    rubric: Mapped[ReviewRubric] = relationship(back_populates="items")


class ReviewAssignment(TimestampMixin, Base):
    __tablename__ = "review_assignments"
    __table_args__ = (
        Index("ix_review_assignments_thesis_expert_round", "thesis_id", "expert_user_id", "round_no"),
        Index("ix_review_assignments_expert_status", "expert_user_id", "status"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    thesis_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("theses.id"), nullable=False, comment="论文ID")
    expert_user_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("sys_users.id"), nullable=False, comment="指派评审专家用户ID")
    assigned_by: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("sys_users.id"), nullable=False, comment="派发组长用户ID")
    dispatch_mode: Mapped[str] = mapped_column(String(16), nullable=False, default=DispatchMode.MANUAL.value, comment="推送方式: auto/manual")
    review_type: Mapped[str] = mapped_column(String(16), nullable=False, default=ReviewType.INITIAL.value, comment="评审类型: initial/recheck")
    round_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1, comment="评审轮次(初审=1,复审递增)")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=AssignmentStatus.PENDING.value, comment="任务状态: pending/draft/submitted/cancelled"
    )
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True, comment="派发时间(UTC)")
    rubric_id: Mapped[int | None] = mapped_column(
        FK_BIGINT, ForeignKey("review_rubrics.id"), nullable=True, comment="锁定使用的评审模板ID"
    )
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True, comment="评审截止时间(UTC)")
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True, comment="收回/改派时间(UTC)")
    revoked_reason: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="收回/改派原因")


class ReviewRecord(TimestampMixin, Base):
    __tablename__ = "review_records"
    __table_args__ = (MYSQL_TABLE_ARGS,)

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    assignment_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("review_assignments.id"), nullable=False, unique=True, comment="关联任务ID")
    rubric_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("review_rubrics.id"), nullable=False, comment="采用评议模板ID")
    thesis_file_id: Mapped[int | None] = mapped_column(
        FK_BIGINT, ForeignKey("thesis_files.id"), nullable=True, comment="评审所依据的论文主文档文件ID"
    )
    veto_political: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="一票否决: 政治方向问题")
    veto_academic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="一票否决: 学术诚信问题")
    veto_reason: Mapped[str | None] = mapped_column(Text, nullable=True, comment="一票否决详细说明")
    total_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True, comment="专家总分")
    grade: Mapped[str | None] = mapped_column(String(16), nullable=True, comment="专家评定等级")
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="", comment="专家评议意见")
    is_draft: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="是否草稿")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True, comment="正式提交时间(UTC)")

    item_scores: Mapped[list[ReviewItemScore]] = relationship(back_populates="record")


class ReviewItemScore(TimestampMixin, Base):
    __tablename__ = "review_item_scores"
    __table_args__ = (
        UniqueConstraint("record_id", "rubric_item_id", name="uq_review_item_scores_record_item"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    record_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("review_records.id"), nullable=False, comment="评议记录ID")
    rubric_item_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("review_rubric_items.id"), nullable=False, comment="二级指标ID")
    score: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, comment="单项得分")
    remark: Mapped[str] = mapped_column(String(500), nullable=False, default="", comment="单项评语")
    max_score_snapshot: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, default=Decimal("0.00"), server_default="0.00", comment="打分时指标满分快照"
    )
    weight_snapshot: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, default=Decimal("0.00"), server_default="0.00", comment="打分时指标权重快照"
    )

    record: Mapped[ReviewRecord] = relationship(back_populates="item_scores")
