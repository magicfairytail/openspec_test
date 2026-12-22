#!/usr/bin/env python3
"""G2.5 CI 校验：在真实 MySQL 8.0 上验证 foundation-amendment 0002 迁移与结构。

覆盖：
1. 0001 -> 0002 (head) 存量数据回填、21 表、列类型与唯一索引；
2. 0002 -> 0001 降级还原与再次 upgrade head 往返；
3. 存量重复邮箱/重复身份证哈希阻断升级时数据无损（记录 MySQL 非事务性 DDL 残留）；
4. 为 pytest 套件创建干净的 MySQL 测试库并授权。

由 `.github/workflows/sdd-governance.yml` 的 MySQL 8.0 作业调用。
"""

from __future__ import annotations

import os
import subprocess
import sys
import traceback
from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine, URL, make_url

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"

from app.core.security import (  # noqa: E402
    decrypt_sensitive,
    encrypt_email,
    hmac_index,
)
from app.db.base import Base  # noqa: E402
import app.models  # noqa: E402,F401

EXPECTED_TABLES = set(Base.metadata.tables.keys())


def _log(message: str) -> None:
    print(message, flush=True)


def _mask(url: str) -> str:
    try:
        return make_url(url).render_as_string(hide_password=True)
    except Exception:  # pragma: no cover - defensive
        return "<unparseable-url>"


def _run_alembic(db_url: str, *args: str) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "-x", f"url={db_url}", *args],
        cwd=str(BACKEND_DIR),
        capture_output=True,
        text=True,
        check=False,
    )
    _log(f"$ (cd backend && alembic {' '.join(args)}) [url={_mask(db_url)}] -> rc={proc.returncode}")
    if proc.stdout.strip():
        _log("  stdout: " + proc.stdout.strip().replace("\n", "\n  "))
    if proc.stderr.strip():
        _log("  stderr: " + proc.stderr.strip().replace("\n", "\n  "))
    return proc


def _ensure_db(root_url: URL, db_name: str, app_user: str, *, drop: bool) -> None:
    root_engine = create_engine(root_url.set(database="mysql"), pool_pre_ping=True)
    try:
        raw_conn = root_engine.raw_connection()
        try:
            cursor = raw_conn.cursor()
            if drop:
                cursor.execute(f"DROP DATABASE IF EXISTS `{db_name}`")
            cursor.execute(f"CREATE DATABASE `{db_name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
            cursor.execute(f"GRANT ALL PRIVILEGES ON `{db_name}`.* TO '{app_user}'@'%'")
            raw_conn.commit()
        finally:
            raw_conn.close()
    finally:
        root_engine.dispose()
    _log(f"[setup] MySQL database `{db_name}` ready (utf8mb4 / utf8mb4_unicode_ci), granted to {app_user}")


def _db_url(app_url: URL, db_name: str) -> str:
    return app_url.set(database=db_name).render_as_string(hide_password=False)


def _column_info(engine: Engine, db_name: str, table: str) -> dict[str, tuple[str, int | None, str]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT COLUMN_NAME, DATA_TYPE, CHARACTER_MAXIMUM_LENGTH, IS_NULLABLE "
                "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=:schema AND TABLE_NAME=:table"
            ),
            {"schema": db_name, "table": table},
        ).fetchall()
    return {str(r[0]): (str(r[1]), r[2], str(r[3])) for r in rows}


def _index_map(engine: Engine, db_name: str, table: str) -> dict[str, tuple[bool, tuple[str, ...]]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT INDEX_NAME, NON_UNIQUE, GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) "
                "FROM information_schema.STATISTICS WHERE TABLE_SCHEMA=:schema AND TABLE_NAME=:table "
                "GROUP BY INDEX_NAME, NON_UNIQUE"
            ),
            {"schema": db_name, "table": table},
        ).fetchall()
    return {
        str(r[0]): (int(r[1]) == 0, tuple(str(r[2]).split(",")))
        for r in rows
    }


def _alembic_version(engine: Engine) -> str | None:
    with engine.connect() as conn:
        return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()


