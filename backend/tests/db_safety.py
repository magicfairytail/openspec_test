"""测试数据库目标安全校验（fail-closed）。

pytest 的 MySQL 路径会执行 ``Base.metadata.drop_all`` 与 ``TRUNCATE TABLE``。
为避免 TEST_DATABASE_URL 配置错误时误删业务库，本模块在任何删表动作之前校验目标：

- 仅允许 MySQL 连接串；
- 主机必须是本机回环地址（127.0.0.1 / localhost / ::1）；
- 必须显式指定库名，且库名必须以 ``_test`` 结尾；
  或显式列入 ``TEST_DATABASE_NAME_ALLOWLIST`` 并同时设置
  ``TEST_DATABASE_ALLOWLIST_CONFIRM=1``；
- 保留库名（mysql / information_schema / performance_schema / sys / 业务库）永远拒绝；
- 必须显式提供账号，不允许空用户名。

校验失败抛出 :class:`UnsafeTestDatabaseError`，调用方不得再执行任何 drop/truncate。
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from sqlalchemy.engine.url import URL, make_url


class UnsafeTestDatabaseError(RuntimeError):
    """TEST_DATABASE_URL 未通过目标数据库安全校验。"""


SAFE_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
ALLOWED_DB_SUFFIX = "_test"
RESERVED_DB_NAMES = frozenset(
    {
        "mysql",
        "information_schema",
        "performance_schema",
        "sys",
        "thesis_spotcheck",
        "thesis_spotcheck_ci",
    }
)
ALLOWLIST_ENV = "TEST_DATABASE_NAME_ALLOWLIST"
ALLOWLIST_CONFIRM_ENV = "TEST_DATABASE_ALLOWLIST_CONFIRM"


def validate_test_database_url(
    url_value: str | URL,
    *,
    environ: Mapping[str, str] | None = None,
) -> URL:
    """校验并返回解析后的测试数据库 URL；不安全时抛 UnsafeTestDatabaseError。"""
    env = os.environ if environ is None else environ

    if isinstance(url_value, URL):
        url = url_value
    else:
        raw = (url_value or "").strip()
        if not raw:
            raise UnsafeTestDatabaseError("拒绝执行测试库重置：TEST_DATABASE_URL 为空")
        try:
            url = make_url(raw)
        except Exception as exc:  # noqa: BLE001 - fail-closed，任何解析失败都拒绝
            raise UnsafeTestDatabaseError("无法解析 TEST_DATABASE_URL，已拒绝执行任何 drop/truncate") from exc

    if url.get_backend_name() != "mysql":
        raise UnsafeTestDatabaseError(
            f"TEST_DATABASE_URL 仅支持 MySQL 连接串（当前后端: {url.get_backend_name()}），已拒绝"
        )

    host = (url.host or "").strip().lower()
    if host not in SAFE_LOOPBACK_HOSTS:
        raise UnsafeTestDatabaseError(
            f"拒绝连接非本机回环测试主机 `{host or '<empty>'}`：仅允许 {sorted(SAFE_LOOPBACK_HOSTS)}"
        )

    db_name = (url.database or "").strip()
    if not db_name:
        raise UnsafeTestDatabaseError("TEST_DATABASE_URL 必须显式指定测试数据库名，已拒绝")

    lowered = db_name.lower()
    if lowered in RESERVED_DB_NAMES:
        raise UnsafeTestDatabaseError(f"拒绝连接保留/业务数据库 `{db_name}`，已阻止任何 drop/truncate")

    allowlist = {
        item.strip().lower()
        for item in str(env.get(ALLOWLIST_ENV, "")).split(",")
        if item.strip()
    }
    allowlist_confirmed = str(env.get(ALLOWLIST_CONFIRM_ENV, "")).strip() == "1"
    has_test_suffix = lowered.endswith(ALLOWED_DB_SUFFIX) and len(lowered) > len(ALLOWED_DB_SUFFIX)
    explicitly_allowlisted = lowered in allowlist and allowlist_confirmed

    if not (has_test_suffix or explicitly_allowlisted):
        raise UnsafeTestDatabaseError(
            f"拒绝连接非测试数据库 `{db_name}`：库名必须以 `{ALLOWED_DB_SUFFIX}` 结尾，"
            f"或列入 {ALLOWLIST_ENV} 并同时设置 {ALLOWLIST_CONFIRM_ENV}=1"
        )

    if not (url.username or "").strip():
        raise UnsafeTestDatabaseError("TEST_DATABASE_URL 必须显式提供测试数据库账号，已拒绝")

    return url
