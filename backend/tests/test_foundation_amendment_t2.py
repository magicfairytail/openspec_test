"""T2 增量：foundation-amendment 冻结规格边角与 HTTP 契约补充测试。

本文件只补充 backend/tests/** 用例，不改动业务实现；发现的实现/规格偏差另行在 T2 报告中列出。
"""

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
import sqlalchemy as sa
from fastapi.testclient import TestClient
from pypdf import PdfReader
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.audit import transition_thesis_status
from app.core.deps import build_current_user
from app.core.enums import ThesisStatus, UserRole, evaluate_rubric_grade, validate_grade_thresholds
from app.core.exceptions import (
    AppError,
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ServiceUnavailableError,
)
from app.core.notifier import (
    count_elapsed_business_days,
    notify_user,
    record_access_log,
    scan_overdue_failed_theses,
)
from app.core.pdf_report import generate_evaluation_pdf
from app.core.security import (
    decrypt_sensitive,
    encrypt_email,
    encrypt_sensitive,
    hash_password,
    hmac_index,
    mask_bank_card,
    mask_email,
    mask_id_card,
    mask_phone,
    normalize_email,
)
from app.core.state_machine import assert_thesis_transition
from app.core.storage import (
    LocalFileStorage,
    ZipEntrySpec,
    create_thesis_file_record,
    strip_pdf_metadata,
)
from app.db.base import utcnow
from app.db.seed import DEFAULT_DEV_PASSWORD, seed_database
from app.models.governance import (
    AccessLog,
    AuditLog,
    Notification,
    SchoolFeedback,
)
from app.models.org_user import College, School, SysUser, VerificationCode
from app.models.review import ReviewAssignment, ReviewRubric
from app.models.thesis import SamplingBatch, SamplingBatchItem, SamplingRule, Thesis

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


def _make_pdf(text_content: str = "sample") -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.drawString(72, 720, text_content)
    c.save()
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


# ---------------- platform-contracts: 状态机边界与审计 ----------------


def test_state_machine_role_and_terminal_boundaries(db_session: Session) -> None:
    # DRAFT / PENDING_SCHOOL 均不得跳过中间状态直达 REVIEWING / PASSED
    for current, target in [
        (ThesisStatus.DRAFT, ThesisStatus.REVIEWING),
        (ThesisStatus.DRAFT, ThesisStatus.SAMPLED),
        (ThesisStatus.PENDING_SCHOOL, ThesisStatus.REVIEWING),
        (ThesisStatus.PENDING_SCHOOL, ThesisStatus.PASSED),
    ]:
        with pytest.raises(ConflictError) as exc:
            assert_thesis_transition(current, target, UserRole.INSTITUTE_ADMIN)
        assert exc.value.code == 40901

    # 角色主体校验：学院不能越权将 PENDING_SCHOOL 上报 SUBMITTED
    with pytest.raises(ForbiddenError) as role_exc:
        assert_thesis_transition(ThesisStatus.PENDING_SCHOOL, ThesisStatus.SUBMITTED, UserRole.COLLEGE)
    assert role_exc.value.code == 40300

    # RETURNED 只能由学院重报回 PENDING_SCHOOL，不能再回退 DRAFT
    assert_thesis_transition(ThesisStatus.RETURNED, ThesisStatus.PENDING_SCHOOL, UserRole.COLLEGE)
    with pytest.raises(ConflictError):
        assert_thesis_transition(ThesisStatus.RETURNED, ThesisStatus.DRAFT, UserRole.COLLEGE)

    # 整改验收：教务处可将 RECTIFIED 关闭或退回重改，学院无权验收
    assert_thesis_transition(ThesisStatus.RECTIFIED, ThesisStatus.RECTIFIED_CLOSED, UserRole.ACADEMIC_AFFAIRS)
    assert_thesis_transition(ThesisStatus.RECTIFIED, ThesisStatus.RECTIFYING, UserRole.ACADEMIC_AFFAIRS)
    with pytest.raises(ForbiddenError):
        assert_thesis_transition(ThesisStatus.RECTIFIED, ThesisStatus.RECTIFIED_CLOSED, UserRole.COLLEGE)

    # 终态不可再流转
    for terminal, target in [
        (ThesisStatus.PASSED, ThesisStatus.FAILED),
        (ThesisStatus.PASSED, ThesisStatus.RECTIFYING),
        (ThesisStatus.RECTIFIED_CLOSED, ThesisStatus.RECTIFYING),
    ]:
        with pytest.raises(ConflictError) as terminal_exc:
            assert_thesis_transition(terminal, target, UserRole.INSTITUTE_ADMIN)
        assert terminal_exc.value.code == 40901


def test_state_transitions_audit_and_cancelled_assignment_rollback_block(db_session: Session) -> None:
    school, college, user = _make_org(db_session, "audit2")
    actor = {"id": user.id, "role": UserRole.ACADEMIC_AFFAIRS.value}

    # 整改验收关闭写入审计
    rectified = _make_thesis(db_session, school, college, user, "AUDIT-R1", status="RECTIFIED")
    transition_thesis_status(
        db_session,
        rectified,
        ThesisStatus.RECTIFIED_CLOSED,
        actor,
        reason="整改材料齐全，验收通过",
        request={"path": f"/api/v1/academic-affairs/theses/{rectified.id}/rectification/close", "ip": "10.0.0.9"},
    )
    log = db_session.scalar(
        select(AuditLog).where(AuditLog.resource_id == str(rectified.id)).order_by(AuditLog.id.desc())
    )
    assert log is not None
    detail = json.loads(log.detail_json)
    assert detail["from_status"] == "RECTIFIED"
    assert detail["to_status"] == "RECTIFIED_CLOSED"
    assert detail["reason"] == "整改材料齐全，验收通过"

    # 角色越权流转不得写入审计
    pending = _make_thesis(db_session, school, college, user, "AUDIT-R2", status="PENDING_SCHOOL")
    log_count = len(list(db_session.scalars(select(AuditLog))))
    with pytest.raises(ForbiddenError):
        transition_thesis_status(db_session, pending, ThesisStatus.SUBMITTED, {"id": user.id, "role": UserRole.COLLEGE.value})
    assert pending.status == "PENDING_SCHOOL"
    assert len(list(db_session.scalars(select(AuditLog)))) == log_count

    # 作废批次回退：即使历史派发已取消（cancelled），仍禁止回退 SUBMITTED
    sampled = _make_thesis(db_session, school, college, user, "AUDIT-R3", status="SAMPLED")
    db_session.add(
        ReviewAssignment(
            thesis_id=sampled.id,
            expert_user_id=user.id,
            assigned_by=user.id,
            round_no=1,
            status="cancelled",
        )
    )
    db_session.flush()
    with pytest.raises(ConflictError) as rollback_exc:
        transition_thesis_status(
            db_session,
            sampled,
            ThesisStatus.SUBMITTED,
            {"id": user.id, "role": UserRole.INSTITUTE_ADMIN.value},
        )
    assert rollback_exc.value.code == 40901

    # 未抽中论文若曾派发过同样禁止回退
    not_sampled = _make_thesis(db_session, school, college, user, "AUDIT-R4", status="NOT_SAMPLED")
    db_session.add(
        ReviewAssignment(
            thesis_id=not_sampled.id,
            expert_user_id=user.id,
            assigned_by=user.id,
            round_no=1,
            status="cancelled",
        )
    )
    db_session.flush()
    with pytest.raises(ConflictError) as ns_exc:
        transition_thesis_status(
            db_session,
            not_sampled,
            ThesisStatus.SUBMITTED,
            {"id": user.id, "role": UserRole.INSTITUTE_ADMIN.value},
        )
    assert ns_exc.value.code == 40901


