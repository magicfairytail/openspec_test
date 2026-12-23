"""Wave 0.5 (foundation-amendment) 迁移、状态机审计、动态等级、安全、存储、PDF 与通知底座测试。"""

from __future__ import annotations

import io
import json
import subprocess
import sys
import zipfile
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.audit import transition_thesis_status
from app.core.config import get_settings
from app.core.deps import build_current_user
from app.core.enums import (
    ThesisStatus,
    UserRole,
    evaluate_rubric_grade,
    get_frozen_enums_payload,
    validate_grade_thresholds,
)
from app.core.exceptions import AppError, BadRequestError, ConflictError, ServiceUnavailableError
from app.core.notifier import (
    count_elapsed_business_days,
    notify_user,
    scan_overdue_failed_theses,
    send_verification_code,
)
from app.core.pdf_report import EvaluationPdfPayload, generate_evaluation_pdf
from app.core.security import (
    decrypt_sensitive,
    encrypt_email,
    encrypt_sensitive,
    generate_temp_password,
    hash_password,
    hmac_index,
    mask_email,
)
from app.core.state_machine import assert_thesis_transition
from app.core.storage import (
    LocalFileStorage,
    ZipEntrySpec,
    create_thesis_file_record,
    strip_docx_metadata,
    strip_pdf_metadata,
)
from app.core.verification import issue_verification_code
from app.db.base import utcnow
from app.db.seed import DEFAULT_DEV_PASSWORD, seed_database
from app.models.governance import AccessLog, AuditLog, Notification, RecheckRequest, SchoolFeedback
from app.models.org_user import College, ExpertProfile, School, SysUser, VerificationCode
from app.models.review import ReviewAssignment
from app.models.thesis import Thesis

BACKEND_DIR = Path(__file__).resolve().parents[1]


# ---------------- helpers ----------------


def _login(tc: TestClient, account: str, password: str = DEFAULT_DEV_PASSWORD):
    return tc.post("/api/v1/auth/login", json={"account": account, "password": password, "remember_me": False})


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _make_org(db: Session, suffix: str = "1") -> tuple[School, College, SysUser]:
    school = School(school_code=f"SC{suffix}", school_name=f"测试大学{suffix}", city_code="510100", profile_completed=True)
    db.add(school)
    db.flush()
    college = College(school_id=school.id, college_code=f"C{suffix}", college_name=f"测试学院{suffix}")
    db.add(college)
    db.flush()
    user = SysUser(
        username=f"user_{suffix}",
        password_hash=hash_password(DEFAULT_DEV_PASSWORD),
        role=UserRole.COLLEGE.value,
        school_id=school.id,
        college_id=college.id,
        must_change_password=False,
        is_first_login=False,
    )
    db.add(user)
    db.flush()
    return school, college, user


def _make_thesis(db: Session, school: School, college: College, user: SysUser, code: str, status: str = "FAILED", **extra) -> Thesis:
    thesis = Thesis(
        thesis_code=code,
        school_id=school.id,
        college_id=college.id,
        uploader_user_id=user.id,
        title=f"论文-{code}",
        student_name="张三",
        student_no="20220001",
        status=status,
        **extra,
    )
    db.add(thesis)
    db.flush()
    return thesis


def _make_pdf(text_content: str = "sample", author: str | None = None, title: str | None = None) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    if author:
        c.setAuthor(author)
    if title:
        c.setTitle(title)
    c.drawString(72, 720, text_content)
    c.save()
    return buf.getvalue()


def _make_docx(core_xml: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", "<w:document>正文</w:document>")
        zf.writestr("docProps/core.xml", core_xml)
    return buf.getvalue()


def _make_zip(name_to_content: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in name_to_content.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _run_alembic(db_url: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", "-x", f"url={db_url}", *args],
        cwd=str(BACKEND_DIR),
        capture_output=True,
        text=True,
        check=False,
    )


def _unread_count(tc: TestClient, token: str) -> int:
    resp = tc.get("/api/v1/notifications/unread-count", headers=_auth_header(token))
    assert resp.status_code == 200
    return resp.json()["data"]["unread_count"]


# ---------------- 4.2.1 迁移与降级保护 ----------------


def test_0002_migration_backfill_and_downgrade_guard(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'legacy_migration.db').as_posix()}"
    p = _run_alembic(db_url, "upgrade", "0001_initial_schema")
    assert p.returncode == 0, p.stderr

    engine = create_engine(db_url)
    legacy_email = "Legacy.User@Example.COM"
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO schools (school_code, school_name, province, city_address, student_count, "
                "profile_completed, status, created_at, updated_at) VALUES "
                "('SC90001', '历史示例大学', '四川省', '成都市', 1000, 1, 1, '2026-01-01', '2026-01-01')"
            )
        )
        school_id = conn.execute(text("SELECT id FROM schools")).scalar_one()
        conn.execute(
            text(
                "INSERT INTO sys_users (username, email, password_hash, role, school_id, real_name, "
                "is_first_login, status, failed_login_count, created_at, updated_at) VALUES "
                "('legacy_user', :email, 'legacy-hash', 'academic_affairs', :sid, '历史用户', 1, 1, 0, "
                "'2026-01-01', '2026-01-01')"
            ),
            {"email": legacy_email, "sid": school_id},
        )

    p = _run_alembic(db_url, "upgrade", "head")
    assert p.returncode == 0, p.stderr

    with engine.begin() as conn:
        columns = [row[1] for row in conn.execute(text("PRAGMA table_info(sys_users)")).fetchall()]
        assert "email" not in columns
        assert "email_enc" in columns and "email_hash" in columns
        row = conn.execute(
            text("SELECT email_enc, email_hash, must_change_password, token_version FROM sys_users WHERE username='legacy_user'")
        ).fetchone()
        assert decrypt_sensitive(row[0]) == legacy_email
        assert row[1] == hmac_index(legacy_email)
        assert bool(row[2]) is True
        assert row[3] == 0

        # 注入一个超过 128 字节的存量邮箱密文，验证 downgrade 阻止有损截断
        oversized = "a" * 120 + "@example.com"
        assert len(oversized.encode("utf-8")) > 128
        conn.execute(
            text("UPDATE sys_users SET email_enc = :enc WHERE username='legacy_user'"),
            {"enc": encrypt_sensitive(oversized)},
        )
    p_blocked = _run_alembic(db_url, "downgrade", "0001_initial_schema")
    assert p_blocked.returncode != 0
    assert "128" in (p_blocked.stdout + p_blocked.stderr)

    with engine.begin() as conn:
        conn.execute(
            text("UPDATE sys_users SET email_enc = :enc WHERE username='legacy_user'"),
            {"enc": encrypt_sensitive(legacy_email)},
        )
    p_ok = _run_alembic(db_url, "downgrade", "0001_initial_schema")
    assert p_ok.returncode == 0, p_ok.stderr
    with engine.begin() as conn:
        restored = conn.execute(text("SELECT email, is_first_login FROM sys_users WHERE username='legacy_user'")).fetchone()
        assert restored[0] == legacy_email
    engine.dispose()


def _sqlite_columns(engine, table: str) -> set[str]:
    with engine.connect() as conn:
        return {row[1] for row in conn.execute(text(f"PRAGMA table_info({table})")).fetchall()}


