"""pytest 公共夹具（隔离测试数据库、TestClient 与临时文件存储）。"""

from __future__ import annotations

import os
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.db.base import Base
from app.db.session import get_db
from app.main import create_app
import app.models  # noqa: F401
from db_safety import validate_test_database_url

# 默认使用 SQLite 临时文件；CI 设置 TEST_DATABASE_URL（MySQL 8.0）时切换为真实 MySQL。
MYSQL_TEST_URL = os.environ.get("TEST_DATABASE_URL", "").strip()


@pytest.fixture(scope="session")
def _mysql_engine() -> Generator[Engine | None, None, None]:
    if not MYSQL_TEST_URL:
        yield None
        return
    # fail-closed：必须先通过目标测试库校验，之后才允许创建引擎 / drop_all。
    safe_url = validate_test_database_url(MYSQL_TEST_URL)
    engine = create_engine(safe_url, pool_pre_ping=True, pool_recycle=1800)
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    try:
        yield engine
    finally:
        engine.dispose()


def _truncate_mysql_tables(engine: Engine) -> None:
    # 二次防线：任何 TRUNCATE 之前再次确认目标仍是合法测试库，校验失败则不执行任何语句。
    validate_test_database_url(engine.url)
    with engine.begin() as conn:
        conn.exec_driver_sql("SET FOREIGN_KEY_CHECKS=0")
        for table in Base.metadata.sorted_tables:
            conn.exec_driver_sql(f"TRUNCATE TABLE `{table.name}`")
        conn.exec_driver_sql("SET FOREIGN_KEY_CHECKS=1")


@pytest.fixture()
def db_session(_mysql_engine: Engine | None, tmp_path: Path) -> Generator[Session, None, None]:
    if _mysql_engine is not None:
        _truncate_mysql_tables(_mysql_engine)
        TestingSessionLocal = sessionmaker(
            bind=_mysql_engine, autocommit=False, autoflush=False, expire_on_commit=False
        )
        session = TestingSessionLocal()
        try:
            yield session
        finally:
            session.close()
        return

    db_file = tmp_path / "test_spotcheck.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _enable_sqlite_fk(dbapi_conn, _conn_record):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def client(db_session: Session) -> Generator[TestClient, None, None]:
    app = create_app()

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app, raise_server_exceptions=False) as tc:
        yield tc
    app.dependency_overrides.clear()
