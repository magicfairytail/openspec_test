"""Wave 0-2 (auth-rbac-and-account-center) 认证、密码策略、敏感脱敏、RBAC 与三级组织隔离测试。"""

from __future__ import annotations

from datetime import timedelta

from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import (
    CurrentUser,
    assert_college_scope,
    assert_school_scope,
    require_initialized_user,
    require_roles,
)
from app.core.enums import UserRole
from app.core.security import decrypt_sensitive, encrypt_sensitive, mask_bank_card, mask_id_card, mask_phone
from app.db.base import utcnow
from app.db.seed import DEFAULT_DEV_PASSWORD, seed_database
from app.db.session import get_db
from app.main import create_app
from app.models.org_user import SysUser, VerificationCode
from app.schemas.common import ok


def _login(tc: TestClient, account: str, password: str = DEFAULT_DEV_PASSWORD, remember_me: bool = False):
    return tc.post(
        "/api/v1/auth/login",
        json={"account": account, "password": password, "remember_me": remember_me},
    )


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ---------- 1. user-authentication: 多标识登录、统一错误文案、5 次锁定、禁用拒绝 ----------


def test_multi_identifier_login_and_masked_profile(client: TestClient, db_session: Session) -> None:
    seed_database(db_session)
    # 幂等性验证：二次执行不再重复写入
    second = seed_database(db_session)
    assert second == {"schools": 0, "colleges": 0, "users": 0}

    # 昵称、手机号、邮箱均可登录
    for identifier in ("expert_01", "13800000005", "expert01@expert.demo.cn"):
        resp = _login(client, identifier)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["access_token"]
        assert data["refresh_token"]
        assert data["user"]["username"] == "expert_01"
        assert data["user"]["role"] == UserRole.EXPERT.value
        assert data["user"]["phone_masked"] == "138****0005"

    # 数据库内手机号为密文而非明文
    raw_user = db_session.scalar(select(SysUser).where(SysUser.username == "expert_01"))
    assert raw_user is not None
    assert raw_user.phone_enc is not None
    assert "13800000005" not in raw_user.phone_enc
    assert decrypt_sensitive(raw_user.phone_enc) == "13800000005"

    # 身份证与银行卡加密脱敏工具验证
    id_cipher = encrypt_sensitive("510104199001011234")
    bank_cipher = encrypt_sensitive("6222021234567890123")
    assert "510104199001011234" not in id_cipher
    assert mask_id_card(decrypt_sensitive(id_cipher)) == "5101**********1234"
    assert mask_bank_card(decrypt_sensitive(bank_cipher)) == "6222***********0123"
    assert mask_phone("13800001234") == "138****1234"


def test_wrong_password_unified_message_and_lockout(client: TestClient, db_session: Session) -> None:
    seed_database(db_session)

    # 不存在账号与错误密码均严格返回“账号或密码错误”
    r_missing = _login(client, "nobody_exists", "AnyPass@123")
    assert r_missing.status_code == 401
    assert r_missing.json()["code"] == 40100
    assert r_missing.json()["message"] == "账号或密码错误"

    for _ in range(5):
        r_wrong = _login(client, "cs_scu", "WrongPass@123")
        assert r_wrong.status_code == 401
        assert r_wrong.json()["message"] == "账号或密码错误"

    # 第 6 次即便密码正确也被锁定拒绝
    r_locked = _login(client, "cs_scu", DEFAULT_DEV_PASSWORD)
    assert r_locked.status_code == 403
    assert r_locked.json()["code"] == 40300

    # 禁用账号拒绝登录
    admin = db_session.scalar(select(SysUser).where(SysUser.username == "ee_scu"))
    assert admin is not None
    admin.status = 0
    db_session.commit()
    r_disabled = _login(client, "ee_scu", DEFAULT_DEV_PASSWORD)
    assert r_disabled.status_code == 403