def _sqlite_tables(engine) -> set[str]:
    with engine.connect() as conn:
        return {
            row[0]
            for row in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).fetchall()
        }


def _sqlite_indexes(engine, table: str) -> dict[str, tuple[bool, tuple[str, ...]]]:
    with engine.connect() as conn:
        result: dict[str, tuple[bool, tuple[str, ...]]] = {}
        for row in conn.execute(text(f"PRAGMA index_list({table})")).fetchall():
            name = row[1]
            cols = tuple(
                str(r[2]) for r in conn.execute(text(f"PRAGMA index_info({name})")).fetchall()
            )
            result[name] = (bool(row[2]), cols)
        return result


def _has_index(indexes: dict[str, tuple[bool, tuple[str, ...]]], unique: bool, cols: tuple[str, ...]) -> bool:
    return any(is_unique is unique and index_cols == cols for is_unique, index_cols in indexes.values())


def _assert_0001_schema_untouched(engine) -> None:
    """0002 预检失败后 schema 必须保持 0001 原状（无 MySQL 半成品残留）。"""
    assert "email" in _sqlite_columns(engine, "sys_users")
    assert {
        "email_enc",
        "email_hash",
        "must_change_password",
        "initial_password_expires_at",
        "token_version",
    }.isdisjoint(_sqlite_columns(engine, "sys_users"))
    assert "city_code" not in _sqlite_columns(engine, "schools")
    assert "is_external" not in _sqlite_columns(engine, "expert_profiles")
    assert "rubric_id" not in _sqlite_columns(engine, "review_assignments")
    assert {"notifications", "access_logs", "sampling_batch_items"}.isdisjoint(_sqlite_tables(engine))
    assert _has_index(_sqlite_indexes(engine, "review_assignments"), True, ("thesis_id", "expert_user_id", "round_no"))
    with engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0001_initial_schema"


def _seed_migration_org(conn, suffix: str) -> tuple[int, int, int]:
    conn.execute(
        text(
            "INSERT INTO schools (school_code, school_name, province, city_address, student_count, "
            "profile_completed, status, created_at, updated_at) VALUES "
            f"('SC{suffix}', '迁移测试大学', '四川省', '成都市', 1000, 1, 1, '2026-01-01', '2026-01-01')"
        )
    )
    school_id = int(conn.execute(text("SELECT id FROM schools WHERE school_code=:code"), {"code": f"SC{suffix}"}).scalar_one())
    conn.execute(
        text(
            "INSERT INTO colleges (school_id, college_code, college_name, created_at, updated_at) "
            "VALUES (:sid, :code, '测试学院', '2026-01-01', '2026-01-01')"
        ),
        {"sid": school_id, "code": f"C{suffix}"},
    )
    college_id = int(
        conn.execute(text("SELECT id FROM colleges WHERE college_code=:code"), {"code": f"C{suffix}"}).scalar_one()
    )
    conn.execute(
        text(
            "INSERT INTO sys_users (username, email, password_hash, role, school_id, real_name, "
            "is_first_login, status, failed_login_count, created_at, updated_at) VALUES "
            "(:username, :email, 'legacy-hash', 'college', :sid, '迁移用户', 0, 1, 0, "
            "'2026-01-01', '2026-01-01')"
        ),
        {"username": f"mig_user_{suffix}", "email": f"mig_{suffix}@example.com", "sid": school_id},
    )
    user_id = int(
        conn.execute(
            text("SELECT id FROM sys_users WHERE username=:u"), {"u": f"mig_user_{suffix}"}
        ).scalar_one()
    )
    return school_id, college_id, user_id


def _insert_thesis(conn, school_id: int, college_id: int, user_id: int, code: str) -> int:
    conn.execute(
        text(
            "INSERT INTO theses (thesis_code, school_id, college_id, uploader_user_id, title, "
            "student_name, student_no, abstract, created_at, updated_at) VALUES "
            "(:code, :sid, :cid, :uid, '迁移测试论文', '张三', '20220001', '', "
            "'2026-01-01', '2026-01-01')"
        ),
        {"code": code, "sid": school_id, "cid": college_id, "uid": user_id},
    )
    return int(conn.execute(text("SELECT id FROM theses WHERE thesis_code=:code"), {"code": code}).scalar_one())


def test_0002_duplicate_email_aborts_before_any_ddl_and_retries(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'dup_email_preflight.db').as_posix()}"
    p = _run_alembic(db_url, "upgrade", "0001_initial_schema")
    assert p.returncode == 0, p.stderr

    engine = create_engine(db_url)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO schools (school_code, school_name, province, city_address, student_count, "
                    "profile_completed, status, created_at, updated_at) VALUES "
                    "('SC90011', '重复邮箱大学', '四川省', '成都市', 1000, 1, 1, '2026-01-01', '2026-01-01')"
                )
            )
            school_id = int(conn.execute(text("SELECT id FROM schools")).scalar_one())
            for username, email in [("dup_1", "dup@example.com"), ("dup_2", " dup@example.com")]:
                conn.execute(
                    text(
                        "INSERT INTO sys_users (username, email, password_hash, role, school_id, real_name, "
                        "is_first_login, status, failed_login_count, created_at, updated_at) VALUES "
                        "(:username, :email, 'legacy-hash', 'academic_affairs', :sid, '重复用户', 0, 1, 0, "
                        "'2026-01-01', '2026-01-01')"
                    ),
                    {"username": username, "email": email, "sid": school_id},
                )

        p_fail = _run_alembic(db_url, "upgrade", "head")
        assert p_fail.returncode != 0
        output = p_fail.stdout + p_fail.stderr
        assert "重复" in output or "email_hash" in output
        _assert_0001_schema_untouched(engine)
        with engine.connect() as conn:
            rows = conn.execute(text("SELECT username, email FROM sys_users ORDER BY username")).fetchall()
            assert rows == [("dup_1", "dup@example.com"), ("dup_2", " dup@example.com")]

        # 修正重复数据后可原样重试 upgrade head（无半成品列导致 Duplicate column name）
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM sys_users WHERE username='dup_2'"))
        p_retry = _run_alembic(db_url, "upgrade", "head")
        assert p_retry.returncode == 0, p_retry.stderr
        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT email_enc, email_hash FROM sys_users WHERE username='dup_1'")
            ).one()
            assert decrypt_sensitive(row[0]) == "dup@example.com"
            assert row[1] == hmac_index("dup@example.com")
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0002_foundation_amendment"
        assignment_idx = _sqlite_indexes(engine, "review_assignments")
        assert _has_index(assignment_idx, False, ("thesis_id", "expert_user_id", "round_no"))
        assert _has_index(assignment_idx, True, ("thesis_id", "expert_user_id", "round_no")) is False
        assert _has_index(_sqlite_indexes(engine, "sys_users"), True, ("email_hash",))

        p_down = _run_alembic(db_url, "downgrade", "0001_initial_schema")
        assert p_down.returncode == 0, p_down.stderr
        assert _has_index(_sqlite_indexes(engine, "review_assignments"), True, ("thesis_id", "expert_user_id", "round_no"))
        assert "ix_review_assignments_thesis_expert_round" not in _sqlite_indexes(engine, "review_assignments")
    finally:
        engine.dispose()