# ---------------- platform-contracts: 动态等级边界 ----------------


def test_grade_threshold_validation_and_rounding_boundaries(db_session: Session) -> None:
    # 非法 JSON / 非数字 / 多键 / D<0 均 42200
    for bad_json in [
        "{not-json",
        '{"A":90,"B":75,"C":60,"D":0,"E":1}',
        '{"A":"x","B":75,"C":60,"D":0}',
        '{"A":90,"B":75,"C":60,"D":-1}',
        '{"A":90,"B":90,"C":60,"D":0}',
    ]:
        with pytest.raises(AppError) as exc:
            validate_grade_thresholds(100, 60, bad_json)
        assert exc.value.code == 42200

    # dict 形式阈值同样被接受
    thresholds = validate_grade_thresholds(Decimal("100"), Decimal("60"), {"A": 90, "B": 75, "C": 60, "D": 0})
    assert thresholds["D"] == Decimal("0")

    rubric = {"max_score": 100, "pass_score": 60, "grade_thresholds_json": {"A": 90, "B": 75, "C": 60, "D": 0}}
    # 59.994 -> 59.99 D；59.995 -> 60.00 C；74.995 -> 75.00 B；89.995 -> 90.00 A
    assert evaluate_rubric_grade("59.994", rubric)[0:2] == (False, "D")
    assert evaluate_rubric_grade("59.995", rubric)[0:2] == (True, "C")
    assert evaluate_rubric_grade("74.995", rubric)[0:2] == (True, "B")
    assert evaluate_rubric_grade("89.995", rubric)[0:2] == (True, "A")
    assert evaluate_rubric_grade("0", rubric)[0:2] == (False, "D")

    # seed 写入的两套标准模板均满足冻结阈值
    seed_database(db_session)
    rubrics = {item.discipline_category: item for item in db_session.scalars(select(ReviewRubric))}
    general = rubrics["通用本科类"]
    assert general.pass_score == Decimal("60.00")
    assert evaluate_rubric_grade(Decimal("60.00"), general)[1] == "C"
    clinical = rubrics["医学"]
    assert clinical.pass_score == Decimal("7.00")
    assert json.loads(clinical.grade_thresholds_json or "{}") == {"A": 9, "B": 8, "C": 7, "D": 0}
    assert evaluate_rubric_grade(Decimal("7.00"), clinical)[1] == "C"
    assert evaluate_rubric_grade(Decimal("5.00"), clinical)[0] is False


# ---------------- user-authentication: 密码边界、强度与改密闭环 ----------------


def test_password_strength_bounds_and_change_password_http_boundaries(
    client: TestClient, db_session: Session
) -> None:
    seed_database(db_session)
    # 强度检测端点边界：分类数与长度分档
    cases = [
        ("1234567", "low", False),
        ("12345678", "low", False),
        ("abcd1234", "medium", True),
        ("Abc12345", "medium", True),
        ("Abcd1234!", "high", True),
        ("Aa1!" + "x" * 60, "high", True),
        ("Aa1!" + "x" * 61, "low", False),  # 65 字符超上限
    ]
    for password, level, passed in cases:
        resp = client.post("/api/v1/auth/password/strength", json={"password": password})
        assert resp.status_code == 200, password
        assert resp.json()["data"]["level"] == level, password
        assert resp.json()["data"]["passed"] is passed, password

    # 低强度密码拒绝文案、确认不一致、原密码错误
    token = _login(client, "leader_01").json()["data"]["access_token"]
    headers = _auth_header(token)
    weak = client.post(
        "/api/v1/auth/change-password",
        headers=headers,
        json={"old_password": DEFAULT_DEV_PASSWORD, "new_password": "12345678", "confirm_password": "12345678"},
    )
    assert weak.status_code == 422
    assert weak.json()["code"] == 42200
    assert weak.json()["message"] == "密码强度为低，需包含字母、数字或符号组合且达到中及以上强度"

    mismatch = client.post(
        "/api/v1/auth/change-password",
        headers=headers,
        json={"old_password": DEFAULT_DEV_PASSWORD, "new_password": "StrongPass#1", "confirm_password": "StrongPass#2"},
    )
    assert mismatch.status_code == 400
    assert mismatch.json()["code"] == 40000

    wrong_old = client.post(
        "/api/v1/auth/change-password",
        headers=headers,
        json={"old_password": "WrongOld#1", "new_password": "StrongPass#1", "confirm_password": "StrongPass#1"},
    )
    assert wrong_old.status_code == 400

    over_chars = client.post(
        "/api/v1/auth/change-password",
        headers=headers,
        json={
            "old_password": DEFAULT_DEV_PASSWORD,
            "new_password": "Aa1!" + "x" * 61,
            "confirm_password": "Aa1!" + "x" * 61,
        },
    )
    assert over_chars.status_code == 422
    assert over_chars.json()["code"] == 42200

    # UTF-8 恰好 72 字节且不超过 64 字符的强密码允许保存
    school, college, _ = _make_org(db_session, "pwd72")
    user = SysUser(
        username="pwd72_user",
        password_hash=hash_password(DEFAULT_DEV_PASSWORD),
        role=UserRole.COLLEGE.value,
        school_id=school.id,
        college_id=college.id,
        must_change_password=False,
    )
    db_session.add(user)
    db_session.commit()
    fresh_token = _login(client, "pwd72_user").json()["data"]["access_token"]
    boundary_password = "A1" + "汉" * 23 + "a"
    assert len(boundary_password) == 26
    assert len(boundary_password.encode("utf-8")) == 72
    ok = client.post(
        "/api/v1/auth/change-password",
        headers=_auth_header(fresh_token),
        json={
            "old_password": DEFAULT_DEV_PASSWORD,
            "new_password": boundary_password,
            "confirm_password": boundary_password,
        },
    )
    assert ok.status_code == 200
    assert _login(client, "pwd72_user", boundary_password).status_code == 200
    assert _login(client, "pwd72_user", DEFAULT_DEV_PASSWORD).status_code == 401

    # 认证凭据类型混淆与未知联系方式错误
    refresh_token = _login(client, "leader_01").json()["data"]["refresh_token"]
    access_as_refresh = client.post("/api/v1/auth/refresh", json={"refresh_token": token})
    assert access_as_refresh.status_code == 401
    assert access_as_refresh.json()["code"] == 40100
    refresh_as_access = client.get("/api/v1/auth/me", headers=_auth_header(refresh_token))
    assert refresh_as_access.status_code == 401

    unknown = client.post(
        "/api/v1/auth/forgot-password/send-code",
        json={"channel": "email", "target": "nobody@example.com"},
    )
    assert unknown.status_code == 400
    assert unknown.json()["code"] == 40000