def test_remember_me_refresh_and_change_password_invalidates_old_tokens(
    client: TestClient, db_session: Session
) -> None:
    seed_database(db_session)

    login_resp = _login(client, "leader_01", DEFAULT_DEV_PASSWORD, remember_me=True)
    assert login_resp.status_code == 200
    tokens = login_resp.json()["data"]
    old_access = tokens["access_token"]
    old_refresh = tokens["refresh_token"]

    # 刷新令牌可换取新 access_token
    refresh_resp = client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
    assert refresh_resp.status_code == 200
    assert refresh_resp.json()["data"]["access_token"]

    # 密码强度检测与拒绝低强度密码
    weak_check = client.post("/api/v1/auth/password/strength", json={"password": "123456"})
    assert weak_check.status_code == 200
    assert weak_check.json()["data"]["level"] == "low"
    assert weak_check.json()["data"]["passed"] is False

    r_weak = client.post(
        "/api/v1/auth/change-password",
        headers=_auth_header(old_access),
        json={"old_password": DEFAULT_DEV_PASSWORD, "new_password": "12345678", "confirm_password": "12345678"},
    )
    assert r_weak.status_code == 422
    assert r_weak.json()["code"] == 42200

    # 中/高强度修改密码成功，旧 access_token 与 old_refresh_token 立即失效
    r_ok = client.post(
        "/api/v1/auth/change-password",
        headers=_auth_header(old_access),
        json={"old_password": DEFAULT_DEV_PASSWORD, "new_password": "NewStrong#2026", "confirm_password": "NewStrong#2026"},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["data"]["relogin_required"] is True

    r_old_me = client.get("/api/v1/auth/me", headers=_auth_header(old_access))
    assert r_old_me.status_code == 401

    r_old_refresh = client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
    assert r_old_refresh.status_code == 401

    # 新密码重新登录成功
    r_relogin = _login(client, "leader_01", "NewStrong#2026")
    assert r_relogin.status_code == 200


def test_forgot_password_code_verification_and_anti_replay(client: TestClient, db_session: Session) -> None:
    seed_database(db_session)

    # 先触发锁定，验证重置密码可同时解锁
    for _ in range(5):
        _login(client, "expert_01", "BadPass@1")
    assert _login(client, "expert_01", DEFAULT_DEV_PASSWORD).status_code == 403

    r_send = client.post(
        "/api/v1/auth/forgot-password/send-code",
        json={"channel": "sms", "target": "13800000005"},
    )
    assert r_send.status_code == 200
    assert r_send.json()["data"]["sent"] is True

    # 60 秒冷却期内重复发送被拒绝
    r_cooldown = client.post(
        "/api/v1/auth/forgot-password/send-code",
        json={"channel": "sms", "target": "13800000005"},
    )
    assert r_cooldown.status_code == 400

    # 错误验证码被拒绝
    r_bad_code = client.post(
        "/api/v1/auth/forgot-password/reset",
        json={
            "channel": "sms",
            "target": "13800000005",
            "code": "000000",
            "new_password": "ResetOk#2026",
            "confirm_password": "ResetOk#2026",
        },
    )
    assert r_bad_code.status_code == 400

    # 正确验证码（mock=123456）重置成功
    r_reset = client.post(
        "/api/v1/auth/forgot-password/reset",
        json={
            "channel": "sms",
            "target": "13800000005",
            "code": "123456",
            "new_password": "ResetOk#2026",
            "confirm_password": "ResetOk#2026",
        },
    )
    assert r_reset.status_code == 200
    assert r_reset.json()["data"]["reset"] is True

    # 重放已核销验证码被拒绝
    r_replay = client.post(
        "/api/v1/auth/forgot-password/reset",
        json={
            "channel": "sms",
            "target": "13800000005",
            "code": "123456",
            "new_password": "ResetAgain#2026",
            "confirm_password": "ResetAgain#2026",
        },
    )
    assert r_replay.status_code == 400

    # 过期验证码被拒绝
    vc = db_session.scalar(select(VerificationCode).order_by(VerificationCode.id.desc()))
    assert vc is not None
    vc.used_at = None
    vc.expires_at = utcnow() - timedelta(minutes=1)
    db_session.commit()
    r_expired = client.post(
        "/api/v1/auth/forgot-password/reset",
        json={
            "channel": "sms",
            "target": "13800000005",
            "code": "123456",
            "new_password": "ResetExp#2026",
            "confirm_password": "ResetExp#2026",
        },
    )
    assert r_expired.status_code == 400

    # 新密码可正常登录且锁定已解除
    assert _login(client, "expert_01", "ResetOk#2026").status_code == 200


# ---------- 2. rbac-and-org-scope: 五角色 RBAC、三级组织数据隔离与首次登录守卫 ----------


def test_rbac_org_scope_and_first_login_guard(db_session: Session) -> None:
    seed_database(db_session)

    app = create_app()

    def _override_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_db

    @app.get("/api/v1/_probe/institute-only")
    def _institute_only(user: CurrentUser = Depends(require_roles(UserRole.INSTITUTE_ADMIN))):
        return ok({"role": user.role.value})

    @app.get("/api/v1/_probe/school/{school_id}")
    def _school_res(
        school_id: int,
        user: CurrentUser = Depends(
            require_roles(UserRole.INSTITUTE_ADMIN, UserRole.ACADEMIC_AFFAIRS, UserRole.COLLEGE)
        ),
    ):
        assert_school_scope(user, school_id)
        return ok({"school_id": school_id})

    @app.get("/api/v1/_probe/school/{school_id}/college/{college_id}")
    def _college_res(
        school_id: int,
        college_id: int,
        user: CurrentUser = Depends(
            require_roles(UserRole.INSTITUTE_ADMIN, UserRole.ACADEMIC_AFFAIRS, UserRole.COLLEGE)
        ),
    ):
        assert_college_scope(user, school_id, college_id)
        return ok({"school_id": school_id, "college_id": college_id})

    @app.get("/api/v1/_probe/initialized-only")
    def _initialized_only(user: CurrentUser = Depends(require_initialized_user)):
        return ok({"user_id": user.id})

    with TestClient(app, raise_server_exceptions=False) as tc:
        admin_tok = _login(tc, "admin").json()["data"]["access_token"]
        jwc_data = _login(tc, "jwc_scu").json()["data"]
        jwc_tok = jwc_data["access_token"]
        scu_id = jwc_data["user"]["school_id"]

        cs_data = _login(tc, "cs_scu").json()["data"]
        cs_tok = cs_data["access_token"]
        cs_college_id = cs_data["user"]["college_id"]

        ee_data = _login(tc, "ee_scu").json()["data"]
        ee_college_id = ee_data["user"]["college_id"]

        jwc_new_tok = _login(tc, "jwc_new").json()["data"]["access_token"]
        expert_new_tok = _login(tc, "expert_new").json()["data"]["access_token"]

        # 1) RBAC: 评估院可进评估院端点，二级学院越权返回 403
        assert tc.get("/api/v1/_probe/institute-only", headers=_auth_header(admin_tok)).status_code == 200
        r_forbid = tc.get("/api/v1/_probe/institute-only", headers=_auth_header(cs_tok))
        assert r_forbid.status_code == 403
        assert r_forbid.json()["code"] == 40300

        # 2) 三级组织数据隔离:
        # 评估院跨校跨院全部放行
        assert tc.get(f"/api/v1/_probe/school/{scu_id + 1}", headers=_auth_header(admin_tok)).status_code == 200
        # 教务处访问本校及本校下属学院放行，访问他校 403
        assert tc.get(f"/api/v1/_probe/school/{scu_id}", headers=_auth_header(jwc_tok)).status_code == 200
        assert (
            tc.get(
                f"/api/v1/_probe/school/{scu_id}/college/{ee_college_id}",
                headers=_auth_header(jwc_tok),
            ).status_code
            == 200
        )
        assert tc.get(f"/api/v1/_probe/school/{scu_id + 1}", headers=_auth_header(jwc_tok)).status_code == 403

        # 二级学院仅限本院，跨同校其他学院返回 403
        assert (
            tc.get(
                f"/api/v1/_probe/school/{scu_id}/college/{cs_college_id}",
                headers=_auth_header(cs_tok),
            ).status_code
            == 200
        )
        r_cross_college = tc.get(
            f"/api/v1/_probe/school/{scu_id}/college/{ee_college_id}",
            headers=_auth_header(cs_tok),
        )
        assert r_cross_college.status_code == 403
        assert r_cross_college.json()["code"] == 40300

        # 3) 首次登录强制初始化守卫 (40301):
        # 新账号默认处于 must_change_password 态，前端优先引导改密
        me_jwc_new = tc.get("/api/v1/auth/me", headers=_auth_header(jwc_new_tok))
        assert me_jwc_new.status_code == 200
        assert me_jwc_new.json()["data"]["onboarding_required_type"] == "change_password"
        assert me_jwc_new.json()["data"]["must_change_password"] is True

        me_exp_new = tc.get("/api/v1/auth/me", headers=_auth_header(expert_new_tok))
        assert me_exp_new.status_code == 200
        assert me_exp_new.json()["data"]["onboarding_required_type"] == "change_password"

        # 常规业务接口拦截并返回 40301
        r_block_jwc = tc.get("/api/v1/_probe/initialized-only", headers=_auth_header(jwc_new_tok))
        assert r_block_jwc.status_code == 403
        assert r_block_jwc.json()["code"] == 40301
        assert r_block_jwc.json()["data"]["onboarding_required_type"] == "change_password"

        r_block_exp = tc.get("/api/v1/_probe/initialized-only", headers=_auth_header(expert_new_tok))
        assert r_block_exp.status_code == 403
        assert r_block_exp.json()["code"] == 40301

        # 改密完成后：新入驻教务处继续被引导补全学校信息，专家继续被引导补全专家档案
        u_jwc = db_session.scalar(select(SysUser).where(SysUser.username == "jwc_new"))
        u_exp = db_session.scalar(select(SysUser).where(SysUser.username == "expert_new"))
        assert u_jwc is not None and u_exp is not None
        u_jwc.must_change_password = False
        u_exp.must_change_password = False
        db_session.commit()

        me_jwc_after = tc.get("/api/v1/auth/me", headers=_auth_header(jwc_new_tok))
        assert me_jwc_after.json()["data"]["onboarding_required_type"] == "school_profile"
        me_exp_after = tc.get("/api/v1/auth/me", headers=_auth_header(expert_new_tok))
        assert me_exp_after.json()["data"]["onboarding_required_type"] == "expert_onboarding"
        assert tc.get("/api/v1/_probe/initialized-only", headers=_auth_header(jwc_new_tok)).status_code == 403

        # 完成角色对应的档案初始化后自动放行
        school = db_session.scalar(select(SysUser).where(SysUser.username == "jwc_new"))
        assert school is not None and school.school is not None
        school.school.profile_completed = True
        profile = u_exp.expert_profile
        assert profile is not None
        profile.profile_completed = True
        db_session.commit()
        assert tc.get("/api/v1/_probe/initialized-only", headers=_auth_header(jwc_new_tok)).status_code == 200
        assert tc.get("/api/v1/_probe/initialized-only", headers=_auth_header(expert_new_tok)).status_code == 200