def test_0002_duplicate_id_card_aborts_before_any_ddl_and_retries(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'dup_id_card_preflight.db').as_posix()}"
    p = _run_alembic(db_url, "upgrade", "0001_initial_schema")
    assert p.returncode == 0, p.stderr

    engine = create_engine(db_url)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO schools (school_code, school_name, province, city_address, student_count, "
                    "profile_completed, status, created_at, updated_at) VALUES "
                    "('SC90012', '重复证件大学', '四川省', '成都市', 1000, 1, 1, '2026-01-01', '2026-01-01')"
                )
            )
            school_id = int(conn.execute(text("SELECT id FROM schools")).scalar_one())
            user_ids: list[int] = []
            for username in ("idc_1", "idc_2"):
                conn.execute(
                    text(
                        "INSERT INTO sys_users (username, email, password_hash, role, school_id, real_name, "
                        "is_first_login, status, failed_login_count, created_at, updated_at) VALUES "
                        "(:username, :email, 'legacy-hash', 'expert', :sid, '专家', 0, 1, 0, "
                        "'2026-01-01', '2026-01-01')"
                    ),
                    {"username": username, "email": f"{username}@example.com", "sid": school_id},
                )
                user_ids.append(
                    int(conn.execute(text("SELECT id FROM sys_users WHERE username=:u"), {"u": username}).scalar_one())
                )
            for uid in user_ids:
                conn.execute(
                    text(
                        "INSERT INTO expert_profiles (user_id, real_name, organization, school_id, title, "
                        "major_field, bank_name, id_card_hash, profile_completed, created_at, updated_at) "
                        "VALUES (:uid, '专家', '单位', :sid, '', '', '', 'dup-id-card-hash', 1, "
                        "'2026-01-01', '2026-01-01')"
                    ),
                    {"uid": uid, "sid": school_id},
                )

        p_fail = _run_alembic(db_url, "upgrade", "head")
        assert p_fail.returncode != 0
        output = p_fail.stdout + p_fail.stderr
        assert "身份证" in output or "id_card_hash" in output
        _assert_0001_schema_untouched(engine)

        with engine.begin() as conn:
            conn.execute(
                text("UPDATE expert_profiles SET id_card_hash = 'unique-id-card-hash' WHERE user_id = :uid"),
                {"uid": user_ids[1]},
            )
        p_retry = _run_alembic(db_url, "upgrade", "head")
        assert p_retry.returncode == 0, p_retry.stderr
        assert _has_index(_sqlite_indexes(engine, "expert_profiles"), True, ("id_card_hash",))
        with engine.connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0002_foundation_amendment"
    finally:
        engine.dispose()


def test_0002_duplicate_school_feedback_aborts_before_any_ddl_and_retries(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'dup_feedback_preflight.db').as_posix()}"
    p = _run_alembic(db_url, "upgrade", "0001_initial_schema")
    assert p.returncode == 0, p.stderr

    engine = create_engine(db_url)
    try:
        with engine.begin() as conn:
            school_id, college_id, user_id = _seed_migration_org(conn, "90013")
            thesis_id = _insert_thesis(conn, school_id, college_id, user_id, "FB-DUP-1")
            for _ in range(2):
                conn.execute(
                    text(
                        "INSERT INTO school_feedbacks (thesis_id, leader_user_id, round_no, summary_comment, "
                        "status_snapshot, pushed_at, created_at, updated_at) VALUES "
                        "(:tid, :uid, 1, '重复反馈', 'SUBMITTED', '2026-01-01', '2026-01-01', '2026-01-01')"
                    ),
                    {"tid": thesis_id, "uid": user_id},
                )

        p_fail = _run_alembic(db_url, "upgrade", "head")
        assert p_fail.returncode != 0
        output = p_fail.stdout + p_fail.stderr
        assert "school_feedbacks" in output or "重复" in output
        _assert_0001_schema_untouched(engine)

        with engine.begin() as conn:
            conn.execute(text("DELETE FROM school_feedbacks WHERE id = (SELECT MAX(id) FROM school_feedbacks)"))
        p_retry = _run_alembic(db_url, "upgrade", "head")
        assert p_retry.returncode == 0, p_retry.stderr
        assert _has_index(_sqlite_indexes(engine, "school_feedbacks"), True, ("thesis_id", "round_no"))
    finally:
        engine.dispose()


def test_0002_downgrade_duplicate_assignment_aborts_before_any_ddl_and_retries(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'dup_assignment_downgrade.db').as_posix()}"
    p = _run_alembic(db_url, "upgrade", "0001_initial_schema")
    assert p.returncode == 0, p.stderr

    engine = create_engine(db_url)
    try:
        with engine.begin() as conn:
            school_id, college_id, user_id = _seed_migration_org(conn, "90014")
            thesis_id = _insert_thesis(conn, school_id, college_id, user_id, "ASG-DUP-1")

        p_up = _run_alembic(db_url, "upgrade", "head")
        assert p_up.returncode == 0, p_up.stderr
        with engine.begin() as conn:
            for _ in range(2):
                conn.execute(
                    text(
                        "INSERT INTO review_assignments (thesis_id, expert_user_id, assigned_by, round_no, "
                        "status, created_at, updated_at) VALUES (:tid, :uid, :uid, 1, 'cancelled', "
                        "'2026-01-01', '2026-01-01')"
                    ),
                    {"tid": thesis_id, "uid": user_id},
                )

        p_fail = _run_alembic(db_url, "downgrade", "0001_initial_schema")
        assert p_fail.returncode != 0
        output = p_fail.stdout + p_fail.stderr
        assert "uq_review_assign_thesis_expert_round" in output or "重复" in output
        # 降级预检失败同样不得留下半成品 schema（MySQL 非事务 DDL 安全）
        with engine.connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0002_foundation_amendment"
        assert "email_enc" in _sqlite_columns(engine, "sys_users")
        assert "rubric_id" in _sqlite_columns(engine, "review_assignments")
        assert {"notifications", "access_logs", "sampling_batch_items"}.issubset(_sqlite_tables(engine))
        assert _has_index(_sqlite_indexes(engine, "review_assignments"), False, ("thesis_id", "expert_user_id", "round_no"))

        with engine.begin() as conn:
            conn.execute(text("DELETE FROM review_assignments WHERE id = (SELECT MAX(id) FROM review_assignments)"))
        p_down = _run_alembic(db_url, "downgrade", "0001_initial_schema")
        assert p_down.returncode == 0, p_down.stderr
        assert _has_index(_sqlite_indexes(engine, "review_assignments"), True, ("thesis_id", "expert_user_id", "round_no"))
        assert "ix_review_assignments_thesis_expert_round" not in _sqlite_indexes(engine, "review_assignments")
        with engine.connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0001_initial_schema"
    finally:
        engine.dispose()


# ---------------- 4.2.2 14 态状态机与强制审计 ----------------