def test_onboarding_two_level_guard_reset_and_change_password_http(
    client: TestClient, db_session: Session
) -> None:
    """初始/重置密码强制改密（全角色）与学校信息/专家档案二级守卫解耦。"""
    seed_database(db_session)
    from app.modules.auth.service import reset_user_temp_password

    admin_user = db_session.scalar(select(SysUser).where(SysUser.username == "admin"))
    jwc_user = db_session.scalar(select(SysUser).where(SysUser.username == "jwc_scu"))
    cs_user = db_session.scalar(select(SysUser).where(SysUser.username == "cs_scu"))
    assert admin_user and jwc_user and cs_user
    admin_ctx = build_current_user(admin_user)

    # 1) 教务处账号被重置密码：旧令牌失效，登录先被 change_password 拦截；改密后无需重填学校信息
    jwc_tokens = _login(client, "jwc_scu").json()["data"]
    reset_jwc = reset_user_temp_password(db_session, admin_ctx, jwc_user.id)
    assert client.get("/api/v1/auth/me", headers=_auth_header(jwc_tokens["access_token"])).status_code == 401
    assert (
        client.post("/api/v1/auth/refresh", json={"refresh_token": jwc_tokens["refresh_token"]}).status_code == 401
    )
    temp_login = _login(client, "jwc_scu", reset_jwc["temp_password"])
    assert temp_login.status_code == 200
    assert temp_login.json()["data"]["user"]["must_change_password"] is True
    assert temp_login.json()["data"]["user"]["onboarding_required_type"] == "change_password"
    temp_token = temp_login.json()["data"]["access_token"]
    changed = client.post(
        "/api/v1/auth/change-password",
        headers=_auth_header(temp_token),
        json={
            "old_password": reset_jwc["temp_password"],
            "new_password": "JwcNewPass#2026",
            "confirm_password": "JwcNewPass#2026",
        },
    )
    assert changed.status_code == 200
    assert client.get("/api/v1/auth/me", headers=_auth_header(temp_token)).status_code == 401
    new_login = _login(client, "jwc_scu", "JwcNewPass#2026")
    assert new_login.status_code == 200
    assert new_login.json()["data"]["user"]["must_change_password"] is False
    assert new_login.json()["data"]["user"]["onboarding_required_type"] is None

    # 2) 二级学院账号重置后同样先强制改密，改密后无二级档案引导
    cs_tokens = _login(client, "cs_scu").json()["data"]
    reset_cs = reset_user_temp_password(db_session, admin_ctx, cs_user.id)
    assert client.get("/api/v1/auth/me", headers=_auth_header(cs_tokens["access_token"])).status_code == 401
    cs_temp_login = _login(client, "cs_scu", reset_cs["temp_password"])
    assert cs_temp_login.status_code == 200
    assert cs_temp_login.json()["data"]["user"]["onboarding_required_type"] == "change_password"
    cs_temp_token = cs_temp_login.json()["data"]["access_token"]
    assert (
        client.post(
            "/api/v1/auth/change-password",
            headers=_auth_header(cs_temp_token),
            json={
                "old_password": reset_cs["temp_password"],
                "new_password": "CsNewPass#2026",
                "confirm_password": "CsNewPass#2026",
            },
        ).status_code
        == 200
    )
    cs_new_login = _login(client, "cs_scu", "CsNewPass#2026")
    assert cs_new_login.json()["data"]["user"]["onboarding_required_type"] is None

    # 3) 新入驻教务处账号：真实 HTTP 改密后进入 school_profile 二级引导（不因改密失败）
    jwc_new_login = _login(client, "jwc_new")
    assert jwc_new_login.status_code == 200
    assert jwc_new_login.json()["data"]["user"]["onboarding_required_type"] == "change_password"
    jwc_new_token = jwc_new_login.json()["data"]["access_token"]
    jwc_new_changed = client.post(
        "/api/v1/auth/change-password",
        headers=_auth_header(jwc_new_token),
        json={
            "old_password": DEFAULT_DEV_PASSWORD,
            "new_password": "JwcNewInit#2026",
            "confirm_password": "JwcNewInit#2026",
        },
    )
    assert jwc_new_changed.status_code == 200
    jwc_new_after = _login(client, "jwc_new", "JwcNewInit#2026")
    assert jwc_new_after.status_code == 200
    assert jwc_new_after.json()["data"]["user"]["onboarding_required_type"] == "school_profile"
    assert jwc_new_after.json()["data"]["user"]["must_change_password"] is False


def test_force_logout_reset_permission_matrix_and_audit_logs(db_session: Session) -> None:
    seed_database(db_session)
    from app.modules.auth.service import force_logout_user, reset_user_temp_password

    admin_user = db_session.scalar(select(SysUser).where(SysUser.username == "admin"))
    jwc_user = db_session.scalar(select(SysUser).where(SysUser.username == "jwc_scu"))
    cs_user = db_session.scalar(select(SysUser).where(SysUser.username == "cs_scu"))
    expert_user = db_session.scalar(select(SysUser).where(SysUser.username == "expert_01"))
    assert admin_user and jwc_user and cs_user and expert_user
    admin_ctx = build_current_user(admin_user)
    jwc_ctx = build_current_user(jwc_user)
    cs_ctx = build_current_user(cs_user)

    # 评估院管理员可跨校管理任意非本人账号并写审计
    res = force_logout_user(db_session, admin_ctx, jwc_user.id)
    assert res["token_version"] == 1
    audit = db_session.scalar(
        select(AuditLog).where(AuditLog.action == "force_logout", AuditLog.resource_id == str(jwc_user.id))
    )
    assert audit is not None
    assert audit.actor_user_id == admin_user.id
    assert audit.actor_role == UserRole.INSTITUTE_ADMIN.value

    # 教务处仅可管理本校 college，不可管理专家或其他角色
    with pytest.raises(ForbiddenError) as exp_exc:
        force_logout_user(db_session, jwc_ctx, expert_user.id)
    assert exp_exc.value.code == 40300
    # 二级学院完全无权执行账号强制下线/重置
    with pytest.raises(ForbiddenError) as college_exc:
        force_logout_user(db_session, cs_ctx, expert_user.id)
    assert college_exc.value.code == 40300
    # 目标账号不存在
    with pytest.raises(NotFoundError) as nf_exc:
        force_logout_user(db_session, admin_ctx, 999999)
    assert nf_exc.value.code == 40400

    # 重置临时密码：解锁、置 must_change_password、保持 profile_completed、写审计、72h TTL
    cs_user.failed_login_count = 5
    cs_user.locked_until = utcnow() + timedelta(minutes=10)
    db_session.commit()
    before_profile_completed = cs_user.school.profile_completed
    reset = reset_user_temp_password(db_session, jwc_ctx, cs_user.id)
    assert len(reset["temp_password"]) == 10
    db_session.refresh(cs_user)
    assert cs_user.failed_login_count == 0
    assert cs_user.locked_until is None
    assert cs_user.must_change_password is True
    assert cs_user.school.profile_completed == before_profile_completed is True
    assert cs_user.token_version == 1
    expires = datetime.fromisoformat(reset["expires_at"])
    delta_hours = (expires - utcnow()).total_seconds() / 3600
    assert 71 <= delta_hours <= 73
    reset_audit = db_session.scalar(
        select(AuditLog).where(AuditLog.action == "reset_temp_password", AuditLog.resource_id == str(cs_user.id))
    )
    assert reset_audit is not None
    assert reset_audit.actor_role == UserRole.ACADEMIC_AFFAIRS.value