def _seed_legacy_rows(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO schools (school_code, school_name, province, city_address, student_count, "
                "profile_completed, status, created_at, updated_at) VALUES "
                "('SC90001', '历史示例大学', '四川省', '成都市', 1000, 1, 1, '2026-01-01', '2026-01-01')"
            )
        )
        school_id = conn.execute(text("SELECT id FROM schools WHERE school_code='SC90001'")).scalar_one()
        conn.execute(
            text(
                "INSERT INTO sys_users (username, email, password_hash, role, school_id, real_name, "
                "is_first_login, status, failed_login_count, created_at, updated_at) VALUES "
                "('legacy_user', :email, 'legacy-hash', 'academic_affairs', :sid, '历史用户', 1, 1, 0, "
                "'2026-01-01', '2026-01-01')"
            ),
            {"email": "Legacy.User@Example.COM", "sid": school_id},
        )
        conn.execute(
            text(
                "INSERT INTO verification_codes (channel, target, purpose, code_hash, expires_at, used_at, "
                "created_at, updated_at) VALUES "
                "('email', 'Legacy.User@Example.COM', 'reset_pwd', 'codehash-1', '2026-01-01 00:05:00', NULL, "
                "'2026-01-01 00:00:00', '2026-01-01 00:00:00'), "
                "('sms', '13800001111', 'bind_phone', 'codehash-2', '2026-01-01 00:05:00', NULL, "
                "'2026-01-01 00:00:00', '2026-01-01 00:00:00')"
            )
        )