def test_state_machine_14_states_and_forced_audit_log(db_session: Session) -> None:
    assert len(list(ThesisStatus)) == 14
    assert {s.value for s in ThesisStatus} == {
        "DRAFT",
        "PENDING_SCHOOL",
        "RETURNED",
        "SUBMITTED",
        "NOT_SAMPLED",
        "SAMPLED",
        "REVIEWING",
        "REVIEWED_PENDING",
        "PASSED",
        "FAILED",
        "RECHECK_APPLIED",
        "RECTIFYING",
        "RECTIFIED",
        "RECTIFIED_CLOSED",
    }
    payload = get_frozen_enums_payload()
    assert len(payload["sichuan_cities"]) == 21
    assert any(c["value"] == "510100" for c in payload["sichuan_cities"])
    assert any(c["value"] == "510700" for c in payload["sichuan_cities"])
    assert len(payload["discipline_categories"]) >= 13

    # 取消 RETURNED -> DRAFT 歧义边
    with pytest.raises(ConflictError) as exc_info:
        assert_thesis_transition(ThesisStatus.RETURNED, ThesisStatus.DRAFT, UserRole.COLLEGE)
    assert exc_info.value.code == 40901

    school, college, user = _make_org(db_session, "audit")
    thesis = _make_thesis(db_session, school, college, user, "AUDIT-1", status="PENDING_SCHOOL")
    actor = {"id": user.id, "role": UserRole.ACADEMIC_AFFAIRS.value}
    transition_thesis_status(
        db_session,
        thesis,
        ThesisStatus.RETURNED,
        actor,
        reason="格式不符合匿名要求",
        request={"path": "/api/v1/academic-affairs/review/1/return", "ip": "10.0.0.8"},
    )
    assert thesis.status == "RETURNED"
    log = db_session.scalar(select(AuditLog).where(AuditLog.resource_id == str(thesis.id)).order_by(AuditLog.id.desc()))
    assert log is not None
    assert log.actor_user_id == user.id
    assert log.actor_role == UserRole.ACADEMIC_AFFAIRS.value
    assert log.action == "thesis_status_transition"
    assert log.request_path == "/api/v1/academic-affairs/review/1/return"
    detail = json.loads(log.detail_json)
    assert detail["from_status"] == "PENDING_SCHOOL"
    assert detail["to_status"] == "RETURNED"
    assert detail["reason"] == "格式不符合匿名要求"

    # 非法跳步不修改状态且不写入审计
    log_count_before = len(list(db_session.scalars(select(AuditLog))))
    with pytest.raises(ConflictError) as conflict:
        transition_thesis_status(db_session, thesis, "DRAFT", actor)
    assert conflict.value.code == 40901
    assert thesis.status == "RETURNED"
    assert len(list(db_session.scalars(select(AuditLog)))) == log_count_before

    # 抽检落选进入 NOT_SAMPLED，未派发批次可作废回退 SUBMITTED
    not_sampled = _make_thesis(db_session, school, college, user, "AUDIT-2", status="NOT_SAMPLED")
    transition_thesis_status(
        db_session,
        not_sampled,
        ThesisStatus.SUBMITTED,
        {"id": user.id, "role": UserRole.INSTITUTE_ADMIN.value},
        reason="未派发批次作废回退",
    )
    assert not_sampled.status == "SUBMITTED"

    # 已被派发过的 SAMPLED 论文禁止作废回退
    sampled = _make_thesis(db_session, school, college, user, "AUDIT-3", status="SAMPLED")
    db_session.add(
        ReviewAssignment(
            thesis_id=sampled.id,
            expert_user_id=user.id,
            assigned_by=user.id,
            round_no=1,
            status="pending",
        )
    )
    db_session.flush()
    with pytest.raises(ConflictError) as rollback_conflict:
        transition_thesis_status(
            db_session,
            sampled,
            ThesisStatus.SUBMITTED,
            {"id": user.id, "role": UserRole.INSTITUTE_ADMIN.value},
        )
    assert rollback_conflict.value.code == 40901
    assert sampled.status == "SAMPLED"


# ---------------- 4.2.3 动态等级判定 ----------------


def test_dynamic_grade_thresholds_rounding_and_clinical_rubric() -> None:
    general_json = '{"A":90,"B":75,"C":60,"D":0}'
    thresholds = validate_grade_thresholds(100, 60, general_json)
    assert thresholds["C"] == Decimal("60")

    for bad_max, bad_pass, bad_json in [
        (100, 60, '{"A":90,"B":75,"C":65,"D":0}'),  # C != pass_score
        (100, 60, '{"A":90,"B":75,"C":60,"D":1}'),  # D != 0
        (90, 60, '{"A":95,"B":75,"C":60,"D":0}'),  # A > max_score
        (100, 60, '{"A":90,"B":55,"C":60,"D":0}'),  # B < C
        (100, 60, '{"A":90,"B":75,"D":0}'),  # 缺少 C 键
    ]:
        with pytest.raises(AppError) as exc:
            validate_grade_thresholds(bad_max, bad_pass, bad_json)
        assert exc.value.code == 42200

    general_rubric = {"max_score": 100, "pass_score": 60, "grade_thresholds_json": general_json}
    # 59.995 先 ROUND_HALF_UP -> 60.00 再判 C 合格
    assert evaluate_rubric_grade(Decimal("59.995"), general_rubric) == (
        True,
        "C",
        "一般",
        Decimal("60.00"),
    )
    assert evaluate_rubric_grade(Decimal("59.994"), general_rubric) == (
        False,
        "D",
        "不合格",
        Decimal("59.99"),
    )
    assert evaluate_rubric_grade(Decimal("90"), general_rubric)[1] == "A"
    assert evaluate_rubric_grade(Decimal("75"), general_rubric)[1] == "B"
    # 一票否决固定 D 且归零
    assert evaluate_rubric_grade(Decimal("99.99"), general_rubric, veto_triggered=True) == (
        False,
        "D",
        "不合格",
        Decimal("0.00"),
    )

    clinical_rubric = {
        "max_score": 10,
        "pass_score": 7,
        "grade_thresholds_json": '{"A":9,"B":8,"C":7,"D":0}',
    }
    assert evaluate_rubric_grade(Decimal("7.00"), clinical_rubric) == (
        True,
        "C",
        "一般",
        Decimal("7.00"),
    )
    assert evaluate_rubric_grade(Decimal("5.00"), clinical_rubric) == (
        False,
        "D",
        "不合格",
        Decimal("5.00"),
    )
    assert evaluate_rubric_grade(Decimal("8.00"), clinical_rubric)[1] == "B"
    assert evaluate_rubric_grade(Decimal("9.00"), clinical_rubric)[1] == "A"


# ---------------- 4.2.4 密码 72 字节边界 ----------------


def test_password_72_byte_limit_rejected(client: TestClient, db_session: Session) -> None:
    seed_database(db_session)
    token = _login(client, "leader_01").json()["data"]["access_token"]

    # 80 个 ASCII 字符（强复杂度）超过 72 字节
    long_ascii = "Aa1!" + "x" * 76
    resp = client.post(
        "/api/v1/auth/change-password",
        headers=_auth_header(token),
        json={"old_password": DEFAULT_DEV_PASSWORD, "new_password": long_ascii, "confirm_password": long_ascii},
    )
    assert resp.status_code == 422
    assert resp.json()["code"] == 42200

    # 28 个字符但 UTF-8 78 字节（中文多字节）同样被拦截
    long_utf8 = "Aa1" + "汉" * 25
    assert len(long_utf8) <= 64 and len(long_utf8.encode("utf-8")) > 72
    resp2 = client.post(
        "/api/v1/auth/change-password",
        headers=_auth_header(token),
        json={"old_password": DEFAULT_DEV_PASSWORD, "new_password": long_utf8, "confirm_password": long_utf8},
    )
    assert resp2.status_code == 422
    assert resp2.json()["code"] == 42200

    # 旧密码仍然有效（未保存）
    assert _login(client, "leader_01", DEFAULT_DEV_PASSWORD).status_code == 200