# ---------------- user-authentication: 验证码通道与敏感索引 ----------------


def test_verification_channel_refusal_and_email_normalization_http(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_database(db_session)
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "verification_provider", "sms_smtp")
    monkeypatch.setattr(settings, "sms_provider", "none")
    monkeypatch.setattr("app.core.verification.secrets.randbelow", lambda _n: 123456)

    # 短信网关不可用：找回密码短信验证码也必须拒绝（严禁降级到站内信/邮件）
    before_codes = len(list(db_session.scalars(select(VerificationCode))))
    before_notifications = len(list(db_session.scalars(select(Notification))))
    resp = client.post(
        "/api/v1/auth/forgot-password/send-code",
        json={"channel": "sms", "target": "13800000005"},
    )
    assert resp.status_code == 503
    assert resp.json()["code"] == 50300
    assert len(list(db_session.scalars(select(VerificationCode)))) == before_codes
    assert len(list(db_session.scalars(select(Notification)))) == before_notifications

    # 邮箱目标大小写/空白统一归一化后仅存 HMAC 哈希
    send_email = client.post(
        "/api/v1/auth/forgot-password/send-code",
        json={"channel": "email", "target": "  Expert01@Expert.Demo.CN  "},
    )
    assert send_email.status_code == 200
    vc = db_session.scalar(select(VerificationCode).order_by(VerificationCode.id.desc()))
    assert vc is not None
    assert vc.target == hmac_index("expert01@expert.demo.cn")
    assert "expert01" not in vc.target.lower()
    assert hmac_index("A@B.COM") == hmac_index(" a@b.com ")

    # 使用不同大小写邮箱重置成功
    reset = client.post(
        "/api/v1/auth/forgot-password/reset",
        json={
            "channel": "email",
            "target": "EXPERT01@EXPERT.DEMO.CN",
            "code": "123456",
            "new_password": "CaseEmail#2026",
            "confirm_password": "CaseEmail#2026",
        },
    )
    assert reset.status_code == 200
    assert _login(client, "Expert01@Expert.Demo.CN", "CaseEmail#2026").status_code == 200

    # 禁用账号不允许发送找回验证码
    user = db_session.scalar(select(SysUser).where(SysUser.username == "leader_01"))
    assert user is not None
    user.status = 0
    db_session.commit()
    disabled = client.post(
        "/api/v1/auth/forgot-password/send-code",
        json={"channel": "email", "target": "leader01@expert.demo.cn"},
    )
    assert disabled.status_code == 403
    assert disabled.json()["code"] == 40300


def test_sensitive_masking_and_email_encryption_edges() -> None:
    assert mask_email(None) is None
    assert mask_email("") is None
    assert mask_email("no-at-sign") == "***"
    assert mask_email("a@b.com") == "***@b.com"
    assert mask_email(" alice@example.com ") == "a***@example.com"
    assert mask_phone(None) is None
    assert mask_phone("12345") == "***"
    assert mask_phone("13800001234") == "138****1234"
    assert mask_id_card("1234") == "****"
    assert mask_id_card("510104199001011234") == "5101**********1234"
    assert mask_bank_card("1234") == "****"
    assert mask_bank_card("6222021234567890123") == "6222***********0123"
    assert normalize_email("  MiXeD@Example.COM ") == "mixed@example.com"

    long_email = "b" * 242 + "@example.com"
    enc, digest = encrypt_email(long_email)
    assert len(enc) <= 512
    assert long_email not in enc
    assert decrypt_sensitive(enc) == long_email.lower()
    enc2, digest2 = encrypt_email(long_email)
    assert enc2 != enc  # Fernet 随机 IV，但哈希稳定
    assert digest2 == digest
    assert decrypt_sensitive("not-a-valid-token") is None
    assert encrypt_sensitive("") != ""


# ---------------- storage-and-schema-baseline: 校验矩阵与双盲打包边界 ----------------