def _verify_main_round_trip(app_url: URL, root_url: URL, app_user: str, db_name: str) -> None:
    _log("== 1. 0001 -> 0002 (head) -> 0001 downgrade -> head upgrade on MySQL 8.0 ==")
    _ensure_db(root_url, db_name, app_user, drop=True)
    url = _db_url(app_url, db_name)

    p = _run_alembic(url, "upgrade", "0001_initial_schema")
    assert p.returncode == 0, "0001 upgrade failed"

    engine = create_engine(url)
    try:
        _seed_legacy_rows(engine)

        p_up = _run_alembic(url, "upgrade", "head")
        assert p_up.returncode == 0, "0002 upgrade failed"

        with engine.connect() as conn:
            charset, collation = conn.execute(text("SELECT @@character_set_server, @@collation_server")).one()
            table_collation = conn.execute(
                text(
                    "SELECT TABLE_COLLATION FROM information_schema.TABLES "
                    "WHERE TABLE_SCHEMA=:schema AND TABLE_NAME='sys_users'"
                ),
                {"schema": db_name},
            ).scalar_one()
        assert str(charset) == "utf8mb4", f"server charset must be utf8mb4, got {charset}"
        assert str(table_collation) == "utf8mb4_unicode_ci", f"table collation mismatch: {table_collation}"
        _log(f"[pass] MySQL server charset={charset}, collation={collation}; sys_users collation={table_collation}")

        inspector = inspect(engine)
        actual_tables = set(inspector.get_table_names()) - {"alembic_version"}
        assert actual_tables == EXPECTED_TABLES, (
            f"table mismatch: missing={EXPECTED_TABLES - actual_tables}, "
            f"unexpected={actual_tables - EXPECTED_TABLES}"
        )
        _log(f"[pass] 21 tables present: {sorted(actual_tables)}")

        user_cols = _column_info(engine, db_name, "sys_users")
        assert "email" not in user_cols, "legacy email column should be removed after 0002"
        assert user_cols["email_enc"][0] == "varchar" and user_cols["email_enc"][1] == 512, user_cols["email_enc"]
        assert user_cols["email_hash"][1] == 64, user_cols["email_hash"]
        assert "must_change_password" in user_cols and "token_version" in user_cols
        _log(f"[pass] sys_users.email_enc is {user_cols['email_enc'][0]}({user_cols['email_enc'][1]}), email column dropped")

        long_email = "a" * 242 + "@example.com"
        long_enc, _ = encrypt_email(long_email)
        assert len(long_enc) <= 512, f"254-byte email ciphertext length {len(long_enc)} > 512"
        _log(f"[pass] 254-byte email Fernet ciphertext length = {len(long_enc)} <= 512")

        with engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT email_enc, email_hash, must_change_password, token_version "
                    "FROM sys_users WHERE username='legacy_user'"
                )
            ).one()
            assert decrypt_sensitive(row[0]) == "Legacy.User@Example.COM"
            assert row[1] == hmac_index("Legacy.User@Example.COM")
            assert int(row[2]) == 1 and int(row[3]) == 0
            codes = conn.execute(
                text("SELECT channel, target FROM verification_codes ORDER BY id")
            ).fetchall()
            assert codes[0][0] == "email" and codes[0][1] == hmac_index("legacy.user@example.com")
            assert "@" not in str(codes[0][1])
            assert codes[1][0] == "sms" and codes[1][1] == "13800001111"
            assert _alembic_version(engine) == "0002_foundation_amendment"
        _log("[pass] legacy email backfilled (lossless), must_change_password synced, legacy verification target hashed/downgrade-safe")

        sys_user_idx = _index_map(engine, db_name, "sys_users")
        assert sys_user_idx.get("uq_sys_users_email_hash") == (True, ("email_hash",)), sys_user_idx
        assert "uq_sys_users_email" not in sys_user_idx, sys_user_idx
        expert_idx = _index_map(engine, db_name, "expert_profiles")
        assert expert_idx.get("uq_expert_profiles_id_card_hash") == (True, ("id_card_hash",)), expert_idx
        feedback_idx = _index_map(engine, db_name, "school_feedbacks")
        assert feedback_idx.get("uq_school_feedbacks_thesis_round") == (True, ("thesis_id", "round_no")), feedback_idx
        item_idx = _index_map(engine, db_name, "sampling_batch_items")
        assert item_idx.get("uq_sampling_batch_items_batch_thesis") == (True, ("batch_id", "thesis_id")), item_idx
        assignment_idx = _index_map(engine, db_name, "review_assignments")
        assert assignment_idx.get("ix_review_assignments_thesis_expert_round") == (
            False,
            ("thesis_id", "expert_user_id", "round_no"),
        ), assignment_idx
        assert not any(
            unique and cols == ("thesis_id", "expert_user_id", "round_no")
            for unique, cols in assignment_idx.values()
        ), f"old unique assignment constraint still exists: {assignment_idx}"
        audit_idx = _index_map(engine, db_name, "audit_logs")
        assert audit_idx.get("ix_audit_logs_created_at") == (False, ("created_at",)), audit_idx
        _log("[pass] unique indexes verified: sys_users.email_hash, expert_profiles.id_card_hash, "
             "school_feedbacks(thesis_id,round_no), sampling_batch_items(batch_id,thesis_id); "
             "review_assignments old unique dropped -> non-unique index; audit_logs created_at index")

        p_down = _run_alembic(url, "downgrade", "0001_initial_schema")
        assert p_down.returncode == 0, "0002 -> 0001 downgrade failed"
        down_tables = set(inspect(engine).get_table_names()) - {"alembic_version"}
        assert "notifications" not in down_tables and "access_logs" not in down_tables
        assert "sampling_batch_items" not in down_tables
        user_cols_down = _column_info(engine, db_name, "sys_users")
        assert "email" in user_cols_down and "email_enc" not in user_cols_down
        with engine.connect() as conn:
            restored = conn.execute(
                text("SELECT email, is_first_login FROM sys_users WHERE username='legacy_user'")
            ).one()
            assert restored[0] == "Legacy.User@Example.COM"
            assert int(restored[1]) == 1
            assert _alembic_version(engine) == "0001_initial_schema"
        sys_user_idx_down = _index_map(engine, db_name, "sys_users")
        assert sys_user_idx_down.get("uq_sys_users_email") == (True, ("email",)), sys_user_idx_down
        assignment_idx_down = _index_map(engine, db_name, "review_assignments")
        assert assignment_idx_down.get("uq_review_assign_thesis_expert_round") == (
            True,
            ("thesis_id", "expert_user_id", "round_no"),
        ), assignment_idx_down
        _log("[pass] downgrade 0002 -> 0001 restored plaintext email, old unique constraints and dropped new tables")

        p_reup = _run_alembic(url, "upgrade", "head")
        assert p_reup.returncode == 0, "re-upgrade after downgrade failed"
        assert _alembic_version(engine) == "0002_foundation_amendment"
        _log("[pass] 0001 -> 0002 -> 0001 -> 0002 round-trip passed")
    finally:
        engine.dispose()