# ---------------- 4.2.5 72h 临时密码与过期拒登 ----------------


def test_temp_password_generation_and_72h_expiry_login_guard(client: TestClient, db_session: Session) -> None:
    temp = generate_temp_password()
    password, expires_at = temp
    assert len(password) == 10
    assert any(ch.isupper() for ch in password)
    assert any(ch.islower() for ch in password)
    assert any(ch.isdigit() for ch in password)
    assert temp.password == password
    delta_hours = (expires_at - utcnow()).total_seconds() / 3600
    assert 71 <= delta_hours <= 73

    school, college, _ = _make_org(db_session, "temp")
    expired_user = SysUser(
        username="temp_expired",
        password_hash=hash_password(password),
        role=UserRole.COLLEGE.value,
        school_id=school.id,
        college_id=college.id,
        is_first_login=True,
        must_change_password=True,
        initial_password_expires_at=utcnow() - timedelta(minutes=1),
    )
    fresh_temp = generate_temp_password()
    fresh_user = SysUser(
        username="temp_fresh",
        password_hash=hash_password(fresh_temp.password),
        role=UserRole.COLLEGE.value,
        school_id=school.id,
        college_id=college.id,
        is_first_login=True,
        must_change_password=True,
        initial_password_expires_at=utcnow() + timedelta(hours=1),
    )
    db_session.add_all([expired_user, fresh_user])
    db_session.commit()

    resp = _login(client, "temp_expired", password)
    assert resp.status_code == 403
    assert resp.json()["code"] == 40300
    assert "临时密码已失效" in resp.json()["message"]
    assert "重新补发" in resp.json()["message"]

    resp_ok = _login(client, "temp_fresh", fresh_temp.password)
    assert resp_ok.status_code == 200
    assert resp_ok.json()["data"]["user"]["must_change_password"] is True
    assert resp_ok.json()["data"]["user"]["onboarding_required_type"] == "change_password"


# ---------------- 4.2.6 254 字节邮箱全模型放行与验证码哈希 ----------------


def test_254_byte_email_login_code_reset_and_verification_target_hash(client: TestClient, db_session: Session) -> None:
    seed_database(db_session)
    long_email = "a" * 242 + "@example.com"
    assert len(long_email) == 254
    enc, digest = encrypt_email(long_email)
    assert len(enc) <= 512  # VARCHAR(512) 完整容纳 Fernet 密文
    assert long_email not in enc

    user = db_session.scalar(select(SysUser).where(SysUser.username == "expert_01"))
    assert user is not None
    user.email_enc = enc
    user.email_hash = digest
    user.must_change_password = False
    db_session.commit()

    # 登录模型接受 254 字节邮箱并返回脱敏字段
    login_resp = _login(client, long_email, DEFAULT_DEV_PASSWORD)
    assert login_resp.status_code == 200
    user_data = login_resp.json()["data"]["user"]
    assert user_data["email_masked"] == mask_email(long_email)
    assert long_email not in json.dumps(user_data, ensure_ascii=False)

    # 发码模型接受 254 字节邮箱且 verification_codes.target 仅存 HMAC 哈希
    send_resp = client.post(
        "/api/v1/auth/forgot-password/send-code",
        json={"channel": "email", "target": long_email},
    )
    assert send_resp.status_code == 200
    assert send_resp.json()["data"]["sent"] is True

    vc = db_session.scalar(select(VerificationCode).order_by(VerificationCode.id.desc()))
    assert vc is not None
    assert vc.channel == "email"
    assert vc.target == hmac_index(long_email)
    assert len(vc.target) == 64
    assert "@" not in vc.target
    assert long_email not in vc.target

    # 重置模型接受 254 字节邮箱并成功重置
    reset_resp = client.post(
        "/api/v1/auth/forgot-password/reset",
        json={
            "channel": "email",
            "target": long_email,
            "code": "123456",
            "new_password": "EmailReset#2026",
            "confirm_password": "EmailReset#2026",
        },
    )
    assert reset_resp.status_code == 200
    assert reset_resp.json()["data"]["reset"] is True
    assert _login(client, long_email, "EmailReset#2026").status_code == 200


# ---------------- 4.2.7 id_card_hash 唯一约束 ----------------


def test_expert_profile_id_card_hash_unique_constraint(db_session: Session) -> None:
    school, college, _ = _make_org(db_session, "idc")
    u1 = SysUser(username="expert_a", password_hash=hash_password("Pass#12345"), role=UserRole.EXPERT.value)
    u2 = SysUser(username="expert_b", password_hash=hash_password("Pass#12345"), role=UserRole.EXPERT.value)
    db_session.add_all([u1, u2])
    db_session.flush()
    shared_hash = hmac_index("510104199001011234")
    db_session.add(ExpertProfile(user_id=u1.id, real_name="专家甲", id_card_hash=shared_hash))
    db_session.commit()
    db_session.add(ExpertProfile(user_id=u2.id, real_name="专家乙", id_card_hash=shared_hash))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()
    # NULL 允许并存互不冲突
    db_session.add(ExpertProfile(user_id=u2.id, real_name="专家乙", id_card_hash=None))
    db_session.commit()


# ---------------- 4.2.8 token_version 强制下线与重置边界 ----------------


def test_token_version_force_logout_and_reset_boundaries(client: TestClient, db_session: Session) -> None:
    seed_database(db_session)
    from app.modules.auth.service import force_logout_user, reset_user_temp_password

    cs_user = db_session.scalar(select(SysUser).where(SysUser.username == "cs_scu"))
    admin_user = db_session.scalar(select(SysUser).where(SysUser.username == "admin"))
    jwc_user = db_session.scalar(select(SysUser).where(SysUser.username == "jwc_scu"))
    assert cs_user and admin_user and jwc_user

    # 登录获取未过期 access/refresh
    cs_tokens = _login(client, "cs_scu").json()["data"]
    assert client.get("/api/v1/auth/me", headers=_auth_header(cs_tokens["access_token"])).status_code == 200

    admin_ctx = build_current_user(admin_user)
    jwc_ctx = build_current_user(jwc_user)

    # 禁止对自己执行强制下线
    with pytest.raises(AppError) as self_exc:
        force_logout_user(db_session, admin_ctx, admin_user.id)
    assert self_exc.value.code == 40000

    # 教务处可对本校学院账号强制下线：仅 token_version += 1，不改密码/档案
    original_hash = cs_user.password_hash
    original_must_change = cs_user.must_change_password
    res = force_logout_user(db_session, jwc_ctx, cs_user.id)
    assert res["token_version"] == 1
    db_session.refresh(cs_user)
    assert cs_user.password_hash == original_hash
    assert cs_user.must_change_password == original_must_change

    # 既有 access_token 与 refresh_token 立即 401
    old_me = client.get("/api/v1/auth/me", headers=_auth_header(cs_tokens["access_token"]))
    assert old_me.status_code == 401
    assert old_me.json()["code"] == 40100
    old_refresh = client.post("/api/v1/auth/refresh", json={"refresh_token": cs_tokens["refresh_token"]})
    assert old_refresh.status_code == 401
    assert old_refresh.json()["code"] == 40100

    # 原密码仍可重新登录
    assert _login(client, "cs_scu", DEFAULT_DEV_PASSWORD).status_code == 200

    # 重置/补发临时密码：不改已完善的 profile_completed
    reset_res = reset_user_temp_password(db_session, admin_ctx, jwc_user.id)
    assert len(reset_res["temp_password"]) == 10
    db_session.refresh(jwc_user)
    assert jwc_user.must_change_password is True
    assert jwc_user.school is not None and jwc_user.school.profile_completed is True
    assert jwc_user.token_version == 1

    # 跨校越权：教务处不能重置他校账号
    other_school = School(school_code="SC-OTHER", school_name="他校", city_code="510700", profile_completed=True)
    db_session.add(other_school)
    db_session.flush()
    other_college = College(school_id=other_school.id, college_code="OC1", college_name="他院")
    db_session.add(other_college)
    db_session.flush()
    other_user = SysUser(
        username="other_college",
        password_hash=hash_password(DEFAULT_DEV_PASSWORD),
        role=UserRole.COLLEGE.value,
        school_id=other_school.id,
        college_id=other_college.id,
        must_change_password=False,
    )
    db_session.add(other_user)
    db_session.commit()
    from app.core.exceptions import ForbiddenError

    with pytest.raises(ForbiddenError):
        force_logout_user(db_session, jwc_ctx, other_user.id)


