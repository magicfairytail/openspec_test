"""Wave 0-1 (core-project-foundation) 契约、状态机、存储与基线迁移自动化测试。"""

from __future__ import annotations

import io
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.enums import ThesisStatus, UserRole
from app.core.exceptions import BadRequestError, ConflictError, ForbiddenError
from app.core.state_machine import assert_thesis_transition
from app.core.storage import LocalFileStorage, ZipEntrySpec
from app.db.base import Base
from app.db.session import get_db
from app.main import create_app
from app.models.org_user import College, School, SysUser
from app.models.thesis import Thesis
from app.schemas.common import PageQuery, ok


# ---------- 1. platform-contracts: 健康检查、统一信封、错误码、分页 ----------


def test_health_check_up(client: TestClient) -> None:
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == 0
    assert body["message"] == "ok"
    assert body["data"]["status"] == "healthy"
    assert body["data"]["database"] == "up"


def test_health_check_db_down_returns_503() -> None:
    app = create_app()

    class BrokenSession:
        def execute(self, *_args, **_kwargs):
            raise RuntimeError("mysql connection lost with secret password=topsecret")

    def _broken_db():
        yield BrokenSession()

    app.dependency_overrides[get_db] = _broken_db
    with TestClient(app, raise_server_exceptions=False) as tc:
        resp = tc.get("/api/v1/health")
    assert resp.status_code == 503
    body = resp.json()
    assert body["code"] == 50300
    assert body["data"]["database"] == "down"
    assert "topsecret" not in resp.text


def test_meta_enums_envelope(client: TestClient) -> None:
    resp = client.get("/api/v1/meta/enums")
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == 0
    role_values = {item["value"] for item in body["data"]["user_roles"]}
    assert role_values == {r.value for r in UserRole}
    status_values = {item["value"] for item in body["data"]["thesis_statuses"]}
    assert status_values == {s.value for s in ThesisStatus}


def test_unified_error_envelopes_422_403_409_500() -> None:
    app = create_app()

    class SampleBody(BaseModel):
        title: str

    @app.post("/api/v1/_test/validate")
    def _validate(payload: SampleBody):
        return ok(payload.model_dump())

    @app.get("/api/v1/_test/page")
    def _page(query: PageQuery = Depends()):
        return ok({"items": [], "total": 0, "page": query.page, "page_size": query.page_size})

    @app.get("/api/v1/_test/forbidden")
    def _forbidden():
        raise ForbiddenError("越权访问其他二级学院资源")

    @app.get("/api/v1/_test/conflict")
    def _conflict():
        raise ConflictError("非法状态跳步", code=40901)

    @app.get("/api/v1/_test/boom")
    def _boom():
        raise RuntimeError("sensitive internal stack details")

    with TestClient(app, raise_server_exceptions=False) as tc:
        # 422 参数校验
        r422 = tc.post("/api/v1/_test/validate", json={})
        assert r422.status_code == 422
        assert r422.json()["code"] == 42200
        assert isinstance(r422.json()["data"], list)

        # 默认分页与超上限分页拒绝
        r_default = tc.get("/api/v1/_test/page")
        assert r_default.status_code == 200
        assert r_default.json()["data"] == {"items": [], "total": 0, "page": 1, "page_size": 20}

        r_over = tc.get("/api/v1/_test/page?page_size=500")
        assert r_over.status_code == 422
        assert r_over.json()["code"] == 42200

        r_zero = tc.get("/api/v1/_test/page?page=0")
        assert r_zero.status_code == 422
        assert r_zero.json()["code"] == 42200

        # 403 越权
        r403 = tc.get("/api/v1/_test/forbidden")
        assert r403.status_code == 403
        assert r403.json()["code"] == 40300

        # 40901 状态机冲突
        r409 = tc.get("/api/v1/_test/conflict")
        assert r409.status_code == 409
        assert r409.json()["code"] == 40901

        # 500 屏蔽内部堆栈
        r500 = tc.get("/api/v1/_test/boom")
        assert r500.status_code == 500
        assert r500.json()["code"] == 50000
        assert "sensitive internal stack details" not in r500.text


# ---------- 2. platform-contracts: 全局论文状态机 ----------


def test_thesis_state_machine_valid_and_invalid_transitions() -> None:
    # 合法流转链
    assert_thesis_transition(ThesisStatus.DRAFT, ThesisStatus.PENDING_SCHOOL, UserRole.COLLEGE)
    assert_thesis_transition(ThesisStatus.PENDING_SCHOOL, ThesisStatus.SUBMITTED, UserRole.ACADEMIC_AFFAIRS)
    assert_thesis_transition(ThesisStatus.PENDING_SCHOOL, ThesisStatus.RETURNED, UserRole.ACADEMIC_AFFAIRS)
    assert_thesis_transition(ThesisStatus.SUBMITTED, ThesisStatus.SAMPLED, UserRole.INSTITUTE_ADMIN)
    assert_thesis_transition(ThesisStatus.SAMPLED, ThesisStatus.REVIEWING, UserRole.EXPERT_LEADER)
    assert_thesis_transition(ThesisStatus.REVIEWING, ThesisStatus.REVIEWED_PENDING, UserRole.EXPERT)
    assert_thesis_transition(ThesisStatus.REVIEWED_PENDING, ThesisStatus.FAILED, UserRole.EXPERT_LEADER)
    assert_thesis_transition(ThesisStatus.FAILED, ThesisStatus.RECHECK_APPLIED, UserRole.ACADEMIC_AFFAIRS)
    assert_thesis_transition(ThesisStatus.RECHECK_APPLIED, ThesisStatus.SAMPLED, UserRole.INSTITUTE_ADMIN)

    # 非法跳步 -> 40901
    with pytest.raises(ConflictError) as exc_info:
        assert_thesis_transition(ThesisStatus.DRAFT, ThesisStatus.SAMPLED, UserRole.INSTITUTE_ADMIN)
    assert exc_info.value.code == 40901

    with pytest.raises(ConflictError) as exc_info2:
        assert_thesis_transition(ThesisStatus.PENDING_SCHOOL, ThesisStatus.PASSED, UserRole.ACADEMIC_AFFAIRS)
    assert exc_info2.value.code == 40901

    # 角色越权 -> 40300
    with pytest.raises(ForbiddenError) as exc_info3:
        assert_thesis_transition(ThesisStatus.PENDING_SCHOOL, ThesisStatus.SUBMITTED, UserRole.COLLEGE)
    assert exc_info3.value.code == 40300


