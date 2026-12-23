"""scripts/ci_mysql_check.py 目标数据库保护单元测试（不依赖真实 MySQL）。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ci_mysql_check as check


def _clear_ci_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "MYSQL_ROOT_URL",
        "MYSQL_APP_URL",
        "MYSQL_TEST_DB",
        "TEST_DATABASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize(
    "db_name",
    [
        "thesis_spotcheck_ci",
        "thesis_spotcheck_ci_dup_email",
        "thesis_spotcheck_ci_dup_idcard",
        "thesis_spotcheck_test",
        "some_feature_test",
    ],
)
def test_validate_db_name_allows_ci_temp_databases(db_name: str) -> None:
    assert check._validate_db_name(db_name) == db_name


@pytest.mark.parametrize(
    "db_name",
    [
        "",
        "thesis_spotcheck",
        "thesis_spotcheck_prod",
        "thesis_spotcheck_production",
        "thesis_spotcheck_staging",
        "thesis_spotcheck_ci_prod",
        "prod_test",
        "mysql",
        "information_schema",
        "performance_schema",
        "sys",
        "Thesis_Spotcheck_ci",
        "thesis-spotcheck-test",
        "thesis_spotcheck_ci`; DROP DATABASE thesis_spotcheck",
        "thesis_spotcheck_ci\nDROP",
        "1_ci",
    ],
)
def test_validate_db_name_rejects_business_and_unsafe_names(db_name: str) -> None:
    with pytest.raises(check.UnsafeDatabaseTargetError):
        check._validate_db_name(db_name)


def test_parse_required_url_rejects_missing_env_and_default_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_ci_env(monkeypatch)
    with pytest.raises(check.UnsafeDatabaseTargetError, match="required"):
        check._parse_required_url("MYSQL_ROOT_URL")
    with pytest.raises(check.UnsafeDatabaseTargetError, match="required"):
        check._parse_required_url("MYSQL_APP_URL")


@pytest.mark.parametrize(
    "raw_url",
    [
        "mysql+pymysql://root@127.0.0.1:3306/",
        "mysql+pymysql://root:root_ci_password@10.0.0.5:3306/",
        "mysql+pymysql://root:root_ci_password@db.prod.example.com:3306/",
        "postgresql://root:root_ci_password@127.0.0.1:5432/thesis_spotcheck_ci",
    ],
)
def test_parse_required_url_rejects_unsafe_credentials_and_hosts(
    monkeypatch: pytest.MonkeyPatch, raw_url: str
) -> None:
    _clear_ci_env(monkeypatch)
    monkeypatch.setenv("MYSQL_ROOT_URL", raw_url)
    with pytest.raises(check.UnsafeDatabaseTargetError):
        check._parse_required_url("MYSQL_ROOT_URL")


def test_parse_required_url_accepts_loopback_mysql_url(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_ci_env(monkeypatch)
    raw_url = "mysql+pymysql://root:root_ci_password@127.0.0.1:3306/"
    monkeypatch.setenv("MYSQL_ROOT_URL", raw_url)
    parsed = check._parse_required_url("MYSQL_ROOT_URL")
    assert parsed.host == "127.0.0.1"
    assert parsed.username == "root"


def test_load_config_rejects_business_database_and_missing_test_db(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_ci_env(monkeypatch)
    monkeypatch.setenv("MYSQL_ROOT_URL", "mysql+pymysql://root:root_ci_password@127.0.0.1:3306/")
    monkeypatch.setenv(
        "MYSQL_APP_URL", "mysql+pymysql://thesis_app:thesis_ci_password@127.0.0.1:3306/thesis_spotcheck"
    )
    monkeypatch.setenv("MYSQL_TEST_DB", "thesis_spotcheck_test")
    with pytest.raises(check.UnsafeDatabaseTargetError, match="business"):
        check._load_config()

    monkeypatch.setenv(
        "MYSQL_APP_URL", "mysql+pymysql://thesis_app:thesis_ci_password@127.0.0.1:3306/thesis_spotcheck_ci"
    )
    monkeypatch.delenv("MYSQL_TEST_DB")
    with pytest.raises(check.UnsafeDatabaseTargetError, match="MYSQL_TEST_DB"):
        check._load_config()

    monkeypatch.setenv("MYSQL_TEST_DB", "thesis_spotcheck")
    with pytest.raises(check.UnsafeDatabaseTargetError):
        check._load_config()


def test_load_config_rejects_root_app_user_and_non_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_ci_env(monkeypatch)
    monkeypatch.setenv("MYSQL_ROOT_URL", "mysql+pymysql://root:root_ci_password@127.0.0.1:3306/")
    monkeypatch.setenv(
        "MYSQL_APP_URL", "mysql+pymysql://root:root_ci_password@127.0.0.1:3306/thesis_spotcheck_ci"
    )
    monkeypatch.setenv("MYSQL_TEST_DB", "thesis_spotcheck_test")
    with pytest.raises(check.UnsafeDatabaseTargetError, match="root"):
        check._load_config()

    monkeypatch.setenv(
        "MYSQL_APP_URL", "mysql+pymysql://thesis_app:thesis_ci_password@192.168.1.20:3306/thesis_spotcheck_ci"
    )
    with pytest.raises(check.UnsafeDatabaseTargetError, match="loopback"):
        check._load_config()


def test_load_config_accepts_valid_ci_targets(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_ci_env(monkeypatch)
    monkeypatch.setenv("MYSQL_ROOT_URL", "mysql+pymysql://root:root_ci_password@127.0.0.1:3306/")
    monkeypatch.setenv(
        "MYSQL_APP_URL",
        "mysql+pymysql://thesis_app:thesis_ci_password@127.0.0.1:3306/thesis_spotcheck_ci?charset=utf8mb4",
    )
    monkeypatch.setenv("MYSQL_TEST_DB", "thesis_spotcheck_test")
    root_url, app_url, app_user, base_db, test_db = check._load_config()
    assert root_url.host == "127.0.0.1"
    assert app_url.host == "127.0.0.1"
    assert app_user == "thesis_app"
    assert base_db == "thesis_spotcheck_ci"
    assert test_db == "thesis_spotcheck_test"


def test_ensure_db_refuses_business_db_before_connecting(monkeypatch: pytest.MonkeyPatch) -> None:
    def _forbidden_create_engine(*args: object, **kwargs: object) -> object:
        raise AssertionError("create_engine must not be called for unsafe database targets")

    monkeypatch.setattr(check, "create_engine", _forbidden_create_engine)
    root_url = make_url("mysql+pymysql://root:root_ci_password@127.0.0.1:3306/")
    with pytest.raises(check.UnsafeDatabaseTargetError):
        check._ensure_db(root_url, "thesis_spotcheck", "thesis_app", drop=True)
    with pytest.raises(check.UnsafeDatabaseTargetError):
        check._ensure_db(root_url, "thesis_spotcheck", "thesis_app", drop=False)
    with pytest.raises(check.UnsafeDatabaseTargetError):
        check._ensure_db(root_url, "thesis_spotcheck_ci", "root", drop=True)
    remote_root = make_url("mysql+pymysql://root:root_ci_password@10.0.0.5:3306/")
    with pytest.raises(check.UnsafeDatabaseTargetError):
        check._ensure_db(remote_root, "thesis_spotcheck_ci", "thesis_app", drop=True)


def test_validate_test_database_url_rejects_business_db(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_ci_env(monkeypatch)
    monkeypatch.setenv(
        "TEST_DATABASE_URL",
        "mysql+pymysql://thesis_app:thesis_ci_password@127.0.0.1:3306/thesis_spotcheck",
    )
    with pytest.raises(check.UnsafeDatabaseTargetError):
        check.validate_test_database_url()

    monkeypatch.setenv(
        "TEST_DATABASE_URL",
        "mysql+pymysql://thesis_app:thesis_ci_password@127.0.0.1:3306/thesis_spotcheck_test?charset=utf8mb4",
    )
    parsed = check.validate_test_database_url()
    assert parsed.database == "thesis_spotcheck_test"


def test_check_test_database_url_cli_returns_nonzero_for_unsafe_target(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_ci_env(monkeypatch)
    assert check.main(["--check-test-database-url"]) == 2
    monkeypatch.setenv(
        "TEST_DATABASE_URL",
        "mysql+pymysql://thesis_app:thesis_ci_password@127.0.0.1:3306/thesis_spotcheck_test",
    )
    assert check.main(["--check-test-database-url"]) == 0


def test_expected_foreign_keys_cover_models() -> None:
    expected = check._expected_foreign_key_signatures()
    assert expected, "Base.metadata should declare foreign keys"
    for table, constrained_columns, referred_table, referred_columns in expected:
        assert table and referred_table
        assert constrained_columns and referred_columns
        assert len(constrained_columns) == len(referred_columns)
    assert ("notifications", ("recipient_user_id",), "sys_users", ("id",)) in expected
    assert ("access_logs", ("user_id",), "sys_users", ("id",)) in expected