# ---------------- 4.2.9 单槽版本化与多附件追加 ----------------


def test_single_slot_versioning_and_multi_attachment_isolation(tmp_path: Path, db_session: Session) -> None:
    school, college, user = _make_org(db_session, "files")
    thesis = _make_thesis(db_session, school, college, user, "FILE-1", status="DRAFT")
    storage = LocalFileStorage(root_dir=tmp_path / "uploads", max_size_bytes=5 * 1024 * 1024)

    main_v1_meta = storage.save("论文v1.pdf", _make_pdf("main v1"), "application/pdf", file_role="main_thesis")
    main_v1 = create_thesis_file_record(db_session, thesis=thesis, file_role="main_thesis", meta=main_v1_meta, uploaded_by=user.id)
    assert main_v1.version == 1 and main_v1.is_current is True

    # 首次上传整改稿只作用于整改槽，绝不失效原 main_thesis
    rect_meta = storage.save("整改论文.pdf", _make_pdf("rectification v1"), "application/pdf", file_role="rectification_thesis")
    rect_v1 = create_thesis_file_record(
        db_session, thesis=thesis, file_role="rectification_thesis", meta=rect_meta, uploaded_by=user.id
    )
    assert rect_v1.version == 1 and rect_v1.is_current is True
    db_session.refresh(main_v1)
    assert main_v1.is_current is True

    # 重传主文档生成 v2 并将 v1 置为历史失效保留
    main_v2_meta = storage.save("论文v2.pdf", _make_pdf("main v2"), "application/pdf", file_role="main_thesis")
    main_v2 = create_thesis_file_record(db_session, thesis=thesis, file_role="main_thesis", meta=main_v2_meta, uploaded_by=user.id)
    assert main_v2.version == 2 and main_v2.is_current is True
    db_session.refresh(main_v1)
    db_session.refresh(rect_v1)
    assert main_v1.is_current is False
    assert main_v1.replaced_by_id == main_v2.id
    assert rect_v1.is_current is True  # 整改稿独立槽位不受影响

    # 多文件追加角色：两份附件并存均保持 is_current = true
    att1_meta = storage.save("实验数据.pdf", _make_pdf("att1"), "application/pdf", file_role="attachment")
    att1 = create_thesis_file_record(db_session, thesis=thesis, file_role="attachment", meta=att1_meta, uploaded_by=user.id)
    att2_meta = storage.save(
        "代码.zip",
        _make_zip({"code.txt": b"print(1)"}),
        "application/zip",
        file_role="attachment",
        sensitive_keywords=["张三", "20220001"],
    )
    att2 = create_thesis_file_record(db_session, thesis=thesis, file_role="attachment", meta=att2_meta, uploaded_by=user.id)
    db_session.refresh(att1)
    assert att1.is_current is True and att2.is_current is True

    # 角色白名单：main_thesis 不允许 .docx
    with pytest.raises(BadRequestError) as ext_exc:
        storage.save("非法.docx", b"not-a-pdf", file_role="main_thesis")
    assert ext_exc.value.code == 40002


# ---------------- 4.2.10 PDF/.docx 元数据剥离与 ZIP 敏感词 ----------------


def test_pdf_docx_metadata_stripping_and_zip_sensitive_name_block(tmp_path: Path) -> None:
    storage = LocalFileStorage(root_dir=tmp_path / "uploads", max_size_bytes=5 * 1024 * 1024)

    pdf_with_meta = _make_pdf("正文内容", author="张三", title="秘密论文题目")
    before_meta = PdfReader(io.BytesIO(pdf_with_meta)).metadata
    assert before_meta and before_meta.get("/Author") == "张三"

    main_meta = storage.save("论文.pdf", pdf_with_meta, "application/pdf", file_role="main_thesis")
    with storage.open_stream(main_meta.object_key) as stream:
        stored_pdf = stream.read()
    after_meta = PdfReader(io.BytesIO(stored_pdf)).metadata
    assert after_meta is None or (
        not after_meta.get("/Author") and not after_meta.get("/Title") and not after_meta.get("/Creator")
    )
    assert "张三" not in (after_meta or {}).values()

    # 直接调用 strip_pdf_metadata 亦可剥离
    assert PdfReader(io.BytesIO(strip_pdf_metadata(pdf_with_meta))).metadata is None

    docx = _make_docx(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<dc:creator>张三</dc:creator><cp:lastModifiedBy>李四</cp:lastModifiedBy>"
        "<dc:title>秘密标题</dc:title><dc:subject>秘密学科</dc:subject></cp:coreProperties>"
    )
    docx_meta = storage.save("附件说明.docx", docx, file_role="attachment")
    with storage.open_stream(docx_meta.object_key) as stream:
        stored_docx = stream.read()
    with zipfile.ZipFile(io.BytesIO(stored_docx)) as zf:
        core_xml = zf.read("docProps/core.xml").decode("utf-8")
        assert "张三" not in core_xml and "李四" not in core_xml
        assert "秘密标题" not in core_xml and "秘密学科" not in core_xml
    # 直接调用 strip_docx_metadata 行为一致
    stripped = strip_docx_metadata(docx)
    with zipfile.ZipFile(io.BytesIO(stripped)) as zf:
        assert "张三" not in zf.read("docProps/core.xml").decode("utf-8")

    # .zip 附件条目名命中敏感词 -> 40002 拦截
    bad_zip = _make_zip({"张三_实验数据.csv": b"1,2,3", "readme.txt": b"ok"})
    with pytest.raises(BadRequestError) as zip_exc:
        storage.save(
            "附件.zip",
            bad_zip,
            "application/zip",
            file_role="attachment",
            sensitive_keywords=["张三", "20220001", "示例大学"],
        )
    assert zip_exc.value.code == 40002


