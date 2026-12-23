#!/usr/bin/env python3
"""G2.5 CI 校验：在真实 MySQL 8.0 上验证 foundation-amendment 0002 迁移与结构。

覆盖：
1. 0001 -> 0002 (head) 存量数据回填、21 表、列类型、唯一索引与外键集合一致性；
2. 0002 -> 0001 降级还原与再次 upgrade head 往返；
3. 存量重复邮箱/重复身份证哈希阻断升级时数据无损、结构零残留，修复数据后重试必须成功；
4. 为 pytest 套件创建干净的 MySQL 测试库并授权。

安全保护（fail-closed，先于任何 DDL/DROP 校验）：
- MYSQL_ROOT_URL / MYSQL_APP_URL / MYSQL_TEST_DB 必须显式提供，不回退默认 root 凭据；
- 连接 host 仅允许 loopback（127.0.0.1 / localhost / ::1）；
- 目标库名仅允许 CI 临时库（thesis_spotcheck_ci* 前缀或 *_test 后缀），拒绝业务库/系统库名；
- `--check-test-database-url` 供工作流在 pytest 前校验 TEST_DATABASE_URL。

由 `.github/workflows/sdd-governance.yml` 的 MySQL 8.0 作业调用。
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import traceback
from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL, Engine, make_url

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import app.models  # noqa: F401
from app.core.security import (
    decrypt_sensitive,
    encrypt_email,
    hmac_index,
)
from app.db.base import Base

EXPECTED_TABLES = set(Base.metadata.tables.keys())

# ---------------------------------------------------------------------------
# 目标数据库 / 凭据 fail-closed 保护
# ---------------------------------------------------------------------------
# 仅允许 CI 临时库：白名单前缀（CI 基础库及其派生库）或 _test 后缀（pytest 专用库）。
CI_DB_ALLOWED_PREFIXES = ("thesis_spotcheck_ci",)
CI_DB_SAFE_SUFFIXES = ("_test",)
# 明确拒绝任何业务库 / MySQL 系统库名，即使其被配置进环境变量。
ALWAYS_FORBIDDEN_DBS = frozenset(
    {"thesis_spotcheck", "mysql", "information_schema", "performance_schema", "sys"}
)
# 拒绝含生产/发布语义的库名片段，避免误把生产库命名为白名单前缀。
FORBIDDEN_DB_TOKENS = frozenset({"prod", "production", "staging", "release", "master"})
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
DB_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
DB_USER_RE = re.compile(r"^[A-Za-z0-9_]{1,32}$")

EMAIL_NEW_COLUMNS = frozenset(
    {"email_enc", "email_hash", "must_change_password", "initial_password_expires_at", "token_version"}
)


class UnsafeDatabaseTargetError(RuntimeError):
    """目标数据库或凭据配置未通过 fail-closed 保护校验，必须在任何 DDL/DROP 之前终止。"""


def _validate_db_name(db_name: str) -> str:
    if not isinstance(db_name, str) or not DB_NAME_RE.fullmatch(db_name):
        raise UnsafeDatabaseTargetError(
            f"refusing unsafe database name {db_name!r}: must match {DB_NAME_RE.pattern}"
        )
    if db_name in ALWAYS_FORBIDDEN_DBS:
        raise UnsafeDatabaseTargetError(f"refusing protected/business database name {db_name!r}")
    risky_tokens = sorted(set(db_name.split("_")) & FORBIDDEN_DB_TOKENS)
    if risky_tokens:
        raise UnsafeDatabaseTargetError(
            f"refusing database name {db_name!r}: contains forbidden token(s) {risky_tokens}"
        )
    is_ci_prefix = any(
        db_name == prefix or db_name.startswith(prefix + "_") for prefix in CI_DB_ALLOWED_PREFIXES
    )
    is_safe_suffix = any(
        db_name.endswith(suffix) and len(db_name) > len(suffix) for suffix in CI_DB_SAFE_SUFFIXES
    )
    if not (is_ci_prefix or is_safe_suffix):
        raise UnsafeDatabaseTargetError(
            f"refusing database name {db_name!r}: only CI temp databases allowed "
            f"(prefix in {CI_DB_ALLOWED_PREFIXES} or suffix in {CI_DB_SAFE_SUFFIXES})"
        )
    return db_name


def _validate_loopback_host(url: URL, env_name: str) -> None:
    host = (url.host or "").strip().lower()
    if host not in LOOPBACK_HOSTS:
        raise UnsafeDatabaseTargetError(
            f"{env_name} host {host!r} is not allowed; only CI loopback hosts "
            f"{sorted(LOOPBACK_HOSTS)} are permitted"
        )


def _parse_required_url(env_name: str) -> URL:
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        raise UnsafeDatabaseTargetError(
            f"{env_name} is required; refusing to fall back to default/root credentials"
        )
    try:
        url = make_url(raw)
    except Exception as exc:  # noqa: BLE001 - normalize parser failure
        raise UnsafeDatabaseTargetError(f"{env_name} is not a valid database URL: {exc}") from exc
    if url.get_backend_name() != "mysql":
        raise UnsafeDatabaseTargetError(
            f"{env_name} must use the mysql backend, got {url.get_backend_name()!r}"
        )
    _validate_loopback_host(url, env_name)
    if not url.username:
        raise UnsafeDatabaseTargetError(f"{env_name} must include an explicit username")
    if not url.password:
        raise UnsafeDatabaseTargetError(
            f"{env_name} must include an explicit non-empty password (no default credentials)"
        )
    return url


def _validate_app_user(app_user: str) -> str:
    if not isinstance(app_user, str) or not DB_USER_RE.fullmatch(app_user):
        raise UnsafeDatabaseTargetError(f"refusing unsafe MySQL app user {app_user!r}")
    if app_user.lower() == "root":
        raise UnsafeDatabaseTargetError("refusing to use MySQL root as the application user")
    return app_user


def _load_config() -> tuple[URL, URL, str, str, str]:
    """在任何数据库操作之前校验全部必需环境变量与目标库名。"""
    root_url = _parse_required_url("MYSQL_ROOT_URL")
    app_url = _parse_required_url("MYSQL_APP_URL")
    app_user = _validate_app_user(app_url.username or "")
    base_db_raw = (app_url.database or "").strip()
    if not base_db_raw:
        raise UnsafeDatabaseTargetError("MYSQL_APP_URL must include an explicit CI database name")
    base_db = _validate_db_name(base_db_raw)
    test_db_raw = os.environ.get("MYSQL_TEST_DB", "").strip()
    if not test_db_raw:
        raise UnsafeDatabaseTargetError("MYSQL_TEST_DB is required and must name a CI test database")
    test_db = _validate_db_name(test_db_raw)
    if test_db == base_db:
        raise UnsafeDatabaseTargetError("MYSQL_TEST_DB must differ from MYSQL_APP_URL database")
    for derived in (f"{base_db}_dup_email", f"{base_db}_dup_idcard"):
        _validate_db_name(derived)
    return root_url, app_url, app_user, base_db, test_db


def validate_test_database_url() -> URL:
    """校验 pytest 使用的 TEST_DATABASE_URL 必须指向 loopback 上的 CI 测试库。"""
    url = _parse_required_url("TEST_DATABASE_URL")
    db_name = (url.database or "").strip()
    if not db_name:
        raise UnsafeDatabaseTargetError("TEST_DATABASE_URL must include an explicit test database name")
    _validate_db_name(db_name)
    return url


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
    # fail-closed：任何 DDL（尤其 DROP DATABASE）前重新校验库名、主机、凭据与授权用户。
    _validate_loopback_host(root_url, "MYSQL_ROOT_URL")
    if not root_url.username or not root_url.password:
        raise UnsafeDatabaseTargetError("MYSQL_ROOT_URL must include explicit username and password")
    _validate_db_name(db_name)
    _validate_app_user(app_user)
    if drop:
        _log(f"[guard] drop allowed only for CI temp database `{db_name}` on loopback host")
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


def _fk_signature(
    table: str, fk: dict[str, object]
) -> tuple[str, tuple[str, ...], str, tuple[str, ...]]:
    return (
        table,
        tuple(str(c) for c in fk.get("constrained_columns", ())),  # type: ignore[union-attr]
        str(fk.get("referred_table")),
        tuple(str(c) for c in fk.get("referred_columns", ())),  # type: ignore[union-attr]
    )


def _expected_foreign_key_signatures() -> set[tuple[str, tuple[str, ...], str, tuple[str, ...]]]:
    expected: set[tuple[str, tuple[str, ...], str, tuple[str, ...]]] = set()
    for table in Base.metadata.sorted_tables:
        for fkc in table.foreign_key_constraints:
            expected.add(
                (
                    table.name,
                    tuple(element.parent.name for element in fkc.elements),
                    fkc.referred_table.name,
                    tuple(element.column.name for element in fkc.elements),
                )
            )
    return expected


def _actual_foreign_key_signatures(
    engine: Engine,
) -> set[tuple[str, tuple[str, ...], str, tuple[str, ...]]]:
    inspector = inspect(engine)
    tables = sorted(set(inspector.get_table_names()) - {"alembic_version"})
    actual: set[tuple[str, tuple[str, ...], str, tuple[str, ...]]] = set()
    for table in tables:
        for fk in inspector.get_foreign_keys(table):
            actual.add(_fk_signature(table, fk))
    return actual


def _verify_foreign_keys(engine: Engine, label: str) -> None:
    """断言数据库实际外键集合与 SQLAlchemy 模型 Base.metadata 完全一致。"""
    expected = _expected_foreign_key_signatures()
    actual = _actual_foreign_key_signatures(engine)
    missing = sorted(expected - actual)
    unexpected = sorted(actual - expected)
    assert not missing and not unexpected, (
        f"{label}: foreign key mismatch vs Base.metadata: expected={len(expected)} actual={len(actual)} "
        f"missing={missing} unexpected={unexpected}"
    )
    _log(f"[pass] {label}: {len(actual)} foreign keys match Base.metadata exactly")


def _schema_snapshot(engine: Engine, db_name: str) -> dict[str, dict[str, object]]:
    """捕获除 alembic_version 外的完整结构快照，用于断言迁移失败后无结构残留。"""
    inspector = inspect(engine)
    tables = sorted(set(inspector.get_table_names()) - {"alembic_version"})
    snapshot: dict[str, dict[str, object]] = {}
    for table in tables:
        columns = tuple(
            (str(col["name"]), str(col["type"]), bool(col["nullable"]))
            for col in inspector.get_columns(table)
        )
        fks = tuple(sorted(_fk_signature(table, fk) for fk in inspector.get_foreign_keys(table)))
        snapshot[table] = {
            "columns": columns,
            "indexes": _index_map(engine, db_name, table),
            "foreign_keys": fks,
        }
    return snapshot


def _schema_diff(
    before: dict[str, dict[str, object]], after: dict[str, dict[str, object]]
) -> str:
    diffs: list[str] = []
    for table in sorted(set(before) | set(after)):
        if before.get(table) != after.get(table):
            diffs.append(f"{table}: before={before.get(table)!r} after={after.get(table)!r}")
    return "; ".join(diffs) or "unknown difference"


def _ensure_schema_unchanged(
    engine: Engine, db_name: str, before: dict[str, dict[str, object]], label: str
) -> None:
    after = _schema_snapshot(engine, db_name)
    assert after == before, (
        f"{label}: migration failure left unexpected schema residuals: {_schema_diff(before, after)}"
    )


def _tail(proc: subprocess.CompletedProcess[str]) -> str:
    text_out = (proc.stderr or proc.stdout or "").strip()
    lines = text_out.splitlines()
    return lines[-1] if lines else f"rc={proc.returncode}"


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
        _verify_foreign_keys(engine, "main head schema")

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
        _verify_foreign_keys(engine, "post round-trip head schema")
        _log("[pass] 0001 -> 0002 -> 0001 -> 0002 round-trip passed")
    finally:
        engine.dispose()


def _verify_duplicate_email(app_url: URL, root_url: URL, app_user: str, db_name: str) -> None:
    _log("== 2. duplicate legacy email aborts 0002 upgrade cleanly and retry succeeds ==")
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
        schema_before = _schema_snapshot(engine, db_name)

        p_fail = _run_alembic(url, "upgrade", "head")
        assert p_fail.returncode != 0, "duplicate legacy email should abort 0002 upgrade"
        output = p_fail.stdout + p_fail.stderr
        assert "重复" in output or "email_hash" in output, output

        # fail-closed：失败后必须与 0001 结构完全一致，任何残留列/表/索引/FK 都判定失败。
        _ensure_schema_unchanged(engine, db_name, schema_before, "duplicate_email abort")
        cols = _column_info(engine, db_name, "sys_users")
        assert "email" in cols, "legacy email column must NOT be dropped when upgrade aborts"
        unexpected_cols = sorted(set(cols) & EMAIL_NEW_COLUMNS)
        assert not unexpected_cols, f"unexpected sys_users residual columns: {unexpected_cols}"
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
        _log(
            "[pass] duplicate email aborted before any DDL: data preserved, alembic_version=0001, "
            "schema identical to 0001 (no residuals)"
        )

        # fail-closed：修复重复数据后重试 upgrade 必须成功，否则抛出并计入 errors 非零退出。
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM sys_users WHERE username='dup_2'"))
        p_retry = _run_alembic(url, "upgrade", "head")
        assert p_retry.returncode == 0, (
            f"retry after fixing duplicate email must succeed, got rc={p_retry.returncode}: "
            f"{_tail(p_retry)}"
        )
        assert _alembic_version(engine) == "0002_foundation_amendment", _alembic_version(engine)
        retry_tables = set(inspect(engine).get_table_names()) - {"alembic_version"}
        assert retry_tables == EXPECTED_TABLES, (
            f"retry table mismatch: missing={EXPECTED_TABLES - retry_tables}, "
            f"unexpected={retry_tables - EXPECTED_TABLES}"
        )
        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT username, email_enc FROM sys_users WHERE username='dup_1'")
            ).one()
            assert decrypt_sensitive(row[1]) == "dup@example.com", row
        _verify_foreign_keys(engine, "duplicate_email retry head schema")
        _log(
            "[pass] retry after fixing duplicate email succeeded: 21 tables, email backfilled, "
            "foreign keys match Base.metadata"
        )
    finally:
        engine.dispose()


def _verify_duplicate_id_card(app_url: URL, root_url: URL, app_user: str, db_name: str) -> None:
    _log("== 3. duplicate legacy id_card_hash aborts 0002 upgrade cleanly and retry succeeds ==")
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
                    int(
                        conn.execute(
                            text("SELECT id FROM sys_users WHERE username=:u"), {"u": username}
                        ).scalar_one()
                    )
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
        schema_before = _schema_snapshot(engine, db_name)

        p_fail = _run_alembic(url, "upgrade", "head")
        assert p_fail.returncode != 0, "duplicate legacy id_card_hash should abort 0002 upgrade"
        output = p_fail.stdout + p_fail.stderr
        assert "身份证" in output or "id_card_hash" in output, output

        # fail-closed：失败后必须与 0001 结构完全一致，不允许「半成品 schema」残留。
        _ensure_schema_unchanged(engine, db_name, schema_before, "duplicate_id_card abort")
        user_cols = _column_info(engine, db_name, "sys_users")
        assert "email" in user_cols, "legacy email column must NOT be dropped when upgrade aborts"
        unexpected_user_cols = sorted(set(user_cols) & EMAIL_NEW_COLUMNS)
        assert not unexpected_user_cols, f"unexpected sys_users residual columns: {unexpected_user_cols}"
        school_cols = _column_info(engine, db_name, "schools")
        assert "city_code" not in school_cols, "schools.city_code residual after aborted upgrade"
        expert_cols = _column_info(engine, db_name, "expert_profiles")
        assert "is_external" not in expert_cols, "expert_profiles.is_external residual after aborted upgrade"
        with engine.connect() as conn:
            user_rows = conn.execute(
                text("SELECT username, email FROM sys_users ORDER BY username")
            ).fetchall()
            assert [tuple(r) for r in user_rows] == [
                ("idc_1", "idc_1@example.com"),
                ("idc_2", "idc_2@example.com"),
            ]
            profiles = conn.execute(text("SELECT COUNT(*) FROM expert_profiles")).scalar_one()
            assert int(profiles) == 2
            version = _alembic_version(engine)
        assert version == "0001_initial_schema", version
        _log(
            "[pass] duplicate id_card_hash aborted before any DDL: data preserved, alembic_version=0001, "
            "schema identical to 0001 (no residuals)"
        )

        # fail-closed：修复重复身份证数据后重试 upgrade 必须成功，否则抛出并计入 errors 非零退出。
        with engine.begin() as conn:
            conn.execute(
                text(
                    "DELETE FROM expert_profiles WHERE user_id = "
                    "(SELECT id FROM sys_users WHERE username='idc_2')"
                )
            )
        p_retry = _run_alembic(url, "upgrade", "head")
        assert p_retry.returncode == 0, (
            f"retry after fixing duplicate id_card_hash must succeed, got rc={p_retry.returncode}: "
            f"{_tail(p_retry)}"
        )
        assert _alembic_version(engine) == "0002_foundation_amendment", _alembic_version(engine)
        retry_tables = set(inspect(engine).get_table_names()) - {"alembic_version"}
        assert retry_tables == EXPECTED_TABLES, (
            f"retry table mismatch: missing={EXPECTED_TABLES - retry_tables}, "
            f"unexpected={retry_tables - EXPECTED_TABLES}"
        )
        with engine.connect() as conn:
            enc_rows = conn.execute(
                text("SELECT username, email_enc FROM sys_users ORDER BY username")
            ).fetchall()
            assert [(str(r[0]), decrypt_sensitive(r[1])) for r in enc_rows] == [
                ("idc_1", "idc_1@example.com"),
                ("idc_2", "idc_2@example.com"),
            ]
            remaining_profiles = conn.execute(text("SELECT COUNT(*) FROM expert_profiles")).scalar_one()
            assert int(remaining_profiles) == 1
        expert_idx = _index_map(engine, db_name, "expert_profiles")
        assert expert_idx.get("uq_expert_profiles_id_card_hash") == (True, ("id_card_hash",)), expert_idx
        _verify_foreign_keys(engine, "duplicate_id_card retry head schema")
        _log(
            "[pass] retry after fixing duplicate id_card_hash succeeded: 21 tables, unique constraint, "
            "email backfill and foreign keys verified"
        )
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--check-test-database-url"]:
        try:
            test_url = validate_test_database_url()
        except UnsafeDatabaseTargetError as exc:
            _log(f"[FAILED] target_guard(TEST_DATABASE_URL): {exc}")
            return 2
        _log(
            f"[guard] TEST_DATABASE_URL target accepted: "
            f"{test_url.render_as_string(hide_password=True)}"
        )
        return 0
    if args:
        _log(f"[FAILED] target_guard: unknown arguments {args!r}")
        return 2

    try:
        root_url, app_url, app_user, base_db, test_db = _load_config()
    except UnsafeDatabaseTargetError as exc:
        _log(f"[FAILED] target_guard: {exc}")
        return 2

    _log(
        f"[guard] target config accepted: root={root_url.render_as_string(hide_password=True)} "
        f"app={app_url.render_as_string(hide_password=True)} app_user={app_user} "
        f"base_db={base_db} test_db={test_db}"
    )

    _log(f"Expected 21 tables: {len(EXPECTED_TABLES)}")
    assert len(EXPECTED_TABLES) == 21, f"expected 21 tables, got {len(EXPECTED_TABLES)}"
    expected_fks = _expected_foreign_key_signatures()
    _log(f"Expected foreign keys from Base.metadata: {len(expected_fks)}")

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