def test_storage_validation_matrix_and_blind_zip_edges(tmp_path: Path, db_session: Session) -> None:
    storage = LocalFileStorage(root_dir=tmp_path / "uploads", max_size_bytes=256 * 1024)

    # 各角色白名单：PDF 单槽角色仅 .pdf；附件允许 .pdf/.doc/.docx/.zip
    for role in ("main_thesis", "plagiarism_report", "rectification_thesis"):
        meta = storage.save(f"{role}.pdf", _make_pdf(role), file_role=role)
        assert meta.object_key.endswith(".pdf")
        assert len(meta.sha256) == 64
    for name in ("a.pdf", "b.doc", "c.docx", "d.zip"):
        storage.save(
            name,
            _make_zip({"readme.txt": b"ok"}) if name.endswith(".zip") else b"content",
            file_role="attachment",
            sensitive_keywords=["张三"] if name.endswith(".zip") else None,
        )

    invalid_calls = [
        ("evil.sh", b"#!/bin/sh", "attachment"),
        ("evil.exe", b"MZ", "attachment"),
        ("paper.docx", b"docx", "main_thesis"),
        ("paper.zip", _make_zip({"a.txt": b"a"}), "plagiarism_report"),
        ("rect.docx", b"docx", "rectification_thesis"),
        ("paper.pdf", b"%PDF-1.4", "unknown_role"),
        ("../paper.pdf", b"%PDF-1.4", "main_thesis"),
        ("sub\\paper.pdf", b"%PDF-1.4", "main_thesis"),
        ("", b"%PDF-1.4", "main_thesis"),
        ("empty.pdf", b"", "main_thesis"),
        ("huge.pdf", b"x" * (256 * 1024 + 1), "main_thesis"),
    ]
    for filename, content, role in invalid_calls:
        with pytest.raises(BadRequestError) as exc:
            storage.save(filename, content, file_role=role)
        assert exc.value.code == 40002, filename

    # zip 路径穿越与非法压缩包均被拦截
    for payload in (
        _make_zip({"../evil.txt": b"x"}),
        _make_zip({"/abs/evil.txt": b"x"}),
        b"not-a-zip",
    ):
        with pytest.raises(BadRequestError) as zip_exc:
            storage.save("附件.zip", payload, file_role="attachment", sensitive_keywords=["张三"])
        assert zip_exc.value.code == 40002

    # 存储键路径穿越与缺失文件
    with pytest.raises(BadRequestError) as key_exc:
        storage.open_stream("../outside.pdf")
    assert key_exc.value.code == 40002
    with pytest.raises(NotFoundError) as missing_exc:
        storage.open_stream("2099/01/not-exist.pdf")
    assert missing_exc.value.code == 40400

    # 无法解析的最小 PDF 不得 fail-open 原样放行，统一拒绝（40002）
    with pytest.raises(BadRequestError) as bad_pdf_exc:
        strip_pdf_metadata(b"%PDF-1.4 broken")
    assert bad_pdf_exc.value.code == 40002

    # 单槽/多附件：查重报告独立版本化，整改附件多份并存
    school, college, user = _make_org(db_session, "zip2")
    thesis = _make_thesis(db_session, school, college, user, "ZIP-T2", status="SAMPLED")
    p1 = storage.save("查重v1.pdf", _make_pdf("p1"), file_role="plagiarism_report")
    p2 = storage.save("查重v2.pdf", _make_pdf("p2"), file_role="plagiarism_report")
    r1 = create_thesis_file_record(db_session, thesis=thesis, file_role="plagiarism_report", meta=p1, uploaded_by=user.id)
    r2 = create_thesis_file_record(db_session, thesis=thesis, file_role="plagiarism_report", meta=p2, uploaded_by=user.id)
    assert r1.version == 1 and r2.version == 2
    db_session.refresh(r1)
    assert r1.is_current is False and r1.replaced_by_id == r2.id
    ra1_meta = storage.save("整改附件1.pdf", _make_pdf("ra1"), file_role="rectification_attachment")
    ra2_meta = storage.save("整改附件2.pdf", _make_pdf("ra2"), file_role="rectification_attachment")
    ra1 = create_thesis_file_record(
        db_session, thesis=thesis, file_role="rectification_attachment", meta=ra1_meta, uploaded_by=user.id
    )
    ra2 = create_thesis_file_record(
        db_session, thesis=thesis, file_role="rectification_attachment", meta=ra2_meta, uploaded_by=user.id
    )
    db_session.refresh(ra1)
    assert ra1.is_current is True and ra2.is_current is True
    with pytest.raises(BadRequestError):
        create_thesis_file_record(db_session, thesis=thesis, file_role="bad_role", meta=ra1_meta, uploaded_by=user.id)

    # 双盲 ZIP：无 file_role 时按文件名推断并剔除查重/匿名化
    main_meta = storage.save("论文.pdf", _make_pdf("main"), file_role="main_thesis")
    rect_meta = storage.save("整改稿.pdf", _make_pdf("rect"), file_role="rectification_thesis")
    note_meta = storage.save("说明.pdf", _make_pdf("note"), file_role="attachment")
    entries = [
        ZipEntrySpec(object_key=main_meta.object_key, arcname="张三_毕业论文.pdf", file_role=None),
        ZipEntrySpec(object_key=rect_meta.object_key, arcname="整改稿.pdf", file_role=None),
        ZipEntrySpec(object_key=note_meta.object_key, arcname="说明.pdf", file_role=None),
        ZipEntrySpec(object_key="missing-report.pdf", arcname="张三_查重报告.pdf", file_role=None),
        ZipEntrySpec(object_key="missing-report2.pdf", arcname="plagiarism_report.pdf", file_role=None),
    ]
    blind_stream = storage.build_thesis_zip_stream(entries, blind_mode=True, thesis_code="/2026 论文#1")
    with zipfile.ZipFile(blind_stream) as zf:
        names = sorted(zf.namelist())
        assert names == ["2026论文1_1.pdf", "2026论文1_main.pdf", "2026论文1_rectification.pdf"]
        assert not any("张三" in n or "查重" in n or "plagiarism" in n for n in names)

    # 全被剔除时抛 NotFound
    only_report = [ZipEntrySpec(object_key="x.pdf", arcname="查重报告.pdf", file_role=None)]
    with pytest.raises(NotFoundError):
        storage.build_thesis_zip_stream(only_report, blind_mode=True)

    # 非盲 ZIP 同名条目自动去重重命名
    same_a = storage.save("same_a.pdf", _make_pdf("a"), file_role="main_thesis")
    same_b = storage.save("same_b.pdf", _make_pdf("b"), file_role="attachment")
    dup_stream = storage.build_thesis_zip_stream(
        [
            ZipEntrySpec(object_key=same_a.object_key, arcname="同名.pdf", file_role="main_thesis"),
            ZipEntrySpec(object_key=same_b.object_key, arcname="同名.pdf", file_role="attachment"),
        ],
        blind_mode=False,
    )
    with zipfile.ZipFile(dup_stream) as zf:
        assert sorted(zf.namelist()) == ["同名.pdf", "同名_1.pdf"]


def test_schema_21_tables_extended_columns_and_unique_constraints(db_session: Session) -> None:
    inspector = sa.inspect(db_session.get_bind())
    expected_columns = {
        "sys_users": {"email_enc", "email_hash", "must_change_password", "initial_password_expires_at", "token_version"},
        "expert_profiles": {"is_external", "id_card_hash"},
        "theses": {
            "discipline_category",
            "supervisor",
            "graduation_year",
            "thesis_type",
            "blind_confirmed",
            "submission_version",
            "last_submitted_main_file_id",
            "last_submitted_plagiarism_file_id",
            "current_round_target_experts",
            "recheck_count",
            "is_deleted",
        },
        "thesis_files": {"version", "is_current", "replaced_by_id"},
        "review_rubrics": {"pass_score", "grade_thresholds_json", "version", "parent_rubric_id"},
        "review_assignments": {"rubric_id", "due_at", "revoked_at", "revoked_reason"},
        "review_records": {"thesis_file_id"},
        "review_item_scores": {"max_score_snapshot", "weight_snapshot"},
        "school_feedbacks": {"expert_opinions_snapshot_json"},
        "rectification_records": {"submit_version", "closed_by", "closed_at", "verify_comment"},
        "sampling_batches": {"graduation_year", "status", "voided_by", "voided_at", "void_reason", "closed_by", "closed_at"},
    }
    for table, columns in expected_columns.items():
        actual = {col["name"] for col in inspector.get_columns(table)}
        assert columns <= actual, f"{table} missing {columns - actual}"

    # 审计日志独立时间索引与通知/访问日志索引
    audit_indexes = {idx["name"] for idx in inspector.get_indexes("audit_logs")}
    assert "ix_audit_logs_created_at" in audit_indexes
    notification_indexes = {idx["name"] for idx in inspector.get_indexes("notifications")}
    assert "ix_notifications_recipient_read_created" in notification_indexes
    access_indexes = {idx["name"] for idx in inspector.get_indexes("access_logs")}
    assert {"ix_access_logs_created_at", "ix_access_logs_event_type_created"} <= access_indexes

    school, college, user = _make_org(db_session, "cons")
    # 邮箱/手机哈希唯一约束
    base = dict(
        password_hash="hash",
        role=UserRole.COLLEGE.value,
        school_id=school.id,
        college_id=college.id,
    )
    shared_email_hash = hmac_index("dup@example.com")
    db_session.add(SysUser(username="email_a", email_hash=shared_email_hash, **base))
    db_session.commit()
    db_session.add(SysUser(username="email_b", email_hash=shared_email_hash, **base))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    shared_phone_hash = hmac_index("13800009999")
    db_session.add(SysUser(username="phone_a", phone_hash=shared_phone_hash, **base))
    db_session.commit()
    db_session.add(SysUser(username="phone_b", phone_hash=shared_phone_hash, **base))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # school_feedbacks UK(thesis_id, round_no)
    thesis = _make_thesis(db_session, school, college, user, "CONS-1", status="FAILED")
    db_session.add(
        SchoolFeedback(
            thesis_id=thesis.id,
            leader_user_id=user.id,
            round_no=1,
            summary_comment="第一轮",
            status_snapshot="FAILED",
            pushed_at=datetime(2026, 3, 2, 9, 0),
        )
    )
    db_session.commit()
    db_session.add(
        SchoolFeedback(
            thesis_id=thesis.id,
            leader_user_id=user.id,
            round_no=1,
            summary_comment="重复轮次",
            status_snapshot="FAILED",
            pushed_at=datetime(2026, 3, 3, 9, 0),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # sampling_batch_items UK(batch_id, thesis_id)
    rule = SamplingRule(rule_name="规则", sample_ratio=Decimal("10.00"))
    db_session.add(rule)
    db_session.flush()
    batch = SamplingBatch(
        batch_code="BATCH-T2",
        rule_id=rule.id,
        sample_ratio=Decimal("10.00"),
        filter_snapshot_json="{}",
        created_by=user.id,
    )
    db_session.add(batch)
    db_session.flush()
    db_session.add(SamplingBatchItem(batch_id=batch.id, thesis_id=thesis.id, outcome="sampled"))
    db_session.commit()
    db_session.add(SamplingBatchItem(batch_id=batch.id, thesis_id=thesis.id, outcome="sampled"))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_0002_migration_duplicate_email_hash_aborts_upgrade(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'dup_email_migration.db').as_posix()}"
    p = _run_alembic(db_url, "upgrade", "0001_initial_schema")
    assert p.returncode == 0, p.stderr

    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO schools (school_code, school_name, province, city_address, student_count, "
                "profile_completed, status, created_at, updated_at) VALUES "
                "('SC90002', '重复邮箱大学', '四川省', '成都市', 1000, 1, 1, '2026-01-01', '2026-01-01')"
            )
        )
        school_id = conn.execute(text("SELECT id FROM schools")).scalar_one()
        for username, email in [("dup_1", "Dup.User@Example.COM"), ("dup_2", "dup.user@example.com")]:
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

    # 迁移中止后存量邮箱数据仍完整保留，未出现有损删除
    with engine.begin() as conn:
        columns = [row[1] for row in conn.execute(text("PRAGMA table_info(sys_users)")).fetchall()]
        assert "email" in columns
        rows = conn.execute(text("SELECT username, email FROM sys_users ORDER BY username")).fetchall()
        assert rows == [("dup_1", "Dup.User@Example.COM"), ("dup_2", "dup.user@example.com")]
    engine.dispose()