# ---------------- 4.2.11 双盲流式 ZIP 剔除查重报告 ----------------


def test_blind_mode_zip_excludes_plagiarism_and_anonymizes_names(tmp_path: Path, db_session: Session) -> None:
    school, college, user = _make_org(db_session, "zip")
    thesis = _make_thesis(db_session, school, college, user, "ZIP-1", status="SAMPLED")
    storage = LocalFileStorage(root_dir=tmp_path / "uploads", max_size_bytes=5 * 1024 * 1024)

    main_pdf = _make_pdf("main blind content", author="张三", title="秘密题目")
    main_meta = storage.save("张三_毕业论文.pdf", main_pdf, "application/pdf", file_role="main_thesis")
    plagiarism_meta = storage.save(
        "张三_查重报告.pdf", _make_pdf("PLAGIARISM_REPORT_BODY"), "application/pdf", file_role="plagiarism_report"
    )
    att1_meta = storage.save("附件一.pdf", _make_pdf("attachment one"), "application/pdf", file_role="attachment")
    att2_meta = storage.save(
        "附件二.zip",
        _make_zip({"data.txt": b"data"}),
        "application/zip",
        file_role="attachment",
        sensitive_keywords=["张三"],
    )
    for meta, role in [
        (main_meta, "main_thesis"),
        (plagiarism_meta, "plagiarism_report"),
        (att1_meta, "attachment"),
        (att2_meta, "attachment"),
    ]:
        create_thesis_file_record(db_session, thesis=thesis, file_role=role, meta=meta, uploaded_by=user.id)

    entries = [
        ZipEntrySpec(object_key=main_meta.object_key, arcname="张三_毕业论文.pdf", file_role="main_thesis"),
        ZipEntrySpec(object_key=plagiarism_meta.object_key, arcname="张三_查重报告.pdf", file_role="plagiarism_report"),
        ZipEntrySpec(object_key=att1_meta.object_key, arcname="附件一.pdf", file_role="attachment"),
        ZipEntrySpec(object_key=att2_meta.object_key, arcname="附件二.zip", file_role="attachment"),
    ]

    # 非盲打包：全部 4 份文件
    full_stream = storage.build_thesis_zip_stream(entries, blind_mode=False, thesis_code="ZIP-1")
    with zipfile.ZipFile(full_stream) as zf:
        assert len(zf.namelist()) == 4
        assert any("查重报告" in name for name in zf.namelist())

    # 双盲打包：仅 3 份（剔除 plagiarism_report），全部匿名论文编号，主文档去掉元数据
    blind_stream = storage.build_thesis_zip_stream(entries, blind_mode=True, thesis_code="ANON2026")
    with zipfile.ZipFile(blind_stream) as zf:
        names = zf.namelist()
        assert len(names) == 3
        assert all(name.startswith("ANON2026") for name in names)
        assert not any("查重" in name or "plagiarism" in name.lower() for name in names)
        assert not any("张三" in name for name in names)
        assert sum(1 for name in names if "_attachment_" in name) == 2
        main_names = [name for name in names if "_main" in name]
        assert len(main_names) == 1
        blind_main_pdf = zf.read(main_names[0])
        assert b"PLAGIARISM_REPORT_BODY" not in blind_main_pdf
        assert PdfReader(io.BytesIO(blind_main_pdf)).metadata is None
        assert all(b"PLAGIARISM_REPORT_BODY" not in zf.read(name) for name in names)


# ---------------- 4.2.12 共享中文 PDF 报告 ----------------


def test_shared_chinese_pdf_report_generation() -> None:
    payload = EvaluationPdfPayload(
        thesis_code="SC202600001",
        title="基于深度学习的图像识别研究",
        school_name="四川示例大学",
        college_name="计算机学院",
        major="计算机科学与技术",
        student_name="张三",
        supervisor="李老师",
        graduation_year=2026,
        discipline_category="工学",
        round_no=1,
        avg_score=Decimal("60.00"),
        grade="C",
        grade_label="一般",
        is_passed=True,
        summary_comment="专家组认为论文达到本科毕业论文基本要求。",
        expert_opinions=[
            {
                "expert_alias": "专家1",
                "total_score": 60,
                "grade": "C",
                "grade_label": "一般",
                "is_passed": True,
                "veto_triggered": False,
                "veto_reason": None,
                "comment": "结构完整，论证基本充分。",
                "real_name": "王教授实名",
                "organization": "秘密单位",
            },
            {
                "expert_alias": "专家2",
                "total_score": 75,
                "grade": "B",
                "grade_label": "良好",
                "is_passed": True,
                "veto_triggered": False,
                "veto_reason": None,
                "comment": "创新性尚可。",
            },
        ],
    )
    pdf_bytes = generate_evaluation_pdf(payload)
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 1000
    reader = PdfReader(io.BytesIO(pdf_bytes))
    extracted = "\n".join((page.extract_text() or "") for page in reader.pages)
    assert "组长反馈总结" in extracted
    assert "专家组认为论文达到本科毕业论文基本要求" in extracted
    assert "专家1" in extracted and "专家2" in extracted
    assert "结构完整" in extracted and "创新性尚可" in extracted
    # 严禁泄露专家真实姓名/单位
    assert "王教授实名" not in extracted
    assert "王教授实名" not in pdf_bytes.decode("latin-1", errors="ignore")
    assert "秘密单位" not in extracted


# ---------------- 4.2.13 短信不可用拒绑与普通通知降级 ----------------


