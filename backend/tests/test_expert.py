"""Track 4 专家与专家组组长端契约测试。"""

from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import ServiceUnavailableError
from app.core.security import (
    create_access_token,
    encrypt_email,
    encrypt_sensitive,
    hmac_index,
    password_signature,
)
from app.core.storage import LocalFileStorage
from app.models.governance import Notification, SchoolFeedback
from app.models.org_user import College, ExpertProfile, School, SysUser
from app.models.review import (
    ReviewAssignment,
    ReviewRecord,
    ReviewRubric,
    ReviewRubricItem,
)
from app.models.thesis import Thesis, ThesisFile
from app.modules.expert import service as expert_service


def _headers(user: SysUser) -> dict[str, str]:
    token, _expires = create_access_token(
        user.id,
        user.role,
        password_signature(user.password_hash),
        int(user.token_version or 0),
    )
    return {"Authorization": f"Bearer {token}"}


def _make_user(
    db: Session,
    username: str,
    role: str,
    *,
    real_name: str,
    school_id: int | None = None,
    college_id: int | None = None,
    phone: str | None = None,
    email: str | None = None,
    must_change_password: bool = False,
) -> SysUser:
    phone = phone or f"139{abs(hash(username)) % 10_000_000:07d}"
    email = email or f"{username}@example.test"
    email_enc, email_hash = encrypt_email(email)
    user = SysUser(
        username=username,
        password_hash="test-password-hash",
        role=role,
        school_id=school_id,
        college_id=college_id,
        real_name=real_name,
        is_first_login=False,
        must_change_password=must_change_password,
        token_version=0,
        status=1,
        phone_enc=encrypt_sensitive(phone),
        phone_hash=hmac_index(phone),
        email_enc=email_enc,
        email_hash=email_hash,
    )
    db.add(user)
    db.flush()
    return user


def _make_profile(
    db: Session,
    user: SysUser,
    *,
    name: str,
    organization: str,
    major: str,
    school_id: int | None,
    is_external: bool = False,
    completed: bool = True,
) -> ExpertProfile:
    profile = ExpertProfile(
        user_id=user.id,
        real_name=name,
        organization=organization,
        school_id=school_id,
        is_external=is_external,
        title="教授",
        major_field=major,
        profile_completed=completed,
    )
    db.add(profile)
    db.flush()
    return profile


def _valid_pdf(text: str) -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.add_metadata({"/Title": text})
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