# ---------------- in-app-notifications: HTTP 契约与访问日志 ----------------


def test_notification_http_auth_pagination_and_error_contract(client: TestClient, db_session: Session) -> None:
    seed_database(db_session)
    jwc_user = db_session.scalar(select(SysUser).where(SysUser.username == "jwc_scu"))
    cs_user = db_session.scalar(select(SysUser).where(SysUser.username == "cs_scu"))
    assert jwc_user and cs_user

    # 未登录访问全部通知/打点端点均 40100
    for method, path in [
        ("get", "/api/v1/notifications/unread-count"),
        ("get", "/api/v1/notifications"),
        ("post", "/api/v1/notifications/read-all"),
        ("post", "/api/v1/notifications/1/read"),
        ("post", "/api/v1/access/ping"),
    ]:
        resp = getattr(client, method)(path, json={}) if method == "post" else getattr(client, method)(path)
        assert resp.status_code == 401, path
        assert resp.json()["code"] == 40100, path

    for idx in range(3):
        notify_user(db_session, jwc_user, "t2", f"通知{idx + 1}", f"内容{idx + 1}", channels=("in_app",))
    notify_user(db_session, cs_user, "t2", "学院专属", "内容", channels=("in_app",))

    jwc_token = _login(client, "jwc_scu").json()["data"]["access_token"]
    cs_token = _login(client, "cs_scu").json()["data"]["access_token"]
    jwc_headers = _auth_header(jwc_token)

    assert client.get("/api/v1/notifications/unread-count", headers=jwc_headers).json()["data"] == {"unread_count": 3}
    assert client.get("/api/v1/notifications/unread-count", headers=_auth_header(cs_token)).json()["data"] == {
        "unread_count": 1
    }

    page1 = client.get("/api/v1/notifications?page=1&page_size=2", headers=jwc_headers)
    assert page1.status_code == 200
    data1 = page1.json()["data"]
    assert data1["total"] == 3 and data1["page"] == 1 and data1["page_size"] == 2
    assert len(data1["items"]) == 2
    assert {item["title"] for item in data1["items"]}.issubset({"通知1", "通知2", "通知3"})
    page2 = client.get("/api/v1/notifications?page=2&page_size=2", headers=jwc_headers).json()["data"]
    assert page2["total"] == 3 and len(page2["items"]) == 1

    # 非法分页参数统一 42200
    for query in ("page=0", "page_size=0", "page_size=101"):
        bad = client.get(f"/api/v1/notifications?{query}", headers=jwc_headers)
        assert bad.status_code == 422, query
        assert bad.json()["code"] == 42200

    # 不存在的通知 -> 40400
    missing = client.post("/api/v1/notifications/999999/read", headers=jwc_headers, json={})
    assert missing.status_code == 404
    assert missing.json()["code"] == 40400

    # unread_only 过滤
    unread_page = client.get("/api/v1/notifications?unread_only=true", headers=jwc_headers).json()["data"]
    assert unread_page["total"] == 3
    assert all(item["is_read"] is False for item in unread_page["items"])

    # 重复标记同一条已读幂等，未读数只递减一次
    first_id = unread_page["items"][0]["id"]
    once = client.post(f"/api/v1/notifications/{first_id}/read", headers=jwc_headers, json={})
    assert once.status_code == 200
    assert once.json()["data"] == {"id": first_id, "is_read": True}
    twice = client.post(f"/api/v1/notifications/{first_id}/read", headers=jwc_headers, json={})
    assert twice.status_code == 200
    assert twice.json()["data"] == {"id": first_id, "is_read": True}
    assert client.get("/api/v1/notifications/unread-count", headers=jwc_headers).json()["data"]["unread_count"] == 2

    # 一键已读仅影响本人，重复调用返回 0
    read_all = client.post("/api/v1/notifications/read-all", headers=jwc_headers, json={})
    assert read_all.status_code == 200
    assert read_all.json()["data"]["marked_count"] == 2
    assert client.post("/api/v1/notifications/read-all", headers=jwc_headers, json={}).json()["data"] == {
        "marked_count": 0
    }
    assert client.get("/api/v1/notifications/unread-count", headers=jwc_headers).json()["data"]["unread_count"] == 0
    assert client.get("/api/v1/notifications/unread-count", headers=_auth_header(cs_token)).json()["data"] == {
        "unread_count": 1
    }
    cs_list = client.get("/api/v1/notifications", headers=_auth_header(cs_token)).json()["data"]
    assert cs_list["total"] == 1 and cs_list["items"][0]["title"] == "学院专属"


