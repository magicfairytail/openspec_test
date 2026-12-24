"""YYY-35 回归：迁移外键与模型完全一致 + 测试配置目标数据库硬保护。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import Engine

from app.db.base import Base
import app.models  # noqa: F401
from db_safety import UnsafeTestDatabaseError, validate_test_database_url

BACKEND_DIR = Path(__file__).resolve().parents[1]

# 0002 曾经缺失的 3 个外键（模型已声明，迁移未创建）
EXPECTED_RESTORED_FKS = {
    ("rectification_records", ("closed_by",), "sys_users", ("id",), "fk_rectification_records_closed_by_sys_users"),
    ("review_assignments", ("rubric_id",), "review_rubrics", ("id",), "fk_review_assignments_rubric_id_review_rubrics"),
    ("review_records", ("thesis_file_id",), "thesis_files", ("id",), "fk_review_records_thesis_file_id_thesis_files"),
}


def _run_alembic(db_url: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", "-x", f"url={db_url}", *args],
        cwd=str(BACKEND_DIR),
        capture_output=True,
        text=True,
        check=False,
    )


def _model_fks() -> tuple[set[tuple[str, tuple[str, ...], str, tuple[str, ...]]], dict[tuple, str]]:
    structural: set[tuple[str, tuple[str, ...], str, tuple[str, ...]]] = set()
    names: dict[tuple, str] = {}
    for table in Base.metadata.sorted_tables:
        for fk in table.foreign_keys:
            key = (table.name, (fk.parent.name,), fk.column.table.name, (fk.column.name,))
            structural.add(key)
            names[key] = fk.constraint.name
    return structural, names


def _schema_fks(engine: Engine) -> tuple[set[tuple[str, tuple[str, ...], str, tuple[str, ...]]], dict[tuple, str]]:
    inspector = inspect(engine)
    structural: set[tuple[str, tuple[str, ...], str, tuple[str, ...]]] = set()
    names: dict[tuple, str] = {}
    for table_name in sorted(inspector.get_table_names()):
        if table_name == "alembic_version":
            continue
        for fk in inspector.get_foreign_keys(table_name):
            key = (
                table_name,
                tuple(fk["constrained_columns"]),
                fk["referred_table"],
                tuple(fk["referred_columns"]),
            )
            structural.add(key)
            names[key] = str(fk.get("name") or "")
    return structural, names


def _assert_fk_parity(engine: Engine) -> None:
    model_structural, model_names = _model_fks()
    schema_structural, schema_names = _schema_fks(engine)

    assert len(model_structural) == 43, f"模型外键数量应为 43，实际 {len(model_structural)}"
    assert model_structural == schema_structural, (
        f"迁移后 schema 外键与模型不一致: "
        f"缺少={sorted(model_structural - schema_structural)}, "
        f"多出={sorted(schema_structural - model_structural)}"
    )
    assert model_names == schema_names, (
        f"外键约束名不一致: 模型独有={sorted(model_names.items() - schema_names.items())}, "
        f"schema 独有={sorted(schema_names.items() - model_names.items())}"
    )
    for expected in EXPECTED_RESTORED_FKS:
        assert expected[:4] in schema_structural
        assert schema_names[expected[:4]] == expected[4]


def _fk_names(engine: Engine, tables: tuple[str, ...]) -> set[str]:
    inspector = inspect(engine)
    names: set[str] = set()
    for table_name in tables:
        for fk in inspector.get_foreign_keys(table_name):
            if fk.get("name"):
                names.add(str(fk["name"]))
    return names


def _columns(engine: Engine, table: str) -> set[str]:
    return {str(col["name"]) for col in inspect(engine).get_columns(table)}


def _drop_all_tables(engine: Engine) -> None:
    """在已校验的测试库内清空全部表（含 alembic_version），用于隔离迁移校验。"""
    with engine.begin() as conn:
        conn.exec_driver_sql("SET FOREIGN_KEY_CHECKS=0")
        try:
            inspector = inspect(conn)
            for table_name in inspector.get_table_names():
                conn.exec_driver_sql(f"DROP TABLE `{table_name}`")
        finally:
            conn.exec_driver_sql("SET FOREIGN_KEY_CHECKS=1")


def _verify_alembic_fk_parity(engine: Engine, db_url: str) -> None:
    """在给定空库上执行 0001 -> head -> 0001 -> head，校验外键一致且对称可逆。"""
    p_up = _run_alembic(db_url, "upgrade", "head")
    assert p_up.returncode == 0, p_up.stderr or p_up.stdout
    _assert_fk_parity(engine)

    p_down = _run_alembic(db_url, "downgrade", "0001_initial_schema")
    assert p_down.returncode == 0, p_down.stderr or p_down.stdout
    restored_fk_names = {item[4] for item in EXPECTED_RESTORED_FKS}
    assert restored_fk_names.isdisjoint(
        _fk_names(engine, ("rectification_records", "review_assignments", "review_records"))
    ), "downgrade 后仍残留 0002 新增外键"
    assert "closed_by" not in _columns(engine, "rectification_records")
    assert "rubric_id" not in _columns(engine, "review_assignments")
    assert "thesis_file_id" not in _columns(engine, "review_records")

    p_reup = _run_alembic(db_url, "upgrade", "head")
    assert p_reup.returncode == 0, p_reup.stderr or p_reup.stdout
    _assert_fk_parity(engine)


def test_migration_foreign_keys_match_models_sqlite_and_mysql(tmp_path: Path, _mysql_engine: Engine | None) -> None:
    # SQLite 路径：每次都用全新临时库跑真实 Alembic 迁移。
    sqlite_url = f"sqlite:///{(tmp_path / 'fk_parity.db').as_posix()}"
    sqlite_engine = create_engine(sqlite_url)
    try:
        _verify_alembic_fk_parity(sqlite_engine, sqlite_url)
    finally:
        sqlite_engine.dispose()

    # MySQL 路径：CI 设置 TEST_DATABASE_URL 后在同一测试库上跑真实 Alembic 迁移并校验。
    if _mysql_engine is not None:
        mysql_url = _mysql_engine.url.render_as_string(hide_password=False)
        try:
            _drop_all_tables(_mysql_engine)
            _verify_alembic_fk_parity(_mysql_engine, mysql_url)
        finally:
            # 迁移校验结束后恢复模型生成的测试 schema，避免影响同一会话里的其他用例。
            _drop_all_tables(_mysql_engine)
            Base.metadata.create_all(bind=_mysql_engine)


@pytest.mark.parametrize(
    "url",
    [
        "mysql+pymysql://thesis_app:pw@127.0.0.1:3306/thesis_spotcheck_test?charset=utf8mb4",
        "mysql+pymysql://thesis_app:pw@localhost:3306/thesis_spotcheck_test",
        "mysql+pymysql://thesis_app:pw@[::1]:3306/thesis_spotcheck_test",
    ],
)
def test_guard_accepts_safe_test_database_urls(url: str) -> None:
    parsed = validate_test_database_url(url)
    assert parsed.database == "thesis_spotcheck_test"


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("mysql+pymysql://thesis_app:pw@127.0.0.1:3306/thesis_spotcheck", "保留/业务数据库"),
        ("mysql+pymysql://thesis_app:pw@127.0.0.1:3306/thesis_spotcheck_ci", "保留/业务数据库"),
        ("mysql+pymysql://root:pw@127.0.0.1:3306/mysql", "保留/业务数据库"),
        ("mysql+pymysql://thesis_app:pw@10.0.0.8:3306/thesis_spotcheck_test", "回环"),
        ("mysql+pymysql://thesis_app:pw@127.0.0.1:3306/", "必须显式指定测试数据库名"),
        ("mysql+pymysql://:pw@127.0.0.1:3306/thesis_spotcheck_test", "显式提供测试数据库账号"),
        ("sqlite:///tmp/foo_test.db", "仅支持 MySQL"),
        ("not-a-url", "无法解析"),
    ],
)
def test_guard_rejects_unsafe_targets(url: str, message: str) -> None:
    with pytest.raises(UnsafeTestDatabaseError) as exc_info:
        validate_test_database_url(url)
    assert message in str(exc_info.value)


def test_guard_allowlist_requires_explicit_confirmation() -> None:
    url = "mysql+pymysql://thesis_app:pw@127.0.0.1:3306/spotcheck_sandbox"
    with pytest.raises(UnsafeTestDatabaseError):
        validate_test_database_url(url, environ={})

    with pytest.raises(UnsafeTestDatabaseError):
        validate_test_database_url(
            url, environ={"TEST_DATABASE_NAME_ALLOWLIST": "spotcheck_sandbox"}
        )

    parsed = validate_test_database_url(
        url,
        environ={
            "TEST_DATABASE_NAME_ALLOWLIST": "spotcheck_sandbox",
            "TEST_DATABASE_ALLOWLIST_CONFIRM": "1",
        },
    )
    assert parsed.database == "spotcheck_sandbox"

    # 白名单不能绕过业务库黑名单
    with pytest.raises(UnsafeTestDatabaseError):
        validate_test_database_url(
            "mysql+pymysql://thesis_app:pw@127.0.0.1:3306/thesis_spotcheck",
            environ={
                "TEST_DATABASE_NAME_ALLOWLIST": "thesis_spotcheck",
                "TEST_DATABASE_ALLOWLIST_CONFIRM": "1",
            },
        )


@pytest.mark.parametrize(
    "unsafe_url",
    [
        "mysql+pymysql://thesis_app:pw@127.0.0.1:3306/thesis_spotcheck",
        "mysql+pymysql://thesis_app:pw@10.0.0.8:3306/thesis_spotcheck_test",
    ],
)
def test_pytest_fails_closed_before_connecting_or_dropping(unsafe_url: str) -> None:
    """配置错误时 fixture 初始化前直接报错，不尝试连接/删库/删表。"""
    env = os.environ.copy()
    env["TEST_DATABASE_URL"] = unsafe_url
    env.pop("TEST_DATABASE_NAME_ALLOWLIST", None)
    env.pop("TEST_DATABASE_ALLOWLIST_CONFIRM", None)
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests/test_foundation.py::test_health_check_up"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    output = proc.stdout + proc.stderr
    assert proc.returncode != 0, output
    assert "UnsafeTestDatabaseError" in output or "拒绝" in output, output
    assert "Can't connect" not in output and "Connection refused" not in output, output