@pytest.fixture()
def scenario(
    db_session: Session,
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, Any]:
    storage = LocalFileStorage(root_dir=tmp_path / "uploads", max_size_bytes=2 * 1024 * 1024)
    monkeypatch.setattr(expert_service, "get_storage", lambda: storage)

    def fake_notify(db: Session, *args: Any, **kwargs: Any) -> Notification:
        recipient_id = kwargs.get("recipient_user_id")
        if recipient_id is None:
            recipient = kwargs.get("recipient") or kwargs.get("user") or (args[0] if args else None)
            recipient_id = recipient.id if isinstance(recipient, SysUser) else recipient
        notification = Notification(
            recipient_user_id=int(recipient_id),
            category=kwargs.get("category", "test"),
            title=kwargs.get("title", "test"),
            content=kwargs.get("content", ""),
            related_thesis_id=kwargs.get("related_thesis_id"),
            channel_delivery_json="{}",
            is_read=False,
        )
        db.add(notification)
        db.flush()
        return notification

    def fake_notify_leaders(db: Session, _scenario: str, **kwargs: Any) -> list[Notification]:
        leader = db.scalar(select(SysUser).where(SysUser.role == "expert_leader", SysUser.status == 1))
        if leader is None:
            return []
        return [
            fake_notify(
                db,
                recipient_user_id=leader.id,
                category=kwargs.get("category", "leader"),
                title=kwargs.get("title", "leader"),
                content=kwargs.get("content", ""),
                related_thesis_id=kwargs.get("thesis_id"),
            )
        ]

    monkeypatch.setattr(expert_service, "notify_user", fake_notify)
    monkeypatch.setattr(expert_service, "notify_expert_leaders", fake_notify_leaders)

    target_school = School(school_code="TARGET01", school_name="目标大学")
    other_school = School(school_code="OTHER01", school_name="外部大学")
    db_session.add_all([target_school, other_school])
    db_session.flush()
    college = College(
        school_id=target_school.id,
        college_code="CS01",
        college_name="目标计算机学院",
    )
    db_session.add(college)
    db_session.flush()

    leader = _make_user(
        db_session,
        "leader_good",
        "expert_leader",
        real_name="王组长",
        school_id=None,
    )
    _make_profile(
        db_session,
        leader,
        name="王组长",
        organization="省评审专家组",
        major="计算机科学与技术",
        school_id=None,
        is_external=True,
    )
    jwc = _make_user(
        db_session,
        "jwc_target",
        "academic_affairs",
        real_name="教务处老师",
        school_id=target_school.id,
    )
    college_user = _make_user(
        db_session,
        "college_target",
        "college",
        real_name="学院老师",
        school_id=target_school.id,
        college_id=college.id,
    )

    expert_a = _make_user(db_session, "expert_a", "expert", real_name="张评审")
    expert_a_profile = _make_profile(
        db_session,
        expert_a,
        name="张评审",
        organization="成都测试学院",
        major="计算机科学与技术",
        school_id=other_school.id,
    )
    expert_a_profile.bank_card_enc = encrypt_sensitive("6222000011112222")
    expert_a_profile.bank_name = "测试银行"
    expert_a_profile.id_card_enc = encrypt_sensitive("510100199001011234")
    expert_a_profile.id_card_hash = hmac_index("510100199001011234")

    expert_b = _make_user(db_session, "expert_b", "expert", real_name="李评审")
    _make_profile(
        db_session,
        expert_b,
        name="李评审",
        organization="另一测试学院",
        major="软件工程",
        school_id=other_school.id,
    )
    expert_c = _make_user(db_session, "expert_c", "expert", real_name="赵评审")
    _make_profile(
        db_session,
        expert_c,
        name="赵评审",
        organization="第三测试学院",
        major="软件工程",
        school_id=other_school.id,
    )
    expert_same = _make_user(db_session, "expert_same", "expert", real_name="同校专家")
    _make_profile(
        db_session,
        expert_same,
        name="同校专家",
        organization="目标大学",
        major="计算机科学与技术",
        school_id=target_school.id,
    )
    expert_unbound = _make_user(db_session, "expert_unbound", "expert", real_name="未绑校专家")
    _make_profile(
        db_session,
        expert_unbound,
        name="未绑校专家",
        organization="未知单位",
        major="计算机科学与技术",
        school_id=None,
        is_external=False,
    )

    thesis = Thesis(
        thesis_code="SC202600001",
        school_id=target_school.id,
        college_id=college.id,
        uploader_user_id=college_user.id,
        title="基于双盲评审的论文质量研究",
        department="计算机学院",
        major="计算机科学与技术",
        student_name="机密学生甲",
        student_no="2022999999",
        supervisor="机密导师乙",
        discipline_category="通用本科类",
        status="SAMPLED",
        review_type="initial",
        feedback_version=0,
        current_round_target_experts=2,
    )
    db_session.add(thesis)
    db_session.flush()

    main_meta = storage.save(
        "毕业论文原稿.pdf",
        _valid_pdf("secret-student-info"),
        "application/pdf",
        file_role="main_thesis",
    )
    plagiarism_meta = storage.save(
        "查重报告.pdf",
        _valid_pdf("plagiarism"),
        "application/pdf",
        file_role="plagiarism_report",
    )
    attachment_buffer = io.BytesIO()
    with zipfile.ZipFile(attachment_buffer, "w", compression=zipfile.ZIP_DEFLATED) as attachment_zip:
        attachment_zip.writestr("data.txt", "synthetic attachment")
    attachment_meta = storage.save(
        "实验数据附件.zip",
        attachment_buffer.getvalue(),
        "application/zip",
        file_role="attachment",
        sensitive_keywords=["机密学生甲"],
    )
    for meta, role in (
        (main_meta, "main_thesis"),
        (plagiarism_meta, "plagiarism_report"),
        (attachment_meta, "attachment"),
    ):
        db_session.add(
            ThesisFile(
                thesis_id=thesis.id,
                file_role=role,
                original_name=meta.original_name,
                object_key=meta.object_key,
                mime_type=meta.mime_type,
                file_size=meta.file_size,
                sha256=hashlib.sha256(storage.open_stream(meta.object_key).read()).hexdigest(),
                uploaded_by=college_user.id,
                version=1,
                is_current=True,
            )
        )

    rubric = ReviewRubric(
        rubric_name="通用本科评审模板",
        discipline_category="通用本科类",
        max_score=100,
        pass_score=60,
        grade_thresholds_json='{"A":90,"B":75,"C":60,"D":0}',
        special_grade_rule_json="{}",
        version=3,
        is_default=True,
        status=1,
    )
    db_session.add(rubric)
    db_session.flush()
    rubric_items = [
        ReviewRubricItem(
            rubric_id=rubric.id,
            level1_name="学术质量",
            level1_weight=60,
            level2_name="选题与综述",
            level2_description="选题价值与文献综述",
            max_score=60,
            sort_order=1,
        ),
        ReviewRubricItem(
            rubric_id=rubric.id,
            level1_name="写作规范",
            level1_weight=40,
            level2_name="结构与规范",
            level2_description="结构与学术规范",
            max_score=40,
            sort_order=2,
        ),
    ]
    db_session.add_all(rubric_items)
    db_session.commit()

    return {
        "client": client,
        "db": db_session,
        "storage": storage,
        "school": target_school,
        "other_school": other_school,
        "college": college,
        "leader": leader,
        "jwc": jwc,
        "college_user": college_user,
        "expert_a": expert_a,
        "expert_b": expert_b,
        "expert_c": expert_c,
        "expert_same": expert_same,
        "expert_unbound": expert_unbound,
        "thesis": thesis,
        "rubric": rubric,
        "rubric_items": rubric_items,
    }


