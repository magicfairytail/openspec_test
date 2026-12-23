"""评估院端（evaluation-institute-portal）契约与边界回归测试。

覆盖 tasks 3.1：账号中心（空壳建校、校内专家必填高校、72h 临时密码与补发、专家所属高校
变更自动撤回冲突在途任务、强制下线）、指标模板版本化与特殊分制、抽检规则与批次（ceil 抽检、
结批/作废）、复审审批（驳回不退还额度）以及大屏 access_logs PV/UV 与越权 403。
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.enums import ReviewType, SamplingOutcome, ThesisStatus, UserRole
from app.core.security import decrypt_sensitive, hash_password, hmac_index
from app.db.base import utcnow
from app.db.seed import DEFAULT_DEV_PASSWORD, seed_database
from app.models.governance import (
    AccessLog,
    AuditLog,
    Notification,
    RecheckRequest,
    SchoolFeedback,
)
from app.models.org_user import College, ExpertProfile, School, SysUser
from app.models.review import ReviewAssignment, ReviewRecord, ReviewRubric
from app.models.thesis import SamplingBatch, SamplingBatchItem, SamplingRule, Thesis

ADMIN_SELF_ID_KEY = "admin"


# ---------------- helpers ----------------


def _login(tc: TestClient, account: str, password: str = DEFAULT_DEV_PASSWORD):
    return tc.post(
        "/api/v1/auth/login",
        json={"account": account, "password": password, "remember_me": False},
    )


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _admin_headers(tc: TestClient, db: Session) -> tuple[dict[str, str], SysUser]:
    seed_database(db)
    admin = db.scalar(select(SysUser).where(SysUser.username == ADMIN_SELF_ID_KEY))
    assert admin is not None
    resp = _login(tc, "admin")
    assert resp.status_code == 200, resp.text
    return _headers(resp.json()["data"]["access_token"]), admin


def _make_org(
    db: Session,
    code: str,
    *,
    city_code: str = "510100",
    profile_completed: bool = True,
) -> tuple[School, College]:
    school = School(
        school_code=code,
        school_name=f"测试高校-{code}",
        city_code=city_code,
        province="四川省",
        city_address="",
        profile_completed=profile_completed,
    )
    db.add(school)
    db.flush()
    college = College(
        school_id=school.id,
        college_code=f"C-{code}",
        college_name=f"测试学院-{code}",
    )
    db.add(college)
    db.flush()
    return school, college


def _make_thesis(
    db: Session,
    school: School,
    college: College,
    uploader: SysUser,
    code: str,
    *,
    status: str = "SUBMITTED",
    graduation_year: int = 2026,
    **extra,
):
    thesis = Thesis(
        thesis_code=code,
        school_id=school.id,
        college_id=college.id,
        uploader_user_id=uploader.id,
        title=f"测试论文-{code}",
        student_name="测试学生",
        student_no=f"NO-{code}",
        status=status,
        graduation_year=graduation_year,
        **extra,
    )
    db.add(thesis)
    db.flush()
    return thesis


def _rubric_payload(**overrides):
    payload = {
        "rubric_name": "通用评审指标模板",
        "discipline_category": "工学",
        "max_score": 100,
        "pass_score": 60,
        "grade_thresholds_json": {"A": 90, "B": 75, "C": 60, "D": 0},
        "is_default": False,
        "items": [
            {
                "level1_name": "指标一",
                "level1_weight": 60,
                "level2_name": "要素一",
                "level2_description": "要素说明一",
                "max_score": 40,
                "sort_order": 0,
            },
            {
                "level1_name": "指标一",
                "level1_weight": 60,
                "level2_name": "要素二",
                "level2_description": "要素说明二",
                "max_score": 20,
                "sort_order": 1,
            },
            {
                "level1_name": "指标二",
                "level1_weight": 40,
                "level2_name": "要素三",
                "level2_description": "要素说明三",
                "max_score": 40,
                "sort_order": 2,
            },
        ],
    }
    payload.update(overrides)
    return payload


# ---------------- 越权与鉴权 ----------------


def test_institute_endpoints_require_institute_admin(client: TestClient, db_session: Session) -> None:
    seed_database(db_session)
    endpoints = [
        ("GET", "/api/v1/institute/accounts", None),
        ("POST", "/api/v1/institute/accounts", {}),
        ("GET", "/api/v1/institute/rubrics", None),
        ("GET", "/api/v1/institute/sampling-rule", None),
        ("PUT", "/api/v1/institute/sampling-rule", {"sample_ratio": 10}),
        ("GET", "/api/v1/institute/sampling-batches", None),
        ("POST", "/api/v1/institute/sampling-batches/generate", {"graduation_year": 2026}),
        ("GET", "/api/v1/institute/rechecks", None),
        ("GET", "/api/v1/institute/dashboard/overview", None),
    ]

    # 未登录统一 40100
    for method, path, body in endpoints:
        resp = getattr(client, method.lower())(path, json=body) if body is not None else getattr(client, method.lower())(path)
        assert resp.status_code == 401, (method, path, resp.text)
        assert resp.json()["code"] == 40100

    # 其余四类非评估院角色统一 403 / 40300
    for username in ("jwc_scu", "cs_scu", "leader_01", "expert_01"):
        token = _login(client, username).json()["data"]["access_token"]
        headers = _headers(token)
        for method, path, body in endpoints:
            resp = (
                getattr(client, method.lower())(path, headers=headers, json=body)
                if body is not None
                else getattr(client, method.lower())(path, headers=headers)
            )
            assert resp.status_code == 403, (username, method, path, resp.text)
            assert resp.json()["code"] == 40300, (username, method, path)


# ---------------- 账号与权限中心 ----------------


def test_account_create_shell_school_expert_constraints_and_masking(
    client: TestClient, db_session: Session
) -> None:
    headers, admin = _admin_headers(client, db_session)
    scu = db_session.scalar(select(School).where(School.school_code == "SC10610"))
    assert scu is not None

    # 教务处缺少 city_code -> 42200
    missing_city = client.post(
        "/api/v1/institute/accounts",
        headers=headers,
        json={"username": "jwc_no_city", "real_name": "无城市教务处", "role": "academic_affairs"},
    )
    assert missing_city.status_code == 422
    assert missing_city.json()["code"] == 42200

    # 非四川省 21 市州编码 -> 42200
    bad_city = client.post(
        "/api/v1/institute/accounts",
        headers=headers,
        json={
            "username": "jwc_bad_city",
            "real_name": "非法城市教务处",
            "role": "academic_affairs",
            "city_code": "999999",
        },
    )
    assert bad_city.status_code == 422
    assert bad_city.json()["code"] == 42200

    # 创建教务处账号并自动建空壳学校
    created = client.post(
        "/api/v1/institute/accounts",
        headers=headers,
        json={
            "username": "jwc_new_uni",
            "real_name": "新校教务处",
            "role": "academic_affairs",
            "phone": "13900001111",
            "email": "Jwc.NewUni@Example.COM",
            "city_code": "510100",
            "school_code": "SC-510100-NEW",
            "school_name": "新校测试大学",
        },
    )
    assert created.status_code == 200, created.text
    data = created.json()["data"]
    assert len(data["temp_password"]) == 10
    assert data["must_change_password"] is True
    assert data["role"] == UserRole.ACADEMIC_AFFAIRS.value
    assert data["phone_masked"] == "139****1111"
    assert data["email_masked"] == "j***@example.com"
    assert data["city_code"] == "510100"
    assert "13900001111" not in json.dumps(data, ensure_ascii=False)
    assert "jwc.newuni@example.com" not in json.dumps(data, ensure_ascii=False).lower()
    expires = datetime.fromisoformat(data["initial_password_expires_at"])
    delta_hours = (expires - utcnow()).total_seconds() / 3600
    assert 71 <= delta_hours <= 73

    new_school = db_session.scalar(select(School).where(School.school_code == "SC-510100-NEW"))
    assert new_school is not None
    assert new_school.profile_completed is False
    assert new_school.city_code == "510100"
    user = db_session.get(SysUser, data["id"])
    assert user is not None
    assert user.school_id == new_school.id
    assert user.password_hash != data["temp_password"]
    assert user.phone_enc != "13900001111"
    assert decrypt_sensitive(user.phone_enc) == "13900001111"
    assert "jwc.newuni@example.com" not in (user.email_enc or "")
    assert user.email_hash == hmac_index("jwc.newuni@example.com")
    assert user.initial_password_expires_at is not None

    # 73h 临时密码可登录，但被 change_password 守卫拦截
    temp_login = _login(client, "jwc_new_uni", data["temp_password"])
    assert temp_login.status_code == 200
    assert temp_login.json()["data"]["user"]["must_change_password"] is True
    assert temp_login.json()["data"]["user"]["onboarding_required_type"] == "change_password"

    # 登录账号/手机号/邮箱唯一冲突 -> 40900
    dup_user = client.post(
        "/api/v1/institute/accounts",
        headers=headers,
        json={"username": "jwc_new_uni", "real_name": "重复", "role": "institute_admin"},
    )
    assert dup_user.status_code == 409
    assert dup_user.json()["code"] == 40900
    dup_phone = client.post(
        "/api/v1/institute/accounts",
        headers=headers,
        json={
            "username": "jwc_dup_phone",
            "real_name": "重复手机",
            "role": "institute_admin",
            "phone": "13900001111",
        },
    )
    assert dup_phone.status_code == 409
    assert dup_phone.json()["code"] == 40900
    dup_email = client.post(
        "/api/v1/institute/accounts",
        headers=headers,
        json={
            "username": "jwc_dup_email",
            "real_name": "重复邮箱",
            "role": "institute_admin",
            "email": "  JWC.NEWUNI@example.com ",
        },
    )
    assert dup_email.status_code == 409
    assert dup_email.json()["code"] == 40900

    # 校内专家未指定 school_id -> 42200 + 精确提示
    missing_school = client.post(
        "/api/v1/institute/accounts",
        headers=headers,
        json={"username": "expert_no_school", "real_name": "无校专家", "role": "expert"},
    )
    assert missing_school.status_code == 422
    assert missing_school.json()["code"] == 42200
    assert missing_school.json()["message"] == "校内专家必须指定所属高校以保障同校回避"

    missing_school_leader = client.post(
        "/api/v1/institute/accounts",
        headers=headers,
        json={
            "username": "leader_no_school",
            "real_name": "无校组长",
            "role": "expert_leader",
            "is_external": False,
        },
    )
    assert missing_school_leader.status_code == 422
    assert missing_school_leader.json()["code"] == 42200

    # 指定 school_id 创建专家 -> 档案记录 school_id
    expert_resp = client.post(
        "/api/v1/institute/accounts",
        headers=headers,
        json={
            "username": "expert_with_school",
            "real_name": "有校专家",
            "role": "expert",
            "school_id": scu.id,
            "major_field": "计算机科学与技术",
        },
    )
    assert expert_resp.status_code == 200, expert_resp.text
    expert_data = expert_resp.json()["data"]
    assert expert_data["school_id"] == scu.id
    assert expert_data["is_external"] is False
    profile = db_session.scalar(
        select(ExpertProfile).where(ExpertProfile.user_id == expert_data["id"])
    )
    assert profile is not None
    assert profile.school_id == scu.id
    assert profile.is_external is False
    assert profile.major_field == "计算机科学与技术"
    assert profile.organization == scu.school_name

    # 校外专家可不填 school_id
    external_resp = client.post(
        "/api/v1/institute/accounts",
        headers=headers,
        json={
            "username": "leader_external",
            "real_name": "校外组长",
            "role": "expert_leader",
            "is_external": True,
        },
    )
    assert external_resp.status_code == 200, external_resp.text
    external_profile = db_session.scalar(
        select(ExpertProfile).where(ExpertProfile.user_id == external_resp.json()["data"]["id"])
    )
    assert external_profile is not None
    assert external_profile.is_external is True
    assert external_profile.school_id is None

    # 账号列表：分页、筛选与脱敏
    listed = client.get(
        "/api/v1/institute/accounts?role=expert&keyword=有校专家&page=1&page_size=1",
        headers=headers,
    )
    assert listed.status_code == 200
    page_data = listed.json()["data"]
    assert page_data["total"] == 1
    assert page_data["page"] == 1
    assert page_data["page_size"] == 1
    assert page_data["items"][0]["username"] == "expert_with_school"
    assert page_data["items"][0]["phone_masked"] is None
    assert "phone_enc" not in page_data["items"][0]
    assert "email_enc" not in page_data["items"][0]

    # 更新姓名/状态；不存在账号 40400
    updated = client.put(
        f"/api/v1/institute/accounts/{expert_data['id']}",
        headers=headers,
        json={"real_name": "改名专家", "status": 0},
    )
    assert updated.status_code == 200
    assert updated.json()["data"]["real_name"] == "改名专家"
    assert updated.json()["data"]["status"] == 0
    assert updated.json()["data"]["revoked_conflict_assignments"] == 0

    missing = client.put(
        "/api/v1/institute/accounts/999999",
        headers=headers,
        json={"real_name": "不存在"},
    )
    assert missing.status_code == 404
    assert missing.json()["code"] == 40400

    # 禁止自锁：管理员禁用自己 -> 40000
    self_disable = client.put(
        f"/api/v1/institute/accounts/{admin.id}",
        headers=headers,
        json={"status": 0},
    )
    assert self_disable.status_code == 400
    assert self_disable.json()["code"] == 40000


def test_expert_school_change_revokes_conflicting_assignments(
    client: TestClient, db_session: Session
) -> None:
    headers, admin = _admin_headers(client, db_session)
    school_a, college_a = _make_org(db_session, "SC-EXP-A")
    school_b, college_b = _make_org(db_session, "SC-EXP-B")
    leader = db_session.scalar(select(SysUser).where(SysUser.username == "leader_01"))
    assert leader is not None

    expert_resp = client.post(
        "/api/v1/institute/accounts",
        headers=headers,
        json={
            "username": "expert_move",
            "real_name": "变更专家",
            "role": "expert",
            "school_id": school_a.id,
        },
    )
    assert expert_resp.status_code == 200, expert_resp.text
    expert_id = expert_resp.json()["data"]["id"]
    seed_rubric = db_session.scalar(select(ReviewRubric).limit(1))

    # 论文 1（高校 B）：pending 在途冲突任务，目标人数 2 必须保持不变
    thesis_conflict = _make_thesis(
        db_session,
        school_b,
        college_b,
        admin,
        "CONFLICT-1",
        status=ThesisStatus.REVIEWING.value,
        current_round_target_experts=2,
    )
    pending_conflict = ReviewAssignment(
        thesis_id=thesis_conflict.id,
        expert_user_id=expert_id,
        assigned_by=leader.id,
        round_no=1,
        status="pending",
        rubric_id=seed_rubric.id if seed_rubric else None,
    )
    # 论文 2（高校 B）：draft 在途冲突任务
    thesis_conflict_draft = _make_thesis(
        db_session,
        school_b,
        college_b,
        admin,
        "CONFLICT-2",
        status=ThesisStatus.REVIEWING.value,
        current_round_target_experts=2,
    )
    draft_conflict = ReviewAssignment(
        thesis_id=thesis_conflict_draft.id,
        expert_user_id=expert_id,
        assigned_by=leader.id,
        round_no=1,
        status="draft",
    )
    # 论文 3（高校 A）：无冲突，保持不变
    thesis_same_school = _make_thesis(
        db_session, school_a, college_a, admin, "SAME-1", status=ThesisStatus.REVIEWING.value
    )
    pending_same = ReviewAssignment(
        thesis_id=thesis_same_school.id,
        expert_user_id=expert_id,
        assigned_by=leader.id,
        round_no=1,
        status="pending",
    )
    # 论文 4（高校 B）：已提交历史任务，保持只读留存
    thesis_submitted = _make_thesis(
        db_session, school_b, college_b, admin, "SUBMITTED-1", status=ThesisStatus.REVIEWING.value
    )
    submitted_assignment = ReviewAssignment(
        thesis_id=thesis_submitted.id,
        expert_user_id=expert_id,
        assigned_by=leader.id,
        round_no=1,
        status="submitted",
    )
    # 其他专家的在途任务不被打扰
    other_expert = db_session.scalar(select(SysUser).where(SysUser.username == "expert_01"))
    assert other_expert is not None
    other_assignment = ReviewAssignment(
        thesis_id=thesis_conflict.id,
        expert_user_id=other_expert.id,
        assigned_by=leader.id,
        round_no=1,
        status="pending",
    )
    db_session.add_all(
        [
            pending_conflict,
            draft_conflict,
            pending_same,
            submitted_assignment,
            other_assignment,
        ]
    )
    db_session.flush()
    submitted_record = ReviewRecord(
        assignment_id=submitted_assignment.id,
        rubric_id=seed_rubric.id,
        comment="历史提交评议记录",
        is_draft=False,
        submitted_at=utcnow(),
    )
    db_session.add(submitted_record)
    db_session.commit()

    leader_notif_before = int(
        db_session.scalar(
            select(func.count(Notification.id)).where(Notification.recipient_user_id == leader.id)
        )
        or 0
    )
    expert_notif_before = int(
        db_session.scalar(
            select(func.count(Notification.id)).where(Notification.recipient_user_id == expert_id)
        )
        or 0
    )

    resp = client.put(
        f"/api/v1/institute/accounts/{expert_id}",
        headers=headers,
        json={"school_id": school_b.id},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["school_id"] == school_b.id
    assert data["revoked_conflict_assignments"] == 2

    db_session.refresh(pending_conflict)
    db_session.refresh(draft_conflict)
    db_session.refresh(pending_same)
    db_session.refresh(submitted_assignment)
    db_session.refresh(other_assignment)
    db_session.refresh(thesis_conflict)
    db_session.refresh(thesis_conflict_draft)
    db_session.refresh(submitted_record)

    for conflicted in (pending_conflict, draft_conflict):
        assert conflicted.status == "cancelled"
        assert conflicted.revoked_reason == "专家所属高校变更触发同校回避"
        assert conflicted.revoked_at is not None
    assert pending_same.status == "pending"
    assert submitted_assignment.status == "submitted"
    assert other_assignment.status == "pending"
    assert thesis_conflict.current_round_target_experts == 2
    assert thesis_conflict.status == ThesisStatus.REVIEWING.value
    assert thesis_conflict_draft.current_round_target_experts == 2
    assert thesis_conflict_draft.status == ThesisStatus.REVIEWING.value
    assert submitted_record.comment == "历史提交评议记录"

    profile = db_session.scalar(
        select(ExpertProfile).where(ExpertProfile.user_id == expert_id)
    )
    assert profile is not None
    assert profile.school_id == school_b.id

    # 通知组长与专家，并写审计日志
    leader_notifs = list(
        db_session.scalars(
            select(Notification).where(
                Notification.recipient_user_id == leader.id,
                Notification.category == "in_transit_cancel",
            )
        )
    )
    assert len(leader_notifs) == 2
    assert all("同校回避" in item.content and "补派" in item.content for item in leader_notifs)
    expert_notifs = list(
        db_session.scalars(
            select(Notification).where(
                Notification.recipient_user_id == expert_id,
                Notification.category == "in_transit_cancel",
            )
        )
    )
    assert len(expert_notifs) == 2
    assert int(
        db_session.scalar(
            select(func.count(Notification.id)).where(Notification.recipient_user_id == leader.id)
        )
        or 0
    ) == leader_notif_before + 2
    assert int(
        db_session.scalar(
            select(func.count(Notification.id)).where(Notification.recipient_user_id == expert_id)
        )
        or 0
    ) == expert_notif_before + 2

    revoke_audits = list(
        db_session.scalars(
            select(AuditLog).where(AuditLog.action == "revoke_conflict_assignment")
        )
    )
    assert len(revoke_audits) == 2
    assert all("同校回避" in (item.detail_json or "") for item in revoke_audits)


def test_force_logout_and_reset_password_semantics(
    client: TestClient, db_session: Session
) -> None:
    headers, admin = _admin_headers(client, db_session)
    jwc = db_session.scalar(select(SysUser).where(SysUser.username == "jwc_scu"))
    assert jwc is not None
    original_password_hash = jwc.password_hash
    original_token_version = int(jwc.token_version or 0)

    tokens = _login(client, "jwc_scu").json()["data"]
    old_headers = _headers(tokens["access_token"])

    # 强制下线：仅 token_version += 1，旧 access/refresh 立即 401，原密码与档案不变
    forced = client.post(
        f"/api/v1/institute/accounts/{jwc.id}/force-logout", headers=headers, json={}
    )
    assert forced.status_code == 200, forced.text
    assert forced.json()["data"] == {
        "user_id": jwc.id,
        "token_version": original_token_version + 1,
    }
    assert client.get("/api/v1/auth/me", headers=old_headers).status_code == 401
    assert (
        client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code
        == 401
    )
    db_session.refresh(jwc)
    assert int(jwc.token_version) == original_token_version + 1
    assert jwc.password_hash == original_password_hash
    assert jwc.must_change_password is False
    assert jwc.school is not None and jwc.school.profile_completed is True
    assert jwc.initial_password_expires_at is None
    # 原密码仍可正常重新登录
    relogin = _login(client, "jwc_scu")
    assert relogin.status_code == 200
    assert relogin.json()["data"]["user"]["must_change_password"] is False
    assert db_session.scalar(
        select(func.count(AuditLog.id)).where(
            AuditLog.action == "force_logout", AuditLog.resource_id == str(jwc.id)
        )
    ) == 1

    # 禁止对自己执行强制下线/重置密码 -> 40000
    self_force = client.post(
        f"/api/v1/institute/accounts/{admin.id}/force-logout", headers=headers, json={}
    )
    assert self_force.status_code == 400
    assert self_force.json()["code"] == 40000
    self_reset = client.post(
        f"/api/v1/institute/accounts/{admin.id}/reset-password", headers=headers, json={}
    )
    assert self_reset.status_code == 400
    assert self_reset.json()["code"] == 40000

    # 重置/补发临时密码：新 72h 随机密码 + token_version += 1 + 解锁 + 不改 profile_completed
    active_tokens = _login(client, "jwc_scu").json()["data"]
    jwc.failed_login_count = 5
    jwc.locked_until = utcnow() + timedelta(minutes=10)
    db_session.commit()
    current_token_version = int(jwc.token_version)
    reset = client.post(
        f"/api/v1/institute/accounts/{jwc.id}/reset-password", headers=headers, json={}
    )
    assert reset.status_code == 200, reset.text
    reset_data = reset.json()["data"]
    assert reset_data["reset"] is True
    assert reset_data["must_change_password"] is True
    assert len(reset_data["temp_password"]) == 10
    expires = datetime.fromisoformat(reset_data["initial_password_expires_at"])
    delta_hours = (expires - utcnow()).total_seconds() / 3600
    assert 71 <= delta_hours <= 73

    db_session.refresh(jwc)
    assert int(jwc.token_version) == current_token_version + 1
    assert jwc.must_change_password is True
    assert jwc.failed_login_count == 0
    assert jwc.locked_until is None
    assert jwc.school is not None and jwc.school.profile_completed is True
    assert client.get("/api/v1/auth/me", headers=_headers(active_tokens["access_token"])).status_code == 401
    assert (
        client.post(
            "/api/v1/auth/refresh", json={"refresh_token": active_tokens["refresh_token"]}
        ).status_code
        == 401
    )
    assert _login(client, "jwc_scu").status_code == 401
    temp_login = _login(client, "jwc_scu", reset_data["temp_password"])
    assert temp_login.status_code == 200
    assert temp_login.json()["data"]["user"]["onboarding_required_type"] == "change_password"

    # 不存在账号 -> 40400
    missing_reset = client.post(
        "/api/v1/institute/accounts/999999/reset-password", headers=headers, json={}
    )
    assert missing_reset.status_code == 404
    assert missing_reset.json()["code"] == 40400
    missing_force = client.post(
        "/api/v1/institute/accounts/999999/force-logout", headers=headers, json={}
    )
    assert missing_force.status_code == 404
    assert missing_force.json()["code"] == 40400


# ---------------- 评审指标模板 ----------------


def test_rubric_validation_clinical_preset_and_version_clone(
    client: TestClient, db_session: Session
) -> None:
    headers, admin = _admin_headers(client, db_session)
    seeded = client.get("/api/v1/institute/rubrics?page_size=100", headers=headers)
    assert seeded.status_code == 200
    seeded_data = seeded.json()["data"]
    assert seeded_data["page_size"] == 100
    assert seeded_data["total"] >= 2
    clinical_seed = next(
        item for item in seeded_data["items"] if item["discipline_category"] == "医学"
    )
    assert clinical_seed["pass_score"] == 7.0
    assert clinical_seed["grade_thresholds_json"] == {"A": 9, "B": 8, "C": 7, "D": 0}

    # 阈值 C != pass_score -> 42200
    bad_c = client.post(
        "/api/v1/institute/rubrics",
        headers=headers,
        json=_rubric_payload(
            grade_thresholds_json={"A": 90, "B": 75, "C": 65, "D": 0},
            pass_score=60,
        ),
    )
    assert bad_c.status_code == 422
    assert bad_c.json()["code"] == 42200

    # D != 0 -> 42200
    bad_d = client.post(
        "/api/v1/institute/rubrics",
        headers=headers,
        json=_rubric_payload(
            grade_thresholds_json={"A": 90, "B": 75, "C": 60, "D": 5},
        ),
    )
    assert bad_d.status_code == 422
    assert bad_d.json()["code"] == 42200

    # 一级权重与下属二级满分之和不一致 -> 42200
    bad_weight = client.post(
        "/api/v1/institute/rubrics",
        headers=headers,
        json=_rubric_payload(
            items=[
                {
                    "level1_name": "指标一",
                    "level1_weight": 60,
                    "level2_name": "要素一",
                    "max_score": 50,
                    "sort_order": 0,
                },
                {
                    "level1_name": "指标二",
                    "level1_weight": 40,
                    "level2_name": "要素二",
                    "max_score": 40,
                    "sort_order": 1,
                },
            ]
        ),
    )
    assert bad_weight.status_code == 422
    assert bad_weight.json()["code"] == 42200

    # 一级权重总和 != max_score -> 42200
    bad_total = client.post(
        "/api/v1/institute/rubrics",
        headers=headers,
        json=_rubric_payload(
            items=[
                {
                    "level1_name": "指标一",
                    "level1_weight": 60,
                    "level2_name": "要素一",
                    "max_score": 60,
                    "sort_order": 0,
                },
                {
                    "level1_name": "指标二",
                    "level1_weight": 30,
                    "level2_name": "要素二",
                    "max_score": 30,
                    "sort_order": 1,
                },
            ]
        ),
    )
    assert bad_total.status_code == 422
    assert bad_total.json()["code"] == 42200

    # 临床医学 9/8/7/0 特殊分制（max_score=9, pass_score=7）
    clinical = client.post(
        "/api/v1/institute/rubrics",
        headers=headers,
        json={
            "rubric_name": "临床医学与护理学评审模板",
            "discipline_category": "临床医学",
            "max_score": 9,
            "pass_score": 7,
            "grade_thresholds_json": {"A": 9, "B": 8, "C": 7, "D": 0},
            "is_default": True,
            "items": [
                {
                    "level1_name": "临床实践能力",
                    "level1_weight": 5,
                    "level2_name": "病例分析",
                    "level2_description": "病例分析能力",
                    "max_score": 3,
                    "sort_order": 0,
                },
                {
                    "level1_name": "临床实践能力",
                    "level1_weight": 5,
                    "level2_name": "基本操作",
                    "level2_description": "临床操作规范",
                    "max_score": 2,
                    "sort_order": 1,
                },
                {
                    "level1_name": "学术规范",
                    "level1_weight": 4,
                    "level2_name": "科研诚信",
                    "level2_description": "学术诚信与规范",
                    "max_score": 4,
                    "sort_order": 2,
                },
            ],
        },
    )
    assert clinical.status_code == 200, clinical.text
    clinical_data = clinical.json()["data"]
    assert clinical_data["version"] == 1
    assert clinical_data["pass_score"] == 7.0
    assert clinical_data["max_score"] == 9.0
    assert clinical_data["grade_thresholds_json"] == {"A": 9, "B": 8, "C": 7, "D": 0}
    assert len(clinical_data["items"]) == 3
    stored = db_session.get(ReviewRubric, clinical_data["id"])
    assert stored is not None
    assert json.loads(stored.grade_thresholds_json or "{}") == {"A": 9, "B": 8, "C": 7, "D": 0}
    assert stored.pass_score == Decimal("7.00")

    # 未被引用模板：原地更新
    created = client.post(
        "/api/v1/institute/rubrics",
        headers=headers,
        json=_rubric_payload(rubric_name="待更新模板", discipline_category="艺术学"),
    )
    assert created.status_code == 200, created.text
    original_id = created.json()["data"]["id"]
    inplace = client.put(
        f"/api/v1/institute/rubrics/{original_id}",
        headers=headers,
        json=_rubric_payload(rubric_name="已原地更新模板", discipline_category="艺术学"),
    )
    assert inplace.status_code == 200
    assert inplace.json()["data"]["id"] == original_id
    assert inplace.json()["data"]["version"] == 1
    assert inplace.json()["data"]["rubric_name"] == "已原地更新模板"

    # 已被引用模板：自动克隆 version + 1，旧版本停用只读，is_default 继承
    reusable = client.post(
        "/api/v1/institute/rubrics",
        headers=headers,
        json=_rubric_payload(
            rubric_name="被引用模板",
            discipline_category="理学",
            is_default=True,
        ),
    )
    assert reusable.status_code == 200, reusable.text
    rubric_id = reusable.json()["data"]["id"]
    school, college = _make_org(db_session, "SC-RUBRIC")
    thesis = _make_thesis(db_session, school, college, admin, "RUBRIC-REF", status="SAMPLED")
    expert = db_session.scalar(select(SysUser).where(SysUser.username == "expert_01"))
    assert expert is not None
    db_session.add(
        ReviewAssignment(
            thesis_id=thesis.id,
            expert_user_id=expert.id,
            assigned_by=admin.id,
            round_no=1,
            status="pending",
            rubric_id=rubric_id,
        )
    )
    db_session.commit()

    updated_payload = _rubric_payload(
        rubric_name="被引用模板",
        discipline_category="理学",
        pass_score=65,
        grade_thresholds_json={"A": 90, "B": 75, "C": 65, "D": 0},
        is_default=True,
    )
    cloned = client.put(
        f"/api/v1/institute/rubrics/{rubric_id}",
        headers=headers,
        json=updated_payload,
    )
    assert cloned.status_code == 200, cloned.text
    cloned_data = cloned.json()["data"]
    assert cloned_data["id"] != rubric_id
    assert cloned_data["version"] == 2
    assert cloned_data["parent_rubric_id"] == rubric_id
    assert cloned_data["pass_score"] == 65.0
    assert cloned_data["is_default"] is True
    assert cloned_data["status"] == 1
    assert cloned_data["discipline_category"] == "理学"

    db_session.expire_all()
    old = db_session.get(ReviewRubric, rubric_id)
    assert old is not None
    assert old.status == 0
    assert old.is_default is False
    assert old.version == 1
    assert old.pass_score == Decimal("60.00")
    assert json.loads(old.grade_thresholds_json or "{}") == {"A": 90, "B": 75, "C": 60, "D": 0}

    # 模板列表分页与学科筛选
    filtered = client.get(
        "/api/v1/institute/rubrics?discipline_category=理学&page=1&page_size=10",
        headers=headers,
    )
    assert filtered.status_code == 200
    filtered_data = filtered.json()["data"]
    assert filtered_data["total"] == 2
    assert {item["id"] for item in filtered_data["items"]} == {rubric_id, cloned_data["id"]}

    missing = client.put(
        "/api/v1/institute/rubrics/999999", headers=headers, json=_rubric_payload()
    )
    assert missing.status_code == 404
    assert missing.json()["code"] == 40400


# ---------------- 抽检规则与批次 ----------------


def _create_org_admin_token(client: TestClient, db_session: Session):
    return _admin_headers(client, db_session)


def test_sampling_rule_validation_and_batch_generation(
    client: TestClient, db_session: Session
) -> None:
    headers, admin = _create_org_admin_token(client, db_session)
    scu = db_session.scalar(select(School).where(School.school_code == "SC10610"))
    assert scu is not None
    college = db_session.scalar(select(College).where(College.school_id == scu.id))
    assert college is not None
    other_school, other_college = _make_org(db_session, "SC-OTHER-CITY", city_code="510700")

    # 默认规则（空库）安全返回
    default_rule = client.get("/api/v1/institute/sampling-rule", headers=headers)
    assert default_rule.status_code == 200
    assert default_rule.json()["data"]["sample_ratio"] == 10.0

    for bad_body in (
        {},
        {"sample_ratio": 0},
        {"sample_ratio": 101},
        {"sample_ratio": 20, "region_filter": "999999"},
    ):
        bad = client.put("/api/v1/institute/sampling-rule", headers=headers, json=bad_body)
        assert bad.status_code == 422, bad_body
        assert bad.json()["code"] == 42200

    saved = client.put(
        "/api/v1/institute/sampling-rule",
        headers=headers,
        json={
            "rule_name": "成都市 20% 抽检",
            "sample_ratio": 20,
            "region_filter": "510100",
            "school_filter": None,
            "major_filter": None,
        },
    )
    assert saved.status_code == 200, saved.text
    rule_data = saved.json()["data"]
    assert rule_data["sample_ratio"] == 20.0
    assert rule_data["region_filter"] == "510100"
    assert rule_data["is_active"] is True
    assert rule_data["updated_by"] == admin.id
    fetched = client.get("/api/v1/institute/sampling-rule", headers=headers)
    assert fetched.json()["data"]["id"] == rule_data["id"]
    assert fetched.json()["data"]["sample_ratio"] == 20.0

    # 7 篇 2026 届成都市 SUBMITTED 候选；另有越界样本不得被抽中
    candidates = [
        _make_thesis(db_session, scu, college, admin, f"CEIL-{i:02d}", status="SUBMITTED")
        for i in range(7)
    ]
    excluded_city = _make_thesis(
        db_session, other_school, other_college, admin, "EXCL-CITY", status="SUBMITTED"
    )
    excluded_year = _make_thesis(
        db_session, scu, college, admin, "EXCL-YEAR", status="SUBMITTED", graduation_year=2027
    )
    excluded_draft = _make_thesis(
        db_session, scu, college, admin, "EXCL-DRAFT", status="DRAFT"
    )
    excluded_deleted = _make_thesis(
        db_session, scu, college, admin, "EXCL-DEL", status="SUBMITTED", is_deleted=True
    )
    db_session.commit()

    generated = client.post(
        "/api/v1/institute/sampling-batches/generate",
        headers=headers,
        json={"graduation_year": 2026},
    )
    assert generated.status_code == 200, generated.text
    gen_data = generated.json()["data"]
    assert gen_data["graduation_year"] == 2026
    assert gen_data["total_candidates"] == 7
    assert gen_data["sampled_count"] == 2  # ceil(7 * 20 / 100) = 2
    assert gen_data["not_sampled_count"] == 5
    assert gen_data["batch_code"]

    batch = db_session.get(SamplingBatch, gen_data["batch_id"])
    assert batch is not None
    assert batch.status == "active"
    assert batch.total_candidates == 7
    assert batch.sampled_count == 2
    assert batch.graduation_year == 2026
    assert batch.created_by == admin.id
    assert json.loads(batch.filter_snapshot_json)["region_filter"] == "510100"

    items = list(
        db_session.scalars(
            select(SamplingBatchItem).where(SamplingBatchItem.batch_id == batch.id)
        )
    )
    assert len(items) == 7
    assert sum(1 for item in items if item.outcome == SamplingOutcome.SAMPLED.value) == 2
    assert sum(1 for item in items if item.outcome == SamplingOutcome.NOT_SAMPLED.value) == 5

    db_session.expire_all()
    for thesis in candidates:
        refreshed = db_session.get(Thesis, thesis.id)
        assert refreshed is not None
        assert refreshed.sampling_batch_id == batch.id
        assert refreshed.status in (ThesisStatus.SAMPLED.value, ThesisStatus.NOT_SAMPLED.value)
    sampled_theses = [
        db_session.get(Thesis, thesis.id) for thesis in candidates
    ]
    assert sum(1 for item in sampled_theses if item and item.status == "SAMPLED") == 2
    assert sum(1 for item in sampled_theses if item and item.status == "NOT_SAMPLED") == 5
    for untouched in (
        excluded_city.id,
        excluded_year.id,
        excluded_draft.id,
        excluded_deleted.id,
    ):
        thesis = db_session.get(Thesis, untouched)
        assert thesis is not None
        assert thesis.sampling_batch_id is None
        assert thesis.status in ("SUBMITTED", "DRAFT")

    # 每篇论文状态流转均有审计
    transition_audits = int(
        db_session.scalar(
            select(func.count(AuditLog.id)).where(AuditLog.action == "thesis_status_transition")
        )
        or 0
    )
    assert transition_audits >= 7

    # 通知全体启用组长（seed 中 leader_01）
    leader = db_session.scalar(select(SysUser).where(SysUser.username == "leader_01"))
    assert leader is not None
    batch_notifs = list(
        db_session.scalars(
            select(Notification).where(
                Notification.recipient_user_id == leader.id,
                Notification.category == "new_batch",
            )
        )
    )
    assert len(batch_notifs) == 1
    assert gen_data["batch_code"] in batch_notifs[0].content
    assert "2 篇" in batch_notifs[0].content

    # 二次立即生成：无候选 -> 40000
    no_candidates = client.post(
        "/api/v1/institute/sampling-batches/generate",
        headers=headers,
        json={"graduation_year": 2026},
    )
    assert no_candidates.status_code == 400
    assert no_candidates.json()["code"] == 40000

    # 同届逾期补报 1 篇 -> 独立补抽批次 ceil(max(1, 0.2)) = 1
    late = _make_thesis(db_session, scu, college, admin, "LATE-01", status="SUBMITTED")
    db_session.commit()
    supplement = client.post(
        "/api/v1/institute/sampling-batches/generate",
        headers=headers,
        json={"graduation_year": 2026},
    )
    assert supplement.status_code == 200, supplement.text
    sup_data = supplement.json()["data"]
    assert sup_data["batch_id"] != gen_data["batch_id"]
    assert sup_data["total_candidates"] == 1
    assert sup_data["sampled_count"] == 1
    assert sup_data["not_sampled_count"] == 0
    late_row = db_session.get(Thesis, late.id)
    assert late_row is not None
    assert late_row.status == ThesisStatus.SAMPLED.value
    assert late_row.sampling_batch_id == sup_data["batch_id"]

    # 批次列表与明细
    batches = client.get(
        "/api/v1/institute/sampling-batches?graduation_year=2026&status=active&page=1&page_size=10",
        headers=headers,
    )
    assert batches.status_code == 200
    batch_page = batches.json()["data"]
    assert batch_page["total"] == 2
    assert {item["id"] for item in batch_page["items"]} == {
        gen_data["batch_id"],
        sup_data["batch_id"],
    }
    sampled_items_resp = client.get(
        f"/api/v1/institute/sampling-batches/{batch.id}/items?outcome=sampled&page=1&page_size=10",
        headers=headers,
    )
    assert sampled_items_resp.status_code == 200
    sampled_items = sampled_items_resp.json()["data"]
    assert sampled_items["total"] == 2
    assert all(item["outcome"] == "sampled" for item in sampled_items["items"])
    assert all(item["thesis_code"] and item["school_name"] for item in sampled_items["items"])

    all_items = client.get(
        f"/api/v1/institute/sampling-batches/{batch.id}/items?page=1&page_size=5",
        headers=headers,
    )
    assert all_items.status_code == 200
    assert all_items.json()["data"]["total"] == 7
    assert len(all_items.json()["data"]["items"]) == 5

    assert (
        client.get("/api/v1/institute/sampling-batches/999999/items", headers=headers).status_code
        == 404
    )
    bad_status = client.get(
        "/api/v1/institute/sampling-batches?status=unknown", headers=headers
    )
    assert bad_status.status_code == 422
    assert bad_status.json()["code"] == 42200


def test_sampling_uses_secrets_system_random(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, admin = _admin_headers(client, db_session)
    scu = db_session.scalar(select(School).where(School.school_code == "SC10610"))
    assert scu is not None
    college = db_session.scalar(select(College).where(College.school_id == scu.id))
    assert college is not None

    # 3 篇候选、33.34% -> ceil(1.0002) = 2，桩函数固定取最后 2 个主键
    theses = [
        _make_thesis(db_session, scu, college, admin, f"RNG-{i:02d}", status="SUBMITTED")
        for i in range(3)
    ]
    db_session.commit()
    client.put(
        "/api/v1/institute/sampling-rule",
        headers=headers,
        json={"sample_ratio": 33.34},
    )

    calls: dict[str, object] = {}

    class FakeSystemRandom:
        def sample(self, population, k):
            population_list = list(population)
            calls["sample"] = (population_list, k)
            return population_list[-k:]

        def shuffle(self, seq):
            pass

    monkeypatch.setattr(secrets, "SystemRandom", FakeSystemRandom)

    resp = client.post(
        "/api/v1/institute/sampling-batches/generate",
        headers=headers,
        json={"graduation_year": 2026},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["sampled_count"] == 2
    population, k = calls["sample"]
    assert population == sorted(id_ for id_ in population)
    assert k == 2
    db_session.expire_all()
    odds = [db_session.get(Thesis, item.id).status for item in theses]
    assert odds == ["NOT_SAMPLED", "SAMPLED", "SAMPLED"]


def test_batch_void_and_close_transitions(client: TestClient, db_session: Session) -> None:
    headers, admin = _admin_headers(client, db_session)
    scu = db_session.scalar(select(School).where(School.school_code == "SC10610"))
    assert scu is not None
    college = db_session.scalar(select(College).where(College.school_id == scu.id))
    assert college is not None
    leader = db_session.scalar(select(SysUser).where(SysUser.username == "leader_01"))
    expert = db_session.scalar(select(SysUser).where(SysUser.username == "expert_01"))
    assert leader is not None and expert is not None

    client.put(
        "/api/v1/institute/sampling-rule",
        headers=headers,
        json={"sample_ratio": 100},
    )

    batch_theses = [
        _make_thesis(db_session, scu, college, admin, f"VOID-{i:02d}", status="SUBMITTED")
        for i in range(3)
    ]
    db_session.commit()
    generated = client.post(
        "/api/v1/institute/sampling-batches/generate",
        headers=headers,
        json={"graduation_year": 2026},
    )
    assert generated.status_code == 200, generated.text
    batch1_id = generated.json()["data"]["batch_id"]
    assert generated.json()["data"]["sampled_count"] == 3

    # 作废原因必填
    missing_reason = client.post(
        f"/api/v1/institute/sampling-batches/{batch1_id}/void",
        headers=headers,
        json={},
    )
    assert missing_reason.status_code == 422
    assert missing_reason.json()["code"] == 42200

    # 正常作废：未派发批次 -> voided，论文原子回退 SUBMITTED，明细保留
    voided = client.post(
        f"/api/v1/institute/sampling-batches/{batch1_id}/void",
        headers=headers,
        json={"reason": "误抽批次"},
    )
    assert voided.status_code == 200, voided.text
    assert voided.json()["data"] == {
        "batch_id": batch1_id,
        "status": "voided",
        "reverted_count": 3,
    }
    batch1 = db_session.get(SamplingBatch, batch1_id)
    assert batch1 is not None
    assert batch1.status == "voided"
    assert batch1.voided_by == admin.id
    assert batch1.voided_at is not None
    assert batch1.void_reason == "误抽批次"
    retained_items = list(
        db_session.scalars(
            select(SamplingBatchItem).where(SamplingBatchItem.batch_id == batch1_id)
        )
    )
    assert len(retained_items) == 3
    db_session.expire_all()
    for thesis in batch_theses:
        refreshed = db_session.get(Thesis, thesis.id)
        assert refreshed is not None
        assert refreshed.status == "SUBMITTED"
        assert refreshed.sampling_batch_id is None

    # 已作废批次不得再次作废或结批
    again = client.post(
        f"/api/v1/institute/sampling-batches/{batch1_id}/void",
        headers=headers,
        json={"reason": "再次作废"},
    )
    assert again.status_code == 409
    assert again.json()["code"] == 40901
    close_voided = client.post(
        f"/api/v1/institute/sampling-batches/{batch1_id}/close", headers=headers, json={}
    )
    assert close_voided.status_code == 409
    assert close_voided.json()["code"] == 40901

    # 回退后可重新参抽；曾派发（含随后回到 SAMPLED）批次禁止作废
    batch2_resp = client.post(
        "/api/v1/institute/sampling-batches/generate",
        headers=headers,
        json={"graduation_year": 2026},
    )
    assert batch2_resp.status_code == 200
    batch2_id = batch2_resp.json()["data"]["batch_id"]
    conflict_thesis = db_session.get(Thesis, batch_theses[0].id)
    assert conflict_thesis is not None
    db_session.add(
        ReviewAssignment(
            thesis_id=conflict_thesis.id,
            expert_user_id=expert.id,
            assigned_by=leader.id,
            round_no=1,
            status="cancelled",
        )
    )
    conflict_thesis.status = "SAMPLED"
    conflict_thesis.review_type = ReviewType.RECHECK.value
    db_session.commit()

    void_dispatched = client.post(
        f"/api/v1/institute/sampling-batches/{batch2_id}/void",
        headers=headers,
        json={"reason": "尝试作废已派发批次"},
    )
    assert void_dispatched.status_code == 409
    assert void_dispatched.json()["code"] == 40901
    batch2 = db_session.get(SamplingBatch, batch2_id)
    assert batch2 is not None and batch2.status == "active"

    # 未达终态拒结批
    db_session.expire_all()
    t0 = db_session.get(Thesis, batch_theses[0].id)
    t1 = db_session.get(Thesis, batch_theses[1].id)
    t2 = db_session.get(Thesis, batch_theses[2].id)
    assert t0 and t1 and t2
    t0.status = "PASSED"
    t1.status = "PASSED"
    t2.status = "REVIEWING"
    db_session.commit()
    refused_close = client.post(
        f"/api/v1/institute/sampling-batches/{batch2_id}/close", headers=headers, json={}
    )
    assert refused_close.status_code == 409
    assert refused_close.json()["code"] == 40901
    assert refused_close.json()["message"] == "批次内尚有未达终态的抽中论文，暂不可结批"

    # 抽中论文非 SAMPLED 时同样禁止作废
    void_not_sampled = client.post(
        f"/api/v1/institute/sampling-batches/{batch2_id}/void",
        headers=headers,
        json={"reason": "状态不符"},
    )
    assert void_not_sampled.status_code == 409
    assert void_not_sampled.json()["code"] == 40901

    # 全部抽中论文达终态（PASSED / RECTIFIED_CLOSED）允许结批
    t2.status = "RECTIFIED_CLOSED"
    db_session.commit()
    closed = client.post(
        f"/api/v1/institute/sampling-batches/{batch2_id}/close", headers=headers, json={}
    )
    assert closed.status_code == 200, closed.text
    close_data = closed.json()["data"]
    assert close_data["batch_id"] == batch2_id
    assert close_data["status"] == "closed"
    assert close_data["closed_at"]
    batch2 = db_session.get(SamplingBatch, batch2_id)
    assert batch2 is not None
    assert batch2.status == "closed"
    assert batch2.closed_by == admin.id
    assert batch2.closed_at is not None

    # 已结批不得再次结批或作废
    repeat_close = client.post(
        f"/api/v1/institute/sampling-batches/{batch2_id}/close", headers=headers, json={}
    )
    assert repeat_close.status_code == 409
    assert repeat_close.json()["code"] == 40901
    void_closed = client.post(
        f"/api/v1/institute/sampling-batches/{batch2_id}/void",
        headers=headers,
        json={"reason": "已结批"},
    )
    assert void_closed.status_code == 409
    assert void_closed.json()["code"] == 40901


# ---------------- 复审审批 ----------------


def test_recheck_approve_reject_and_quota_not_refunded(
    client: TestClient, db_session: Session
) -> None:
    headers, admin = _admin_headers(client, db_session)
    scu = db_session.scalar(select(School).where(School.school_code == "SC10610"))
    assert scu is not None
    college = db_session.scalar(select(College).where(College.school_id == scu.id))
    assert college is not None
    jwc = db_session.scalar(select(SysUser).where(SysUser.username == "jwc_scu"))
    leader = db_session.scalar(select(SysUser).where(SysUser.username == "leader_01"))
    assert jwc is not None and leader is not None

    # 批准：保持 feedback_version 不变、review_type=recheck、feedback_pushed=False、回 SAMPLED
    approve_thesis = _make_thesis(
        db_session,
        scu,
        college,
        jwc,
        "RECHECK-APPROVE",
        status=ThesisStatus.RECHECK_APPLIED.value,
        feedback_version=1,
        recheck_count=1,
        review_type=ReviewType.INITIAL.value,
        feedback_pushed=True,
    )
    approve_recheck = RecheckRequest(
        thesis_id=approve_thesis.id,
        school_id=scu.id,
        applicant_user_id=jwc.id,
        reason="对评分有异议，申请复审",
        status="pending",
    )
    db_session.add(approve_recheck)
    db_session.commit()

    approved = client.post(
        f"/api/v1/institute/rechecks/{approve_recheck.id}/decide",
        headers=headers,
        json={"decision": "approved", "decision_comment": "同意复审"},
    )
    assert approved.status_code == 200, approved.text
    approved_data = approved.json()["data"]
    assert approved_data == {
        "recheck_id": approve_recheck.id,
        "status": "approved",
        "thesis_status": "SAMPLED",
        "review_type": "recheck",
        "recheck_count": 1,
    }
    db_session.expire_all()
    refreshed_thesis = db_session.get(Thesis, approve_thesis.id)
    refreshed_recheck = db_session.get(RecheckRequest, approve_recheck.id)
    assert refreshed_thesis is not None and refreshed_recheck is not None
    assert refreshed_thesis.feedback_version == 1
    assert refreshed_thesis.review_type == "recheck"
    assert refreshed_thesis.feedback_pushed is False
    assert refreshed_thesis.status == "SAMPLED"
    assert refreshed_thesis.recheck_count == 1
    assert refreshed_recheck.status == "approved"
    assert refreshed_recheck.reviewer_user_id == admin.id
    assert refreshed_recheck.decision_comment == "同意复审"
    assert refreshed_recheck.decided_at is not None

    # 通知教务处与全体启用组长
    school_notifs = list(
        db_session.scalars(
            select(Notification).where(
                Notification.related_thesis_id == approve_thesis.id,
                Notification.recipient_user_id == jwc.id,
                Notification.category == "recheck_approved",
            )
        )
    )
    assert len(school_notifs) == 1
    assert "2" in school_notifs[0].content
    leader_notifs = list(
        db_session.scalars(
            select(Notification).where(
                Notification.recipient_user_id == leader.id,
                Notification.category == "recheck_approved",
            )
        )
    )
    assert len(leader_notifs) == 1

    # 写审计日志（状态流转 + 复审审批）
    assert (
        db_session.scalar(
            select(func.count(AuditLog.id)).where(
                AuditLog.action == "recheck_decide",
                AuditLog.resource_id == str(approve_recheck.id),
            )
        )
        == 1
    )
    transition_log = db_session.scalar(
        select(AuditLog)
        .where(AuditLog.action == "thesis_status_transition")
        .order_by(AuditLog.id.desc())
    )
    assert transition_log is not None
    detail = json.loads(transition_log.detail_json)
    assert detail["to_status"] == "SAMPLED"

    # 重复审批 -> 40901
    repeat = client.post(
        f"/api/v1/institute/rechecks/{approve_recheck.id}/decide",
        headers=headers,
        json={"decision": "rejected", "decision_comment": "重复审批"},
    )
    assert repeat.status_code == 409
    assert repeat.json()["code"] == 40901

    # 驳回：恢复 FAILED，recheck_count 不退还（保持 1）
    reject_thesis = _make_thesis(
        db_session,
        scu,
        college,
        jwc,
        "RECHECK-REJECT",
        status=ThesisStatus.RECHECK_APPLIED.value,
        feedback_version=1,
        recheck_count=1,
        review_type=ReviewType.INITIAL.value,
        feedback_pushed=True,
    )
    reject_recheck = RecheckRequest(
        thesis_id=reject_thesis.id,
        school_id=scu.id,
        applicant_user_id=jwc.id,
        reason="申请复审",
        status="pending",
    )
    db_session.add(reject_recheck)
    db_session.commit()

    rejected = client.post(
        f"/api/v1/institute/rechecks/{reject_recheck.id}/decide",
        headers=headers,
        json={"decision": "rejected", "decision_comment": "证据不足，维持原结论"},
    )
    assert rejected.status_code == 200, rejected.text
    rejected_data = rejected.json()["data"]
    assert rejected_data["status"] == "rejected"
    assert rejected_data["thesis_status"] == "FAILED"
    assert rejected_data["recheck_count"] == 1
    db_session.expire_all()
    rejected_thesis_row = db_session.get(Thesis, reject_thesis.id)
    rejected_recheck_row = db_session.get(RecheckRequest, reject_recheck.id)
    assert rejected_thesis_row is not None and rejected_recheck_row is not None
    assert rejected_thesis_row.status == "FAILED"
    assert rejected_thesis_row.recheck_count == 1
    assert rejected_thesis_row.feedback_version == 1
    assert rejected_recheck_row.status == "rejected"
    assert rejected_recheck_row.decision_comment == "证据不足，维持原结论"
    reject_notif = db_session.scalar(
        select(Notification).where(
            Notification.related_thesis_id == reject_thesis.id,
            Notification.recipient_user_id == jwc.id,
            Notification.category == "recheck_rejected",
        )
    )
    assert reject_notif is not None
    assert "整改" in reject_notif.content

    # 重复审批已驳回单 -> 40901
    repeat_reject = client.post(
        f"/api/v1/institute/rechecks/{reject_recheck.id}/decide",
        headers=headers,
        json={"decision": "approved", "decision_comment": "重复"},
    )
    assert repeat_reject.status_code == 409
    assert repeat_reject.json()["code"] == 40901

    # 非 RECHECK_APPLIED 状态的论文审批 -> 40901
    invalid_thesis = _make_thesis(
        db_session,
        scu,
        college,
        jwc,
        "RECHECK-INVALID",
        status=ThesisStatus.FAILED.value,
        feedback_version=1,
        recheck_count=1,
    )
    invalid_recheck = RecheckRequest(
        thesis_id=invalid_thesis.id,
        school_id=scu.id,
        applicant_user_id=jwc.id,
        reason="非法状态申请",
        status="pending",
    )
    db_session.add(invalid_recheck)
    db_session.commit()
    invalid_resp = client.post(
        f"/api/v1/institute/rechecks/{invalid_recheck.id}/decide",
        headers=headers,
        json={"decision": "approved", "decision_comment": "同意"},
    )
    assert invalid_resp.status_code == 409
    assert invalid_resp.json()["code"] == 40901
    db_session.rollback()

    # 列表查询：状态/学校/关键词筛选与分页
    listed = client.get(
        "/api/v1/institute/rechecks?status=approved&page=1&page_size=10", headers=headers
    )
    assert listed.status_code == 200
    listed_data = listed.json()["data"]
    assert listed_data["total"] == 1
    item = listed_data["items"][0]
    assert item["thesis_code"] == "RECHECK-APPROVE"
    assert item["thesis_status"] == "SAMPLED"
    assert item["school_name"] == scu.school_name
    assert item["applicant_name"]
    assert item["recheck_count"] == 1
    assert item["review_type"] == "recheck"
    assert item["feedback_version"] == 1

    by_keyword = client.get(
        "/api/v1/institute/rechecks?keyword=RECHECK-REJECT", headers=headers
    )
    assert by_keyword.status_code == 200
    assert by_keyword.json()["data"]["total"] == 1
    assert by_keyword.json()["data"]["items"][0]["status"] == "rejected"
    by_school = client.get(
        f"/api/v1/institute/rechecks?school_id={scu.id}", headers=headers
    )
    assert by_school.json()["data"]["total"] == 3

    assert (
        client.post(
            "/api/v1/institute/rechecks/999999/decide",
            headers=headers,
            json={"decision": "approved", "decision_comment": "x"},
        ).status_code
        == 404
    )
    bad_decision = client.post(
        f"/api/v1/institute/rechecks/{approve_recheck.id}/decide",
        headers=headers,
        json={"decision": "maybe", "decision_comment": "x"},
    )
    assert bad_decision.status_code == 422
    assert bad_decision.json()["code"] == 42200


# ---------------- 系统使用数据大屏 ----------------


def test_dashboard_overview_empty_and_with_business_data(
    client: TestClient, db_session: Session
) -> None:
    # 空库：创建仅一个评估院管理员，确认所有数值/比率安全为 0 / 0.0
    admin = SysUser(
        username="dash_admin",
        password_hash=hash_password(DEFAULT_DEV_PASSWORD),
        role=UserRole.INSTITUTE_ADMIN.value,
        real_name="大屏管理员",
        must_change_password=False,
        is_first_login=False,
        status=1,
    )
    db_session.add(admin)
    db_session.commit()
    headers = _headers(_login(client, "dash_admin").json()["data"]["access_token"])
    # 登录成功本身会写一条 access_logs，空库口径验证前清空访问日志
    for log in db_session.scalars(select(AccessLog)):
        db_session.delete(log)
    db_session.commit()

    empty = client.get("/api/v1/institute/dashboard/overview", headers=headers)
    assert empty.status_code == 200, empty.text
    empty_data = empty.json()["data"]
    assert empty_data["kpi"]["total_theses"] == 0
    assert empty_data["kpi"]["sampled_count"] == 0
    assert empty_data["kpi"]["passed_count"] == 0
    assert empty_data["kpi"]["failed_count"] == 0
    assert empty_data["kpi"]["pass_rate"] == 0.0
    assert empty_data["kpi"]["avg_score"] == 0.0
    assert empty_data["kpi"]["avg_plagiarism_rate"] == 0.0
    assert empty_data["kpi"]["school_count"] == 0
    assert empty_data["kpi"]["expert_count"] == 0
    assert empty_data["kpi"]["recheck_count"] == 0
    assert empty_data["traffic_stats"]["pv"] == 0
    assert empty_data["traffic_stats"]["uv"] == 0
    assert empty_data["monthly_trend"] == []
    assert empty_data["school_ranking"] == []
    assert empty_data["plagiarism_distribution"] == []
    assert empty_data["grade_distribution"] == []
    assert empty_data["recent_batches"] == []

    # 写入业务数据与访问日志
    school_a, college_a = _make_org(db_session, "SC-DASH-A", city_code="510100")
    school_b, college_b = _make_org(db_session, "SC-DASH-B", city_code="510700")
    jwc = SysUser(
        username="dash_jwc",
        password_hash=hash_password(DEFAULT_DEV_PASSWORD),
        role=UserRole.ACADEMIC_AFFAIRS.value,
        school_id=school_a.id,
        real_name="教务处甲",
        must_change_password=False,
        is_first_login=False,
        status=1,
    )
    db_session.add(jwc)
    db_session.flush()
    expert = SysUser(
        username="dash_expert",
        password_hash=hash_password(DEFAULT_DEV_PASSWORD),
        role=UserRole.EXPERT.value,
        real_name="专家甲",
        must_change_password=False,
        is_first_login=False,
        status=1,
    )
    db_session.add(expert)
    db_session.flush()
    db_session.add(
        ExpertProfile(
            user_id=expert.id,
            real_name="专家甲",
            school_id=school_b.id,
            is_external=False,
            profile_completed=True,
        )
    )

    t1 = _make_thesis(
        db_session,
        school_a,
        college_a,
        admin,
        "DASH-1",
        status="PASSED",
        graduation_year=2026,
        plagiarism_rate=Decimal("5.00"),
        avg_score=Decimal("88.00"),
        final_grade="B",
        submitted_at=datetime(2026, 3, 10, 9, 0),
    )
    t2 = _make_thesis(
        db_session,
        school_a,
        college_a,
        admin,
        "DASH-2",
        status="FAILED",
        graduation_year=2026,
        plagiarism_rate=Decimal("25.00"),
        avg_score=Decimal("55.00"),
        final_grade="D",
        submitted_at=datetime(2026, 4, 15, 9, 0),
    )
    _make_thesis(
        db_session,
        school_b,
        college_b,
        admin,
        "DASH-3",
        status="REVIEWING",
        graduation_year=2026,
        plagiarism_rate=Decimal("45.00"),
        submitted_at=datetime(2026, 5, 1, 9, 0),
    )
    _make_thesis(
        db_session,
        school_b,
        college_b,
        admin,
        "DASH-DRAFT",
        status="DRAFT",
        graduation_year=2026,
        plagiarism_rate=Decimal("2.00"),
    )
    _make_thesis(
        db_session,
        school_a,
        college_a,
        admin,
        "DASH-2027",
        status="SUBMITTED",
        graduation_year=2027,
        submitted_at=datetime(2026, 6, 1, 9, 0),
    )
    _make_thesis(
        db_session,
        school_a,
        college_a,
        admin,
        "DASH-DELETED",
        status="PASSED",
        graduation_year=2026,
        is_deleted=True,
    )
    # t1 两轮发布：最新轮次为 PASSED/B；t2 最新为 FAILED/D
    db_session.add_all(
        [
            SchoolFeedback(
                thesis_id=t1.id,
                leader_user_id=admin.id,
                round_no=1,
                summary_comment="首轮未通过",
                grade_snapshot="D",
                status_snapshot="FAILED",
                pushed_at=datetime(2026, 3, 15, 9, 0),
            ),
            SchoolFeedback(
                thesis_id=t1.id,
                leader_user_id=admin.id,
                round_no=2,
                summary_comment="复审通过",
                avg_score_snapshot=Decimal("88.00"),
                grade_snapshot="B",
                status_snapshot="PASSED",
                pushed_at=datetime(2026, 5, 20, 9, 0),
            ),
            SchoolFeedback(
                thesis_id=t2.id,
                leader_user_id=admin.id,
                round_no=1,
                summary_comment="未通过",
                avg_score_snapshot=Decimal("55.00"),
                grade_snapshot="D",
                status_snapshot="FAILED",
                pushed_at=datetime(2026, 4, 20, 9, 0),
            ),
            RecheckRequest(
                thesis_id=t1.id,
                school_id=school_a.id,
                applicant_user_id=jwc.id,
                reason="复审申请",
                status="approved",
            ),
        ]
    )
    # access_logs：4 条 2026 年（admin 2 条 + jwc 2 条）+ 1 条 2025 年
    now = utcnow()
    logs = [
        AccessLog(
            user_id=admin.id,
            role=UserRole.INSTITUTE_ADMIN.value,
            event_type="login",
            path="/api/v1/auth/login",
            ip_hash=hmac_index("10.0.0.1"),
            created_at=now,
            updated_at=now,
        ),
        AccessLog(
            user_id=admin.id,
            role=UserRole.INSTITUTE_ADMIN.value,
            event_type="workspace_open",
            path="/institute/dashboard",
            ip_hash=hmac_index("10.0.0.1"),
            created_at=now,
            updated_at=now,
        ),
        AccessLog(
            user_id=jwc.id,
            role=UserRole.ACADEMIC_AFFAIRS.value,
            event_type="login",
            path="/api/v1/auth/login",
            ip_hash=hmac_index("10.0.0.2"),
            created_at=now,
            updated_at=now,
        ),
        AccessLog(
            user_id=jwc.id,
            role=UserRole.ACADEMIC_AFFAIRS.value,
            event_type="dashboard_open",
            path="/institute/dashboard",
            ip_hash=hmac_index("10.0.0.2"),
            created_at=now,
            updated_at=now,
        ),
        AccessLog(
            user_id=admin.id,
            role=UserRole.INSTITUTE_ADMIN.value,
            event_type="login",
            path="/api/v1/auth/login",
            ip_hash=hmac_index("10.0.0.1"),
            created_at=datetime(2025, 6, 1, 9, 0),
            updated_at=datetime(2025, 6, 1, 9, 0),
        ),
    ]
    db_session.add_all(logs)
    rule = SamplingRule(rule_name="大屏规则", sample_ratio=Decimal("20.00"), is_active=True)
    db_session.add(rule)
    db_session.flush()
    batch = SamplingBatch(
        batch_code="SB-DASH-2026",
        rule_id=rule.id,
        sample_ratio=Decimal("20.00"),
        filter_snapshot_json="{}",
        total_candidates=3,
        sampled_count=2,
        graduation_year=2026,
        status="active",
        created_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    db_session.add(batch)
    db_session.commit()

    overview = client.get(
        "/api/v1/institute/dashboard/overview?graduation_year=2026&year=2026",
        headers=headers,
    )
    assert overview.status_code == 200, overview.text
    data = overview.json()["data"]
    kpi = data["kpi"]
    assert kpi["total_theses"] == 3
    assert kpi["sampled_count"] == 3
    assert kpi["published_count"] == 2
    assert kpi["passed_count"] == 1
    assert kpi["failed_count"] == 1
    assert kpi["pass_rate"] == 50.0
    assert kpi["reviewing_count"] == 1
    assert kpi["school_count"] == 2
    assert kpi["expert_count"] == 1
    assert kpi["recheck_count"] == 1
    assert kpi["avg_score"] == 71.5
    assert kpi["avg_plagiarism_rate"] == 25.0

    traffic = data["traffic_stats"]
    assert traffic["pv"] == 4
    assert traffic["uv"] == 2
    assert traffic["login_count"] == 2
    assert traffic["workspace_open_count"] == 1
    assert traffic["dashboard_open_count"] == 1
    assert len(traffic["by_hour"]) == 24
    assert traffic["today_pv"] == 4
    assert traffic["today_uv"] == 2
    events = {item["event_type"]: item["pv"] for item in traffic["by_event"]}
    assert events == {"login": 2, "workspace_open": 1, "dashboard_open": 1}
    roles = {item["role"]: item for item in traffic["by_role"]}
    assert roles[UserRole.INSTITUTE_ADMIN.value]["pv"] == 2
    assert roles[UserRole.ACADEMIC_AFFAIRS.value]["pv"] == 2

    trend = {item["month"]: item for item in data["monthly_trend"]}
    assert len(trend) == 12
    assert trend["2026-03"]["theses"] == 1
    assert trend["2026-03"]["sampled_count"] == 1
    assert trend["2026-03"]["reviewed_count"] == 1
    assert trend["2026-04"]["theses"] == 1
    assert trend["2026-05"]["theses"] == 1
    assert trend["2026-12"]["pv"] == 4
    assert trend["2026-12"]["uv"] == 2
    assert trend["2026-01"]["theses"] == 0

    ranking = data["school_ranking"]
    assert len(ranking) == 2
    assert ranking[0]["school_id"] == school_a.id
    assert ranking[0]["count"] == 2
    assert ranking[0]["passed_count"] == 1
    assert ranking[0]["published_count"] == 2
    assert ranking[0]["pass_rate"] == 50.0
    assert ranking[1]["school_id"] == school_b.id
    assert ranking[1]["count"] == 1
    assert ranking[1]["pass_rate"] == 0.0

    plagiarism = {item["range"]: item["count"] for item in data["plagiarism_distribution"]}
    assert plagiarism == {
        "0-10%": 1,
        "10-20%": 0,
        "20-30%": 1,
        "30-40%": 0,
        "40%以上": 1,
    }
    grades = {item["grade"]: item["count"] for item in data["grade_distribution"]}
    assert grades == {"A": 0, "B": 1, "C": 0, "D": 1}
    assert len(data["recent_batches"]) == 1
    assert data["recent_batches"][0]["batch_code"] == "SB-DASH-2026"

    # 不带 graduation_year 时纳入 2027 届；自然年不加筛选时纳入 2025 年访问日志
    all_years = client.get("/api/v1/institute/dashboard/overview", headers=headers)
    assert all_years.status_code == 200
    all_data = all_years.json()["data"]
    assert all_data["kpi"]["total_theses"] == 4
    assert all_data["kpi"]["school_count"] == 2
    assert all_data["traffic_stats"]["pv"] == 5
    assert all_data["traffic_stats"]["uv"] == 2
    # 2027 届论文无评审结论，不改变通过率分母（仍为 2 篇已发布论文）
    assert all_data["kpi"]["published_count"] == 2
    assert all_data["kpi"]["pass_rate"] == 50.0

    only_2025 = client.get(
        "/api/v1/institute/dashboard/overview?year=2025", headers=headers
    )
    assert only_2025.status_code == 200
    assert only_2025.json()["data"]["traffic_stats"]["pv"] == 1
    assert only_2025.json()["data"]["kpi"]["total_theses"] == 0


# ================= T2 增量：权限矩阵 / 契约边界 / 状态流转补充 =================


def test_institute_write_and_detail_endpoints_require_institute_admin(
    client: TestClient, db_session: Session
) -> None:
    """补充 T2 权限矩阵：全部写接口与详情子路由同样只允许 institute_admin（40100 / 40300）。"""
    seed_database(db_session)
    endpoints = [
        ("PUT", "/api/v1/institute/accounts/1", {"real_name": "越权改名"}),
        ("POST", "/api/v1/institute/accounts/1/reset-password", {}),
        ("POST", "/api/v1/institute/accounts/1/force-logout", {}),
        ("POST", "/api/v1/institute/rubrics", _rubric_payload()),
        ("PUT", "/api/v1/institute/rubrics/1", _rubric_payload()),
        ("GET", "/api/v1/institute/sampling-batches/1/items", None),
        ("POST", "/api/v1/institute/sampling-batches/1/void", {"reason": "越权作废"}),
        ("POST", "/api/v1/institute/sampling-batches/1/close", {}),
        (
            "POST",
            "/api/v1/institute/rechecks/1/decide",
            {"decision": "approved", "decision_comment": "越权审批"},
        ),
    ]

    for method, path, body in endpoints:
        resp = (
            getattr(client, method.lower())(path, json=body)
            if body is not None
            else getattr(client, method.lower())(path)
        )
        assert resp.status_code == 401, (method, path, resp.text)
        assert resp.json()["code"] == 40100, (method, path)

    for username in ("jwc_scu", "cs_scu", "leader_01", "expert_01"):
        headers = _headers(_login(client, username).json()["data"]["access_token"])
        for method, path, body in endpoints:
            resp = (
                getattr(client, method.lower())(path, headers=headers, json=body)
                if body is not None
                else getattr(client, method.lower())(path, headers=headers)
            )
            assert resp.status_code == 403, (username, method, path, resp.text)
            assert resp.json()["code"] == 40300, (username, method, path)


def test_account_update_boundaries_and_list_filters(
    client: TestClient, db_session: Session
) -> None:
    headers, admin = _admin_headers(client, db_session)
    school_a, _ = _make_org(db_session, "SC-ACC-EDGE-A")
    db_session.commit()

    # 评估院端不直接创建/管理二级学院账号 -> 42200
    college_create = client.post(
        "/api/v1/institute/accounts",
        headers=headers,
        json={"username": "college_edge", "real_name": "二级学院", "role": "college"},
    )
    assert college_create.status_code == 422
    assert college_create.json()["code"] == 42200

    # 创建专家时 school_id 不存在 -> 40400
    bad_school_create = client.post(
        "/api/v1/institute/accounts",
        headers=headers,
        json={
            "username": "expert_bad_school",
            "real_name": "无效高校专家",
            "role": "expert",
            "school_id": 999999,
        },
    )
    assert bad_school_create.status_code == 404
    assert bad_school_create.json()["code"] == 40400

    created = client.post(
        "/api/v1/institute/accounts",
        headers=headers,
        json={
            "username": "expert_edge",
            "real_name": "边界专家",
            "role": "expert",
            "phone": "13800002222",
            "email": "Edge.Expert@Example.com",
            "school_id": school_a.id,
        },
    )
    assert created.status_code == 200, created.text
    expert_id = created.json()["data"]["id"]

    # 更新为不存在高校 -> 40400
    bad_update = client.put(
        f"/api/v1/institute/accounts/{expert_id}",
        headers=headers,
        json={"school_id": 999999},
    )
    assert bad_update.status_code == 404
    assert bad_update.json()["code"] == 40400

    # 所属高校未变化时不触发任何撤回
    same_school = client.put(
        f"/api/v1/institute/accounts/{expert_id}",
        headers=headers,
        json={"school_id": school_a.id, "real_name": "边界专家"},
    )
    assert same_school.status_code == 200, same_school.text
    assert same_school.json()["data"]["revoked_conflict_assignments"] == 0

    # 转为校外专家并清空所属高校 -> 允许；再改回校内且未指定高校 -> 42200
    external = client.put(
        f"/api/v1/institute/accounts/{expert_id}",
        headers=headers,
        json={"school_id": None, "is_external": True},
    )
    assert external.status_code == 200, external.text
    external_data = external.json()["data"]
    assert external_data["is_external"] is True
    assert external_data["school_id"] is None
    profile = db_session.scalar(
        select(ExpertProfile).where(ExpertProfile.user_id == expert_id)
    )
    assert profile is not None
    assert profile.school_id is None
    assert profile.is_external is True
    assert profile.organization == "校外专家"

    missing_school = client.put(
        f"/api/v1/institute/accounts/{expert_id}",
        headers=headers,
        json={"is_external": False},
    )
    assert missing_school.status_code == 422
    assert missing_school.json()["code"] == 42200

    # 管理员禁止变更本人角色 -> 40000
    self_role = client.put(
        f"/api/v1/institute/accounts/{admin.id}",
        headers=headers,
        json={"role": UserRole.ACADEMIC_AFFAIRS.value},
    )
    assert self_role.status_code == 400
    assert self_role.json()["code"] == 40000

    # 账号列表：非法角色筛选 42200；手机号/邮箱精确哈希检索与状态筛选
    bad_role = client.get("/api/v1/institute/accounts?role=bogus", headers=headers)
    assert bad_role.status_code == 422
    assert bad_role.json()["code"] == 42200

    by_phone = client.get(
        "/api/v1/institute/accounts?role=expert&keyword=13800002222",
        headers=headers,
    )
    assert by_phone.status_code == 200
    assert by_phone.json()["data"]["total"] == 1
    assert by_phone.json()["data"]["items"][0]["id"] == expert_id
    assert by_phone.json()["data"]["items"][0]["phone_masked"] == "138****2222"

    by_email = client.get(
        "/api/v1/institute/accounts?keyword=edge.expert@example.com",
        headers=headers,
    )
    assert by_email.status_code == 200
    assert by_email.json()["data"]["total"] == 1
    assert by_email.json()["data"]["items"][0]["id"] == expert_id
    assert by_email.json()["data"]["items"][0]["email_masked"] == "e***@example.com"

    disabled_filter = client.get(
        "/api/v1/institute/accounts?role=expert&status=0&keyword=13800002222",
        headers=headers,
    )
    assert disabled_filter.status_code == 200
    assert disabled_filter.json()["data"]["total"] == 0


def test_rubric_threshold_boundaries_defaults_and_record_clone(
    client: TestClient, db_session: Session
) -> None:
    headers, admin = _admin_headers(client, db_session)

    # 阈值非法族：A>max_score / A==B / B==C / 缺键 / 多键 / D<0 全部 42200
    invalid_thresholds = [
        {"A": 101, "B": 75, "C": 60, "D": 0},
        {"A": 90, "B": 90, "C": 60, "D": 0},
        {"A": 90, "B": 60, "C": 60, "D": 0},
        {"A": 90, "B": 75, "C": 60},
        {"A": 90, "B": 75, "C": 60, "D": 0, "E": 1},
        {"A": 90, "B": 75, "C": 60, "D": -1},
    ]
    for thresholds in invalid_thresholds:
        resp = client.post(
            "/api/v1/institute/rubrics",
            headers=headers,
            json=_rubric_payload(grade_thresholds_json=thresholds),
        )
        assert resp.status_code == 422, (thresholds, resp.text)
        assert resp.json()["code"] == 42200, thresholds

    # 权重与指标项边界：同一级权重不一致 / 权重<=0 / 二级满分<=0
    inconsistent_weight = client.post(
        "/api/v1/institute/rubrics",
        headers=headers,
        json=_rubric_payload(
            items=[
                {
                    "level1_name": "指标一",
                    "level1_weight": 60,
                    "level2_name": "要素一",
                    "max_score": 30,
                },
                {
                    "level1_name": "指标一",
                    "level1_weight": 50,
                    "level2_name": "要素二",
                    "max_score": 20,
                },
            ]
        ),
    )
    assert inconsistent_weight.status_code == 422
    assert inconsistent_weight.json()["code"] == 42200

    non_positive_cases = [
        [
            {
                "level1_name": "指标一",
                "level1_weight": 0,
                "level2_name": "要素一",
                "max_score": 1,
            }
        ],
        [
            {
                "level1_name": "指标一",
                "level1_weight": 10,
                "level2_name": "要素一",
                "max_score": 0,
            }
        ],
    ]
    for items in non_positive_cases:
        resp = client.post(
            "/api/v1/institute/rubrics",
            headers=headers,
            json=_rubric_payload(
                max_score=10,
                pass_score=6,
                grade_thresholds_json={"A": 9, "B": 8, "C": 6, "D": 0},
                items=items,
            ),
        )
        assert resp.status_code == 422, (items, resp.text)
        assert resp.json()["code"] == 42200

    # grade_thresholds_json 以 JSON 字符串传入时仍按契约归一化为对象返回
    string_thresholds = client.post(
        "/api/v1/institute/rubrics",
        headers=headers,
        json=_rubric_payload(
            rubric_name="字符串阈值模板",
            discipline_category="哲学",
            grade_thresholds_json=json.dumps({"A": 90, "B": 75, "C": 60, "D": 0}),
        ),
    )
    assert string_thresholds.status_code == 200, string_thresholds.text
    assert string_thresholds.json()["data"]["grade_thresholds_json"] == {
        "A": 90,
        "B": 75,
        "C": 60,
        "D": 0,
    }

    # 同门类默认模板唯一：新建 is_default 自动清除旧默认标记
    first_default = client.post(
        "/api/v1/institute/rubrics",
        headers=headers,
        json=_rubric_payload(
            rubric_name="历史学默认一", discipline_category="历史学", is_default=True
        ),
    )
    second_default = client.post(
        "/api/v1/institute/rubrics",
        headers=headers,
        json=_rubric_payload(
            rubric_name="历史学默认二", discipline_category="历史学", is_default=True
        ),
    )
    assert first_default.status_code == 200 and second_default.status_code == 200
    history = client.get(
        "/api/v1/institute/rubrics?discipline_category=历史学&page_size=100",
        headers=headers,
    )
    assert history.status_code == 200
    history_items = {item["id"]: item for item in history.json()["data"]["items"]}
    assert history_items[first_default.json()["data"]["id"]]["is_default"] is False
    assert history_items[second_default.json()["data"]["id"]]["is_default"] is True

    # 未被引用模板可原地修改状态（status=0 停用），状态筛选生效
    first_id = first_default.json()["data"]["id"]
    disabled = client.put(
        f"/api/v1/institute/rubrics/{first_id}",
        headers=headers,
        json=_rubric_payload(
            rubric_name="历史学默认一（停用）",
            discipline_category="历史学",
            is_default=False,
            status=0,
        ),
    )
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["data"]["id"] == first_id
    assert disabled.json()["data"]["status"] == 0
    disabled_list = client.get(
        "/api/v1/institute/rubrics?discipline_category=历史学&status=0",
        headers=headers,
    )
    assert disabled_list.json()["data"]["total"] == 1
    assert disabled_list.json()["data"]["items"][0]["id"] == first_id

    # 仅被 review_records 引用（无 review_assignments 引用）同样触发克隆 version+1
    record_rubric = client.post(
        "/api/v1/institute/rubrics",
        headers=headers,
        json=_rubric_payload(
            rubric_name="被评议记录引用模板",
            discipline_category="理学",
            is_default=True,
        ),
    )
    assert record_rubric.status_code == 200, record_rubric.text
    record_rubric_id = record_rubric.json()["data"]["id"]
    school, college = _make_org(db_session, "SC-RUBRIC-RECORD")
    thesis = _make_thesis(db_session, school, college, admin, "RUBRIC-RECORD-REF", status="SAMPLED")
    expert = db_session.scalar(select(SysUser).where(SysUser.username == "expert_01"))
    assert expert is not None
    assignment = ReviewAssignment(
        thesis_id=thesis.id,
        expert_user_id=expert.id,
        assigned_by=admin.id,
        round_no=1,
        status="submitted",
        rubric_id=None,
    )
    db_session.add(assignment)
    db_session.flush()
    db_session.add(
        ReviewRecord(
            assignment_id=assignment.id,
            rubric_id=record_rubric_id,
            comment="历史评议引用",
            is_draft=False,
            submitted_at=utcnow(),
        )
    )
    db_session.commit()

    cloned = client.put(
        f"/api/v1/institute/rubrics/{record_rubric_id}",
        headers=headers,
        json=_rubric_payload(
            rubric_name="被评议记录引用模板 v2",
            discipline_category="理学",
            pass_score=65,
            grade_thresholds_json={"A": 90, "B": 75, "C": 65, "D": 0},
            is_default=True,
        ),
    )
    assert cloned.status_code == 200, cloned.text
    cloned_data = cloned.json()["data"]
    assert cloned_data["id"] != record_rubric_id
    assert cloned_data["version"] == 2
    assert cloned_data["parent_rubric_id"] == record_rubric_id
    assert cloned_data["pass_score"] == 65.0
    db_session.expire_all()
    old = db_session.get(ReviewRubric, record_rubric_id)
    assert old is not None
    assert old.status == 0
    assert old.is_default is False
    assert old.pass_score == Decimal("60.00")
    record_row = db_session.scalar(
        select(ReviewRecord).where(ReviewRecord.assignment_id == assignment.id)
    )
    assert record_row is not None
    assert record_row.rubric_id == record_rubric_id


def test_sampling_filters_and_explicit_rule_selection(
    client: TestClient, db_session: Session
) -> None:
    headers, admin = _admin_headers(client, db_session)

    # 尚无生效规则且未传 rule_id -> 40000；显式 rule_id 不存在 -> 40400
    no_rule = client.post(
        "/api/v1/institute/sampling-batches/generate",
        headers=headers,
        json={"graduation_year": 2026},
    )
    assert no_rule.status_code == 400
    assert no_rule.json()["code"] == 40000
    unknown_rule = client.post(
        "/api/v1/institute/sampling-batches/generate",
        headers=headers,
        json={"graduation_year": 2026, "rule_id": 999999},
    )
    assert unknown_rule.status_code == 404
    assert unknown_rule.json()["code"] == 40400

    school_a, college_a = _make_org(db_session, "SC-FILT-A", city_code="510100")
    school_b, college_b = _make_org(db_session, "SC-FILT-B", city_code="510100")
    school_c, college_c = _make_org(db_session, "SC-FILT-C", city_code="510700")
    thesis_a_cs = _make_thesis(
        db_session,
        school_a,
        college_a,
        admin,
        "FILT-A-CS",
        major="计算机科学与技术",
        discipline_category="工学",
    )
    thesis_a_law = _make_thesis(
        db_session,
        school_a,
        college_a,
        admin,
        "FILT-A-LAW",
        major="法学",
        discipline_category="法学",
    )
    thesis_b_cs = _make_thesis(
        db_session,
        school_b,
        college_b,
        admin,
        "FILT-B-CS",
        major="计算机科学与技术",
        discipline_category="工学",
    )
    thesis_b_law = _make_thesis(
        db_session,
        school_b,
        college_b,
        admin,
        "FILT-B-LAW",
        major="公共管理",
        discipline_category="法学",
    )
    _make_thesis(
        db_session,
        school_c,
        college_c,
        admin,
        "FILT-C-CS",
        major="计算机科学与技术",
        discipline_category="工学",
    )
    _make_thesis(
        db_session,
        school_a,
        college_a,
        admin,
        "FILT-A-2027",
        major="计算机科学与技术",
        discipline_category="工学",
        graduation_year=2027,
    )
    db_session.commit()

    # 市州 + 高校代码 + 专业名称模糊过滤
    rule_a = client.put(
        "/api/v1/institute/sampling-rule",
        headers=headers,
        json={
            "rule_name": "A 校计算机抽检",
            "sample_ratio": 100,
            "region_filter": "510100",
            "school_filter": "SC-FILT-A",
            "major_filter": "计算机",
        },
    )
    assert rule_a.status_code == 200, rule_a.text
    assert rule_a.json()["data"]["school_filter"] == "SC-FILT-A"
    assert rule_a.json()["data"]["major_filter"] == "计算机"
    first = client.post(
        "/api/v1/institute/sampling-batches/generate",
        headers=headers,
        json={"graduation_year": 2026},
    )
    assert first.status_code == 200, first.text
    assert first.json()["data"]["total_candidates"] == 1
    assert first.json()["data"]["sampled_count"] == 1
    db_session.expire_all()
    assert db_session.get(Thesis, thesis_a_cs.id).status == "SAMPLED"
    for untouched in (thesis_a_law, thesis_b_cs, thesis_b_law):
        assert db_session.get(Thesis, untouched.id).status == "SUBMITTED"

    # 高校 ID 数值过滤 + 学科门类精确匹配（thesis_b_law 专业名不含“法学”）
    rule_b = client.put(
        "/api/v1/institute/sampling-rule",
        headers=headers,
        json={
            "sample_ratio": 100,
            "region_filter": "510100",
            "school_filter": str(school_b.id),
            "major_filter": "法学",
        },
    )
    assert rule_b.status_code == 200, rule_b.text
    assert rule_b.json()["data"]["id"] == rule_a.json()["data"]["id"]
    assert rule_b.json()["data"]["rule_name"] == "A 校计算机抽检"
    second = client.post(
        "/api/v1/institute/sampling-batches/generate",
        headers=headers,
        json={"graduation_year": 2026},
    )
    assert second.status_code == 200, second.text
    assert second.json()["data"]["total_candidates"] == 1
    db_session.expire_all()
    assert db_session.get(Thesis, thesis_b_law.id).status == "SAMPLED"
    assert db_session.get(Thesis, thesis_a_law.id).status == "SUBMITTED"
    assert db_session.get(Thesis, thesis_b_cs.id).status == "SUBMITTED"

    # 显式 rule_id 使用指定（非活动）规则，且不改写当前生效规则
    inactive_rule = SamplingRule(
        rule_name="全量补抽规则",
        sample_ratio=Decimal("100.00"),
        is_active=False,
        updated_by=admin.id,
    )
    db_session.add(inactive_rule)
    db_session.commit()
    third = client.post(
        "/api/v1/institute/sampling-batches/generate",
        headers=headers,
        json={"graduation_year": 2026, "rule_id": inactive_rule.id},
    )
    assert third.status_code == 200, third.text
    assert third.json()["data"]["total_candidates"] == 3  # a_law + b_cs + c_cs
    assert third.json()["data"]["sampled_count"] == 3
    current_rule = client.get("/api/v1/institute/sampling-rule", headers=headers)
    assert current_rule.json()["data"]["id"] == rule_a.json()["data"]["id"]
    assert current_rule.json()["data"]["school_filter"] == str(school_b.id)


def test_batch_void_atomicity_not_found_and_outcome_filter_validation(
    client: TestClient, db_session: Session
) -> None:
    headers, admin = _admin_headers(client, db_session)

    missing_void = client.post(
        "/api/v1/institute/sampling-batches/999999/void",
        headers=headers,
        json={"reason": "不存在批次"},
    )
    assert missing_void.status_code == 404
    assert missing_void.json()["code"] == 40400
    missing_close = client.post(
        "/api/v1/institute/sampling-batches/999999/close",
        headers=headers,
        json={},
    )
    assert missing_close.status_code == 404
    assert missing_close.json()["code"] == 40400

    scu = db_session.scalar(select(School).where(School.school_code == "SC10610"))
    assert scu is not None
    college = db_session.scalar(select(College).where(College.school_id == scu.id))
    assert college is not None
    client.put(
        "/api/v1/institute/sampling-rule",
        headers=headers,
        json={"sample_ratio": 50},
    )
    theses = [
        _make_thesis(db_session, scu, college, admin, f"VOID-EDGE-{i}", status="SUBMITTED")
        for i in range(2)
    ]
    db_session.commit()
    generated = client.post(
        "/api/v1/institute/sampling-batches/generate",
        headers=headers,
        json={"graduation_year": 2026},
    )
    assert generated.status_code == 200, generated.text
    batch_id = generated.json()["data"]["batch_id"]
    assert generated.json()["data"]["sampled_count"] == 1

    bad_outcome = client.get(
        f"/api/v1/institute/sampling-batches/{batch_id}/items?outcome=bogus",
        headers=headers,
    )
    assert bad_outcome.status_code == 422
    assert bad_outcome.json()["code"] == 42200

    items = list(
        db_session.scalars(
            select(SamplingBatchItem).where(SamplingBatchItem.batch_id == batch_id)
        )
    )
    sampled_item = next(item for item in items if item.outcome == "sampled")
    not_sampled_item = next(item for item in items if item.outcome == "not_sampled")

    # 抽中论文状态漂移（无派发记录）-> 40901；其余明细不得被部分回退
    sampled_thesis = db_session.get(Thesis, sampled_item.thesis_id)
    assert sampled_thesis is not None
    sampled_thesis.status = "REVIEWING"
    db_session.commit()
    drift_sampled = client.post(
        f"/api/v1/institute/sampling-batches/{batch_id}/void",
        headers=headers,
        json={"reason": "状态漂移"},
    )
    assert drift_sampled.status_code == 409
    assert drift_sampled.json()["code"] == 40901
    db_session.expire_all()
    assert db_session.get(SamplingBatch, batch_id).status == "active"
    assert db_session.get(Thesis, sampled_item.thesis_id).status == "REVIEWING"
    assert db_session.get(Thesis, not_sampled_item.thesis_id).status == "NOT_SAMPLED"

    # 恢复抽中论文后，未抽中论文状态漂移 -> 40901，且抽中论文保持 SAMPLED（无部分回退）
    sampled_thesis = db_session.get(Thesis, sampled_item.thesis_id)
    assert sampled_thesis is not None
    sampled_thesis.status = "SAMPLED"
    not_sampled_thesis = db_session.get(Thesis, not_sampled_item.thesis_id)
    assert not_sampled_thesis is not None
    not_sampled_thesis.status = "SUBMITTED"
    db_session.commit()
    drift_not_sampled = client.post(
        f"/api/v1/institute/sampling-batches/{batch_id}/void",
        headers=headers,
        json={"reason": "未抽中论文状态漂移"},
    )
    assert drift_not_sampled.status_code == 409
    assert drift_not_sampled.json()["code"] == 40901
    db_session.expire_all()
    assert db_session.get(SamplingBatch, batch_id).status == "active"
    still_sampled = db_session.get(Thesis, sampled_item.thesis_id)
    assert still_sampled is not None
    assert still_sampled.status == "SAMPLED"
    assert still_sampled.sampling_batch_id == batch_id

    # 状态恢复后作废成功，抽中与未抽中论文一并回退 SUBMITTED
    not_sampled_thesis = db_session.get(Thesis, not_sampled_item.thesis_id)
    assert not_sampled_thesis is not None
    not_sampled_thesis.status = "NOT_SAMPLED"
    db_session.commit()
    voided = client.post(
        f"/api/v1/institute/sampling-batches/{batch_id}/void",
        headers=headers,
        json={"reason": "状态恢复后作废"},
    )
    assert voided.status_code == 200, voided.text
    assert voided.json()["data"]["reverted_count"] == 2
    db_session.expire_all()
    for thesis in theses:
        refreshed = db_session.get(Thesis, thesis.id)
        assert refreshed is not None
        assert refreshed.status == "SUBMITTED"
        assert refreshed.sampling_batch_id is None


def test_recheck_invalid_status_filter_and_reject_audit(
    client: TestClient, db_session: Session
) -> None:
    headers, admin = _admin_headers(client, db_session)
    bad_filter = client.get("/api/v1/institute/rechecks?status=bogus", headers=headers)
    assert bad_filter.status_code == 422
    assert bad_filter.json()["code"] == 42200

    scu = db_session.scalar(select(School).where(School.school_code == "SC10610"))
    assert scu is not None
    college = db_session.scalar(select(College).where(College.school_id == scu.id))
    assert college is not None
    jwc = db_session.scalar(select(SysUser).where(SysUser.username == "jwc_scu"))
    assert jwc is not None

    reject_thesis = _make_thesis(
        db_session,
        scu,
        college,
        jwc,
        "RCHK-REJ",
        status=ThesisStatus.RECHECK_APPLIED.value,
        feedback_version=1,
        recheck_count=1,
        review_type=ReviewType.INITIAL.value,
        feedback_pushed=True,
    )
    pending_thesis = _make_thesis(
        db_session,
        scu,
        college,
        jwc,
        "RCHK-PENDING",
        status=ThesisStatus.RECHECK_APPLIED.value,
        feedback_version=1,
        recheck_count=1,
        review_type=ReviewType.INITIAL.value,
        feedback_pushed=True,
    )
    reject_recheck = RecheckRequest(
        thesis_id=reject_thesis.id,
        school_id=scu.id,
        applicant_user_id=jwc.id,
        reason="证据不足申请复审",
        status="pending",
    )
    pending_recheck = RecheckRequest(
        thesis_id=pending_thesis.id,
        school_id=scu.id,
        applicant_user_id=jwc.id,
        reason="待审批复审",
        status="pending",
    )
    db_session.add_all([reject_recheck, pending_recheck])
    db_session.commit()

    rejected = client.post(
        f"/api/v1/institute/rechecks/{reject_recheck.id}/decide",
        headers=headers,
        json={"decision": "rejected", "decision_comment": "证据不足"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["data"]["thesis_status"] == "FAILED"
    assert rejected.json()["data"]["recheck_count"] == 1

    decide_audit = db_session.scalar(
        select(AuditLog).where(
            AuditLog.action == "recheck_decide",
            AuditLog.resource_id == str(reject_recheck.id),
        )
    )
    assert decide_audit is not None
    decide_detail = json.loads(decide_audit.detail_json)
    assert decide_detail["decision"] == "rejected"
    assert decide_detail["thesis_status"] == "FAILED"
    assert decide_detail["review_type"] == "initial"
    assert decide_detail["feedback_version"] == 1
    assert decide_detail["recheck_count"] == 1

    transition_audit = db_session.scalar(
        select(AuditLog)
        .where(
            AuditLog.action == "thesis_status_transition",
            AuditLog.resource_id == str(reject_thesis.id),
        )
        .order_by(AuditLog.id.desc())
    )
    assert transition_audit is not None
    transition_detail = json.loads(transition_audit.detail_json)
    assert transition_detail["from_status"] == "RECHECK_APPLIED"
    assert transition_detail["to_status"] == "FAILED"

    # 列表筛选、关键词与分页
    rejected_list = client.get(
        "/api/v1/institute/rechecks?status=rejected", headers=headers
    )
    assert rejected_list.status_code == 200
    assert rejected_list.json()["data"]["total"] == 1
    assert rejected_list.json()["data"]["items"][0]["id"] == reject_recheck.id

    pending_list = client.get(
        "/api/v1/institute/rechecks?status=pending", headers=headers
    )
    assert pending_list.status_code == 200
    assert pending_list.json()["data"]["total"] == 1
    assert pending_list.json()["data"]["items"][0]["id"] == pending_recheck.id

    keyword_list = client.get(
        "/api/v1/institute/rechecks?keyword=RCHK-REJ", headers=headers
    )
    assert keyword_list.status_code == 200
    assert keyword_list.json()["data"]["total"] == 1
    assert keyword_list.json()["data"]["items"][0]["id"] == reject_recheck.id

    page_one = client.get(
        "/api/v1/institute/rechecks?page=1&page_size=1", headers=headers
    )
    page_two = client.get(
        "/api/v1/institute/rechecks?page=2&page_size=1", headers=headers
    )
    assert page_one.status_code == 200 and page_two.status_code == 200
    assert page_one.json()["data"]["total"] == 2
    assert len(page_one.json()["data"]["items"]) == 1
    assert len(page_two.json()["data"]["items"]) == 1
    assert page_one.json()["data"]["items"][0]["id"] != page_two.json()["data"]["items"][0]["id"]


def test_dashboard_anonymous_uv_ranking_cap_and_recent_batches_limit(
    client: TestClient, db_session: Session
) -> None:
    admin = SysUser(
        username="dash_edge_admin",
        password_hash=hash_password(DEFAULT_DEV_PASSWORD),
        role=UserRole.INSTITUTE_ADMIN.value,
        real_name="大屏边界管理员",
        must_change_password=False,
        is_first_login=False,
        status=1,
    )
    db_session.add(admin)
    db_session.commit()
    headers = _headers(_login(client, "dash_edge_admin").json()["data"]["access_token"])
    for log in db_session.scalars(select(AccessLog)):
        db_session.delete(log)
    db_session.commit()

    now = utcnow()
    db_session.add_all(
        [
            AccessLog(
                user_id=None,
                role="anonymous",
                event_type="workspace_open",
                path="/login",
                ip_hash=hmac_index("10.9.9.1"),
                created_at=now,
                updated_at=now,
            ),
            AccessLog(
                user_id=None,
                role="anonymous",
                event_type="workspace_open",
                path="/login",
                ip_hash=hmac_index("10.9.9.1"),
                created_at=now,
                updated_at=now,
            ),
            AccessLog(
                user_id=None,
                role="anonymous",
                event_type="workspace_open",
                path="/login",
                ip_hash=hmac_index("10.9.9.2"),
                created_at=now,
                updated_at=now,
            ),
            AccessLog(
                user_id=admin.id,
                role=UserRole.INSTITUTE_ADMIN.value,
                event_type="login",
                path="/api/v1/auth/login",
                ip_hash=hmac_index("10.9.9.3"),
                created_at=now,
                updated_at=now,
            ),
        ]
    )

    # 12 所高校各 1 篇论文 -> 高校排行 Top10 截断且按 (count, sampled_count, school_id) 稳定排序
    school_records = [
        _make_org(db_session, f"SC-CAP-{index:02d}") for index in range(12)
    ]
    for index, (school, college) in enumerate(school_records):
        _make_thesis(
            db_session,
            school,
            college,
            admin,
            f"CAP-{index:02d}",
            status="SUBMITTED",
        )

    # 6 个批次 -> 最近批次仅返回最新 5 条
    rule = SamplingRule(
        rule_name="大屏边界规则",
        sample_ratio=Decimal("10.00"),
        is_active=True,
        updated_by=admin.id,
    )
    db_session.add(rule)
    db_session.flush()
    for index in range(6):
        created_at = now + timedelta(minutes=index)
        db_session.add(
            SamplingBatch(
                batch_code=f"SB-CAP-{index}",
                rule_id=rule.id,
                sample_ratio=Decimal("10.00"),
                filter_snapshot_json="{}",
                total_candidates=1,
                sampled_count=1,
                graduation_year=2026,
                status="active",
                created_by=admin.id,
                created_at=created_at,
                updated_at=created_at,
            )
        )
    db_session.commit()

    resp = client.get(
        "/api/v1/institute/dashboard/overview?graduation_year=2026",
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]

    traffic = data["traffic_stats"]
    assert traffic["pv"] == 4
    assert traffic["uv"] == 3  # 匿名 IP1 + 匿名 IP2 + 登录管理员
    assert traffic["login_count"] == 1
    assert traffic["workspace_open_count"] == 3
    assert sum(item["pv"] for item in traffic["by_hour"]) == 4
    by_day_latest = traffic["by_day"][-1]
    assert by_day_latest["pv"] == 4
    assert by_day_latest["uv"] == 3
    by_event = {item["event_type"]: item["pv"] for item in traffic["by_event"]}
    assert by_event == {"login": 1, "workspace_open": 3}

    ranking = data["school_ranking"]
    assert len(ranking) == 10
    expected_ids = sorted(school.id for school, _ in school_records)[:10]
    assert [item["school_id"] for item in ranking] == expected_ids
    assert data["kpi"]["school_count"] == 12
    assert data["kpi"]["total_theses"] == 12

    recent = data["recent_batches"]
    assert len(recent) == 5
    assert [item["batch_code"] for item in recent] == [
        "SB-CAP-5",
        "SB-CAP-4",
        "SB-CAP-3",
        "SB-CAP-2",
        "SB-CAP-1",
    ]


# ---------------- 修订回归：Reviewer 重要项与并发锁 ----------------


def _for_update_tables(statements: list[object]) -> list[str]:
    """按执行顺序提取带 FOR UPDATE 的 SELECT 目标表名（用于验证固定锁顺序）。"""
    tables: list[str] = []
    for stmt in statements:
        if getattr(stmt, "_for_update_arg", None) is None:
            continue
        for desc in getattr(stmt, "column_descriptions", []):
            entity = desc.get("entity")
            if entity is not None and hasattr(entity, "__tablename__"):
                tables.append(entity.__tablename__)
                break
    return tables


def test_rubric_clone_inherits_default_and_forces_active_version(
    client: TestClient, db_session: Session
) -> None:
    headers, admin = _admin_headers(client, db_session)
    school, college = _make_org(db_session, "SC-RUBRIC-FIX")
    thesis = _make_thesis(db_session, school, college, admin, "RUBRIC-FIX-REF", status="SAMPLED")
    expert = db_session.scalar(select(SysUser).where(SysUser.username == "expert_01"))
    assert expert is not None

    def _reference(rubric_id: int, round_no: int) -> None:
        db_session.add(
            ReviewAssignment(
                thesis_id=thesis.id,
                expert_user_id=expert.id,
                assigned_by=admin.id,
                round_no=round_no,
                status="pending",
                rubric_id=rubric_id,
            )
        )
        db_session.commit()

    # 1) 初始默认模板（被引用）：更新时省略 is_default 应继承旧版 True，新版本默认生效 status=1
    created = client.post(
        "/api/v1/institute/rubrics",
        headers=headers,
        json=_rubric_payload(
            rubric_name="默认继承模板",
            discipline_category="教育学",
            is_default=True,
        ),
    )
    assert created.status_code == 200, created.text
    v1_id = created.json()["data"]["id"]
    _reference(v1_id, 1)

    payload_omit_default = _rubric_payload(
        rubric_name="默认继承模板",
        discipline_category="教育学",
        pass_score=65,
        grade_thresholds_json={"A": 90, "B": 75, "C": 65, "D": 0},
    )
    payload_omit_default.pop("is_default", None)
    payload_omit_default.pop("status", None)
    v2_resp = client.put(
        f"/api/v1/institute/rubrics/{v1_id}",
        headers=headers,
        json=payload_omit_default,
    )
    assert v2_resp.status_code == 200, v2_resp.text
    v2 = v2_resp.json()["data"]
    assert v2["id"] != v1_id
    assert v2["version"] == 2
    assert v2["parent_rubric_id"] == v1_id
    assert v2["is_default"] is True
    assert v2["status"] == 1
    assert v2["pass_score"] == 65.0
    db_session.expire_all()
    old_v1 = db_session.get(ReviewRubric, v1_id)
    assert old_v1 is not None
    assert old_v1.status == 0
    assert old_v1.is_default is False
    assert old_v1.pass_score == Decimal("60.00")

    # 2) 旧版停用后编辑（模拟前端残留提交 status=0 且省略 is_default）：
    #    克隆新版本仍强制 status=1 生效，并继承 v2 的默认标记
    _reference(v2["id"], 2)
    payload_stale_status = _rubric_payload(
        rubric_name="默认继承模板 v3",
        discipline_category="教育学",
        pass_score=66,
        grade_thresholds_json={"A": 90, "B": 75, "C": 66, "D": 0},
        status=0,
    )
    payload_stale_status.pop("is_default", None)
    v3_resp = client.put(
        f"/api/v1/institute/rubrics/{v2['id']}",
        headers=headers,
        json=payload_stale_status,
    )
    assert v3_resp.status_code == 200, v3_resp.text
    v3 = v3_resp.json()["data"]
    assert v3["id"] not in (v1_id, v2["id"])
    assert v3["version"] == 3
    assert v3["parent_rubric_id"] == v2["id"]
    assert v3["status"] == 1
    assert v3["is_default"] is True
    assert v3["pass_score"] == 66.0
    db_session.expire_all()
    old_v2 = db_session.get(ReviewRubric, v2["id"])
    assert old_v2 is not None
    assert old_v2.status == 0
    assert old_v2.is_default is False
    assert old_v2.pass_score == Decimal("65.00")

    # 3) 显式提交 is_default=False 时应尊重显式值，不再继承默认标记
    _reference(v3["id"], 3)
    v4_resp = client.put(
        f"/api/v1/institute/rubrics/{v3['id']}",
        headers=headers,
        json=_rubric_payload(
            rubric_name="默认继承模板 v4",
            discipline_category="教育学",
            is_default=False,
        ),
    )
    assert v4_resp.status_code == 200, v4_resp.text
    v4 = v4_resp.json()["data"]
    assert v4["version"] == 4
    assert v4["is_default"] is False
    assert v4["status"] == 1
    db_session.expire_all()
    old_v3 = db_session.get(ReviewRubric, v3["id"])
    assert old_v3 is not None
    assert old_v3.status == 0
    assert old_v3.is_default is False


def test_sampling_generate_rule_id_zero_or_negative_requires_saved_rule(
    client: TestClient, db_session: Session
) -> None:
    headers, admin = _admin_headers(client, db_session)
    scu = db_session.scalar(select(School).where(School.school_code == "SC10610"))
    assert scu is not None
    college = db_session.scalar(select(College).where(College.school_id == scu.id))
    assert college is not None

    # 无生效规则：省略 rule_id、rule_id=0、rule_id<0 统一明确 40000「请先保存抽检规则」
    for body in (
        {"graduation_year": 2026},
        {"graduation_year": 2026, "rule_id": 0},
        {"graduation_year": 2026, "rule_id": -1},
    ):
        resp = client.post(
            "/api/v1/institute/sampling-batches/generate",
            headers=headers,
            json=body,
        )
        assert resp.status_code == 400, (body, resp.text)
        assert resp.json()["code"] == 40000
        assert resp.json()["message"] == "请先保存抽检规则"

    # 显式正整数但不存在仍为 40400
    missing = client.post(
        "/api/v1/institute/sampling-batches/generate",
        headers=headers,
        json={"graduation_year": 2026, "rule_id": 999999},
    )
    assert missing.status_code == 404
    assert missing.json()["code"] == 40400

    # 保存生效规则后，rule_id=0 视为使用当前生效规则
    saved = client.put(
        "/api/v1/institute/sampling-rule",
        headers=headers,
        json={"sample_ratio": 100},
    )
    assert saved.status_code == 200, saved.text
    active_rule_id = saved.json()["data"]["id"]
    _make_thesis(db_session, scu, college, admin, "RULE-ZERO-1", status="SUBMITTED")
    db_session.commit()

    generated = client.post(
        "/api/v1/institute/sampling-batches/generate",
        headers=headers,
        json={"graduation_year": 2026, "rule_id": 0},
    )
    assert generated.status_code == 200, generated.text
    batch = db_session.get(SamplingBatch, generated.json()["data"]["batch_id"])
    assert batch is not None
    assert batch.rule_id == active_rule_id


def test_decide_recheck_locks_request_row_before_thesis(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, admin = _admin_headers(client, db_session)
    scu = db_session.scalar(select(School).where(School.school_code == "SC10610"))
    assert scu is not None
    college = db_session.scalar(select(College).where(College.school_id == scu.id))
    assert college is not None
    jwc = db_session.scalar(select(SysUser).where(SysUser.username == "jwc_scu"))
    assert jwc is not None

    thesis = _make_thesis(
        db_session,
        scu,
        college,
        jwc,
        "LOCK-RECHECK-1",
        status=ThesisStatus.RECHECK_APPLIED.value,
        feedback_version=1,
        recheck_count=1,
    )
    recheck = RecheckRequest(
        thesis_id=thesis.id,
        school_id=scu.id,
        applicant_user_id=jwc.id,
        reason="并发锁顺序验证",
        status="pending",
    )
    db_session.add(recheck)
    db_session.commit()

    seen: list[object] = []
    original_scalar = db_session.scalar

    def _spy_scalar(stmt, *args, **kwargs):
        seen.append(stmt)
        return original_scalar(stmt, *args, **kwargs)

    monkeypatch.setattr(db_session, "scalar", _spy_scalar)

    approved = client.post(
        f"/api/v1/institute/rechecks/{recheck.id}/decide",
        headers=headers,
        json={"decision": "approved", "decision_comment": "同意复审"},
    )
    assert approved.status_code == 200, approved.text

    lock_tables = _for_update_tables(seen)
    # 固定锁顺序：先 FOR UPDATE 锁 recheck_requests，再锁 theses
    assert lock_tables[:2] == ["recheck_requests", "theses"], lock_tables
    # 状态校验前必须已经持有复审单行锁
    recheck_stmt_index = next(
        index
        for index, stmt in enumerate(seen)
        if getattr(stmt, "_for_update_arg", None) is not None
        and any(
            (desc.get("entity") is not None and getattr(desc["entity"], "__tablename__", "") == "recheck_requests")
            for desc in getattr(stmt, "column_descriptions", [])
        )
    )
    thesis_lock_index = next(
        index
        for index, stmt in enumerate(seen)
        if getattr(stmt, "_for_update_arg", None) is not None
        and any(
            (desc.get("entity") is not None and getattr(desc["entity"], "__tablename__", "") == "theses")
            for desc in getattr(stmt, "column_descriptions", [])
        )
    )
    assert recheck_stmt_index < thesis_lock_index

    # 已审批后再次提交：后续读取到非 pending 状态并返回 40901
    repeat = client.post(
        f"/api/v1/institute/rechecks/{recheck.id}/decide",
        headers=headers,
        json={"decision": "rejected", "decision_comment": "重复审批"},
    )
    assert repeat.status_code == 409
    assert repeat.json()["code"] == 40901


def test_batch_void_and_close_lock_batch_row_for_update(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, admin = _admin_headers(client, db_session)
    scu = db_session.scalar(select(School).where(School.school_code == "SC10610"))
    assert scu is not None
    college = db_session.scalar(select(College).where(College.school_id == scu.id))
    assert college is not None
    client.put(
        "/api/v1/institute/sampling-rule",
        headers=headers,
        json={"sample_ratio": 100},
    )

    # 批次 1：作废路径锁 sampling_batches 行
    _make_thesis(db_session, scu, college, admin, "LOCK-VOID-1", status="SUBMITTED")
    db_session.commit()
    generated = client.post(
        "/api/v1/institute/sampling-batches/generate",
        headers=headers,
        json={"graduation_year": 2026},
    )
    assert generated.status_code == 200, generated.text
    batch1_id = generated.json()["data"]["batch_id"]

    seen_void: list[object] = []
    original_scalar_void = db_session.scalar
    original_scalars_void = db_session.scalars

    def _spy_void_scalar(stmt, *args, **kwargs):
        seen_void.append(stmt)
        return original_scalar_void(stmt, *args, **kwargs)

    def _spy_void_scalars(stmt, *args, **kwargs):
        seen_void.append(stmt)
        return original_scalars_void(stmt, *args, **kwargs)

    monkeypatch.setattr(db_session, "scalar", _spy_void_scalar)
    monkeypatch.setattr(db_session, "scalars", _spy_void_scalars)
    voided = client.post(
        f"/api/v1/institute/sampling-batches/{batch1_id}/void",
        headers=headers,
        json={"reason": "锁顺序回归"},
    )
    assert voided.status_code == 200, voided.text
    void_lock_tables = _for_update_tables(seen_void)
    assert void_lock_tables[:2] == ["sampling_batches", "theses"], void_lock_tables

    # 批次 2：结批路径锁 sampling_batches 行
    monkeypatch.setattr(db_session, "scalar", original_scalar_void)
    monkeypatch.setattr(db_session, "scalars", original_scalars_void)
    _make_thesis(db_session, scu, college, admin, "LOCK-CLOSE-1", status="SUBMITTED")
    db_session.commit()
    generated2 = client.post(
        "/api/v1/institute/sampling-batches/generate",
        headers=headers,
        json={"graduation_year": 2026},
    )
    assert generated2.status_code == 200, generated2.text
    batch2_id = generated2.json()["data"]["batch_id"]
    for item in db_session.scalars(
        select(SamplingBatchItem).where(SamplingBatchItem.batch_id == batch2_id)
    ):
        thesis_row = db_session.get(Thesis, item.thesis_id)
        assert thesis_row is not None
        thesis_row.status = "PASSED"
    db_session.commit()

    seen_close: list[object] = []

    def _spy_close_scalar(stmt, *args, **kwargs):
        seen_close.append(stmt)
        return original_scalar_void(stmt, *args, **kwargs)

    def _spy_close_scalars(stmt, *args, **kwargs):
        seen_close.append(stmt)
        return original_scalars_void(stmt, *args, **kwargs)

    monkeypatch.setattr(db_session, "scalar", _spy_close_scalar)
    monkeypatch.setattr(db_session, "scalars", _spy_close_scalars)
    closed = client.post(
        f"/api/v1/institute/sampling-batches/{batch2_id}/close",
        headers=headers,
        json={},
    )
    assert closed.status_code == 200, closed.text
    close_lock_tables = _for_update_tables(seen_close)
    assert close_lock_tables[:2] == ["sampling_batches", "theses"], close_lock_tables