def _verify_duplicate_email(app_url: URL, root_url: URL, app_user: str, db_name: str) -> None:
    _log("== 2. duplicate legacy email aborts 0002 upgrade (data preservation / half-schema observation) ==")
    _ensure_db(root_url, db_name, app_user, drop=True)
    url = _db_url(app_url, db_name)
    p = _run_alembic(url, "upgrade", "0001_initial_schema")
    assert p.returncode == 0, "0001 upgrade failed"

    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO schools (school_code, school_name, province, city_address, student_count, "
                    "profile_completed, status, created_at, updated_at) VALUES "
                    "('SC90002', '重复邮箱大学', '四川省', '成都市', 1000, 1, 1, '2026-01-01', '2026-01-01')"
                )
            )
            school_id = conn.execute(text("SELECT id FROM schools WHERE school_code='SC90002'")).scalar_one()
            # MySQL 0001 的 uq_sys_users_email 在 utf8mb4_unicode_ci 下大小写不敏感，
            # 用前导空格构造两个可共存但 strip+lower 后 HMAC 相同的存量邮箱，触发 0002 重复校验。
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

        p_fail = _run_alembic(url, "upgrade", "head")
        assert p_fail.returncode != 0, "duplicate legacy email should abort 0002 upgrade"
        output = p_fail.stdout + p_fail.stderr
        assert "重复" in output or "email_hash" in output, output

        cols = _column_info(engine, db_name, "sys_users")
        assert "email" in cols, "legacy email column must NOT be dropped when upgrade aborts"
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT username, email FROM sys_users ORDER BY username")
            ).fetchall()
            assert [tuple(r) for r in rows] == [
                ("dup_1", "dup@example.com"),
                ("dup_2", " dup@example.com"),
            ]
            version = _alembic_version(engine)
        assert version == "0001_initial_schema", version
        leftover = sorted(
            set(cols)
            & {"email_enc", "email_hash", "must_change_password", "initial_password_expires_at", "token_version"}
        )
        _log(
            f"[observed] duplicate email aborted cleanly with data preserved; "
            f"alembic_version={version}; MySQL non-transactional DDL leftover sys_users additions={leftover}"
        )

        # 记录半成品 schema 行为：修复重复数据后直接重试 upgrade 的实测结果（MySQL DDL 自动提交，列已残留）
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM sys_users WHERE username='dup_2'"))
        p_retry = _run_alembic(url, "upgrade", "head")
        if p_retry.returncode == 0:
            _log("[observed] retry after fixing duplicate email succeeded")
        else:
            tail = (p_retry.stderr or p_retry.stdout).strip().splitlines()
            _log(
                "[observed] retry after fixing duplicate email failed on MySQL non-transactional half-schema: "
                + (tail[-1] if tail else "unknown error")
            )
    finally:
        engine.dispose()


