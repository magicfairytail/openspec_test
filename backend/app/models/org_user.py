"""三级组织（学校/二级学院）、用户账号、专家档案与验证码模型。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, SmallInteger, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, FK_BIGINT, MYSQL_TABLE_ARGS, PK_BIGINT, TimestampMixin


class School(TimestampMixin, Base):
    __tablename__ = "schools"
    __table_args__ = (
        Index("ix_schools_province_city", "province", "city_address"),
        Index("ix_schools_city_code", "city_code"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    school_code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, comment="高校代码")
    school_name: Mapped[str] = mapped_column(String(128), nullable=False, comment="高校名称")
    province: Mapped[str] = mapped_column(String(64), nullable=False, default="四川省", comment="省份")
    city_address: Mapped[str] = mapped_column(String(255), nullable=False, default="", comment="市区地址")
    city_code: Mapped[str] = mapped_column(
        String(32), nullable=False, default="510100", server_default="510100", comment="四川省21市州编码"
    )
    student_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="学生人数")
    profile_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="学校信息是否已完善")
    status: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1, comment="状态: 1启用 0禁用")

    colleges: Mapped[list[College]] = relationship(back_populates="school")


class College(TimestampMixin, Base):
    __tablename__ = "colleges"
    __table_args__ = (
        UniqueConstraint("school_id", "college_code", name="uq_colleges_school_code"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    school_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("schools.id"), nullable=False, comment="所属高校ID")
    college_code: Mapped[str] = mapped_column(String(64), nullable=False, comment="二级学院代码")
    college_name: Mapped[str] = mapped_column(String(128), nullable=False, comment="二级学院名称")
    contact_name: Mapped[str] = mapped_column(String(64), nullable=False, default="", comment="联系人")
    contact_phone: Mapped[str] = mapped_column(String(64), nullable=False, default="", comment="联系电话")
    status: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1, comment="状态: 1启用 0禁用")

    school: Mapped[School] = relationship(back_populates="colleges")


class SysUser(TimestampMixin, Base):
    __tablename__ = "sys_users"
    __table_args__ = (
        Index("ix_sys_users_role_org", "role", "school_id", "college_id"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, comment="登录账号/昵称")
    phone_enc: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="手机号密文")
    phone_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True, comment="手机号HMAC索引")
    email_enc: Mapped[str | None] = mapped_column(
        String(512), nullable=True, comment="邮箱密文(VARCHAR(512) 容纳 254 字节邮箱 Fernet 密文)"
    )
    email_hash: Mapped[str | None] = mapped_column(
        String(64), nullable=True, unique=True, comment="规范化邮箱 HMAC-SHA256 唯一索引"
    )
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False, comment="bcrypt密码哈希")
    role: Mapped[str] = mapped_column(String(32), nullable=False, comment="角色枚举")
    school_id: Mapped[int | None] = mapped_column(FK_BIGINT, ForeignKey("schools.id"), nullable=True, comment="所属高校ID")
    college_id: Mapped[int | None] = mapped_column(FK_BIGINT, ForeignKey("colleges.id"), nullable=True, comment="所属二级学院ID")
    real_name: Mapped[str] = mapped_column(String(64), nullable=False, default="", comment="真实姓名")
    is_first_login: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="兼容字段：是否首次登录")
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="1", comment="是否必须修改初始/重置密码"
    )
    initial_password_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=False), nullable=True, comment="初始临时密码过期时间(UTC)"
    )
    token_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0", comment="令牌版本号(强制下线自增)"
    )
    status: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1, comment="状态: 1启用 0禁用")
    failed_login_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="连续登录失败次数")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True, comment="锁定截止时间(UTC)")
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True, comment="最近登录时间(UTC)")

    school: Mapped[School | None] = relationship()
    college: Mapped[College | None] = relationship()
    expert_profile: Mapped[ExpertProfile | None] = relationship(back_populates="user", uselist=False)


class ExpertProfile(TimestampMixin, Base):
    __tablename__ = "expert_profiles"
    __table_args__ = (
        UniqueConstraint("id_card_hash", name="uq_expert_profiles_id_card_hash"),
        Index("ix_expert_profiles_major_field", "major_field"),
        Index("ix_expert_profiles_school_id", "school_id"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(FK_BIGINT, ForeignKey("sys_users.id"), nullable=False, unique=True, comment="关联用户ID")
    real_name: Mapped[str] = mapped_column(String(64), nullable=False, default="", comment="专家姓名")
    organization: Mapped[str] = mapped_column(String(128), nullable=False, default="", comment="所属组织/单位")
    school_id: Mapped[int | None] = mapped_column(FK_BIGINT, ForeignKey("schools.id"), nullable=True, comment="所属高校ID(用于同校回避)")
    is_external: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0", comment="是否校外专家/组长"
    )
    title: Mapped[str] = mapped_column(String(64), nullable=False, default="", comment="职称")
    major_field: Mapped[str] = mapped_column(String(128), nullable=False, default="", comment="评审专业领域")
    bank_card_enc: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="银行卡号密文")
    bank_name: Mapped[str] = mapped_column(String(128), nullable=False, default="", comment="开户行")
    id_card_enc: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="身份证号密文")
    id_card_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="身份证号HMAC唯一索引")
    profile_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="专家信息是否已完善")

    user: Mapped[SysUser] = relationship(back_populates="expert_profile")


class VerificationCode(TimestampMixin, Base):
    __tablename__ = "verification_codes"
    __table_args__ = (
        Index("ix_verification_codes_lookup", "target", "purpose", "expires_at"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(PK_BIGINT, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(FK_BIGINT, ForeignKey("sys_users.id"), nullable=True, comment="关联用户ID")
    channel: Mapped[str] = mapped_column(String(16), nullable=False, comment="通道: sms / email")
    target: Mapped[str] = mapped_column(
        String(128), nullable=False, comment="规范化目标(手机/邮箱)的 HMAC-SHA256 哈希，不存明文"
    )
    purpose: Mapped[str] = mapped_column(String(32), nullable=False, comment="用途: bind_phone / bind_email / reset_pwd")
    code_hash: Mapped[str] = mapped_column(String(128), nullable=False, comment="验证码哈希")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), nullable=False, comment="过期时间(UTC)")
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True, comment="核销时间(UTC)")