# ---------- 3. storage-and-schema-baseline: 18 表基线、约束与 Alembic ----------


def test_baseline_schema_has_all_18_tables_and_enforces_constraints(db_session: Session) -> None:
    expected_tables = {
        "schools",
        "colleges",
        "sys_users",
        "expert_profiles",
        "verification_codes",
        "sampling_rules",
        "sampling_batches",
        "sampling_batch_items",
        "theses",
        "thesis_files",
        "review_rubrics",
        "review_rubric_items",
        "review_assignments",
        "review_records",
        "review_item_scores",
        "school_feedbacks",
        "recheck_requests",
        "rectification_records",
        "audit_logs",
        "notifications",
        "access_logs",
    }
    assert expected_tables == set(Base.metadata.tables.keys())

    school = School(school_code="SC10610", school_name="示例大学")
    db_session.add(school)
    db_session.flush()

    college = College(school_id=school.id, college_code="CS01", college_name="计算机学院")
    db_session.add(college)
    db_session.flush()

    user = SysUser(
        username="college_uploader",
        password_hash="hash",
        role=UserRole.COLLEGE.value,
        school_id=school.id,
        college_id=college.id,
    )
    db_session.add(user)
    db_session.flush()

    t1 = Thesis(
        thesis_code="SC202600001",
        school_id=school.id,
        college_id=college.id,
        uploader_user_id=user.id,
        title="本科论文一",
        student_name="张三",
        student_no="20220001",
    )
    db_session.add(t1)
    db_session.commit()

    # 重复论文编号触发唯一约束
    t_dup = Thesis(
        thesis_code="SC202600001",
        school_id=school.id,
        college_id=college.id,
        uploader_user_id=user.id,
        title="重复编号论文",
        student_name="李四",
        student_no="20220002",
    )
    db_session.add(t_dup)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # 不存在的 school_id / college_id 触发外键约束
    t_bad_fk = Thesis(
        thesis_code="SC202600002",
        school_id=999999,
        college_id=999999,
        uploader_user_id=user.id,
        title="非法外键论文",
        student_name="王五",
        student_no="20220003",
    )
    db_session.add(t_bad_fk)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_alembic_upgrade_downgrade_upgrade_cycle(tmp_path: Path) -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    db_url = f"sqlite:///{(tmp_path / 'alembic_cycle.db').as_posix()}"

    for args in (
        ["-m", "alembic", "-x", f"url={db_url}", "upgrade", "head"],
        ["-m", "alembic", "-x", f"url={db_url}", "downgrade", "base"],
        ["-m", "alembic", "-x", f"url={db_url}", "upgrade", "head"],
    ):
        proc = subprocess.run(
            [sys.executable, *args],
            cwd=str(backend_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"Alembic failed ({args}): {proc.stdout}\n{proc.stderr}"


# ---------- 4. storage-and-schema-baseline: 安全上传与打包下载 ----------


def test_local_storage_upload_validation_and_zip_download(tmp_path: Path) -> None:
    storage = LocalFileStorage(root_dir=tmp_path / "uploads", max_size_bytes=1024 * 1024)

    # 合法 PDF 与附件上传
    main_meta = storage.save("毕业论文终稿.pdf", b"%PDF-1.4 sample content", "application/pdf")
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w") as _zf:
        _zf.writestr("data.txt", b"ok")
    att_meta = storage.save(
        "实验数据附件.zip", zip_buf.getvalue(), "application/zip", sensitive_keywords=["张三"]
    )
    assert main_meta.object_key.endswith(".pdf")
    assert len(main_meta.sha256) == 64

    # 打包下载 ZIP
    zip_stream = storage.build_zip_stream(
        [
            ZipEntrySpec(object_key=main_meta.object_key, arcname=main_meta.original_name),
            ZipEntrySpec(object_key=att_meta.object_key, arcname=att_meta.original_name),
        ]
    )
    with zipfile.ZipFile(zip_stream, "r") as zf:
        names = set(zf.namelist())
        assert names == {"毕业论文终稿.pdf", "实验数据附件.zip"}
        assert zf.read("毕业论文终稿.pdf") == b"%PDF-1.4 sample content"

    # 非法扩展名被拒绝
    with pytest.raises(BadRequestError) as e_ext:
        storage.save("evil.exe", b"MZ...")
    assert e_ext.value.code == 40002

    # 路径穿越文件名被拒绝
    with pytest.raises(BadRequestError) as e_trav:
        storage.save("../etc/passwd.pdf", b"hack")
    assert e_trav.value.code == 40002

    # 超过体积上限被拒绝
    with pytest.raises(BadRequestError) as e_size:
        storage.save("huge.pdf", b"x" * (1024 * 1024 + 1))
    assert e_size.value.code == 40002