def test_access_ping_validation_ip_hash_and_audit_isolation(client: TestClient, db_session: Session) -> None:
    seed_database(db_session)
    jwc_user = db_session.scalar(select(SysUser).where(SysUser.username == "jwc_scu"))
    assert jwc_user is not None
    token = _login(client, "jwc_scu").json()["data"]["access_token"]
    headers = _auth_header(token)

    audit_before = len(list(db_session.scalars(select(AuditLog))))
    ping = client.post(
        "/api/v1/access/ping",
        headers=headers,
        json={"event_type": "workspace_open", "path": "/college/workspace"},
    )
    assert ping.status_code == 200
    assert ping.json()["data"] == {"recorded": True}
    logs = list(db_session.scalars(select(AccessLog).where(AccessLog.event_type == "workspace_open")))
    assert len(logs) == 1
    assert logs[0].event_type == "workspace_open"
    assert logs[0].path == "/college/workspace"
    assert logs[0].role == UserRole.ACADEMIC_AFFAIRS.value
    assert logs[0].ip_hash == hmac_index("testclient")
    assert logs[0].ip_hash != "testclient"
    assert len(list(db_session.scalars(select(AuditLog)))) == audit_before

    bad_type = client.post(
        "/api/v1/access/ping",
        headers=headers,
        json={"event_type": "login", "path": "/"},
    )
    assert bad_type.status_code == 422
    assert bad_type.json()["code"] == 42200

    long_path = client.post(
        "/api/v1/access/ping",
        headers=headers,
        json={"event_type": "dashboard_open", "path": "/" + "a" * 300},
    )
    assert long_path.status_code == 422
    assert long_path.json()["code"] == 42200

    with pytest.raises(BadRequestError) as service_exc:
        record_access_log(db_session, user=jwc_user, event_type="unknown", path="/")
    assert service_exc.value.code == 40000


def test_notification_channel_delivery_matrix_and_scan_holidays(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    school, college, uploader = _make_org(db_session, "notif")
    jwc_active = SysUser(
        username="jwc_active",
        password_hash="h",
        role=UserRole.ACADEMIC_AFFAIRS.value,
        school_id=school.id,
        phone_enc=encrypt_sensitive("13800009997"),
        must_change_password=False,
        status=1,
    )
    jwc_active_2 = SysUser(
        username="jwc_active_2",
        password_hash="h",
        role=UserRole.ACADEMIC_AFFAIRS.value,
        school_id=school.id,
        must_change_password=False,
        status=1,
    )
    jwc_disabled = SysUser(
        username="jwc_disabled",
        password_hash="h",
        role=UserRole.ACADEMIC_AFFAIRS.value,
        school_id=school.id,
        must_change_password=False,
        status=0,
    )
    other_school = School(school_code="SC-OTHER2", school_name="他校", city_code="510700", profile_completed=True)
    db_session.add(other_school)
    db_session.flush()
    jwc_other = SysUser(
        username="jwc_other",
        password_hash="h",
        role=UserRole.ACADEMIC_AFFAIRS.value,
        school_id=other_school.id,
        must_change_password=False,
        status=1,
    )
    db_session.add_all([jwc_active, jwc_active_2, jwc_disabled, jwc_other])
    db_session.flush()

    # 默认三通道在开发 mock 环境下：站内信 created + 邮件 mock + 短信 sent
    no_contact_user = SysUser(username="no_contact", password_hash="h", role=UserRole.EXPERT.value, must_change_password=False)
    db_session.add(no_contact_user)
    db_session.commit()
    n1 = notify_user(db_session, no_contact_user, "t", "无联系方式", "内容")
    delivery = json.loads(n1.channel_delivery_json)
    assert delivery["in_app"]["status"] == "created"
    assert delivery["email"]["status"] == "skipped_no_email_contact"
    assert delivery["sms"]["status"] == "skipped_no_phone_contact"

    # 双通道降级补发：仅请求 sms 且短信不可用时自动补发 email 并标记降级目标
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "sms_provider", "none")
    n2 = notify_user(db_session, jwc_active, "t", "仅短信降级", "内容", channels=("sms",))
    d2 = json.loads(n2.channel_delivery_json)
    assert d2["sms"]["status"] == "degraded"
    assert d2["sms"]["degraded_to"] == "in_app+smtp_email"
    assert "email" in d2

    # 工作日计算尊重节假日
    assert count_elapsed_business_days(date(2026, 3, 2), date(2026, 3, 6)) == 4
    assert count_elapsed_business_days(date(2026, 3, 2), date(2026, 3, 6), {date(2026, 3, 4)}) == 3

    thesis = _make_thesis(db_session, school, college, uploader, "OVERDUE-HOL", status="FAILED")
    deleted_thesis = _make_thesis(db_session, school, college, uploader, "OVERDUE-DEL", status="FAILED", is_deleted=True)
    no_anchor = _make_thesis(db_session, school, college, uploader, "OVERDUE-NONE", status="FAILED")
    db_session.add_all(
        [
            SchoolFeedback(
                thesis_id=thesis.id,
                leader_user_id=jwc_active.id,
                round_no=1,
                summary_comment="未通过",
                status_snapshot="FAILED",
                pushed_at=datetime(2026, 3, 2, 9, 0),
            ),
            SchoolFeedback(
                thesis_id=deleted_thesis.id,
                leader_user_id=jwc_active.id,
                round_no=1,
                summary_comment="未通过",
                status_snapshot="FAILED",
                pushed_at=datetime(2026, 1, 5, 9, 0),
            ),
        ]
    )
    db_session.commit()

    # 2026-03-24 原本第 16 工作日，加入 2026-03-10 节假日后仅第 15 工作日不触发
    assert scan_overdue_failed_theses(db_session, business_days=15, holidays=[date(2026, 3, 10)], now=datetime(2026, 3, 24, 9, 0)) == []
    # 2026-03-25 为第 16 工作日：仅触发未删除且有锚点的论文，向本校全部启用教务处发送
    triggered = scan_overdue_failed_theses(
        db_session, business_days=15, holidays=[date(2026, 3, 10)], now=datetime(2026, 3, 25, 9, 0)
    )
    assert triggered == [thesis.id]
    recipients = {
        item.recipient_user_id
        for item in db_session.scalars(
            select(Notification).where(Notification.related_thesis_id == thesis.id, Notification.category == "overdue_failed")
        )
    }
    assert recipients == {jwc_active.id, jwc_active_2.id}
    assert jwc_disabled.id not in recipients and jwc_other.id not in recipients
    assert (
        list(
            db_session.scalars(
                select(Notification).where(Notification.related_thesis_id == deleted_thesis.id)
            )
        )
        == []
    )
    assert (
        list(
            db_session.scalars(
                select(Notification).where(Notification.related_thesis_id == no_anchor.id)
            )
        )
        == []
    )
    # 同一锚点日重复扫描不重复催办
    assert (
        scan_overdue_failed_theses(
            db_session, business_days=15, holidays=[date(2026, 3, 10)], now=datetime(2026, 3, 25, 10, 0)
        )
        == []
    )