def _dispatch_manual(scenario: dict[str, Any], expert_ids: list[int] | None = None) -> dict[str, Any]:
    client: TestClient = scenario["client"]
    ids = expert_ids or [scenario["expert_a"].id, scenario["expert_b"].id]
    response = client.post(
        "/api/v1/expert/leader/dispatch",
        headers=_headers(scenario["leader"]),
        json={
            "thesis_id": scenario["thesis"].id,
            "dispatch_mode": "manual",
            "expert_user_ids": ids,
            "due_days": 14,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


def _assignment_id(db: Session, thesis_id: int, expert_user_id: int) -> int:
    value = db.scalar(
        select(ReviewAssignment.id).where(
            ReviewAssignment.thesis_id == thesis_id,
            ReviewAssignment.expert_user_id == expert_user_id,
            ReviewAssignment.status != "cancelled",
        )
    )
    assert value is not None
    return value


def _valid_submit(scores: tuple[str, str], *, comment: str | None = None) -> dict[str, Any]:
    return {
        "veto_political": False,
        "veto_academic": False,
        "comment": comment or "论文选题具有现实意义，论证较充分，格式基本符合学校规范要求。",
        "item_scores": [
            {"rubric_item_id": 0, "score": scores[0]},
            {"rubric_item_id": 0, "score": scores[1]},
        ],
    }


def _submit_payload(scenario: dict[str, Any], scores: tuple[str, str], **overrides: Any) -> dict[str, Any]:
    payload = _valid_submit(scores)
    payload["item_scores"] = [
        {"rubric_item_id": scenario["rubric_items"][0].id, "score": scores[0]},
        {"rubric_item_id": scenario["rubric_items"][1].id, "score": scores[1]},
    ]
    payload.update(overrides)
    return payload


def test_profile_onboarding_role_rules_and_immutable_fields(
    scenario: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client: TestClient = scenario["client"]
    db: Session = scenario["db"]
    leader_new = _make_user(db, "leader_new", "expert_leader", real_name="新组长")
    expert_new = _make_user(db, "expert_new", "expert", real_name="新专家")
    expert_new2 = _make_user(db, "expert_new2", "expert", real_name="新专家二")
    db.commit()

    leader_headers = _headers(leader_new)
    res = client.post(
        "/api/v1/expert/onboarding",
        headers=leader_headers,
        json={
            "real_name": "新组长",
            "organization": "省外评审机构",
            "title": "教授",
            "major_field": "计算机科学与技术",
            "bank_card": "6222000011112222",
        },
    )
    assert res.status_code == 422
    assert res.json()["code"] == 42200

    res = client.post(
        "/api/v1/expert/onboarding",
        headers=leader_headers,
        json={
            "real_name": "新组长",
            "organization": "省外评审机构",
            "title": "教授",
            "major_field": "计算机科学与技术",
        },
    )
    assert res.status_code == 200, res.text
    assert res.json()["data"]["completed"] is True

    expert_headers = _headers(expert_new)
    res = client.post(
        "/api/v1/expert/onboarding",
        headers=expert_headers,
        json={
            "real_name": "新专家",
            "organization": "测试大学",
            "title": "副教授",
            "major_field": "软件工程",
        },
    )
    assert res.status_code == 422
    assert res.json()["code"] == 42200

    res = client.post(
        "/api/v1/expert/onboarding",
        headers=expert_headers,
        json={
            "real_name": "新专家",
            "organization": "测试大学",
            "title": "副教授",
            "major_field": "软件工程",
            "bank_card": "6222000011113333",
            "bank_name": "测试银行",
            "id_card": "510100199001019999",
            "school_id": scenario["other_school"].id,
        },
    )
    assert res.status_code == 422
    assert res.json()["code"] == 42200

    res = client.post(
        "/api/v1/expert/onboarding",
        headers=expert_headers,
        json={
            "real_name": "新专家",
            "organization": "测试大学",
            "title": "副教授",
            "major_field": "软件工程",
            "bank_card": "6222000011113333",
            "bank_name": "测试银行",
            "id_card": "510100199001019999",
        },
    )
    assert res.status_code == 200

    res = client.post(
        "/api/v1/expert/onboarding",
        headers=_headers(expert_new2),
        json={
            "real_name": "新专家二",
            "organization": "另一大学",
            "title": "教授",
            "major_field": "计算机",
            "bank_card": "6222000011114444",
            "bank_name": "测试银行",
            "id_card": "510100199001019999",
        },
    )
    assert res.status_code == 409
    assert res.json()["code"] == 40900

    res = client.get("/api/v1/expert/profile", headers=_headers(scenario["expert_a"]))
    assert res.status_code == 200
    profile = res.json()["data"]
    assert profile["bank_card_masked"].endswith("2222")
    assert profile["id_card_masked"].endswith("1234")
    assert "510100199001011234" not in res.text
    assert "6222000011112222" not in res.text

    res = client.put(
        "/api/v1/expert/profile",
        headers=_headers(scenario["leader"]),
        json={"is_external": True},
    )
    assert res.status_code == 422
    assert res.json()["code"] == 42200

    original_phone_enc = scenario["expert_a"].phone_enc

    def _sms_unavailable(*_args: Any, **_kwargs: Any):
        raise ServiceUnavailableError("短信网关不可用", code=50300)

    monkeypatch.setattr(expert_service, "issue_verification_code", _sms_unavailable)
    res = client.post(
        "/api/v1/expert/profile/send-bind-code",
        headers=expert_headers,
        json={"channel": "sms", "target": "13912345678"},
    )
    assert res.status_code == 503
    assert res.json()["code"] == 50300
    db.refresh(scenario["expert_a"])
    assert scenario["expert_a"].phone_enc == original_phone_enc


def test_manual_and_auto_dispatch_with_same_school_guard(scenario: dict[str, Any]) -> None:
    client: TestClient = scenario["client"]
    leader_headers = _headers(scenario["leader"])
    thesis_id = scenario["thesis"].id

    res = client.get("/api/v1/expert/leader/dispatch-pool", headers=leader_headers)
    assert res.status_code == 200
    assert [item["thesis_id"] for item in res.json()["data"]["items"]] == [thesis_id]

    res = client.get(
        "/api/v1/expert/leader/available-experts",
        headers=leader_headers,
        params={"thesis_id": thesis_id, "page_size": 100},
    )
    assert res.status_code == 200
    available_ids = {item["user_id"] for item in res.json()["data"]["items"]}
    assert scenario["expert_same"].id not in available_ids
    assert scenario["expert_unbound"].id not in available_ids
    assert scenario["expert_a"].id in available_ids
    assert scenario["expert_b"].id in available_ids

    res = client.post(
        "/api/v1/expert/leader/dispatch",
        headers=leader_headers,
        json={"thesis_id": thesis_id, "dispatch_mode": "auto", "auto_count": 2},
    )
    assert res.status_code == 400
    assert res.json()["code"] == 40000
    assert res.json()["data"]["available_count"] == 1
    scenario["db"].refresh(scenario["thesis"])
    assert scenario["thesis"].status == "SAMPLED"

    res = client.post(
        "/api/v1/expert/leader/dispatch",
        headers=leader_headers,
        json={
            "thesis_id": thesis_id,
            "dispatch_mode": "manual",
            "expert_user_ids": [scenario["expert_same"].id],
        },
    )
    assert res.status_code == 400
    assert res.json()["code"] == 40000

    data = _dispatch_manual(scenario)
    assert data["thesis_status"] == "REVIEWING"
    assert data["round_no"] == 1
    assert data["rubric_id"] == scenario["rubric"].id
    assert data["target_expert_count"] == 2
    assert set(data["assigned_expert_ids"]) == {scenario["expert_a"].id, scenario["expert_b"].id}
    scenario["db"].refresh(scenario["thesis"])
    assert scenario["thesis"].status == "REVIEWING"
    assert scenario["thesis"].current_round_target_experts == 2


def test_blind_review_draft_submit_rounding_and_feedback(scenario: dict[str, Any]) -> None:
    client: TestClient = scenario["client"]
    db: Session = scenario["db"]
    _dispatch_manual(scenario)
    thesis_id = scenario["thesis"].id
    assignment_a = _assignment_id(db, thesis_id, scenario["expert_a"].id)
    assignment_b = _assignment_id(db, thesis_id, scenario["expert_b"].id)
    headers_a = _headers(scenario["expert_a"])
    headers_b = _headers(scenario["expert_b"])

    res = client.get("/api/v1/expert/assignments", headers=headers_a)
    assert res.status_code == 200
    assert res.json()["data"]["total"] == 1
    for leaked in ("机密学生甲", "2022999999", "机密导师乙", "目标大学", "目标计算机学院"):
        assert leaked not in res.text

    res = client.get(f"/api/v1/expert/assignments/{assignment_a}", headers=headers_a)
    assert res.status_code == 200
    detail = res.json()["data"]
    assert detail["rubric"]["rubric_id"] == scenario["rubric"].id
    assert len(detail["rubric"]["items"]) == 2
    assert detail["record"]["submitted_at"] is None
    for leaked in ("机密学生甲", "2022999999", "机密导师乙", "目标大学", "目标计算机学院"):
        assert leaked not in res.text

    res = client.get(f"/api/v1/expert/assignments/{assignment_a}", headers=headers_b)
    assert res.status_code == 403

    res = client.post(
        f"/api/v1/expert/assignments/{assignment_a}/save-draft",
        headers=headers_a,
        json={
            "comment": "暂存草稿意见",
            "item_scores": [{"rubric_item_id": scenario["rubric_items"][0].id, "score": "59.99"}],
        },
    )
    assert res.status_code == 200
    res = client.get(f"/api/v1/expert/assignments/{assignment_a}", headers=headers_a)
    record = res.json()["data"]["record"]
    assert record["comment"] == "暂存草稿意见"
    assert record["item_scores"][0]["score"] == "59.99"
    assert record["total_score"] is None and record["grade"] is None

    res = client.post(
        f"/api/v1/expert/assignments/{assignment_a}/submit",
        headers=headers_a,
        json=_submit_payload(scenario, ("59.99", "0"), comment="太短"),
    )
    assert res.status_code == 422 and res.json()["code"] == 42200

    res = client.post(
        f"/api/v1/expert/assignments/{assignment_a}/submit",
        headers=headers_a,
        json=_submit_payload(
            scenario,
            ("59.99", "0"),
            comment="本意见由张评审本人填写，内容具有真实意义并且超过二十个字。",
        ),
    )
    assert res.status_code == 422 and res.json()["code"] == 42200

    incomplete = _submit_payload(scenario, ("59.99", "0"))
    incomplete["item_scores"] = incomplete["item_scores"][:1]
    res = client.post(
        f"/api/v1/expert/assignments/{assignment_a}/submit",
        headers=headers_a,
        json=incomplete,
    )
    assert res.status_code == 422 and res.json()["code"] == 42200

    res = client.post(
        f"/api/v1/expert/assignments/{assignment_a}/submit",
        headers=headers_a,
        json=_submit_payload(scenario, ("59.99", "0")),
    )
    assert res.status_code == 200
    first = res.json()["data"]
    assert first["total_score"] == "59.99"
    assert first["grade"] == "D"
    assert first["is_passed"] is False
    assert first["thesis_status"] == "REVIEWING"

    res = client.post(f"/api/v1/expert/assignments/{assignment_b}/submit", headers=headers_b, json=_submit_payload(scenario, ("60.00", "0")))
    assert res.status_code == 200
    second = res.json()["data"]
    assert second["total_score"] == "60.00"
    assert second["grade"] == "C"
    assert second["is_passed"] is True
    assert second["thesis_status"] == "REVIEWED_PENDING"

    db.refresh(scenario["thesis"])
    assert str(scenario["thesis"].avg_score) == "60.00"
    assert scenario["thesis"].final_grade == "C"
    stored_records = list(db.scalars(select(ReviewRecord).order_by(ReviewRecord.id)))
    assert stored_records[0].thesis_file_id is not None
    assert stored_records[0].submitted_at is not None
    item_score = stored_records[0].item_scores[0] if stored_records[0].item_scores else None
    if item_score is None:
        db.refresh(stored_records[0])
        item_score = stored_records[0].item_scores[0]
    assert str(item_score.max_score_snapshot) == "60.00"

    res = client.get("/api/v1/expert/leader/results", headers=_headers(scenario["leader"]))
    assert res.status_code == 200
    assert res.json()["data"]["items"][0]["status"] == "REVIEWED_PENDING"

    res = client.get(f"/api/v1/expert/leader/results/{thesis_id}", headers=_headers(scenario["leader"]))
    assert res.status_code == 200
    assert {item["real_name"] for item in res.json()["data"]["experts"]} == {"张评审", "李评审"}

    res = client.post(
        f"/api/v1/expert/leader/results/{thesis_id}/feedback",
        headers=_headers(scenario["leader"]),
        json={"expected_round_no": 2, "summary_comment": "轮次已过期的反馈请求。"},
    )
    assert res.status_code == 409 and res.json()["code"] == 40901

    res = client.post(
        f"/api/v1/expert/leader/results/{thesis_id}/feedback",
        headers=_headers(scenario["leader"]),
        json={"expected_round_no": 1, "summary_comment": "经张评审评阅，论文达到本科要求。"},
    )
    assert res.status_code == 422 and res.json()["code"] == 42200

    res = client.post(
        f"/api/v1/expert/leader/results/{thesis_id}/feedback",
        headers=_headers(scenario["leader"]),
        json={
            "expected_round_no": 1,
            "summary_comment": "经专家组评议，论文达到本科毕业论文基本要求，请学校按反馈意见办理后续事宜。",
        },
    )
    assert res.status_code == 200
    feedback_data = res.json()["data"]
    assert feedback_data["thesis_status"] == "PASSED"
    assert feedback_data["feedback_pushed"] is True

    db.refresh(scenario["thesis"])
    assert scenario["thesis"].feedback_version == 1
    assert scenario["thesis"].feedback_pushed is True
    feedback = db.get(SchoolFeedback, feedback_data["feedback_id"])
    assert feedback is not None
    assert feedback.round_no == 1
    assert feedback.expert_opinions_snapshot_json
    assert "张评审" not in feedback.expert_opinions_snapshot_json
    assert "成都测试学院" not in feedback.expert_opinions_snapshot_json
    original_comments = [item.comment for item in db.scalars(select(ReviewRecord))]
    assert "张评审" not in original_comments[0]
    notified_ids = set(db.scalars(select(Notification.recipient_user_id)))
    assert scenario["jwc"].id in notified_ids
    assert scenario["college_user"].id in notified_ids


def test_veto_allows_empty_items_and_forces_zero_grade(scenario: dict[str, Any]) -> None:
    client: TestClient = scenario["client"]
    db: Session = scenario["db"]
    _dispatch_manual(scenario)
    assignment_a = _assignment_id(db, scenario["thesis"].id, scenario["expert_a"].id)
    assignment_b = _assignment_id(db, scenario["thesis"].id, scenario["expert_b"].id)

    res = client.post(
        f"/api/v1/expert/assignments/{assignment_a}/submit",
        headers=_headers(scenario["expert_a"]),
        json={
            "veto_political": False,
            "veto_academic": True,
            "veto_reason": "存在明确学术诚信问题，需要学校进一步核查处理。",
            "comment": "经核查发现论文核心数据存在明显异常，已按规定作出一票否决处理。",
            "item_scores": [],
        },
    )
    assert res.status_code == 200, res.text
    veto_result = res.json()["data"]
    assert veto_result["total_score"] == "0.00"
    assert veto_result["grade"] == "D"
    assert veto_result["is_passed"] is False
    assert veto_result["thesis_status"] == "REVIEWING"

    res = client.post(
        f"/api/v1/expert/assignments/{assignment_b}/submit",
        headers=_headers(scenario["expert_b"]),
        json=_submit_payload(scenario, ("55.00", "0")),
    )
    assert res.status_code == 200, res.text
    assert res.json()["data"]["thesis_status"] == "REVIEWED_PENDING"
    db.refresh(scenario["thesis"])
    assert str(scenario["thesis"].avg_score) == "0.00"
    assert scenario["thesis"].final_grade == "D"


def test_blind_bundle_excludes_plagiarism_and_leader_bundle_is_complete(scenario: dict[str, Any]) -> None:
    client: TestClient = scenario["client"]
    db: Session = scenario["db"]
    _dispatch_manual(scenario)
    assignment_id = _assignment_id(db, scenario["thesis"].id, scenario["expert_a"].id)

    res = client.get(
        f"/api/v1/expert/assignments/{assignment_id}/download-bundle",
        headers=_headers(scenario["expert_a"]),
    )
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("application/zip")
    with zipfile.ZipFile(io.BytesIO(res.content)) as archive:
        names = archive.namelist()
        assert len(names) == 2
        assert "查重报告.pdf" not in names
        assert "毕业论文原稿.pdf" not in names
        assert "实验数据附件.zip" not in names

    res = client.get(
        f"/api/v1/expert/assignments/{assignment_id}/preview-pdf",
        headers=_headers(scenario["expert_a"]),
    )
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("application/pdf")
    assert res.content.startswith(b"%PDF-")

    res = client.get(
        f"/api/v1/expert/leader/results/{scenario['thesis'].id}/download-bundle",
        headers=_headers(scenario["leader"]),
    )
    assert res.status_code == 200
    with zipfile.ZipFile(io.BytesIO(res.content)) as archive:
        assert set(archive.namelist()) == {"毕业论文原稿.pdf", "查重报告.pdf", "实验数据附件.zip"}


def test_reassign_urge_and_single_success_supplement(scenario: dict[str, Any]) -> None:
    client: TestClient = scenario["client"]
    db: Session = scenario["db"]
    leader_headers = _headers(scenario["leader"])
    _dispatch_manual(scenario)
    assignment_a = _assignment_id(db, scenario["thesis"].id, scenario["expert_a"].id)

    res = client.post(
        f"/api/v1/expert/leader/assignments/{assignment_a}/urge",
        headers=leader_headers,
        json={},
    )
    assert res.status_code == 200 and res.json()["data"]["urged"] is True

    res = client.post(
        f"/api/v1/expert/leader/assignments/{assignment_a}/reassign",
        headers=leader_headers,
        json={
            "new_expert_user_id": scenario["expert_c"].id,
            "reason": "原专家超期未提交",
            "due_days": 7,
        },
    )
    assert res.status_code == 200
    reassign = res.json()["data"]
    assert reassign["cancelled_assignment_id"] == assignment_a
    old_assignment = db.get(ReviewAssignment, assignment_a)
    new_assignment = db.get(ReviewAssignment, reassign["new_assignment_id"])
    assert old_assignment.status == "cancelled"
    assert old_assignment.revoked_at is not None
    assert new_assignment.status == "pending"
    assert new_assignment.round_no == old_assignment.round_no
    assert new_assignment.rubric_id == old_assignment.rubric_id

    cancelled_b = _assignment_id(db, scenario["thesis"].id, scenario["expert_b"].id)
    target_assignment = db.get(ReviewAssignment, cancelled_b)
    target_assignment.status = "cancelled"
    db.add(target_assignment)
    db.commit()

    res = client.post(
        f"/api/v1/expert/leader/theses/{scenario['thesis'].id}/supplement-dispatch",
        headers=leader_headers,
        json={"expert_user_ids": [scenario["expert_c"].id], "due_days": 7},
    )
    assert res.status_code == 409

    # 专家 C 已在改派后处于本轮有效任务中，改用另一名合资格专家完成唯一一次补派。
    expert_d = _make_user(db, "expert_d", "expert", real_name="钱评审")
    _make_profile(
        db,
        expert_d,
        name="钱评审",
        organization="第四测试学院",
        major="软件工程",
        school_id=scenario["other_school"].id,
    )
    db.commit()
    res = client.post(
        f"/api/v1/expert/leader/theses/{scenario['thesis'].id}/supplement-dispatch",
        headers=leader_headers,
        json={"expert_user_ids": [expert_d.id], "due_days": 7},
    )
    assert res.status_code == 200
    supplemented = res.json()["data"]
    assert supplemented["active_expert_count"] == 2
    assert supplemented["target_expert_count"] == 2

    res = client.post(
        f"/api/v1/expert/leader/theses/{scenario['thesis'].id}/supplement-dispatch",
        headers=leader_headers,
        json={"expert_user_ids": [expert_d.id], "due_days": 7},
    )
    assert res.status_code == 409
    assert res.json()["code"] == 40901