def _verify_duplicate_id_card(app_url: URL, root_url: URL, app_user: str, db_name: str) -> None:
    _log("== 3. duplicate legacy id_card_hash aborts 0002 upgrade (data preservation / half-schema observation) ==")
    _ensure_db(root_url, db_name, app_user, drop=True)
    url = _db_url(app_url, db_name)
    p = _run_alembic(url, "upgrade", "0001_initial_schema")
    assert p.returncode == 0, "0001 upgrade failed"

    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO schools (school_code, school_name, province, city_address, student_count, "
                    "profile_completed, status, created_at, updated_at) VALUES "
                    "('SC90003', '重复证件大学', '四川省', '成都市', 1000, 1, 1, '2026-01-01', '2026-01-01')"
                )
            )
            school_id = conn.execute(text("SELECT id FROM schools WHERE school_code='SC90003'")).scalar_one()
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

        p_fail = _run_alembic(url, "upgrade", "head")
        assert p_fail.returncode != 0, "duplicate legacy id_card_hash should abort 0002 upgrade"
        output = p_fail.stdout + p_fail.stderr
        assert "身份证" in output or "id_card_hash" in output, output

        user_cols = _column_info(engine, db_name, "sys_users")
        with engine.connect() as conn:
            if "email" in user_cols:
                user_rows = conn.execute(text("SELECT username, email FROM sys_users ORDER BY username")).fetchall()
                assert [tuple(r) for r in user_rows] == [
                    ("idc_1", "idc_1@example.com"),
                    ("idc_2", "idc_2@example.com"),
                ]
            else:
                # MySQL DDL 非事务性：0002 在重复身份证校验前已执行 sys_users 邮箱回填并删旧 email 列
                enc_rows = conn.execute(
                    text("SELECT username, email_enc FROM sys_users ORDER BY username")
                ).fetchall()
                assert [(str(r[0]), decrypt_sensitive(r[1])) for r in enc_rows] == [
                    ("idc_1", "idc_1@example.com"),
                    ("idc_2", "idc_2@example.com"),
                ]
            profiles = conn.execute(text("SELECT COUNT(*) FROM expert_profiles")).scalar_one()
            assert int(profiles) == 2
            version = _alembic_version(engine)
        assert version == "0001_initial_schema", version
        school_cols = _column_info(engine, db_name, "schools")
        expert_cols = _column_info(engine, db_name, "expert_profiles")
        _log(
            f"[observed] duplicate id_card_hash aborted with user data preserved; alembic_version={version}; "
            f"MySQL non-transactional DDL leftovers: schools.city_code={'city_code' in school_cols}, "
            f"sys_users.legacy_email_dropped={'email' not in user_cols}, "
            f"sys_users.email_enc={'email_enc' in user_cols}, expert_profiles.is_external={'is_external' in expert_cols}"
        )
    finally:
        engine.dispose()


def main() -> int:
    root_url = make_url(
        os.environ.get("MYSQL_ROOT_URL", "mysql+pymysql://root:root_ci_password@127.0.0.1:3306/")
    )
    app_url = make_url(
        os.environ.get(
            "MYSQL_APP_URL",
            "mysql+pymysql://thesis_app:thesis_ci_password@127.0.0.1:3306/thesis_spotcheck_ci?charset=utf8mb4",
        )
    )
    app_user = app_url.username or "thesis_app"
    base_db = app_url.database or "thesis_spotcheck_ci"
    test_db = os.environ.get("MYSQL_TEST_DB", "thesis_spotcheck_test")

    _log(f"Expected 21 tables: {len(EXPECTED_TABLES)}")
    assert len(EXPECTED_TABLES) == 21, f"expected 21 tables, got {len(EXPECTED_TABLES)}"

    errors: list[str] = []
    checks = [
        ("main_round_trip", lambda: _verify_main_round_trip(app_url, root_url, app_user, base_db)),
        ("duplicate_email", lambda: _verify_duplicate_email(app_url, root_url, app_user, f"{base_db}_dup_email")),
        (
            "duplicate_id_card",
            lambda: _verify_duplicate_id_card(app_url, root_url, app_user, f"{base_db}_dup_idcard"),
        ),
    ]
    for name, fn in checks:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            _log(f"[FAILED] {name}: {exc}")
            _log(traceback.format_exc())
            errors.append(f"{name}: {exc}")

    try:
        _ensure_db(root_url, test_db, app_user, drop=True)
    except Exception as exc:  # noqa: BLE001
        _log(f"[FAILED] provision_test_db: {exc}")
        _log(traceback.format_exc())
        errors.append(f"provision_test_db: {exc}")

    if errors:
        _log("MYSQL 8.0 MIGRATION CHECKS FAILED:")
        for item in errors:
            _log(f"  - {item}")
        return 1
    _log("ALL MYSQL 8.0 MIGRATION CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