def test_sms_unavailable_rejects_bind_code_and_degrades_ordinary_notification(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_database(db_session)
    settings = get_settings()
    user = db_session.scalar(select(SysUser).where(SysUser.username == "expert_01"))
    assert user is not None
    original_phone_hash = user.phone_hash

    # 生产验证码通道 + 短信网关不可用：绑定新手机号验证码必须拒绝且不落无效验证码记录
    monkeypatch.setattr(settings, "verification_provider", "sms_smtp")
    monkeypatch.setattr(settings, "sms_provider", "none")
    target_phone = "13900009999"
    before_codes = len(list(db_session.scalars(select(VerificationCode))))
    with pytest.raises(ServiceUnavailableError) as exc:
        issue_verification_code(
            db_session, channel="sms", target=target_phone, purpose="bind_phone", user_id=user.id
        )
    assert exc.value.code == 50300
    assert len(list(db_session.scalars(select(VerificationCode)))) == before_codes
    with pytest.raises(ServiceUnavailableError) as exc2:
        send_verification_code("sms", target_phone, "654321", "bind_phone")
    assert exc2.value.code == 50300
    db_session.refresh(user)
    assert user.phone_hash == original_phone_hash

    # 普通业务通知短信不可用时：记录告警并自动降级为站内信 + SMTP 邮件双通道
    before_notifications = len(list(db_session.scalars(select(Notification))))
    notification = notify_user(
        db_session,
        user,
        "dispatch",
        "评审任务派发",
        "您有一条新的评审任务，请于截止时间前提交。",
        channels=("in_app", "email", "sms"),
    )
    assert notification.id is not None
    assert len(list(db_session.scalars(select(Notification)))) == before_notifications + 1
    delivery = json.loads(notification.channel_delivery_json)
    assert delivery["in_app"]["status"] == "created"
    assert delivery["sms"]["status"] == "degraded"
    assert "email" in delivery
    assert delivery["sms"].get("degraded_to") == "in_app+smtp_email"


# ---------------- 4.2.14 超时扫描、个人隔离核销与访问日志 ----------------


def test_overdue_scan_business_days_recalc_dedupe_and_notification_isolation(
    client: TestClient, db_session: Session
) -> None:
    seed_database(db_session)
    school = db_session.scalar(select(School).where(School.school_code == "SC10610"))
    jwc_user = db_session.scalar(select(SysUser).where(SysUser.username == "jwc_scu"))
    cs_user = db_session.scalar(select(SysUser).where(SysUser.username == "cs_scu"))
    assert school and jwc_user and cs_user
    college = db_session.scalar(select(College).where(College.school_id == school.id, College.college_code == "CS01"))
    assert college is not None

    # 2026-03-02 周一；2026-03-24 周二
    assert count_elapsed_business_days(date(2026, 3, 2), date(2026, 3, 24)) == 16
    assert count_elapsed_business_days(date(2026, 3, 3), date(2026, 3, 24)) == 15

    thesis_a = _make_thesis(db_session, school, college, cs_user, "OVERDUE-A", status="FAILED")
    thesis_b = _make_thesis(db_session, school, college, cs_user, "OVERDUE-B", status="FAILED")
    thesis_c = _make_thesis(db_session, school, college, cs_user, "OVERDUE-C", status="FAILED")
    db_session.add_all(
        [
            SchoolFeedback(
                thesis_id=thesis_a.id,
                leader_user_id=jwc_user.id,
                round_no=1,
                summary_comment="未通过",
                status_snapshot="FAILED",
                pushed_at=datetime(2026, 3, 3, 9, 0),
            ),
            SchoolFeedback(
                thesis_id=thesis_b.id,
                leader_user_id=jwc_user.id,
                round_no=1,
                summary_comment="未通过",
                status_snapshot="FAILED",
                pushed_at=datetime(2026, 3, 2, 9, 0),
            ),
            SchoolFeedback(
                thesis_id=thesis_c.id,
                leader_user_id=jwc_user.id,
                round_no=1,
                summary_comment="未通过",
                status_snapshot="FAILED",
                pushed_at=datetime(2026, 1, 5, 9, 0),
            ),
            RecheckRequest(
                thesis_id=thesis_c.id,
                school_id=school.id,
                applicant_user_id=jwc_user.id,
                reason="申请复审",
                status="rejected",
                decided_at=datetime(2026, 3, 23, 9, 0),
            ),
        ]
    )
    db_session.commit()

    scan_now = datetime(2026, 3, 24, 9, 0)
    triggered = scan_overdue_failed_theses(db_session, business_days=15, now=scan_now)
    assert triggered == [thesis_b.id]

    overdue_notifications = list(
        db_session.scalars(
            select(Notification).where(Notification.related_thesis_id == thesis_b.id)
        )
    )
    assert len(overdue_notifications) == 1
    assert overdue_notifications[0].recipient_user_id == jwc_user.id
    assert overdue_notifications[0].category == "overdue_failed"
    # 同一锚点日重复扫描不重复催办
    assert scan_overdue_failed_theses(db_session, business_days=15, now=scan_now) == []
    assert len(list(db_session.scalars(select(Notification).where(Notification.related_thesis_id == thesis_b.id)))) == 1
    # 论文 C 驳回重算为第 1 工作日、论文 A 仅满 15 工作日，均未催办
    assert list(db_session.scalars(select(Notification).where(Notification.related_thesis_id == thesis_a.id))) == []
    assert list(db_session.scalars(select(Notification).where(Notification.related_thesis_id == thesis_c.id))) == []

    # 个人隔离：给 cs_scu 也发一条通知
    notify_user(db_session, cs_user, "test_only", "仅学院可见通知", "内容", channels=("in_app",))
    cs_notification = db_session.scalar(
        select(Notification).where(Notification.recipient_user_id == cs_user.id).order_by(Notification.id.desc())
    )
    assert cs_notification is not None

    jwc_token = _login(client, "jwc_scu").json()["data"]["access_token"]
    cs_token = _login(client, "cs_scu").json()["data"]["access_token"]

    initial_unread = _unread_count(client, jwc_token)
    assert initial_unread >= 1

    # 通知列表仅返回本人
    list_resp = client.get("/api/v1/notifications?page=1&page_size=20", headers=_auth_header(jwc_token))
    assert list_resp.status_code == 200
    data = list_resp.json()["data"]
    assert data["total"] >= 1
    assert all(item["title"] != "仅学院可见通知" for item in data["items"])
    assert any(item["related_thesis_id"] == thesis_b.id for item in data["items"])

    # 尝试核销他人通知 -> 40300 且状态不变
    forbidden_resp = client.post(
        f"/api/v1/notifications/{cs_notification.id}/read", headers=_auth_header(jwc_token), json={}
    )
    assert forbidden_resp.status_code == 403
    assert forbidden_resp.json()["code"] == 40300
    db_session.refresh(cs_notification)
    assert cs_notification.is_read is False

    # 核销本人通知后未读计数递减
    own_notification = overdue_notifications[0]
    read_resp = client.post(
        f"/api/v1/notifications/{own_notification.id}/read", headers=_auth_header(jwc_token), json={}
    )
    assert read_resp.status_code == 200
    assert read_resp.json()["data"] == {"id": own_notification.id, "is_read": True}
    assert _unread_count(client, jwc_token) == initial_unread - 1

    # 一键已读仅影响本人
    read_all_resp = client.post("/api/v1/notifications/read-all", headers=_auth_header(jwc_token), json={})
    assert read_all_resp.status_code == 200
    assert read_all_resp.json()["data"]["marked_count"] == initial_unread - 1
    assert _unread_count(client, jwc_token) == 0
    assert _unread_count(client, cs_token) >= 1

    # 访问日志打点写入独立 access_logs，不污染 audit_logs
    audit_before = len(list(db_session.scalars(select(AuditLog))))
    ping_resp = client.post(
        "/api/v1/access/ping",
        headers=_auth_header(jwc_token),
        json={"event_type": "dashboard_open", "path": "/institute/dashboard"},
    )
    assert ping_resp.status_code == 200
    assert ping_resp.json()["data"] == {"recorded": True}
    access_logs = list(db_session.scalars(select(AccessLog).where(AccessLog.event_type == "dashboard_open")))
    assert len(access_logs) == 1
    assert access_logs[0].user_id == jwc_user.id
    assert access_logs[0].role == UserRole.ACADEMIC_AFFAIRS.value
    assert access_logs[0].event_type == "dashboard_open"
    assert len(access_logs[0].ip_hash) == 64
    assert len(list(db_session.scalars(select(AuditLog)))) == audit_before

    # meta/enums 扩展字典
    enums_resp = client.get("/api/v1/meta/enums")
    assert enums_resp.status_code == 200
    enums_data = enums_resp.json()["data"]
    assert len(enums_data["sichuan_cities"]) == 21
    assert len(enums_data["discipline_categories"]) >= 13
    assert len(enums_data["thesis_statuses"]) == 14
