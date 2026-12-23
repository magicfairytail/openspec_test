"""foundation-amendment: 18 -> 21 tables, email encryption backfill and constraint upgrades

Revision ID: 0002_foundation_amendment
Revises: 0001_initial_schema
Create Date: 2026-12-22 15:30:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision: str = "0002_foundation_amendment"
down_revision: Union[str, Sequence[str], None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PK_BIGINT = sa.BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql").with_variant(sa.Integer(), "sqlite")
FK_BIGINT = sa.BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql").with_variant(sa.Integer(), "sqlite")

MYSQL_OPTS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_unicode_ci",
}

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def _batch(table: str):
    return op.batch_alter_table(table, naming_convention=NAMING_CONVENTION)


def _preflight_upgrade_data(bind) -> list[tuple[int, str | None, bool, str | None]]:
    """在任何 DDL 之前完成存量数据校验。

    MySQL 的 DDL 会隐式提交且不可回滚；若数据校验与 DDL 交错执行，校验失败会留下
    「半成品 schema」（alembic_version 仍为 0001，但部分新列/索引已落库），修正数据后
    也无法直接重试 upgrade。因此所有会阻断升级的检查必须前移到第一条 DDL 之前，
    保证失败时数据库结构与数据保持 0001 原状，修正数据后可重新 upgrade head。
    """
    from app.core.security import hmac_index

    legacy_rows = bind.execute(
        sa.text("SELECT id, email, is_first_login FROM sys_users")
    ).fetchall()
    seen_hashes: dict[str, int] = {}
    prepared_users: list[tuple[int, str | None, bool, str | None]] = []
    for row in legacy_rows:
        user_id = row[0]
        legacy_email = row[1]
        is_first_login = bool(row[2])
        raw_email: str | None = None
        digest: str | None = None
        if legacy_email is not None and str(legacy_email).strip():
            raw_email = str(legacy_email).strip()
            digest = hmac_index(raw_email)
            if digest in seen_hashes:
                raise RuntimeError(
                    f"存量邮箱存在重复，无法建立 email_hash 唯一索引: user_id={user_id} 与 {seen_hashes[digest]}"
                )
            seen_hashes[digest] = user_id
        prepared_users.append((user_id, raw_email, is_first_login, digest))

    duplicate_id_cards = bind.execute(
        sa.text(
            "SELECT id_card_hash, COUNT(*) AS cnt FROM expert_profiles "
            "WHERE id_card_hash IS NOT NULL GROUP BY id_card_hash HAVING COUNT(*) > 1"
        )
    ).fetchall()
    if duplicate_id_cards:
        raise RuntimeError("存量专家身份证哈希存在重复，无法建立 uq_expert_profiles_id_card_hash 唯一约束")

    duplicate_feedbacks = bind.execute(
        sa.text(
            "SELECT thesis_id, round_no, COUNT(*) AS cnt FROM school_feedbacks "
            "GROUP BY thesis_id, round_no HAVING COUNT(*) > 1"
        )
    ).fetchall()
    if duplicate_feedbacks:
        raise RuntimeError("存量 school_feedbacks 存在重复 (thesis_id, round_no)，无法建立唯一约束")

    return prepared_users


def upgrade() -> None:
    bind = op.get_bind()

    # ---------- 0. 数据预检（必须先于任何 DDL，避免 MySQL 非事务 DDL 留下半成品 schema） ----------
    prepared_users = _preflight_upgrade_data(bind)

    # ---------- 1. schools.city_code ----------
    with _batch("schools") as batch_op:
        batch_op.add_column(
            sa.Column("city_code", sa.String(32), nullable=False, server_default="510100")
        )
    op.create_index("ix_schools_city_code", "schools", ["city_code"])

    # ---------- 2. sys_users 邮箱加密回填与安全字段 ----------
    with _batch("sys_users") as batch_op:
        batch_op.add_column(sa.Column("email_enc", sa.String(512), nullable=True))
        batch_op.add_column(sa.Column("email_hash", sa.String(64), nullable=True))
        batch_op.add_column(
            sa.Column("must_change_password", sa.Boolean(), nullable=False, server_default=sa.true())
        )
        batch_op.add_column(sa.Column("initial_password_expires_at", sa.DateTime(), nullable=True))
        batch_op.add_column(
            sa.Column("token_version", sa.Integer(), nullable=False, server_default="0")
        )

    from app.core.security import encrypt_sensitive, hmac_index

    for user_id, raw_email, is_first_login, digest in prepared_users:
        if raw_email is not None and digest is not None:
            bind.execute(
                sa.text(
                    "UPDATE sys_users SET email_enc = :email_enc, email_hash = :email_hash, "
                    "must_change_password = :mcp WHERE id = :user_id"
                ),
                {
                    "email_enc": encrypt_sensitive(raw_email),
                    "email_hash": digest,
                    "mcp": is_first_login,
                    "user_id": user_id,
                },
            )
        else:
            bind.execute(
                sa.text("UPDATE sys_users SET must_change_password = :mcp WHERE id = :user_id"),
                {"mcp": is_first_login, "user_id": user_id},
            )

    with _batch("sys_users") as batch_op:
        batch_op.drop_constraint("uq_sys_users_email", type_="unique")
        batch_op.drop_column("email")
        batch_op.create_unique_constraint("uq_sys_users_email_hash", ["email_hash"])

    # ---------- 2.1 存量 verification_codes 邮箱明文目标哈希刷新 ----------
    # 基线（0001）中 channel='email' 的 target 为明文小写邮箱；0002 统一刷新为 HMAC-SHA256 哈希。
    # 取舍：不直接删除存量验证码（TTL 仅 5 分钟，保留可避免升级窗口内正在进行的找回密码/绑定流程中断），
    # 仅处理仍含 '@' 的明文目标，已是哈希形态的行保持不变（downgrade 不还原明文，保持脱敏目标）。
    legacy_codes = bind.execute(
        sa.text("SELECT id, target FROM verification_codes WHERE channel = 'email'")
    ).fetchall()
    for code_row in legacy_codes:
        code_id = code_row[0]
        code_target = code_row[1]
        if code_target is None:
            continue
        target_text = str(code_target).strip()
        if "@" not in target_text:
            continue
        bind.execute(
            sa.text("UPDATE verification_codes SET target = :target WHERE id = :code_id"),
            {"target": hmac_index(target_text.lower()), "code_id": code_id},
        )

    # ---------- 3. expert_profiles: is_external + id_card_hash 唯一约束 ----------
    # 重复 id_card_hash 已在 _preflight_upgrade_data 中校验（先于任何 DDL）。
    with _batch("expert_profiles") as batch_op:
        batch_op.add_column(
            sa.Column("is_external", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch_op.create_unique_constraint("uq_expert_profiles_id_card_hash", ["id_card_hash"])

    # ---------- 4. sampling_batches 扩展 ----------
    with _batch("sampling_batches") as batch_op:
        batch_op.add_column(
            sa.Column("graduation_year", sa.Integer(), nullable=False, server_default="2026")
        )
        batch_op.add_column(
            sa.Column("status", sa.String(16), nullable=False, server_default="active")
        )
        batch_op.add_column(sa.Column("voided_by", FK_BIGINT, nullable=True))
        batch_op.add_column(sa.Column("voided_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("void_reason", sa.String(500), nullable=True))
        batch_op.add_column(sa.Column("closed_by", FK_BIGINT, nullable=True))
        batch_op.add_column(sa.Column("closed_at", sa.DateTime(), nullable=True))

    # ---------- 5. sampling_batch_items 新表 ----------
    op.create_table(
        "sampling_batch_items",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("batch_id", FK_BIGINT, sa.ForeignKey("sampling_batches.id"), nullable=False),
        sa.Column("thesis_id", FK_BIGINT, sa.ForeignKey("theses.id"), nullable=False),
        sa.Column("outcome", sa.String(16), nullable=False, server_default="sampled"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("batch_id", "thesis_id", name="uq_sampling_batch_items_batch_thesis"),
        **MYSQL_OPTS,
    )
    op.create_index("ix_sampling_batch_items_thesis_id", "sampling_batch_items", ["thesis_id"])

    # ---------- 6. theses 扩展 ----------
    with _batch("theses") as batch_op:
        batch_op.add_column(
            sa.Column("discipline_category", sa.String(64), nullable=False, server_default="通用本科类")
        )
        batch_op.add_column(
            sa.Column("supervisor", sa.String(64), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column("graduation_year", sa.Integer(), nullable=False, server_default="2026")
        )
        batch_op.add_column(
            sa.Column("thesis_type", sa.String(32), nullable=False, server_default="毕业论文")
        )
        batch_op.add_column(
            sa.Column("blind_confirmed", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch_op.add_column(
            sa.Column("submission_version", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.add_column(sa.Column("last_submitted_main_file_id", FK_BIGINT, nullable=True))
        batch_op.add_column(sa.Column("last_submitted_plagiarism_file_id", FK_BIGINT, nullable=True))
        batch_op.add_column(
            sa.Column(
                "current_round_target_experts", sa.Integer(), nullable=False, server_default="2"
            )
        )
        batch_op.add_column(
            sa.Column("recheck_count", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.add_column(
            sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.false())
        )
    op.create_index(
        "ix_theses_graduation_discipline_status",
        "theses",
        ["graduation_year", "discipline_category", "status"],
    )

    # ---------- 7. thesis_files 版本化扩展 ----------
    with _batch("thesis_files") as batch_op:
        batch_op.add_column(
            sa.Column("version", sa.Integer(), nullable=False, server_default="1")
        )
        batch_op.add_column(
            sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.true())
        )
        batch_op.add_column(sa.Column("replaced_by_id", FK_BIGINT, nullable=True))

    # ---------- 8. review_rubrics 动态阈值扩展 ----------
    with _batch("review_rubrics") as batch_op:
        batch_op.add_column(
            sa.Column("pass_score", sa.Numeric(5, 2), nullable=False, server_default="60.00")
        )
        batch_op.add_column(sa.Column("grade_thresholds_json", sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column("version", sa.Integer(), nullable=False, server_default="1")
        )
        batch_op.add_column(sa.Column("parent_rubric_id", FK_BIGINT, nullable=True))

    # ---------- 9. review_assignments 改派与模板锁定扩展 ----------
    # MySQL 以唯一索引 uq_review_assign_thesis_expert_round 作为 FK
    # review_assignments.thesis_id -> theses.id 的支撑索引，直接 DROP INDEX 会报 1553。
    # 必须先创建同列普通索引接管 FK 支撑，再删除唯一约束（最终形态仅保留普通索引）。
    op.create_index(
        "ix_review_assignments_thesis_expert_round",
        "review_assignments",
        ["thesis_id", "expert_user_id", "round_no"],
    )
    with _batch("review_assignments") as batch_op:
        batch_op.add_column(sa.Column("rubric_id", FK_BIGINT, nullable=True))
        batch_op.add_column(sa.Column("due_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("revoked_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("revoked_reason", sa.String(255), nullable=True))
        batch_op.create_foreign_key(
            "fk_review_assignments_rubric_id_review_rubrics",
            "review_rubrics",
            ["rubric_id"],
            ["id"],
        )
        batch_op.drop_constraint("uq_review_assign_thesis_expert_round", type_="unique")

    # ---------- 10. review_records / review_item_scores 扩展 ----------
    with _batch("review_records") as batch_op:
        batch_op.add_column(sa.Column("thesis_file_id", FK_BIGINT, nullable=True))
        batch_op.create_foreign_key(
            "fk_review_records_thesis_file_id_thesis_files",
            "thesis_files",
            ["thesis_file_id"],
            ["id"],
        )
    with _batch("review_item_scores") as batch_op:
        batch_op.add_column(
            sa.Column("max_score_snapshot", sa.Numeric(5, 2), nullable=False, server_default="0.00")
        )
        batch_op.add_column(
            sa.Column("weight_snapshot", sa.Numeric(5, 2), nullable=False, server_default="0.00")
        )

    # ---------- 11. school_feedbacks 轮次唯一约束与匿名快照 ----------
    # 重复 (thesis_id, round_no) 已在 _preflight_upgrade_data 中校验（先于任何 DDL）。
    with _batch("school_feedbacks") as batch_op:
        batch_op.add_column(sa.Column("expert_opinions_snapshot_json", sa.Text(), nullable=True))
        batch_op.create_unique_constraint(
            "uq_school_feedbacks_thesis_round", ["thesis_id", "round_no"]
        )

    # ---------- 12. rectification_records 验收乐观锁扩展 ----------
    with _batch("rectification_records") as batch_op:
        batch_op.add_column(
            sa.Column("submit_version", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.add_column(sa.Column("closed_by", FK_BIGINT, nullable=True))
        batch_op.add_column(sa.Column("closed_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("verify_comment", sa.Text(), nullable=True))
        batch_op.create_foreign_key(
            "fk_rectification_records_closed_by_sys_users",
            "sys_users",
            ["closed_by"],
            ["id"],
        )

    # ---------- 13. audit_logs 独立时间索引 ----------
    op.create_index("ix_audit_logs_created_at", "audit_logs", ["created_at"])

    # ---------- 14. notifications / access_logs 新表 ----------
    op.create_table(
        "notifications",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("recipient_user_id", FK_BIGINT, sa.ForeignKey("sys_users.id"), nullable=False),
        sa.Column("category", sa.String(64), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("related_thesis_id", FK_BIGINT, nullable=True),
        sa.Column("channel_delivery_json", sa.Text(), nullable=False),
        sa.Column("is_read", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("read_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        **MYSQL_OPTS,
    )
    op.create_index(
        "ix_notifications_recipient_read_created",
        "notifications",
        ["recipient_user_id", "is_read", "created_at"],
    )

    op.create_table(
        "access_logs",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("user_id", FK_BIGINT, sa.ForeignKey("sys_users.id"), nullable=True),
        sa.Column("role", sa.String(32), nullable=False, server_default="anonymous"),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("path", sa.String(255), nullable=False, server_default=""),
        sa.Column("ip_hash", sa.String(64), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        **MYSQL_OPTS,
    )
    op.create_index("ix_access_logs_created_at", "access_logs", ["created_at"])
    op.create_index(
        "ix_access_logs_event_type_created", "access_logs", ["event_type", "created_at"]
    )


def downgrade() -> None:
    bind = op.get_bind()

    # ---------- 0. 有损降级 / 唯一冲突预检（先于任何 DDL，避免 MySQL 非事务 DDL 留下半成品 schema） ----------
    duplicate_assignments = bind.execute(
        sa.text(
            "SELECT thesis_id, expert_user_id, round_no, COUNT(*) AS cnt FROM review_assignments "
            "GROUP BY thesis_id, expert_user_id, round_no HAVING COUNT(*) > 1"
        )
    ).fetchall()
    if duplicate_assignments:
        raise RuntimeError(
            "存在重复的评审派发记录 (thesis_id, expert_user_id, round_no)，无法重建 "
            "uq_review_assign_thesis_expert_round 唯一约束，已阻止降级"
        )

    # 有损降级防护：>128 字节邮箱主动阻断截断
    from app.core.security import decrypt_sensitive

    email_rows = bind.execute(
        sa.text("SELECT id, email_enc FROM sys_users WHERE email_enc IS NOT NULL")
    ).fetchall()
    restored_emails: list[tuple[int, str]] = []
    seen_plain: set[str] = set()
    for row in email_rows:
        user_id = row[0]
        plain = decrypt_sensitive(row[1])
        if plain is None:
            raise RuntimeError(f"无法解密用户 {user_id} 的 email_enc，已阻止降级防止邮箱丢失")
        if len(plain.encode("utf-8")) > 128:
            raise RuntimeError(
                f"用户 {user_id} 的邮箱明文超过 128 字节，降级到 0001 的 VARCHAR(128) 会截断数据，"
                "已阻止有损降级；请先备份并处理超长邮箱后再执行 downgrade"
            )
        normalized = plain.strip().lower()
        if normalized in seen_plain:
            raise RuntimeError(f"存在重复邮箱 {plain}，无法还原 0001 的 email 唯一约束，已阻止降级")
        seen_plain.add(normalized)
        restored_emails.append((user_id, plain))

    with _batch("sys_users") as batch_op:
        batch_op.add_column(sa.Column("email", sa.String(128), nullable=True))
    for user_id, plain in restored_emails:
        bind.execute(
            sa.text("UPDATE sys_users SET email = :email WHERE id = :user_id"),
            {"email": plain, "user_id": user_id},
        )
    with _batch("sys_users") as batch_op:
        batch_op.drop_constraint("uq_sys_users_email_hash", type_="unique")
        batch_op.drop_column("email_enc")
        batch_op.drop_column("email_hash")
        batch_op.drop_column("must_change_password")
        batch_op.drop_column("initial_password_expires_at")
        batch_op.drop_column("token_version")
        batch_op.create_unique_constraint("uq_sys_users_email", ["email"])

    # ---------- 1. 删除新增表 ----------
    op.drop_table("access_logs")
    op.drop_table("notifications")
    op.drop_table("sampling_batch_items")

    # ---------- 2. 回退索引与既有表增量列 ----------
    op.drop_index("ix_audit_logs_created_at", table_name="audit_logs")
    op.drop_index("ix_theses_graduation_discipline_status", table_name="theses")
    op.drop_index("ix_schools_city_code", table_name="schools")

    with _batch("rectification_records") as batch_op:
        batch_op.drop_constraint("fk_rectification_records_closed_by_sys_users", type_="foreignkey")
        batch_op.drop_column("verify_comment")
        batch_op.drop_column("closed_at")
        batch_op.drop_column("closed_by")
        batch_op.drop_column("submit_version")

    with _batch("school_feedbacks") as batch_op:
        batch_op.drop_constraint("uq_school_feedbacks_thesis_round", type_="unique")
        batch_op.drop_column("expert_opinions_snapshot_json")

    with _batch("review_item_scores") as batch_op:
        batch_op.drop_column("weight_snapshot")
        batch_op.drop_column("max_score_snapshot")

    with _batch("review_records") as batch_op:
        batch_op.drop_constraint("fk_review_records_thesis_file_id_thesis_files", type_="foreignkey")
        batch_op.drop_column("thesis_file_id")

    with _batch("review_assignments") as batch_op:
        batch_op.drop_column("revoked_reason")
        batch_op.drop_column("revoked_at")
        batch_op.drop_column("due_at")
        batch_op.drop_constraint("fk_review_assignments_rubric_id_review_rubrics", type_="foreignkey")
        batch_op.drop_column("rubric_id")
        batch_op.create_unique_constraint(
            "uq_review_assign_thesis_expert_round", ["thesis_id", "expert_user_id", "round_no"]
        )
    # 对称顺序：先重建唯一约束（重新接管 FK thesis_id -> theses.id 的支撑索引），
    # 再删除普通索引 ix_review_assignments_thesis_expert_round，避免 MySQL 1553。
    op.drop_index("ix_review_assignments_thesis_expert_round", table_name="review_assignments")

    with _batch("review_rubrics") as batch_op:
        batch_op.drop_column("parent_rubric_id")
        batch_op.drop_column("version")
        batch_op.drop_column("grade_thresholds_json")
        batch_op.drop_column("pass_score")

    with _batch("thesis_files") as batch_op:
        batch_op.drop_column("replaced_by_id")
        batch_op.drop_column("is_current")
        batch_op.drop_column("version")

    with _batch("theses") as batch_op:
        batch_op.drop_column("is_deleted")
        batch_op.drop_column("recheck_count")
        batch_op.drop_column("current_round_target_experts")
        batch_op.drop_column("last_submitted_plagiarism_file_id")
        batch_op.drop_column("last_submitted_main_file_id")
        batch_op.drop_column("submission_version")
        batch_op.drop_column("blind_confirmed")
        batch_op.drop_column("thesis_type")
        batch_op.drop_column("graduation_year")
        batch_op.drop_column("supervisor")
        batch_op.drop_column("discipline_category")

    with _batch("sampling_batches") as batch_op:
        batch_op.drop_column("closed_at")
        batch_op.drop_column("closed_by")
        batch_op.drop_column("void_reason")
        batch_op.drop_column("voided_at")
        batch_op.drop_column("voided_by")
        batch_op.drop_column("status")
        batch_op.drop_column("graduation_year")

    with _batch("expert_profiles") as batch_op:
        batch_op.drop_constraint("uq_expert_profiles_id_card_hash", type_="unique")
        batch_op.drop_column("is_external")

    with _batch("schools") as batch_op:
        batch_op.drop_column("city_code")