def test_notifier_smtp_and_http_sms_adapters_with_stubs(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """用标准库桩验证 SMTP/HTTP 短信适配器与三通道真实发送分支，不访问外网。"""
    import smtplib
    import urllib.error
    import urllib.request

    from app.core.config import get_settings
    from app.core.notifier import (
        HttpSmsProvider,
        SmtpEmailProvider,
        is_sms_gateway_available,
        send_verification_code,
    )

    settings = get_settings()
    sent_messages: list[object] = []

    class _FakeSmtpSsl:
        def __init__(self, host, port, timeout=10):
            assert (host, port) == ("smtp.example.com", 465)

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def login(self, username, password):
            assert (username, password) == ("mailer", "secret")

        def send_message(self, msg):
            sent_messages.append(msg)

    class _FakeSmtpStartTls:
        started = False

        def __init__(self, host, port, timeout=10):
            assert (host, port) == ("smtp.example.com", 587)

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def starttls(self):
            _FakeSmtpStartTls.started = True

        def login(self, username, password):
            assert (username, password) == ("mailer", "secret")

        def send_message(self, msg):
            sent_messages.append(msg)

    monkeypatch.setattr(smtplib, "SMTP_SSL", _FakeSmtpSsl)
    monkeypatch.setattr(smtplib, "SMTP", _FakeSmtpStartTls)
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_port", 465)
    monkeypatch.setattr(settings, "smtp_username", "mailer")
    monkeypatch.setattr(settings, "smtp_password", "secret")
    monkeypatch.setattr(settings, "smtp_from", "no-reply@example.com")
    monkeypatch.setattr(settings, "smtp_use_ssl", True)

    provider = SmtpEmailProvider.from_settings()
    assert provider.is_configured is True
    provider.send_email("target@example.com", "主题", "正文")
    provider.send_code("target@example.com", "123456", "bind_email")
    assert len(sent_messages) == 2
    first = sent_messages[0]
    assert first["To"] == "target@example.com"
    assert first["From"] == "no-reply@example.com"
    assert first["Subject"] == "主题"
    second = sent_messages[1]
    assert "绑定邮箱" in second["Subject"]
    assert "123456" in second.get_content()

    # 非 SSL 走 STARTTLS 分支
    monkeypatch.setattr(settings, "smtp_port", 587)
    monkeypatch.setattr(settings, "smtp_use_ssl", False)
    monkeypatch.setattr(settings, "smtp_use_tls", True)
    SmtpEmailProvider.from_settings().send_email("target@example.com", "TLS 主题", "正文")
    assert _FakeSmtpStartTls.started is True
    assert len(sent_messages) == 3

    # 未配置 SMTP 直接抛 50300
    monkeypatch.setattr(settings, "smtp_host", "")
    with pytest.raises(ServiceUnavailableError) as smtp_exc:
        SmtpEmailProvider.from_settings().send_email("target@example.com", "x", "y")
    assert smtp_exc.value.code == 50300

    # HTTP 短信适配器：未配置拒绝；配置后以 JSON + Bearer 调用
    unconfigured_sms = HttpSmsProvider(api_url="", api_key="")
    assert unconfigured_sms.is_configured is False
    with pytest.raises(ServiceUnavailableError) as sms_exc:
        unconfigured_sms.send_sms("13800000005", "内容")
    assert sms_exc.value.code == 50300

    captured_requests: list[object] = []

    class _FakeResponse:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    def _fake_urlopen(request, timeout=10):
        captured_requests.append(request)
        return _FakeResponse()

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    monkeypatch.setattr(settings, "sms_provider", "http")
    monkeypatch.setattr(settings, "sms_api_url", "https://sms.example.com/send")
    monkeypatch.setattr(settings, "sms_api_key", "sms-key")
    sms_provider = HttpSmsProvider.from_settings()
    assert sms_provider.is_configured is True
    sms_provider.send_code("13800000005", "654321", "bind_phone")
    req = captured_requests[0]
    assert req.full_url == "https://sms.example.com/send"
    assert req.get_method() == "POST"
    assert req.headers["Authorization"] == "Bearer sms-key"
    body = json.loads(req.data.decode("utf-8"))
    assert body["phone"] == "13800000005"
    assert "绑定手机号" in body["content"] and "654321" in body["content"]

    # 网关异常统一映射 50300
    def _raise_url_error(_request, timeout=10):
        raise urllib.error.URLError("gateway down")

    monkeypatch.setattr(urllib.request, "urlopen", _raise_url_error)
    with pytest.raises(ServiceUnavailableError) as gateway_exc:
        sms_provider.send_sms("13800000005", "内容")
    assert gateway_exc.value.code == 50300

    # 验证码通道：mock 下短信可用；生产邮件未配置 SMTP 拒绝
    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    assert is_sms_gateway_available() is True
    send_verification_code("sms", "13800000005", "111111", "reset_pwd")
    monkeypatch.setattr(settings, "verification_provider", "sms_smtp")
    monkeypatch.setattr(settings, "app_env", "production")
    with pytest.raises(ServiceUnavailableError) as mail_exc:
        send_verification_code("email", "target@example.com", "222222", "reset_pwd")
    assert mail_exc.value.code == 50300

    # 普通通知在 SMTP 可用时走真实 email=sent，短信 http 配置可用时 sms=sent
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_from", "no-reply@example.com")
    monkeypatch.setattr(settings, "app_env", "development")
    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    seed_database(db_session)
    expert = db_session.scalar(select(SysUser).where(SysUser.username == "expert_01"))
    assert expert is not None
    notification = notify_user(db_session, expert, "dispatch", "真实通道通知", "正文", channels=("in_app", "email", "sms"))
    delivery = json.loads(notification.channel_delivery_json)
    assert delivery["email"]["status"] == "sent"
    assert delivery["sms"]["status"] == "sent"
    assert delivery["sms"]["channel"] == "configured"

    # 通过 HTTP 触发找回密码短信成功发送（走 http 网关桩）
    client.post("/api/v1/auth/forgot-password/send-code", json={"channel": "sms", "target": "13800000005"}).raise_for_status()


# ---------------- storage-and-schema-baseline: 共享中文 PDF 报告边界 ----------------


def test_pdf_report_mapping_payload_veto_and_empty_opinions() -> None:
    payload = {
        "thesis_code": "SC202600002",
        "title": "中文论文题目",
        "round_no": 2,
        "avg_score": "59.99",
        "grade": "D",
        "grade_label": "不合格",
        "is_passed": False,
        "summary_comment": "经复议维持不合格结论。",
        "expert_opinions": [
            {
                "expert_alias": "专家1",
                "total_score": 99,
                "grade": "D",
                "grade_label": "不合格",
                "is_passed": False,
                "veto_triggered": True,
                "veto_reason": "学术诚信问题",
                "comment": "触发一票否决。",
                "real_name": "李教授实名",
                "organization": "保密单位",
                "email": "secret@example.com",
            }
        ],
    }
    pdf_bytes = generate_evaluation_pdf(payload)
    assert pdf_bytes.startswith(b"%PDF-")
    reader = PdfReader(io.BytesIO(pdf_bytes))
    extracted = "\n".join((page.extract_text() or "") for page in reader.pages)
    compacted = extracted.replace("\n", "")
    assert "中文论文题目" in extracted
    assert "专家1" in extracted
    assert "学术诚信问" in compacted and "学术诚信问题" in compacted
    assert "触发一票否决" in compacted
    assert "李教授实名" not in extracted
    assert "保密单位" not in extracted
    assert "secret@example.com" not in extracted
    assert b"secret@example.com" not in pdf_bytes
    assert b"\xe6\x9d\x8e\xe6\x95\x99\xe6\x8e\x88" not in pdf_bytes  # 李教授 的 UTF-8 字节不出现在原始流
    meta = reader.metadata or {}
    assert "李教授实名" not in json.dumps({k: str(v) for k, v in meta.items()}, ensure_ascii=False)

    empty_bytes = generate_evaluation_pdf({"thesis_code": "EMPTY", "title": "空明细", "expert_opinions": []})
    empty_text = "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(empty_bytes)).pages)
    assert "（无专家明细）" in empty_text
