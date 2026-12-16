"""initial 18-table baseline schema for sc thesis spotcheck

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-16 14:40:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision: str = "0001_initial_schema"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PK_BIGINT = sa.BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql").with_variant(sa.Integer(), "sqlite")
FK_BIGINT = sa.BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql").with_variant(sa.Integer(), "sqlite")

MYSQL_OPTS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_unicode_ci",
}


def upgrade() -> None:
    op.create_table(
        "schools",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("school_code", sa.String(64), nullable=False),
        sa.Column("school_name", sa.String(128), nullable=False),
        sa.Column("province", sa.String(64), nullable=False, server_default="四川省"),
        sa.Column("city_address", sa.String(255), nullable=False, server_default=""),
        sa.Column("student_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("profile_completed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.SmallInteger(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("school_code", name="uq_schools_school_code"),
        **MYSQL_OPTS,
    )
    op.create_index("ix_schools_province_city", "schools", ["province", "city_address"])

    op.create_table(
        "colleges",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("school_id", FK_BIGINT, sa.ForeignKey("schools.id"), nullable=False),
        sa.Column("college_code", sa.String(64), nullable=False),
        sa.Column("college_name", sa.String(128), nullable=False),
        sa.Column("contact_name", sa.String(64), nullable=False, server_default=""),
        sa.Column("contact_phone", sa.String(64), nullable=False, server_default=""),
        sa.Column("status", sa.SmallInteger(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("school_id", "college_code", name="uq_colleges_school_code"),
        **MYSQL_OPTS,
    )

    op.create_table(
        "sys_users",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("username", sa.String(64), nullable=False),
        sa.Column("phone_enc", sa.String(255), nullable=True),
        sa.Column("phone_hash", sa.String(64), nullable=True),
        sa.Column("email", sa.String(128), nullable=True),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("school_id", FK_BIGINT, sa.ForeignKey("schools.id"), nullable=True),
        sa.Column("college_id", FK_BIGINT, sa.ForeignKey("colleges.id"), nullable=True),
        sa.Column("real_name", sa.String(64), nullable=False, server_default=""),
        sa.Column("is_first_login", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("status", sa.SmallInteger(), nullable=False, server_default="1"),
        sa.Column("failed_login_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("locked_until", sa.DateTime(), nullable=True),
        sa.Column("last_login_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("username", name="uq_sys_users_username"),
        sa.UniqueConstraint("phone_hash", name="uq_sys_users_phone_hash"),
        sa.UniqueConstraint("email", name="uq_sys_users_email"),
        **MYSQL_OPTS,
    )
    op.create_index("ix_sys_users_role_org", "sys_users", ["role", "school_id", "college_id"])

    op.create_table(
        "expert_profiles",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("user_id", FK_BIGINT, sa.ForeignKey("sys_users.id"), nullable=False),
        sa.Column("real_name", sa.String(64), nullable=False, server_default=""),
        sa.Column("organization", sa.String(128), nullable=False, server_default=""),
        sa.Column("school_id", FK_BIGINT, sa.ForeignKey("schools.id"), nullable=True),
        sa.Column("title", sa.String(64), nullable=False, server_default=""),
        sa.Column("major_field", sa.String(128), nullable=False, server_default=""),
        sa.Column("bank_card_enc", sa.String(255), nullable=True),
        sa.Column("bank_name", sa.String(128), nullable=False, server_default=""),
        sa.Column("id_card_enc", sa.String(255), nullable=True),
        sa.Column("id_card_hash", sa.String(64), nullable=True),
        sa.Column("profile_completed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("user_id", name="uq_expert_profiles_user_id"),
        **MYSQL_OPTS,
    )
    op.create_index("ix_expert_profiles_major_field", "expert_profiles", ["major_field"])
    op.create_index("ix_expert_profiles_school_id", "expert_profiles", ["school_id"])

    op.create_table(
        "verification_codes",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("user_id", FK_BIGINT, sa.ForeignKey("sys_users.id"), nullable=True),
        sa.Column("channel", sa.String(16), nullable=False),
        sa.Column("target", sa.String(128), nullable=False),
        sa.Column("purpose", sa.String(32), nullable=False),
        sa.Column("code_hash", sa.String(128), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        **MYSQL_OPTS,
    )
    op.create_index("ix_verification_codes_lookup", "verification_codes", ["target", "purpose", "expires_at"])

    op.create_table(
        "sampling_rules",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("rule_name", sa.String(128), nullable=False, server_default="默认抽检规则"),
        sa.Column("sample_ratio", sa.Numeric(5, 2), nullable=False),
        sa.Column("region_filter", sa.String(128), nullable=True),
        sa.Column("school_filter", sa.String(128), nullable=True),
        sa.Column("major_filter", sa.String(128), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("updated_by", FK_BIGINT, sa.ForeignKey("sys_users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        **MYSQL_OPTS,
    )
    op.create_index("ix_sampling_rules_is_active", "sampling_rules", ["is_active"])

    op.create_table(
        "sampling_batches",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("batch_code", sa.String(64), nullable=False),
        sa.Column("rule_id", FK_BIGINT, sa.ForeignKey("sampling_rules.id"), nullable=False),
        sa.Column("sample_ratio", sa.Numeric(5, 2), nullable=False),
        sa.Column("filter_snapshot_json", sa.Text(), nullable=False),
        sa.Column("total_candidates", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sampled_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by", FK_BIGINT, sa.ForeignKey("sys_users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("batch_code", name="uq_sampling_batches_batch_code"),
        **MYSQL_OPTS,
    )

    op.create_table(
        "theses",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("thesis_code", sa.String(64), nullable=False),
        sa.Column("school_id", FK_BIGINT, sa.ForeignKey("schools.id"), nullable=False),
        sa.Column("college_id", FK_BIGINT, sa.ForeignKey("colleges.id"), nullable=False),
        sa.Column("uploader_user_id", FK_BIGINT, sa.ForeignKey("sys_users.id"), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("department", sa.String(128), nullable=False, server_default=""),
        sa.Column("major", sa.String(128), nullable=False, server_default=""),
        sa.Column("class_name", sa.String(64), nullable=False, server_default=""),
        sa.Column("student_name", sa.String(64), nullable=False),
        sa.Column("student_no", sa.String(64), nullable=False),
        sa.Column("abstract", sa.Text(), nullable=False),
        sa.Column("plagiarism_rate", sa.Numeric(5, 2), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="DRAFT"),
        sa.Column("review_type", sa.String(16), nullable=False, server_default="initial"),
        sa.Column("sampling_batch_id", FK_BIGINT, sa.ForeignKey("sampling_batches.id"), nullable=True),
        sa.Column("avg_score", sa.Numeric(5, 2), nullable=True),
        sa.Column("final_grade", sa.String(16), nullable=True),
        sa.Column("school_review_comment", sa.Text(), nullable=True),
        sa.Column("feedback_pushed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("feedback_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("submitted_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("thesis_code", name="uq_theses_thesis_code"),
        **MYSQL_OPTS,
    )
    op.create_index("ix_theses_org_status", "theses", ["school_id", "college_id", "status"])
    op.create_index("ix_theses_major_status", "theses", ["major", "status"])
    op.create_index("ix_theses_sampling_batch_id", "theses", ["sampling_batch_id"])

    op.create_table(
        "thesis_files",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("thesis_id", FK_BIGINT, sa.ForeignKey("theses.id"), nullable=False),
        sa.Column("file_role", sa.String(32), nullable=False),
        sa.Column("original_name", sa.String(255), nullable=False),
        sa.Column("object_key", sa.String(255), nullable=False),
        sa.Column("mime_type", sa.String(128), nullable=False, server_default="application/octet-stream"),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("uploaded_by", FK_BIGINT, sa.ForeignKey("sys_users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("object_key", name="uq_thesis_files_object_key"),
        **MYSQL_OPTS,
    )
    op.create_index("ix_thesis_files_thesis_role", "thesis_files", ["thesis_id", "file_role"])

    op.create_table(
        "review_rubrics",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("rubric_name", sa.String(128), nullable=False),
        sa.Column("discipline_category", sa.String(64), nullable=False, server_default="通用本科类"),
        sa.Column("max_score", sa.Numeric(5, 2), nullable=False, server_default="100.00"),
        sa.Column("special_grade_rule_json", sa.Text(), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.SmallInteger(), nullable=False, server_default="1"),
        sa.Column("created_by", FK_BIGINT, sa.ForeignKey("sys_users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        **MYSQL_OPTS,
    )
    op.create_index("ix_review_rubrics_category_status", "review_rubrics", ["discipline_category", "status"])

    op.create_table(
        "review_rubric_items",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("rubric_id", FK_BIGINT, sa.ForeignKey("review_rubrics.id"), nullable=False),
        sa.Column("level1_name", sa.String(64), nullable=False),
        sa.Column("level1_weight", sa.Numeric(5, 2), nullable=False),
        sa.Column("level2_name", sa.String(128), nullable=False),
        sa.Column("level2_description", sa.Text(), nullable=False),
        sa.Column("max_score", sa.Numeric(5, 2), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        **MYSQL_OPTS,
    )
    op.create_index("ix_review_rubric_items_rubric_sort", "review_rubric_items", ["rubric_id", "sort_order"])

    op.create_table(
        "review_assignments",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("thesis_id", FK_BIGINT, sa.ForeignKey("theses.id"), nullable=False),
        sa.Column("expert_user_id", FK_BIGINT, sa.ForeignKey("sys_users.id"), nullable=False),
        sa.Column("assigned_by", FK_BIGINT, sa.ForeignKey("sys_users.id"), nullable=False),
        sa.Column("dispatch_mode", sa.String(16), nullable=False, server_default="manual"),
        sa.Column("review_type", sa.String(16), nullable=False, server_default="initial"),
        sa.Column("round_no", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("assigned_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("thesis_id", "expert_user_id", "round_no", name="uq_review_assign_thesis_expert_round"),
        **MYSQL_OPTS,
    )
    op.create_index("ix_review_assignments_expert_status", "review_assignments", ["expert_user_id", "status"])

    op.create_table(
        "review_records",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("assignment_id", FK_BIGINT, sa.ForeignKey("review_assignments.id"), nullable=False),
        sa.Column("rubric_id", FK_BIGINT, sa.ForeignKey("review_rubrics.id"), nullable=False),
        sa.Column("veto_political", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("veto_academic", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("veto_reason", sa.Text(), nullable=True),
        sa.Column("total_score", sa.Numeric(5, 2), nullable=True),
        sa.Column("grade", sa.String(16), nullable=True),
        sa.Column("comment", sa.Text(), nullable=False),
        sa.Column("is_draft", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("submitted_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("assignment_id", name="uq_review_records_assignment_id"),
        **MYSQL_OPTS,
    )

    op.create_table(
        "review_item_scores",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("record_id", FK_BIGINT, sa.ForeignKey("review_records.id"), nullable=False),
        sa.Column("rubric_item_id", FK_BIGINT, sa.ForeignKey("review_rubric_items.id"), nullable=False),
        sa.Column("score", sa.Numeric(5, 2), nullable=False),
        sa.Column("remark", sa.String(500), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("record_id", "rubric_item_id", name="uq_review_item_scores_record_item"),
        **MYSQL_OPTS,
    )

    op.create_table(
        "school_feedbacks",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("thesis_id", FK_BIGINT, sa.ForeignKey("theses.id"), nullable=False),
        sa.Column("leader_user_id", FK_BIGINT, sa.ForeignKey("sys_users.id"), nullable=False),
        sa.Column("round_no", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("summary_comment", sa.Text(), nullable=False),
        sa.Column("avg_score_snapshot", sa.Numeric(5, 2), nullable=True),
        sa.Column("grade_snapshot", sa.String(16), nullable=True),
        sa.Column("status_snapshot", sa.String(32), nullable=False),
        sa.Column("pushed_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        **MYSQL_OPTS,
    )
    op.create_index("ix_school_feedbacks_thesis_round", "school_feedbacks", ["thesis_id", "round_no"])

    op.create_table(
        "recheck_requests",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("thesis_id", FK_BIGINT, sa.ForeignKey("theses.id"), nullable=False),
        sa.Column("school_id", FK_BIGINT, sa.ForeignKey("schools.id"), nullable=False),
        sa.Column("applicant_user_id", FK_BIGINT, sa.ForeignKey("sys_users.id"), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("reviewer_user_id", FK_BIGINT, sa.ForeignKey("sys_users.id"), nullable=True),
        sa.Column("decision_comment", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        **MYSQL_OPTS,
    )
    op.create_index("ix_recheck_requests_thesis_status", "recheck_requests", ["thesis_id", "status"])
    op.create_index("ix_recheck_requests_school_status", "recheck_requests", ["school_id", "status"])

    op.create_table(
        "rectification_records",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("thesis_id", FK_BIGINT, sa.ForeignKey("theses.id"), nullable=False),
        sa.Column("school_id", FK_BIGINT, sa.ForeignKey("schools.id"), nullable=False),
        sa.Column("college_id", FK_BIGINT, sa.ForeignKey("colleges.id"), nullable=False),
        sa.Column("issued_by", FK_BIGINT, sa.ForeignKey("sys_users.id"), nullable=False),
        sa.Column("issue_note", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("response_note", sa.Text(), nullable=True),
        sa.Column("submitted_by", FK_BIGINT, sa.ForeignKey("sys_users.id"), nullable=True),
        sa.Column("submitted_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        **MYSQL_OPTS,
    )
    op.create_index("ix_rectification_records_college_status", "rectification_records", ["college_id", "status"])

    op.create_table(
        "audit_logs",
        sa.Column("id", PK_BIGINT, primary_key=True, autoincrement=True),
        sa.Column("actor_user_id", FK_BIGINT, sa.ForeignKey("sys_users.id"), nullable=True),
        sa.Column("actor_role", sa.String(32), nullable=False, server_default="anonymous"),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("resource_type", sa.String(64), nullable=False),
        sa.Column("resource_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("ip_address", sa.String(64), nullable=False, server_default=""),
        sa.Column("request_path", sa.String(255), nullable=False, server_default=""),
        sa.Column("detail_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        **MYSQL_OPTS,
    )
    op.create_index("ix_audit_logs_actor_created", "audit_logs", ["actor_user_id", "created_at"])
    op.create_index("ix_audit_logs_resource", "audit_logs", ["resource_type", "resource_id"])


def downgrade() -> None:
    op.drop_table("audit_logs")
    op.drop_table("rectification_records")
    op.drop_table("recheck_requests")
    op.drop_table("school_feedbacks")
    op.drop_table("review_item_scores")
    op.drop_table("review_records")
    op.drop_table("review_assignments")
    op.drop_table("review_rubric_items")
    op.drop_table("review_rubrics")
    op.drop_table("thesis_files")
    op.drop_table("theses")
    op.drop_table("sampling_batches")
    op.drop_table("sampling_rules")
    op.drop_table("verification_codes")
    op.drop_table("expert_profiles")
    op.drop_table("sys_users")
    op.drop_table("colleges")
    op.drop_table("schools")
