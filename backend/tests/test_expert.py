"""专家与专家组组长端契约、双盲、并发锁与脱敏反馈回归测试。"""

from __future__ import annotations

import hashlib
import io
import json
import threading
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from reportlab.pdfgen import canvas
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.deps import CurrentUser
from app.core.enums import AssignmentStatus, ReviewType, ThesisStatus, UserRole
from app.core.exceptions import ConflictError
from app.core.security import (
    decrypt_sensitive,
    email_hash_for,
    encrypt_email,
    encrypt_sensitive,
    hash_password,
    hmac_index,
)
from app.core.storage import get_storage
from app.db.base import utcnow
from app.db.seed import DEFAULT_DEV_PASSWORD
from app.models.governance import AuditLog, Notification, SchoolFeedback
from app.models.org_user import College, ExpertProfile, School, SysUser
from app.models.review import (
    ReviewAssignment,
    ReviewItemScore,
    ReviewRecord,
    ReviewRubric,
    ReviewRubricItem,
)
from app.models.thesis import Thesis, ThesisFile
from app.modules.expert import service
from app.modules.expert.schemas import (
    ReassignRequest,
    ReviewDraftRequest,
    ReviewItemScoreInput,
    SupplementDispatchRequest,
)


def _password_hash() -> str:
    return hash_password(DEFAULT_DEV_PASSWORD)


PASSWORD_HASH = _password_hash()


def _headers(tc: TestClient, username: str) -> dict[str, str]:
    response = tc.post(
        "/api/v1/auth/login",
        json={
            "account": username,
            "password": DEFAULT_DEV_PASSWORD,
            "remember_me": False,
        },
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['data']['access_token']}"}


def _make_org(db: Session, code: str, *, city_code: str = "510100") -> tuple[School, College]:
    school = School(
        school_code=code,
        school_name=f"测试高校-{code}",
        city_code=city_code,
        province="四川省",
        city_address="",
        profile_completed=True,
        status=1,
    )
    db.add(school)
    db.flush()
    college = College(
        school_id=school.id,
        college_code=f"C-{code}",
        college_name=f"测试学院-{code}",
        status=1,
    )
    db.add(college)
    db.flush()
    return school, college


def _make_user(
    db: Session,
    username: str,
    *,
    role: UserRole = UserRole.EXPERT,
    school: School | None = None,
    college: College | None = None,
    real_name: str = "测试人员",
    organization: str = "测试机构",
    major_field: str = "计算机科学与技术",
    is_external: bool | None = None,
    profile_completed: bool = True,
    bank_card: str | None = None,
    bank_name: str = "",
    id_card: str | None = None,
    phone: str | None = None,
    email: str | None = None,
) -> SysUser:
    phone_hash = hmac_index(phone) if phone else None
    email_enc = encrypt_email(email)[0] if email else None
    email_hash = email_hash_for(email) if email else None
    user = SysUser(
        username=username,
        phone_enc=encrypt_sensitive(phone) if phone else None,
        phone_hash=phone_hash,
        email_enc=email_enc,
        email_hash=email_hash,
        password_hash=PASSWORD_HASH,
        role=role.value,
        school_id=school.id if school else None,
        college_id=college.id if college else None,
        real_name=real_name,
        is_first_login=False,
        must_change_password=False,
        status=1,
    )
    db.add(user)
    db.flush()
    resolved_external = (
        is_external
        if is_external is not None
        else school is None
    )
    profile = ExpertProfile(
        user_id=user.id,
        real_name=real_name,
        organization=organization,
        school_id=school.id if school else None,
        is_external=resolved_external,
        title="教授" if profile_completed else "",
        major_field=major_field,
        bank_card_enc=encrypt_sensitive(bank_card) if bank_card else None,
        bank_name=bank_name,
        id_card_enc=encrypt_sensitive(id_card) if id_card else None,
        id_card_hash=hmac_index(id_card) if id_card else None,
        profile_completed=profile_completed,
    )
    db.add(profile)
    db.flush()
    return user


def _make_thesis(
    db: Session,
    school: School,
    college: College,
    uploader: SysUser,
    code: str,
    *,
    status: str = ThesisStatus.REVIEWING.value,
    discipline_category: str = "通用本科类",
    major: str = "计算机科学与技术",
    target: int = 2,
    feedback_version: int = 0,
    review_type: str = ReviewType.INITIAL.value,
    title: str | None = None,
) -> Thesis:
    thesis = Thesis(
        thesis_code=code,
        school_id=school.id,
        college_id=college.id,
        uploader_user_id=uploader.id,
        title=title or f"匿名测试论文-{code}",
        department="计算机学院",
        major=major,
        class_name="计科1班",
        student_name=f"学生-{code}",
        student_no=f"SN-{code}",
        abstract="摘要内容",
        status=status,
        review_type=review_type,
        discipline_category=discipline_category,
        supervisor=f"导师-{code}",
        current_round_target_experts=target,
        feedback_version=feedback_version,
        feedback_pushed=False,
    )
    db.add(thesis)
    db.flush()
    return thesis


def _make_rubric(
    db: Session,
    *,
    discipline: str = "通用本科类",
    max_score: Decimal = Decimal("100.00"),
    pass_score: Decimal = Decimal("60.00"),
    thresholds: dict[str, int] | None = None,
    item_scores: list[Decimal] | None = None,
    status: int = 1,
) -> tuple[ReviewRubric, list[ReviewRubricItem]]:
    item_scores = item_scores or [max_score]
    rubric = ReviewRubric(
        rubric_name=f"{discipline}模板",
        discipline_category=discipline,
        max_score=max_score,
        special_grade_rule_json="{}",
        pass_score=pass_score,
        grade_thresholds_json=json.dumps(
            thresholds or {"A": 90, "B": 75, "C": 60, "D": 0},
            ensure_ascii=False,
        ),
        version=1,
        is_default=True,
        status=status,
    )
    db.add(rubric)
    db.flush()
    items: list[ReviewRubricItem] = []
    for index, item_score in enumerate(item_scores):
        item = ReviewRubricItem(
            rubric_id=rubric.id,
            level1_name="论文质量",
            level1_weight=max_score,
            level2_name=f"评审要素{index + 1}",
            level2_description=f"要素说明{index + 1}",
            max_score=item_score,
            sort_order=index,
        )
        db.add(item)
        items.append(item)
    db.flush()
    return rubric, items


def _make_assignment(
    db: Session,
    thesis: Thesis,
    expert: SysUser,
    leader: SysUser,
    rubric: ReviewRubric,
    *,
    round_no: int = 1,
    status: str = AssignmentStatus.PENDING.value,
    due_at=None,
) -> ReviewAssignment:
    now = utcnow()
    assignment = ReviewAssignment(
        thesis_id=thesis.id,
        expert_user_id=expert.id,
        assigned_by=leader.id,
        dispatch_mode="manual",
        review_type=thesis.review_type,
        round_no=round_no,
        status=status,
        assigned_at=now,
        rubric_id=rubric.id,
        due_at=due_at or now + timedelta(days=7),
    )
    db.add(assignment)
    db.flush()
    return assignment


def _pdf_bytes(text: str = "anonymous paper") -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer)
    pdf.drawString(72, 720, text)
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _pdf_bytes_with_identity(identity: str) -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer)
    pdf.setAuthor(f"Author-{identity}")
    pdf.setTitle(f"Title-{identity}")
    pdf.setSubject(f"Subject-{identity}")
    pdf.setCreator(f"Creator-{identity}")
    pdf.drawString(72, 720, "sensitive attachment body")
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _docx_bytes_with_identity(identity: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "docProps/core.xml",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<cp:coreProperties '
                'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
                'xmlns:dc="http://purl.org/dc/elements/1.1/">'
                f"<dc:creator>{identity}-Author</dc:creator>"
                f"<cp:lastModifiedBy>{identity}-LastBy</cp:lastModifiedBy>"
                f"<dc:title>{identity}-Title</dc:title>"
                f"<dc:subject>{identity}-Subject</dc:subject>"
                f"<dc:description>{identity}-Description</dc:description>"
                "</cp:coreProperties>"
            ),
        )
        archive.writestr(
            "docProps/app.xml",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
                f"<Company>{identity}-Company</Company>"
                f"<Manager>{identity}-Manager</Manager>"
                "</Properties>"
            ),
        )
        archive.writestr(
            "word/comments.xml",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:comments xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                f'<w:comment w:id="1" w:author="{identity}-CommentAuthor" w:initials="{identity}-CI">'
                "<w:t>generic attached comment body</w:t></w:comment>"
                "</w:comments>"
            ),
        )
        archive.writestr(
            "word/people.xml",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w15:people xmlns:w15="http://schemas.microsoft.com/office/word/2012/wordml">'
                f"<w15:person>{identity}-Person</w15:person>"
                "</w15:people>"
            ),
        )
        archive.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?><w:document '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body/></w:document>',
        )
    return buffer.getvalue()


def _add_file(
    db: Session,
    thesis: Thesis,
    uploader: SysUser,
    *,
    role: str,
    filename: str,
    content: bytes | None = None,
    version: int = 1,
) -> ThesisFile:
    content = content or _pdf_bytes(filename)
    meta = get_storage().save(
        filename,
        content,
        mime_type="application/pdf",
        file_role=role,
    )
    row = ThesisFile(
        thesis_id=thesis.id,
        file_role=role,
        original_name=filename,
        object_key=meta.object_key,
        mime_type=meta.mime_type,
        file_size=meta.file_size,
        sha256=meta.sha256,
        uploaded_by=uploader.id,
        version=version,
        is_current=True,
    )
    db.add(row)
    db.flush()
    return row


def _add_raw_stored_file(
    db: Session,
    thesis: Thesis,
    uploader: SysUser,
    *,
    role: str,
    filename: str,
    content: bytes,
    version: int = 1,
) -> ThesisFile:
    """直接写入未剥离的旧/异常原件，用于证明盲审 ZIP 会二次清除所有条目元数据。"""
    settings = get_settings()
    root = Path(settings.storage_root)
    suffix = Path(filename).suffix.lower()
    key_seed = f"{role}:{filename}:".encode() + content
    object_key = f"legacy/{hashlib.sha256(key_seed).hexdigest()[:20]}{suffix}"
    target = root / object_key
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    row = ThesisFile(
        thesis_id=thesis.id,
        file_role=role,
        original_name=filename,
        object_key=object_key,
        mime_type=(
            "application/pdf"
            if suffix == ".pdf"
            else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        ),
        file_size=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        uploaded_by=uploader.id,
        version=version,
        is_current=True,
    )
    db.add(row)
    db.flush()
    return row


def _review_payload(
    items: list[ReviewRubricItem],
    scores: list[Decimal | int | float],
    *,
    comment: str = "论文结构完整、论证充分、研究方法规范，符合本科毕业论文质量要求。",
    veto_political: bool = False,
    veto_academic: bool = False,
    veto_reason: str | None = None,
    extra: dict | None = None,
) -> dict:
    payload = {
        "veto_political": veto_political,
        "veto_academic": veto_academic,
        "veto_reason": veto_reason,
        "comment": comment,
        "item_scores": [
            {
                "rubric_item_id": item.id,
                "score": float(score),
                "remark": "",
            }
            for item, score in zip(items, scores, strict=False)
        ],
    }
    if extra:
        payload.update(extra)
    return payload


def _admin_uploader(db: Session) -> SysUser:
    return _make_user(
        db,
        "uploader_admin",
        role=UserRole.INSTITUTE_ADMIN,
        real_name="上传管理员",
    )


def _current_user_for(user: SysUser) -> CurrentUser:
    return CurrentUser(
        id=user.id,
        username=user.username,
        real_name=user.real_name,
        role=UserRole(user.role),
        school_id=user.school_id,
        school_name=None,
        college_id=user.college_id,
        college_name=None,
        phone_masked=None,
        email_masked=None,
        is_first_login=False,
        must_change_password=False,
        onboarding_required_type=None,
    )


# ---------------- 档案、最小必要采集与安全换绑 ----------------


def test_role_specific_onboarding_forbidden_settlement_and_readonly_school(
    client: TestClient, db_session: Session
) -> None:
    school_a, _ = _make_org(db_session, "SC-PROFILE-A")
    school_b, _ = _make_org(db_session, "SC-PROFILE-B")
    ext_leader = _make_user(
        db_session,
        "ext_leader",
        role=UserRole.EXPERT_LEADER,
        school=None,
        real_name="校外组长",
        organization="",
        is_external=True,
        profile_completed=False,
    )
    expert_new = _make_user(
        db_session,
        "expert_new",
        role=UserRole.EXPERT,
        school=school_a,
        real_name="新进专家",
        organization="",
        profile_completed=False,
    )
    expert_dup = _make_user(
        db_session,
        "expert_dup",
        role=UserRole.EXPERT,
        school=school_a,
        real_name="重复证件专家",
        organization="",
        profile_completed=False,
    )
    expert_normal = _make_user(
        db_session,
        "expert_normal",
        role=UserRole.EXPERT,
        school=school_a,
        real_name="已建档专家",
        organization="成都专家测试大学",
        bank_card="6222000011112222",
        bank_name="测试银行",
        id_card="510101199001011111",
        phone="13811112222",
        email="normal@example.com",
    )
    db_session.commit()

    leader_headers = _headers(client, ext_leader.username)
    leader_empty_bank = client.post(
        "/api/v1/expert/onboarding",
        headers=leader_headers,
        json={
            "real_name": "校外组长",
            "organization": "独立评审组织",
            "title": "教授",
            "major_field": "计算机科学与技术",
            "bank_name": "",
        },
    )
    assert leader_empty_bank.status_code == 422
    assert leader_empty_bank.json()["code"] == 42200
    onboarding = client.post(
        "/api/v1/expert/onboarding",
        headers=leader_headers,
        json={
            "real_name": "校外组长",
            "organization": "独立评审组织",
            "title": "教授",
            "major_field": "计算机科学与技术",
        },
    )
    assert onboarding.status_code == 200, onboarding.text
    assert onboarding.json()["data"]["profile_completed"] is True
    assert onboarding.json()["data"]["bank_name"] is None
    assert onboarding.json()["data"]["bank_card_masked"] is None
    assert onboarding.json()["data"]["id_card_masked"] is None

    forbidden_leader = client.put(
        "/api/v1/expert/profile",
        headers=leader_headers,
        json={"bank_card": "6222000033334444"},
    )
    assert forbidden_leader.status_code == 422
    assert forbidden_leader.json()["code"] == 42200
    forbidden_id = client.put(
        "/api/v1/expert/profile",
        headers=leader_headers,
        json={"id_card": "510101199001012222"},
    )
    assert forbidden_id.status_code == 422
    for forbidden_payload in (
        {"bank_name": ""},
        {"bank_name": "   "},
        {"bank_name": None},
        {"bank_name": "测试银行"},
    ):
        leader_forbidden = client.put(
            "/api/v1/expert/profile",
            headers=leader_headers,
            json=forbidden_payload,
        )
        assert leader_forbidden.status_code == 422, (forbidden_payload, leader_forbidden.text)
        assert leader_forbidden.json()["code"] == 42200

    expert_headers = _headers(client, expert_new.username)
    missing_settlement = client.post(
        "/api/v1/expert/onboarding",
        headers=expert_headers,
        json={
            "real_name": "新进专家",
            "organization": "普通专家单位",
            "title": "副教授",
            "major_field": "计算机科学与技术",
        },
    )
    assert missing_settlement.status_code == 422
    assert missing_settlement.json()["code"] == 42200
    missing_bank_name = client.post(
        "/api/v1/expert/onboarding",
        headers=expert_headers,
        json={
            "real_name": "新进专家",
            "organization": "普通专家单位",
            "title": "副教授",
            "major_field": "计算机科学与技术",
            "bank_card": "6222000099998888",
            "id_card": "510101199202023333",
        },
    )
    assert missing_bank_name.status_code == 422
    assert missing_bank_name.json()["code"] == 42200
    completed = client.post(
        "/api/v1/expert/onboarding",
        headers=expert_headers,
        json={
            "real_name": "新进专家",
            "organization": "普通专家单位",
            "title": "副教授",
            "major_field": "计算机科学与技术",
            "bank_card": "6222000099998888",
            "bank_name": "测试银行",
            "id_card": "510101199202023333",
        },
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["data"]["bank_name"] == "测试银行"
    assert completed.json()["data"]["bank_card_masked"] == "6222********8888"
    assert "6222000099998888" not in json.dumps(completed.json())

    dup_headers = _headers(client, expert_dup.username)
    duplicate = client.post(
        "/api/v1/expert/onboarding",
        headers=dup_headers,
        json={
            "real_name": "重复证件专家",
            "organization": "普通专家单位",
            "title": "讲师",
            "major_field": "计算机科学与技术",
            "bank_card": "6222000010101010",
            "bank_name": "测试银行",
            "id_card": "510101199202023333",
        },
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == 40900

    normal_headers = _headers(client, expert_normal.username)
    tamper_school = client.put(
        "/api/v1/expert/profile",
        headers=normal_headers,
        json={"real_name": "已建档专家", "school_id": school_b.id},
    )
    assert tamper_school.status_code == 422
    assert tamper_school.json()["code"] == 42200
    tamper_external = client.put(
        "/api/v1/expert/profile",
        headers=normal_headers,
        json={"is_external": True},
    )
    assert tamper_external.status_code == 422
    profile = client.get("/api/v1/expert/profile", headers=normal_headers)
    assert profile.status_code == 200
    assert profile.json()["data"]["bank_name"] == "测试银行"
    profile_json = json.dumps(profile.json(), ensure_ascii=False)
    assert "6222000011112222" not in profile_json
    assert "510101199001011111" not in profile_json
    assert "13811112222" not in profile_json
    assert "normal@example.com" not in profile_json.lower()

    # 省略、null、空串、纯空白开户行均视为不修改，保留已保存值并可重新回显。
    for update_payload in (
        {"title": "正教授"},
        {"bank_name": ""},
        {"bank_name": "   "},
        {"bank_name": None},
    ):
        partial_update = client.put(
            "/api/v1/expert/profile",
            headers=normal_headers,
            json=update_payload,
        )
        assert partial_update.status_code == 200, (update_payload, partial_update.text)
        assert partial_update.json()["data"]["bank_name"] == "测试银行"
        assert partial_update.json()["data"]["bank_card_masked"] == "6222********2222"
    reloaded = client.get("/api/v1/expert/profile", headers=normal_headers)
    assert reloaded.status_code == 200
    assert reloaded.json()["data"]["bank_name"] == "测试银行"
    db_session.expire_all()
    stored_profile = db_session.scalar(
        select(ExpertProfile).where(ExpertProfile.user_id == expert_normal.id)
    )
    assert stored_profile is not None
    assert stored_profile.bank_name == "测试银行"
    assert decrypt_sensitive(stored_profile.bank_card_enc) == "6222000011112222"


def test_contact_binding_one_time_code_replay_and_sms_no_downgrade(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    school, college = _make_org(db_session, "SC-BIND")
    expert = _make_user(
        db_session,
        "bind_expert",
        school=school,
        real_name="换绑专家",
        organization="换绑专家组织",
        bank_card="6222333344445555",
        bank_name="测试银行",
        id_card="510101198808088888",
        phone="13812345678",
        email="old@example.com",
    )
    _make_user(
        db_session,
        "jwc_bind",
        role=UserRole.ACADEMIC_AFFAIRS,
        school=school,
        college=college,
        real_name="教务处换绑测试",
    )
    db_session.commit()
    settings = get_settings()
    monkeypatch.setattr(settings, "verification_provider", "mock")
    monkeypatch.setattr(settings, "mock_verification_code", "123456")
    headers = _headers(client, expert.username)

    sent = client.post(
        "/api/v1/expert/profile/send-bind-code",
        headers=headers,
        json={"channel": "email", "target": "New.Bind@Example.com"},
    )
    assert sent.status_code == 200, sent.text
    assert sent.json()["data"]["ttl_seconds"] == 300
    bound = client.post(
        "/api/v1/expert/profile/bind-contact",
        headers=headers,
        json={
            "channel": "email",
            "target": "New.Bind@Example.com",
            "code": "123456",
        },
    )
    assert bound.status_code == 200, bound.text
    assert bound.json()["data"]["email_masked"] == "n***@example.com"
    db_session.expire_all()
    refreshed = db_session.scalar(select(SysUser).where(SysUser.id == expert.id))
    assert refreshed is not None
    assert decrypt_sensitive(refreshed.email_enc) == "new.bind@example.com"
    assert refreshed.email_hash == email_hash_for("new.bind@example.com")
    replay = client.post(
        "/api/v1/expert/profile/bind-contact",
        headers=headers,
        json={
            "channel": "email",
            "target": "New.Bind@Example.com",
            "code": "123456",
        },
    )
    assert replay.status_code == 400
    assert replay.json()["code"] == 40000

    monkeypatch.setattr(settings, "sms_provider", "none")
    sms_fail = client.post(
        "/api/v1/expert/profile/send-bind-code",
        headers=headers,
        json={"channel": "sms", "target": "13987654321"},
    )
    assert sms_fail.status_code in (400, 503)
    assert sms_fail.json()["code"] in (40000, 50300)
    db_session.expire_all()
    unchanged = db_session.scalar(select(SysUser).where(SysUser.id == expert.id))
    assert unchanged is not None
    assert decrypt_sensitive(unchanged.phone_enc) == "13812345678"
    assert unchanged.phone_hash == hmac_index("13812345678")


# ---------------- 真双盲、PDF 与匿名 ZIP ----------------


def test_expert_assignments_are_blind_cancelled_denied_and_plagiarism_excluded(
    client: TestClient,
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "uploads"))
    school, college = _make_org(db_session, "SC-BLIND")
    uploader = _admin_uploader(db_session)
    leader = _make_user(
        db_session,
        "blind_leader",
        role=UserRole.EXPERT_LEADER,
        real_name="双盲组长",
        organization="外部评审组",
        is_external=True,
    )
    expert = _make_user(
        db_session,
        "blind_expert",
        school=None,
        real_name="盲审专家甲",
        organization="独立专家机构",
        is_external=True,
    )
    other_expert = _make_user(
        db_session,
        "blind_expert_other",
        school=None,
        real_name="盲审专家乙",
        organization="另一独立机构",
        is_external=True,
    )
    rubric, items = _make_rubric(db_session)
    thesis = _make_thesis(
        db_session,
        school,
        college,
        uploader,
        "BLIND-1",
        status=ThesisStatus.REVIEWING.value,
    )
    assignment = _make_assignment(db_session, thesis, expert, leader, rubric)
    other_assignment = _make_assignment(db_session, thesis, other_expert, leader, rubric)
    pdf_identity = "Student-PDF-SECRET-2026"
    docx_identity = "Student-DOCX-SECRET-2026"
    main_raw = _pdf_bytes_with_identity(pdf_identity)
    attachment_pdf_raw = _pdf_bytes_with_identity(pdf_identity)
    plagiarism_raw = _pdf_bytes_with_identity("Student-PLAGIARISM-SECRET-2026")
    attachment_docx_raw = _docx_bytes_with_identity(docx_identity)
    main_file = _add_raw_stored_file(
        db_session,
        thesis,
        uploader,
        role="main_thesis",
        filename="学生-机密_主文档.pdf",
        content=main_raw,
    )
    _add_raw_stored_file(
        db_session,
        thesis,
        uploader,
        role="plagiarism_report",
        filename="查重报告-绝密.pdf",
        content=plagiarism_raw,
    )
    _add_raw_stored_file(
        db_session,
        thesis,
        uploader,
        role="attachment",
        filename="学生-机密_附件.pdf",
        content=attachment_pdf_raw,
    )
    attachment_docx = _add_raw_stored_file(
        db_session,
        thesis,
        uploader,
        role="attachment",
        filename="学生-机密_附件.docx",
        content=attachment_docx_raw,
    )

    thesis_cancelled = _make_thesis(
        db_session,
        school,
        college,
        uploader,
        "BLIND-CANCELLED",
        status=ThesisStatus.REVIEWING.value,
    )
    cancelled_assignment = _make_assignment(
        db_session,
        thesis_cancelled,
        expert,
        leader,
        rubric,
        status=AssignmentStatus.CANCELLED.value,
    )
    db_session.commit()
    # 确认测试准备的是带身份元数据的“旧/异常落盘原件”，避免误用已清理样本。
    raw_pdf_reader = PdfReader(
        io.BytesIO((Path(settings.storage_root) / main_file.object_key).read_bytes())
    )
    assert pdf_identity in json.dumps(
        {str(k): str(v) for k, v in (raw_pdf_reader.metadata or {}).items()}
    )
    with zipfile.ZipFile(
        io.BytesIO((Path(settings.storage_root) / attachment_docx.object_key).read_bytes())
    ) as raw_docx:
        assert docx_identity.encode() in raw_docx.read("docProps/core.xml")
    headers = _headers(client, expert.username)

    listed = client.get("/api/v1/expert/assignments", headers=headers)
    assert listed.status_code == 200, listed.text
    data = listed.json()["data"]
    assert data["total"] == 1
    assert data["items"][0]["assignment_id"] == assignment.id
    serialized = json.dumps(listed.json(), ensure_ascii=False)
    for forbidden in (
        "school_name",
        "college_name",
        "student_name",
        "student_no",
        "supervisor",
        "学生-机密",
        "导师-BLIND-1",
        "测试高校-SC-BLIND",
        "plagiarism_report",
    ):
        assert forbidden not in serialized

    detail = client.get(
        f"/api/v1/expert/assignments/{assignment.id}", headers=headers
    )
    assert detail.status_code == 200, detail.text
    detail_data = detail.json()["data"]
    assert detail_data["draft"]["submitted_at"] is None
    assert detail_data["draft"]["total_score"] is None
    assert detail_data["draft"]["grade"] is None
    assert len(detail_data["rubric"]["items"]) == len(items)
    detail_json = json.dumps(detail.json(), ensure_ascii=False)
    for forbidden in (
        "school_name",
        "college_name",
        "student_name",
        "student_no",
        "supervisor",
        "学生-机密",
    ):
        assert forbidden not in detail_json

    preview = client.get(
        f"/api/v1/expert/assignments/{assignment.id}/preview-pdf",
        headers=headers,
    )
    assert preview.status_code == 200
    assert preview.headers["content-type"].startswith("application/pdf")
    assert f"ANON-{thesis.id:06d}_main.pdf" in preview.headers["content-disposition"]
    assert preview.content.startswith(b"%PDF")
    assert b"Author" not in preview.content

    bundle = client.get(
        f"/api/v1/expert/assignments/{assignment.id}/download-bundle",
        headers=headers,
    )
    assert bundle.status_code == 200, bundle.text
    assert bundle.headers["content-type"].startswith("application/zip")
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        names = archive.namelist()
        main_zip_name = f"ANON-{thesis.id:06d}_main.pdf"
        pdf_attachment_name = f"ANON-{thesis.id:06d}_attachment_1.pdf"
        docx_attachment_name = f"ANON-{thesis.id:06d}_attachment_2.docx"
        for name in names:
            if name.endswith(".pdf"):
                metadata = PdfReader(io.BytesIO(archive.read(name))).metadata or {}
                metadata_text = json.dumps(
                    {str(key): str(value) for key, value in metadata.items()}
                )
                assert pdf_identity not in metadata_text
                assert "Student-PLAGIARISM-SECRET-2026" not in metadata_text
                lowered_keys = {str(key).lower() for key in metadata}
                assert not lowered_keys & {"/author", "/title", "/subject", "/creator"}
        with zipfile.ZipFile(io.BytesIO(archive.read(docx_attachment_name))) as docx_zip:
            for part_name in (
                "docProps/core.xml",
                "docProps/app.xml",
                "word/comments.xml",
                "word/people.xml",
            ):
                part_root = ET.fromstring(docx_zip.read(part_name))
                values = [elem.text or "" for elem in part_root.iter()] + [
                    value
                    for elem in part_root.iter()
                    for value in elem.attrib.values()
                ]
                assert all(docx_identity not in value for value in values), part_name
            assert docx_identity.encode() not in docx_zip.read("word/document.xml")
    assert len(names) == 3
    assert all("plagiarism" not in name and "查重" not in name for name in names)
    assert all("学生-机密" not in name for name in names)
    assert set(names) == {main_zip_name, pdf_attachment_name, docx_attachment_name}

    cancelled = client.get(
        f"/api/v1/expert/assignments/{cancelled_assignment.id}", headers=headers
    )
    assert cancelled.status_code == 403
    assert cancelled.json()["code"] == 40300
    other = client.get(
        f"/api/v1/expert/assignments/{other_assignment.id}", headers=headers
    )
    assert other.status_code == 403
    assert other.json()["code"] == 40300


# ---------------- 草稿、否决、权威重算与汇总 ----------------


def test_draft_restore_submit_validation_and_authoritative_score(
    client: TestClient,
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "uploads"))
    school, college = _make_org(db_session, "SC-SCORE")
    other_school, _ = _make_org(db_session, "SC-EXPERT-ORG")
    uploader = _admin_uploader(db_session)
    leader = _make_user(
        db_session,
        "score_leader",
        role=UserRole.EXPERT_LEADER,
        real_name="评分组长",
        organization="外部评审组",
        is_external=True,
    )
    expert = _make_user(
        db_session,
        "score_expert",
        school=other_school,
        real_name="欧阳教授",
        organization="成都专家测试大学",
        bank_card="6222444455556666",
        bank_name="测试银行",
        id_card="510101197707077777",
    )
    expert2 = _make_user(
        db_session,
        "score_expert_2",
        school=other_school,
        real_name="第二位专家",
        organization="第二专家大学",
    )
    rubric, items = _make_rubric(
        db_session,
        item_scores=[
            Decimal("25"),
            Decimal("25"),
            Decimal("20"),
            Decimal("20"),
            Decimal("10"),
        ],
    )
    other_rubric, other_items = _make_rubric(
        db_session, discipline="法学", max_score=Decimal("100.00")
    )
    thesis = _make_thesis(db_session, school, college, uploader, "SCORE-1", target=2)
    main_file = _add_file(
        db_session, thesis, uploader, role="main_thesis", filename="score-main.pdf"
    )
    assignment = _make_assignment(db_session, thesis, expert, leader, rubric)
    _make_assignment(db_session, thesis, expert2, leader, rubric)
    db_session.commit()
    headers = _headers(client, expert.username)

    draft_payload = {
        "veto_political": False,
        "veto_academic": False,
        "comment": "尚在阅读中的草稿评语",
        "item_scores": [
            {"rubric_item_id": items[0].id, "score": 20, "remark": "先记一部分"},
            {"rubric_item_id": items[1].id, "score": 18, "remark": ""},
        ],
    }
    saved = client.post(
        f"/api/v1/expert/assignments/{assignment.id}/save-draft",
        headers=headers,
        json=draft_payload,
    )
    assert saved.status_code == 200, saved.text
    restored = client.get(
        f"/api/v1/expert/assignments/{assignment.id}", headers=headers
    ).json()["data"]
    assert restored["status"] == "draft"
    assert restored["draft"]["comment"] == "尚在阅读中的草稿评语"
    assert {row["rubric_item_id"]: row["score"] for row in restored["draft"]["item_scores"]} == {
        items[0].id: 20.0,
        items[1].id: 18.0,
    }

    short = client.post(
        f"/api/v1/expert/assignments/{assignment.id}/submit",
        headers=headers,
        json=_review_payload(items, [20, 18, 15, 15, 10], comment="太短"),
    )
    assert short.status_code == 422
    assert short.json()["code"] == 42200
    with_name = client.post(
        f"/api/v1/expert/assignments/{assignment.id}/submit",
        headers=headers,
        json=_review_payload(
            items,
            [20, 18, 15, 15, 10],
            comment="欧阳教授认为该论文结构完整且论证充分，选题具有较强的实践价值与推广意义。",
        ),
    )
    assert with_name.status_code == 422
    assert with_name.json()["code"] == 42200
    with_org = client.post(
        f"/api/v1/expert/assignments/{assignment.id}/submit",
        headers=headers,
        json=_review_payload(
            items,
            [20, 18, 15, 15, 10],
            comment="本论文结构完整且论证充分，成都专家测试大学评审认为其具有较强的实践价值。",
        ),
    )
    assert with_org.status_code == 422
    assert with_org.json()["code"] == 42200

    missing = client.post(
        f"/api/v1/expert/assignments/{assignment.id}/submit",
        headers=headers,
        json=_review_payload(items, [20, 18, 15, 15]),
    )
    assert missing.status_code == 422
    negative = client.post(
        f"/api/v1/expert/assignments/{assignment.id}/submit",
        headers=headers,
        json=_review_payload(items, [-1, 18, 15, 15, 10]),
    )
    assert negative.status_code == 422
    duplicate_payload = _review_payload(items, [20, 18, 15, 15, 10])
    duplicate_payload["item_scores"][1]["rubric_item_id"] = items[0].id
    duplicate = client.post(
        f"/api/v1/expert/assignments/{assignment.id}/submit",
        headers=headers,
        json=duplicate_payload,
    )
    assert duplicate.status_code == 422
    cross_payload = _review_payload(items, [20, 18, 15, 15, 10])
    cross_payload["item_scores"][0]["rubric_item_id"] = other_items[0].id
    cross = client.post(
        f"/api/v1/expert/assignments/{assignment.id}/submit",
        headers=headers,
        json=cross_payload,
    )
    assert cross.status_code == 422

    submitted = client.post(
        f"/api/v1/expert/assignments/{assignment.id}/submit",
        headers=headers,
        json=_review_payload(
            items,
            [20, 18, 15, 15, 10],
            extra={"total_score": 99, "grade": "A"},
        ),
    )
    assert submitted.status_code == 200, submitted.text
    result = submitted.json()["data"]
    assert result["total_score"] == 78.0
    assert result["grade"] == "B"
    assert result["thesis_status"] == "REVIEWING"
    record = db_session.scalar(
        select(ReviewRecord).where(ReviewRecord.assignment_id == assignment.id)
    )
    assert record is not None
    assert record.total_score == Decimal("78.00")
    assert record.thesis_file_id == main_file.id
    snapshots = list(
        db_session.scalars(
            select(ReviewItemScore).where(ReviewItemScore.record_id == record.id)
        )
    )
    assert len(snapshots) == 5
    assert {row.max_score_snapshot for row in snapshots} == {
        Decimal("25.00"),
        Decimal("20.00"),
        Decimal("10.00"),
    }
    repeat = client.post(
        f"/api/v1/expert/assignments/{assignment.id}/submit",
        headers=headers,
        json=_review_payload(items, [20, 18, 15, 15, 10]),
    )
    assert repeat.status_code == 409
    assert repeat.json()["code"] == 40901
    assert other_rubric.id != rubric.id


def test_veto_empty_items_zero_score_rounding_and_full_submit_settlement(
    client: TestClient,
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "uploads"))
    school, college = _make_org(db_session, "SC-SETTLE")
    expert_school, _ = _make_org(db_session, "SC-EXPERT-SETTLE")
    uploader = _admin_uploader(db_session)
    leader = _make_user(
        db_session,
        "settle_leader",
        role=UserRole.EXPERT_LEADER,
        real_name="汇总组长",
        organization="外部评审组",
        is_external=True,
    )
    expert1 = _make_user(
        db_session,
        "settle_expert_1",
        school=expert_school,
        real_name="零号专家",
        organization="零号专家大学",
    )
    expert2 = _make_user(
        db_session,
        "settle_expert_2",
        school=expert_school,
        real_name="二号专家",
        organization="二号专家大学",
    )
    experts = [expert1, expert2]
    rubric, items = _make_rubric(
        db_session,
        max_score=Decimal("100.00"),
        pass_score=Decimal("60.00"),
        thresholds={"A": 90, "B": 75, "C": 60, "D": 0},
        item_scores=[Decimal("100.00")],
    )

    # 一票否决：无需任何二级要素，直接 0.00 / D，并完成目标 1 人汇总。
    veto_thesis = _make_thesis(
        db_session,
        school,
        college,
        uploader,
        "SETTLE-VETO",
        target=1,
    )
    _add_file(db_session, veto_thesis, uploader, role="main_thesis", filename="veto-main.pdf")
    veto_assignment = _make_assignment(db_session, veto_thesis, expert1, leader, rubric)
    db_session.commit()
    veto_headers = _headers(client, expert1.username)
    veto_resp = client.post(
        f"/api/v1/expert/assignments/{veto_assignment.id}/submit",
        headers=veto_headers,
        json={
            "veto_academic": True,
            "veto_reason": "存在严重学术不端线索，需按程序处理。",
            "comment": "经核查该论文存在严重学术诚信问题，现依据评审规范作出否定性结论。",
            "item_scores": [],
        },
    )
    assert veto_resp.status_code == 200, veto_resp.text
    assert veto_resp.json()["data"]["total_score"] == 0.0
    assert veto_resp.json()["data"]["grade"] == "D"
    assert veto_resp.json()["data"]["thesis_status"] == "REVIEWED_PENDING"
    db_session.expire_all()
    veto_row = db_session.get(Thesis, veto_thesis.id)
    assert veto_row is not None
    assert veto_row.avg_score == Decimal("0.00")
    assert veto_row.final_grade == "D"

    # 通用 59.995 边界：先 ROUND_HALF_UP 到 60.00，再判 C 且仅结算一次。
    boundary = _make_thesis(
        db_session,
        school,
        college,
        uploader,
        "SETTLE-59995",
        target=2,
    )
    _add_file(db_session, boundary, uploader, role="main_thesis", filename="boundary-main.pdf")
    a1 = _make_assignment(db_session, boundary, expert1, leader, rubric)
    a2 = _make_assignment(db_session, boundary, expert2, leader, rubric)
    # 又一篇论文：一人被取消，仅一人提交不得提前汇总。
    gap_thesis = _make_thesis(
        db_session,
        school,
        college,
        uploader,
        "SETTLE-GAP",
        target=2,
    )
    _add_file(db_session, gap_thesis, uploader, role="main_thesis", filename="gap-main.pdf")
    gap_assignment = _make_assignment(db_session, gap_thesis, expert1, leader, rubric)
    cancelled = _make_assignment(db_session, gap_thesis, expert2, leader, rubric)
    cancelled.status = AssignmentStatus.CANCELLED.value
    db_session.commit()

    headers1 = _headers(client, expert1.username)
    headers2 = _headers(client, expert2.username)
    first = client.post(
        f"/api/v1/expert/assignments/{a1.id}/submit",
        headers=headers1,
        json=_review_payload(items, [Decimal("59.99")]),
    )
    assert first.status_code == 200, first.text
    assert first.json()["data"]["thesis_status"] == "REVIEWING"
    second = client.post(
        f"/api/v1/expert/assignments/{a2.id}/submit",
        headers=headers2,
        json=_review_payload(items, [Decimal("60.00")]),
    )
    assert second.status_code == 200, second.text
    assert second.json()["data"]["thesis_status"] == "REVIEWED_PENDING"
    assert second.json()["data"]["avg_score"] == 60.0
    assert second.json()["data"]["final_grade"] == "C"
    db_session.expire_all()
    boundary_row = db_session.get(Thesis, boundary.id)
    assert boundary_row is not None
    assert boundary_row.avg_score == Decimal("60.00")
    assert boundary_row.final_grade == "C"
    assert boundary_row.status == "REVIEWED_PENDING"
    completion_notes = list(
        db_session.scalars(
            select(Notification).where(
                Notification.related_thesis_id == boundary.id,
                Notification.category == "review_completed",
            )
        )
    )
    assert len(completion_notes) == 1

    gap = client.post(
        f"/api/v1/expert/assignments/{gap_assignment.id}/submit",
        headers=headers1,
        json=_review_payload(items, [Decimal("88.00")]),
    )
    assert gap.status_code == 200
    assert gap.json()["data"]["thesis_status"] == "REVIEWING"

    # 临床小分制：8 + 7 的均值 7.50，判 C / 合格。
    clinical_rubric, clinical_items = _make_rubric(
        db_session,
        discipline="医学",
        max_score=Decimal("10.00"),
        pass_score=Decimal("7.00"),
        thresholds={"A": 9, "B": 8, "C": 7, "D": 0},
        item_scores=[Decimal("10.00")],
    )
    clinical = _make_thesis(
        db_session,
        school,
        college,
        uploader,
        "SETTLE-CLINICAL",
        discipline_category="医学",
        target=2,
    )
    _add_file(db_session, clinical, uploader, role="main_thesis", filename="clinical-main.pdf")
    c1 = _make_assignment(db_session, clinical, expert1, leader, clinical_rubric)
    c2 = _make_assignment(db_session, clinical, expert2, leader, clinical_rubric)
    db_session.commit()
    clinical_first = client.post(
        f"/api/v1/expert/assignments/{c1.id}/submit",
        headers=headers1,
        json=_review_payload(clinical_items, [Decimal("8.00")]),
    )
    assert clinical_first.status_code == 200, clinical_first.text
    clinical_second = client.post(
        f"/api/v1/expert/assignments/{c2.id}/submit",
        headers=headers2,
        json=_review_payload(clinical_items, [Decimal("7.00")]),
    )
    assert clinical_second.status_code == 200, clinical_second.text
    assert clinical_second.json()["data"]["avg_score"] == 7.5
    assert clinical_second.json()["data"]["final_grade"] == "C"

    # 双专家中一人否决：汇总强制归零 D。
    veto_pair = _make_thesis(
        db_session,
        school,
        college,
        uploader,
        "SETTLE-VETO-PAIR",
        target=2,
    )
    _add_file(db_session, veto_pair, uploader, role="main_thesis", filename="vp-main.pdf")
    vp1 = _make_assignment(db_session, veto_pair, expert1, leader, rubric)
    vp2 = _make_assignment(db_session, veto_pair, expert2, leader, rubric)
    db_session.commit()
    vp_first = client.post(
        f"/api/v1/expert/assignments/{vp1.id}/submit",
        headers=headers1,
        json={
            "veto_political": True,
            "veto_reason": "存在政治方向问题，应按一票否决处理。",
            "comment": "该论文相关内容存在政治方向问题，依据评审规范触发一票否决程序处理。",
            "item_scores": [],
        },
    )
    assert vp_first.status_code == 200, vp_first.text
    vp_second = client.post(
        f"/api/v1/expert/assignments/{vp2.id}/submit",
        headers=headers2,
        json=_review_payload(items, [Decimal("86.00")]),
    )
    assert vp_second.status_code == 200, vp_second.text
    assert vp_second.json()["data"]["avg_score"] == 0.0
    assert vp_second.json()["data"]["final_grade"] == "D"
    assert all(row.id for row in experts)
    assert clinical.id != veto_pair.id


def test_submit_locks_theses_row_before_latest_settlement_count(
    client: TestClient,
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "uploads"))
    school, college = _make_org(db_session, "SC-LOCK-SUBMIT")
    expert_school, _ = _make_org(db_session, "SC-LOCK-EXPERT")
    uploader = _admin_uploader(db_session)
    leader = _make_user(
        db_session,
        "lock_submit_leader",
        role=UserRole.EXPERT_LEADER,
        real_name="锁序组长",
        organization="外部评审组",
        is_external=True,
    )
    expert1 = _make_user(
        db_session,
        "lock_submit_expert_1",
        school=expert_school,
        real_name="锁序专家一",
        organization="锁序专家大学",
    )
    expert2 = _make_user(
        db_session,
        "lock_submit_expert_2",
        school=expert_school,
        real_name="锁序专家二",
        organization="锁序专家大学",
    )
    rubric, items = _make_rubric(db_session)
    thesis = _make_thesis(db_session, school, college, uploader, "LOCK-SUBMIT", target=2)
    _add_file(db_session, thesis, uploader, role="main_thesis", filename="lock-submit.pdf")
    a1 = _make_assignment(db_session, thesis, expert1, leader, rubric)
    a2 = _make_assignment(db_session, thesis, expert2, leader, rubric)
    db_session.commit()
    headers1 = _headers(client, expert1.username)
    headers2 = _headers(client, expert2.username)
    assert client.post(
        f"/api/v1/expert/assignments/{a1.id}/submit",
        headers=headers1,
        json=_review_payload(items, [80]),
    ).status_code == 200

    seen: list[object] = []
    original_scalar = db_session.scalar
    original_execute = db_session.execute

    def spy_scalar(stmt, *args, **kwargs):
        seen.append(stmt)
        return original_scalar(stmt, *args, **kwargs)

    def spy_execute(stmt, *args, **kwargs):
        seen.append(stmt)
        return original_execute(stmt, *args, **kwargs)

    monkeypatch.setattr(db_session, "scalar", spy_scalar)
    monkeypatch.setattr(db_session, "execute", spy_execute)
    response = client.post(
        f"/api/v1/expert/assignments/{a2.id}/submit",
        headers=headers2,
        json=_review_payload(items, [90]),
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["thesis_status"] == "REVIEWED_PENDING"
    lock_tables: list[str] = []
    for stmt in seen:
        if getattr(stmt, "_for_update_arg", None) is None:
            continue
        for description in getattr(stmt, "column_descriptions", []):
            entity = description.get("entity")
            if entity is not None and hasattr(entity, "__tablename__"):
                lock_tables.append(entity.__tablename__)
                break
    assert lock_tables[0] == "theses", lock_tables


# ---------------- 共享派发、催办、改派与并发安全补派 ----------------


def test_shared_dispatch_auto_fallback_same_school_urge_reassign_and_supplement(
    client: TestClient, db_session: Session
) -> None:
    school_a, college_a = _make_org(db_session, "SC-DISPATCH-A")
    school_b, _ = _make_org(db_session, "SC-DISPATCH-B")
    uploader = _admin_uploader(db_session)
    leader1 = _make_user(
        db_session,
        "dispatch_leader_1",
        role=UserRole.EXPERT_LEADER,
        real_name="组长一",
        organization="外部评审组",
        is_external=True,
    )
    leader2 = _make_user(
        db_session,
        "dispatch_leader_2",
        role=UserRole.EXPERT_LEADER,
        real_name="组长二",
        organization="外部评审组",
        is_external=True,
    )
    same_major_ok = _make_user(
        db_session,
        "same_major_ok",
        school=school_b,
        real_name="同专业可用专家",
        organization="第二高校专家部",
        major_field="超冷门专业",
    )
    same_school = _make_user(
        db_session,
        "same_school_bad",
        school=school_a,
        real_name="同校专家",
        organization="第一高校",
        major_field="超冷门专业",
    )
    cross_major = _make_user(
        db_session,
        "cross_major_ok",
        school=school_b,
        real_name="相近专业专家",
        organization="第二高校专家部",
        major_field="相近专业",
    )
    unbound = _make_user(
        db_session,
        "unbound_bad",
        school=None,
        is_external=False,
        real_name="未绑校专家",
        organization="未知机构",
        major_field="超冷门专业",
    )
    replacement = _make_user(
        db_session,
        "replacement_ok",
        school=school_b,
        real_name="改派专家",
        organization="第二高校专家部",
        major_field="其他专业",
    )
    fourth = _make_user(
        db_session,
        "supplement_ok",
        school=school_b,
        real_name="补派专家",
        organization="第二高校专家部",
        major_field="其他专业",
    )
    rubric, _ = _make_rubric(db_session, discipline="交叉学科")
    thesis = _make_thesis(
        db_session,
        school_a,
        college_a,
        uploader,
        "DISPATCH-1",
        status=ThesisStatus.SAMPLED.value,
        discipline_category="交叉学科",
        major="超冷门专业",
    )
    shared_other = _make_thesis(
        db_session,
        school_b,
        college_a,
        uploader,
        "DISPATCH-SHARED",
        status=ThesisStatus.SAMPLED.value,
        discipline_category="交叉学科",
        major="超冷门专业",
    )
    db_session.commit()
    leader1_headers = _headers(client, leader1.username)
    leader2_headers = _headers(client, leader2.username)

    pool_leader1 = client.get("/api/v1/expert/leader/dispatch-pool", headers=leader1_headers)
    pool_leader2 = client.get("/api/v1/expert/leader/dispatch-pool", headers=leader2_headers)
    assert pool_leader1.status_code == 200 and pool_leader2.status_code == 200
    assert pool_leader1.json()["data"]["total"] == 2
    assert pool_leader2.json()["data"]["total"] == 2
    assert {row["thesis_id"] for row in pool_leader2.json()["data"]["items"]} == {
        thesis.id,
        shared_other.id,
    }

    available = client.get(
        f"/api/v1/expert/leader/available-experts?thesis_id={thesis.id}",
        headers=leader1_headers,
    )
    assert available.status_code == 200
    available_ids = {row["user_id"] for row in available.json()["data"]["items"]}
    assert available_ids == {same_major_ok.id}
    assert same_school.id not in available_ids
    assert unbound.id not in available_ids
    cross_available = client.get(
        f"/api/v1/expert/leader/available-experts?thesis_id={thesis.id}&cross_major=true",
        headers=leader1_headers,
    )
    assert {row["user_id"] for row in cross_available.json()["data"]["items"]} == {
        same_major_ok.id,
        cross_major.id,
        replacement.id,
        fourth.id,
    }

    auto = client.post(
        "/api/v1/expert/leader/dispatch",
        headers=leader1_headers,
        json={"thesis_id": thesis.id, "dispatch_mode": "auto", "auto_count": 2},
    )
    assert auto.status_code == 400
    assert auto.json()["code"] == 40000
    assert auto.json()["data"]["available_count"] == 1
    assert auto.json()["data"]["fallback_mode"] == "manual"

    same_school_resp = client.post(
        "/api/v1/expert/leader/dispatch",
        headers=leader1_headers,
        json={
            "thesis_id": thesis.id,
            "dispatch_mode": "manual",
            "expert_user_ids": [same_school.id],
        },
    )
    assert same_school_resp.status_code == 400
    assert same_school_resp.json()["code"] == 40000
    unbound_resp = client.post(
        "/api/v1/expert/leader/dispatch",
        headers=leader2_headers,
        json={
            "thesis_id": thesis.id,
            "dispatch_mode": "manual",
            "expert_user_ids": [unbound.id],
        },
    )
    assert unbound_resp.status_code == 400

    manual = client.post(
        "/api/v1/expert/leader/dispatch",
        headers=leader2_headers,
        json={
            "thesis_id": thesis.id,
            "dispatch_mode": "manual",
            "expert_user_ids": [same_major_ok.id, cross_major.id],
            "due_days": 14,
        },
    )
    assert manual.status_code == 200, manual.text
    manual_data = manual.json()["data"]
    assert manual_data["rubric_id"] == rubric.id
    assert manual_data["target_expert_count"] == 2
    assert manual_data["thesis_status"] == "REVIEWING"
    assignments = list(
        db_session.scalars(
            select(ReviewAssignment).where(ReviewAssignment.thesis_id == thesis.id)
        )
    )
    assert len(assignments) == 2
    assert {row.rubric_id for row in assignments} == {rubric.id}
    assert {row.round_no for row in assignments} == {1}
    assert {row.status for row in assignments} == {"pending"}
    dispatch_notes = list(
        db_session.scalars(
            select(Notification).where(Notification.category == "expert_dispatch")
        )
    )
    assert len(dispatch_notes) == 2

    target_assignment = assignments[0]
    original_due = target_assignment.due_at
    urged = client.post(
        f"/api/v1/expert/leader/assignments/{target_assignment.id}/urge",
        headers=leader1_headers,
        json={},
    )
    assert urged.status_code == 200, urged.text
    db_session.expire_all()
    urged_assignment = db_session.get(ReviewAssignment, target_assignment.id)
    assert urged_assignment is not None and urged_assignment.due_at == original_due
    assert db_session.scalar(
        select(Notification.id).where(
            Notification.category == "review_urge",
            Notification.related_thesis_id == thesis.id,
        )
    ) is not None

    reassigned = client.post(
        f"/api/v1/expert/leader/assignments/{target_assignment.id}/reassign",
        headers=leader1_headers,
        json={
            "new_expert_user_id": replacement.id,
            "reason": "原专家长期未响应",
            "due_days": 7,
        },
    )
    assert reassigned.status_code == 200, reassigned.text
    db_session.expire_all()
    old_assignment = db_session.get(ReviewAssignment, target_assignment.id)
    new_assignment = db_session.get(
        ReviewAssignment, reassigned.json()["data"]["new_assignment_id"]
    )
    assert old_assignment is not None and old_assignment.status == "cancelled"
    assert new_assignment is not None and new_assignment.status == "pending"
    assert new_assignment.round_no == old_assignment.round_no
    assert new_assignment.rubric_id == rubric.id
    assert new_assignment.due_at >= original_due
    old_expert_headers = _headers(
        client,
        same_major_ok.username if target_assignment.expert_user_id == same_major_ok.id else cross_major.username,
    )
    denied = client.get(
        f"/api/v1/expert/assignments/{target_assignment.id}",
        headers=old_expert_headers,
    )
    assert denied.status_code == 403
    assert denied.json()["code"] == 40300

    # 缺额补派：目标 2，一提交一取消，仅一个缺额；第二次必须基于锁后计数返回 40901。
    supplement_thesis = _make_thesis(
        db_session,
        school_a,
        college_a,
        uploader,
        "SUPPLEMENT-1",
        target=2,
    )
    leader = leader1
    submitted_assignment = _make_assignment(
        db_session,
        supplement_thesis,
        same_major_ok,
        leader,
        rubric,
        status="submitted",
        due_at=utcnow() + timedelta(days=10),
    )
    cancelled_assignment = _make_assignment(
        db_session,
        supplement_thesis,
        cross_major,
        leader,
        rubric,
        status="cancelled",
        due_at=utcnow() + timedelta(days=10),
    )
    db_session.commit()
    supplement = client.post(
        f"/api/v1/expert/leader/theses/{supplement_thesis.id}/supplement-dispatch",
        headers=leader1_headers,
        json={"expert_user_ids": [replacement.id], "due_days": 7},
    )
    assert supplement.status_code == 200, supplement.text
    assert supplement.json()["data"]["active_expert_count"] == 2
    again = client.post(
        f"/api/v1/expert/leader/theses/{supplement_thesis.id}/supplement-dispatch",
        headers=leader2_headers,
        json={"expert_user_ids": [fourth.id], "due_days": 7},
    )
    assert again.status_code == 409
    assert again.json()["code"] == 40901
    db_session.expire_all()
    active_after = list(
        db_session.scalars(
            select(ReviewAssignment).where(
                ReviewAssignment.thesis_id == supplement_thesis.id,
                ReviewAssignment.status != "cancelled",
            )
        )
    )
    assert len(active_after) == 2
    assert submitted_assignment.id in {row.id for row in active_after}
    assert cancelled_assignment.status == "cancelled"


# ---------------- 组长阶段授权、最小化明细与脱敏反馈 ----------------


def test_leader_stage_authorization_masked_detail_and_feedback_atomicity(
    client: TestClient,
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "uploads"))
    school, college = _make_org(db_session, "SC-RESULT")
    expert_school, _ = _make_org(db_session, "SC-RESULT-EXP")
    uploader = _admin_uploader(db_session)
    leader = _make_user(
        db_session,
        "result_leader",
        role=UserRole.EXPERT_LEADER,
        real_name="结果组长",
        organization="外部评审组",
        is_external=True,
    )
    jwc = _make_user(
        db_session,
        "result_jwc",
        role=UserRole.ACADEMIC_AFFAIRS,
        school=school,
        real_name="结果教务处",
    )
    college_user = _make_user(
        db_session,
        "result_college",
        role=UserRole.COLLEGE,
        school=school,
        college=college,
        real_name="结果学院",
    )
    expert1 = _make_user(
        db_session,
        "expert_hidden_01",
        school=expert_school,
        real_name="专家甲",
        organization="成都专家测试大学",
        bank_card="6222555566667777",
        bank_name="测试银行",
        id_card="510101196606061111",
        phone="13700001111",
        email="hidden01@example.com",
    )
    expert2 = _make_user(
        db_session,
        "expert_hidden_02",
        school=expert_school,
        real_name="专家乙",
        organization="另一测试大学",
        bank_card="6222555566668888",
        bank_name="测试银行",
        id_card="510101196606062222",
        phone="13700002222",
        email="hidden02@example.com",
    )
    rubric, items = _make_rubric(
        db_session,
        pass_score=Decimal("60.00"),
        thresholds={"A": 90, "B": 75, "C": 60, "D": 0},
        item_scores=[Decimal("100.00")],
    )

    sampled = _make_thesis(
        db_session,
        school,
        college,
        uploader,
        "RESULT-SAMPLED",
        status=ThesisStatus.SAMPLED.value,
        target=2,
    )
    _make_assignment(
        db_session,
        sampled,
        expert1,
        leader,
        rubric,
        status=AssignmentStatus.CANCELLED.value,
    )
    submitted = _make_thesis(
        db_session,
        school,
        college,
        uploader,
        "RESULT-SUBMITTED",
        status=ThesisStatus.SUBMITTED.value,
        target=2,
    )
    result_thesis = _make_thesis(
        db_session,
        school,
        college,
        uploader,
        "RESULT-ROUND2",
        status=ThesisStatus.REVIEWED_PENDING.value,
        target=2,
        feedback_version=1,
    )
    result_thesis.avg_score = Decimal("78.00")
    result_thesis.final_grade = "C"
    _add_file(
        db_session,
        result_thesis,
        uploader,
        role="main_thesis",
        filename="result-main.pdf",
    )
    _add_file(
        db_session,
        result_thesis,
        uploader,
        role="plagiarism_report",
        filename="result-plagiarism.pdf",
    )
    # 历史第 1 轮证明跨轮锁定；当前第 2 轮专家与不可变原始评语。
    _make_assignment(
        db_session,
        result_thesis,
        expert1,
        leader,
        rubric,
        round_no=1,
        status=AssignmentStatus.CANCELLED.value,
    )
    current_assignments = [
        _make_assignment(
            db_session, result_thesis, expert1, leader, rubric, round_no=2, status="submitted"
        ),
        _make_assignment(
            db_session, result_thesis, expert2, leader, rubric, round_no=2, status="submitted"
        ),
    ]
    raw_comment = (
        "成都专家测试大学评审认为论文结构完整、论证充分、研究方法规范，原始记录不可修改。"
    )
    db_session.add_all(
        [
            ReviewRecord(
                assignment_id=current_assignments[0].id,
                rubric_id=rubric.id,
                total_score=Decimal("78.00"),
                grade="B",
                comment=raw_comment,
                is_draft=False,
                submitted_at=utcnow(),
            ),
            ReviewRecord(
                assignment_id=current_assignments[1].id,
                rubric_id=rubric.id,
                total_score=Decimal("78.00"),
                grade="B",
                comment="匿名副本中的正常专家意见，不含任何可识别身份信息。",
                is_draft=False,
                submitted_at=utcnow(),
            ),
        ]
    )
    db_session.commit()
    headers = _headers(client, leader.username)

    for blocked in (sampled, submitted):
        detail_blocked = client.get(
            f"/api/v1/expert/leader/results/{blocked.id}", headers=headers
        )
        assert detail_blocked.status_code == 403
        assert detail_blocked.json()["code"] == 40300
        bundle_blocked = client.get(
            f"/api/v1/expert/leader/results/{blocked.id}/download-bundle",
            headers=headers,
        )
        assert bundle_blocked.status_code == 403
        assert bundle_blocked.json()["code"] == 40300

    listed = client.get("/api/v1/expert/leader/results", headers=headers)
    assert listed.status_code == 200
    assert {row["thesis_id"] for row in listed.json()["data"]["items"]} == {result_thesis.id}

    detail = client.get(
        f"/api/v1/expert/leader/results/{result_thesis.id}", headers=headers
    )
    assert detail.status_code == 200, detail.text
    detail_data = detail.json()["data"]
    assert len(detail_data["experts"]) == 2
    assert detail_data["experts"][0]["username_masked"] == "e***1"
    assert all("username" not in row for row in detail_data["experts"])
    detail_json = json.dumps(detail.json(), ensure_ascii=False)
    for secret in (
        "expert_hidden_01",
        "expert_hidden_02",
        "510101196606061111",
        "6222555566667777",
        "13700001111",
        "hidden01@example.com",
    ):
        assert secret not in detail_json.lower()

    bundle = client.get(
        f"/api/v1/expert/leader/results/{result_thesis.id}/download-bundle",
        headers=headers,
    )
    assert bundle.status_code == 200
    assert bundle.headers["content-type"].startswith("application/zip")
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        assert any("plagiarism" in name for name in archive.namelist())
        assert any(name.endswith("_main_thesis_1.pdf") or "_main_thesis_" in name for name in archive.namelist())

    old_round = client.post(
        f"/api/v1/expert/leader/results/{result_thesis.id}/feedback",
        headers=headers,
        json={"expected_round_no": 1, "summary_comment": "合法的匿名总结反馈"},
    )
    assert old_round.status_code == 409
    assert old_round.json()["code"] == 40901
    named_summary = client.post(
        f"/api/v1/expert/leader/results/{result_thesis.id}/feedback",
        headers=headers,
        json={
            "expected_round_no": 2,
            "summary_comment": "专家甲给出的意见具有较高参考价值，请学校认真整改。",
        },
    )
    assert named_summary.status_code == 422
    assert named_summary.json()["code"] == 42200
    dirty_opinion = client.post(
        f"/api/v1/expert/leader/results/{result_thesis.id}/feedback",
        headers=headers,
        json={
            "expected_round_no": 2,
            "summary_comment": "本轮评审已完成，请学校依据匿名专家意见开展后续工作。",
            "sanitized_expert_opinions": [
                {
                    "expert_alias": "专家A",
                    "comment": "成都专家测试大学认为论文需要进一步补充实验数据并完善论证。",
                    "veto_reason": None,
                }
            ],
        },
    )
    assert dirty_opinion.status_code == 422
    assert dirty_opinion.json()["code"] == 42200
    dirty_username = client.post(
        f"/api/v1/expert/leader/results/{result_thesis.id}/feedback",
        headers=headers,
        json={
            "expected_round_no": 2,
            "summary_comment": "本轮评审已完成，请学校依据匿名专家意见开展后续工作。",
            "sanitized_expert_opinions": [
                {
                    "expert_alias": "专家A",
                    "comment": "论文需要进一步补充实验数据并完善论证，匿名评审意见可供参考。",
                    "veto_reason": "由 expert_hidden_01 提出",
                }
            ],
        },
    )
    assert dirty_username.status_code == 422
    db_session.expire_all()
    untouched = db_session.get(Thesis, result_thesis.id)
    assert untouched is not None
    assert untouched.feedback_version == 1
    assert untouched.feedback_pushed is False
    assert db_session.scalar(
        select(SchoolFeedback.id).where(SchoolFeedback.thesis_id == result_thesis.id)
    ) is None
    assert db_session.scalar(
        select(Notification.id).where(Notification.category == "review_feedback_published")
    ) is None

    published = client.post(
        f"/api/v1/expert/leader/results/{result_thesis.id}/feedback",
        headers=headers,
        json={
            "expected_round_no": 2,
            "summary_comment": "本轮评审已完成，请学校依据匿名专家意见开展后续工作。",
            "sanitized_expert_opinions": [
                {
                    "expert_alias": "专家A",
                    "comment": "论文需要进一步补充实验数据并完善论证，匿名评审意见可供参考。",
                    "veto_reason": None,
                },
                {
                    "expert_alias": "专家B",
                    "comment": "论文结构与研究方法总体规范，经人工脱敏后形成对外反馈。",
                    "veto_reason": None,
                },
            ],
        },
    )
    assert published.status_code == 200, published.text
    assert published.json()["data"]["thesis_status"] == "PASSED"
    assert published.json()["data"]["feedback_pushed"] is True
    db_session.expire_all()
    feedback = db_session.scalar(
        select(SchoolFeedback).where(SchoolFeedback.thesis_id == result_thesis.id)
    )
    assert feedback is not None and feedback.round_no == 2
    snapshot = json.loads(feedback.expert_opinions_snapshot_json or "[]")
    assert snapshot[0]["expert_alias"] == "专家A"
    original_record = db_session.scalar(
        select(ReviewRecord).where(ReviewRecord.assignment_id == current_assignments[0].id)
    )
    assert original_record is not None and original_record.comment == raw_comment
    published_thesis = db_session.get(Thesis, result_thesis.id)
    assert published_thesis is not None
    assert published_thesis.feedback_version == 2
    assert published_thesis.feedback_pushed is True
    feedback_notes = list(
        db_session.scalars(
            select(Notification).where(
                Notification.related_thesis_id == result_thesis.id,
                Notification.category == "review_feedback_published",
            )
        )
    )
    assert {row.recipient_user_id for row in feedback_notes} >= {jwc.id, college_user.id}

    # 自动脱敏路径：原始评语中的机构与账号被替换为 *** 后才写入对外快照。
    auto_thesis = _make_thesis(
        db_session,
        school,
        college,
        uploader,
        "RESULT-AUTO-MASK",
        status=ThesisStatus.REVIEWED_PENDING.value,
        target=1,
        feedback_version=0,
    )
    auto_thesis.avg_score = Decimal("0.00")
    auto_thesis.final_grade = "D"
    auto_assignment = _make_assignment(
        db_session,
        auto_thesis,
        expert1,
        leader,
        rubric,
        status="submitted",
    )
    db_session.add(
        ReviewRecord(
            assignment_id=auto_assignment.id,
            rubric_id=rubric.id,
            veto_political=True,
            veto_reason="成都专家测试大学 expert_hidden_01 发现不可逆问题。",
            total_score=Decimal("0.00"),
            grade="D",
            comment="成都专家测试大学 expert_hidden_01 经评审提出严重意见，需学校逐项核查整改。",
            is_draft=False,
            submitted_at=utcnow(),
        )
    )
    db_session.commit()
    auto_published = client.post(
        f"/api/v1/expert/leader/results/{auto_thesis.id}/feedback",
        headers=headers,
        json={
            "expected_round_no": 1,
            "summary_comment": "该轮评审结论为不合格，请学校依据匿名专家意见落实整改。",
        },
    )
    assert auto_published.status_code == 200, auto_published.text
    assert auto_published.json()["data"]["thesis_status"] == "FAILED"
    db_session.expire_all()
    auto_feedback = db_session.scalar(
        select(SchoolFeedback).where(SchoolFeedback.thesis_id == auto_thesis.id)
    )
    assert auto_feedback is not None
    auto_snapshot = json.loads(auto_feedback.expert_opinions_snapshot_json or "[]")
    auto_json = json.dumps(auto_snapshot, ensure_ascii=False)
    assert "成都专家测试大学" not in auto_json
    assert "expert_hidden_01" not in auto_json
    assert "***" in auto_json


def test_mysql8_concurrent_submit_settles_latest_committed_record_once(
    _mysql_engine: Engine | None,
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if _mysql_engine is None:
        pytest.skip("仅在 TEST_DATABASE_URL 指向 MySQL 8 测试库时执行真实并发事务")
    settings = get_settings()
    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "uploads"))
    school, college = _make_org(db_session, "SC-MYSQL-SUBMIT")
    expert_school, _ = _make_org(db_session, "SC-MYSQL-SUBMIT-EXP")
    uploader = _admin_uploader(db_session)
    leader = _make_user(
        db_session,
        "mysql_submit_leader",
        role=UserRole.EXPERT_LEADER,
        real_name="并发汇总组长",
        organization="外部评审组",
        is_external=True,
    )
    expert1 = _make_user(
        db_session,
        "mysql_submit_expert_1",
        school=expert_school,
        real_name="并发专家一",
        organization="并发专家大学",
    )
    expert2 = _make_user(
        db_session,
        "mysql_submit_expert_2",
        school=expert_school,
        real_name="并发专家二",
        organization="并发专家大学",
    )
    rubric, items = _make_rubric(db_session)
    thesis = _make_thesis(db_session, school, college, uploader, "MYSQL-SUBMIT-1", target=2)
    _add_file(db_session, thesis, uploader, role="main_thesis", filename="mysql-main.pdf")
    assignment1 = _make_assignment(db_session, thesis, expert1, leader, rubric)
    assignment2 = _make_assignment(db_session, thesis, expert2, leader, rubric)
    db_session.commit()

    session_factory = sessionmaker(
        bind=_mysql_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    barrier = threading.Barrier(2)

    def _submit(expert: SysUser, assignment_id: int, score: int) -> dict | Exception:
        worker = session_factory()
        try:
            # 建立早于竞争者提交的 REPEATABLE READ 快照，迫使实现必须使用锁后当前读。
            worker.execute(
                select(ReviewAssignment.id).where(ReviewAssignment.id == assignment_id)
            )
            barrier.wait(timeout=20)
            request = ReviewDraftRequest(
                comment="论文结构完整、论证充分、研究方法规范，符合本科毕业论文质量要求。",
                item_scores=[
                    ReviewItemScoreInput(
                        rubric_item_id=items[0].id,
                        score=Decimal(score),
                        remark="",
                    )
                ],
            )
            return service.submit_review(
                worker,
                _current_user_for(expert),
                assignment_id,
                request,
                {"path": "/concurrent-submit"},
            )
        except Exception as exc:
            return exc
        finally:
            worker.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        future1 = executor.submit(_submit, expert1, assignment1.id, 80)
        future2 = executor.submit(_submit, expert2, assignment2.id, 90)
        results = [future1.result(timeout=30), future2.result(timeout=30)]

    failures = [item for item in results if isinstance(item, Exception)]
    assert failures == [], failures
    db_session.expire_all()
    refreshed_thesis = db_session.get(Thesis, thesis.id)
    assert refreshed_thesis is not None
    assert refreshed_thesis.status == "REVIEWED_PENDING"
    assert refreshed_thesis.avg_score == Decimal("85.00")
    assert refreshed_thesis.final_grade == "B"
    submitted = list(
        db_session.scalars(
            select(ReviewAssignment).where(
                ReviewAssignment.thesis_id == thesis.id,
                ReviewAssignment.status == "submitted",
            )
        )
    )
    assert len(submitted) == 2
    completion_notes = list(
        db_session.scalars(
            select(Notification).where(
                Notification.related_thesis_id == thesis.id,
                Notification.category == "review_completed",
            )
        )
    )
    assert len(completion_notes) == 1


def test_mysql8_concurrent_supplement_only_one_request_succeeds(
    _mysql_engine: Engine | None,
    db_session: Session,
) -> None:
    if _mysql_engine is None:
        pytest.skip("仅在 TEST_DATABASE_URL 指向 MySQL 8 测试库时执行真实并发事务")
    school, college = _make_org(db_session, "SC-MYSQL-SUPP")
    expert_school, _ = _make_org(db_session, "SC-MYSQL-SUPP-EXP")
    uploader = _admin_uploader(db_session)
    leader1 = _make_user(
        db_session,
        "mysql_supp_leader_1",
        role=UserRole.EXPERT_LEADER,
        real_name="补派组长一",
        organization="外部评审组",
        is_external=True,
    )
    leader2 = _make_user(
        db_session,
        "mysql_supp_leader_2",
        role=UserRole.EXPERT_LEADER,
        real_name="补派组长二",
        organization="外部评审组",
        is_external=True,
    )
    active_expert = _make_user(
        db_session,
        "mysql_supp_active",
        school=expert_school,
        real_name="已交专家",
        organization="补派专家大学",
    )
    cancelled_expert = _make_user(
        db_session,
        "mysql_supp_cancelled",
        school=expert_school,
        real_name="撤单专家",
        organization="补派专家大学",
    )
    candidate3 = _make_user(
        db_session,
        "mysql_supp_candidate_3",
        school=expert_school,
        real_name="候选专家三",
        organization="补派专家大学",
    )
    candidate4 = _make_user(
        db_session,
        "mysql_supp_candidate_4",
        school=expert_school,
        real_name="候选专家四",
        organization="补派专家大学",
    )
    rubric, _ = _make_rubric(db_session)
    thesis = _make_thesis(db_session, school, college, uploader, "MYSQL-SUPP-1", target=2)
    _make_assignment(
        db_session,
        thesis,
        active_expert,
        leader1,
        rubric,
        status=AssignmentStatus.SUBMITTED.value,
        due_at=utcnow() + timedelta(days=10),
    )
    _make_assignment(
        db_session,
        thesis,
        cancelled_expert,
        leader1,
        rubric,
        status=AssignmentStatus.CANCELLED.value,
        due_at=utcnow() + timedelta(days=10),
    )
    db_session.commit()

    session_factory = sessionmaker(
        bind=_mysql_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    barrier = threading.Barrier(2)

    def _supplement(
        leader: SysUser, candidate: SysUser
    ) -> dict | ConflictError | Exception:
        worker = session_factory()
        try:
            # 先建立可能过期的快照，再同时竞争 theses 行锁。
            worker.execute(select(Thesis.id).where(Thesis.id == thesis.id))
            barrier.wait(timeout=20)
            return service.supplement_dispatch(
                worker,
                _current_user_for(leader),
                thesis.id,
                SupplementDispatchRequest(
                    expert_user_ids=[candidate.id],
                    due_days=7,
                ),
                {"path": "/concurrent-supplement"},
            )
        except Exception as exc:
            return exc
        finally:
            worker.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        future3 = executor.submit(_supplement, leader1, candidate3)
        future4 = executor.submit(_supplement, leader2, candidate4)
        results = [future3.result(timeout=30), future4.result(timeout=30)]

    successes = [item for item in results if isinstance(item, dict)]
    conflicts = [item for item in results if isinstance(item, ConflictError)]
    assert len(successes) == 1, results
    assert len(conflicts) == 1, results
    assert conflicts[0].code == 40901
    db_session.expire_all()
    added_assignment = db_session.get(
        ReviewAssignment, successes[0]["added_assignment_ids"][0]
    )
    assert added_assignment is not None
    losing_candidate = (
        candidate4 if added_assignment.expert_user_id == candidate3.id else candidate3
    )
    assert db_session.scalar(
        select(ReviewAssignment.id).where(
            ReviewAssignment.thesis_id == thesis.id,
            ReviewAssignment.expert_user_id == losing_candidate.id,
        )
    ) is None
    round_audits = list(
        db_session.scalars(
            select(AuditLog).where(
                AuditLog.resource_type == "thesis",
                AuditLog.resource_id == str(thesis.id),
                AuditLog.action.in_(("supplement_dispatch", "review_reassign")),
            )
        )
    )
    assert [row.action for row in round_audits] == ["supplement_dispatch"]
    assert len(
        list(
            db_session.scalars(
                select(Notification).where(
                    Notification.related_thesis_id == thesis.id,
                    Notification.category == "expert_dispatch",
                )
            )
        )
    ) == 1
    active_after = list(
        db_session.scalars(
            select(ReviewAssignment).where(
                ReviewAssignment.thesis_id == thesis.id,
                ReviewAssignment.status != "cancelled",
            )
        )
    )
    assert len(active_after) == 2
    assert db_session.get(Thesis, thesis.id).status == "REVIEWING"

    # 并发冲突结束后的普通顺序改派仍可正常执行，证明冲突判定不阻断合法后续操作。
    sequential_worker = session_factory()
    try:
        sequential_result = service.reassign_assignment(
            sequential_worker,
            _current_user_for(leader1),
            added_assignment.id,
            ReassignRequest(
                new_expert_user_id=losing_candidate.id,
                reason="并发结束后的正常顺序改派",
                due_days=7,
            ),
            {"path": "/sequential-reassign"},
        )
    finally:
        sequential_worker.close()
    assert sequential_result["new_expert_user_id"] == losing_candidate.id
    db_session.rollback()
    db_session.expire_all()
    active_after_sequential = list(
        db_session.scalars(
            select(ReviewAssignment).where(
                ReviewAssignment.thesis_id == thesis.id,
                ReviewAssignment.status != "cancelled",
            )
        )
    )
    assert len(active_after_sequential) == 2
    assert db_session.get(ReviewAssignment, added_assignment.id).status == "cancelled"


def test_mysql8_concurrent_reassign_only_one_request_succeeds(
    _mysql_engine: Engine | None,
    db_session: Session,
) -> None:
    if _mysql_engine is None:
        pytest.skip("仅在 TEST_DATABASE_URL 指向 MySQL 8 测试库时执行真实并发事务")
    school, college = _make_org(db_session, "SC-MYSQL-REASSIGN")
    expert_school, _ = _make_org(db_session, "SC-MYSQL-REASSIGN-EXP")
    uploader = _admin_uploader(db_session)
    leader1 = _make_user(
        db_session,
        "mysql_reassign_leader_1",
        role=UserRole.EXPERT_LEADER,
        real_name="改派组长一",
        organization="外部评审组",
        is_external=True,
    )
    leader2 = _make_user(
        db_session,
        "mysql_reassign_leader_2",
        role=UserRole.EXPERT_LEADER,
        real_name="改派组长二",
        organization="外部评审组",
        is_external=True,
    )
    original1 = _make_user(
        db_session,
        "mysql_reassign_original_1",
        school=expert_school,
        real_name="原专家一",
        organization="改派专家大学",
    )
    original2 = _make_user(
        db_session,
        "mysql_reassign_original_2",
        school=expert_school,
        real_name="原专家二",
        organization="改派专家大学",
    )
    replacement3 = _make_user(
        db_session,
        "mysql_reassign_replacement_3",
        school=expert_school,
        real_name="改派候选三",
        organization="改派专家大学",
    )
    replacement4 = _make_user(
        db_session,
        "mysql_reassign_replacement_4",
        school=expert_school,
        real_name="改派候选四",
        organization="改派专家大学",
    )
    rubric, _ = _make_rubric(db_session)
    thesis = _make_thesis(db_session, school, college, uploader, "MYSQL-REASSIGN-1", target=2)
    assignment1 = _make_assignment(db_session, thesis, original1, leader1, rubric)
    assignment2 = _make_assignment(db_session, thesis, original2, leader1, rubric)
    db_session.commit()

    session_factory = sessionmaker(
        bind=_mysql_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    barrier = threading.Barrier(2)

    def _reassign(
        leader: SysUser,
        assignment_id: int,
        replacement: SysUser,
    ) -> dict | ConflictError | Exception:
        worker = session_factory()
        try:
            # 两边都在锁前读取任务，建立相同旧快照，再竞争同一 theses 行锁。
            worker.execute(
                select(ReviewAssignment.id).where(ReviewAssignment.id == assignment_id)
            )
            barrier.wait(timeout=20)
            return service.reassign_assignment(
                worker,
                _current_user_for(leader),
                assignment_id,
                ReassignRequest(
                    new_expert_user_id=replacement.id,
                    reason="并发改派验证",
                    due_days=7,
                ),
                {"path": "/concurrent-reassign"},
            )
        except Exception as exc:
            return exc
        finally:
            worker.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        future3 = executor.submit(_reassign, leader1, assignment1.id, replacement3)
        future4 = executor.submit(_reassign, leader2, assignment2.id, replacement4)
        results = [future3.result(timeout=30), future4.result(timeout=30)]

    successes = [item for item in results if isinstance(item, dict)]
    conflicts = [item for item in results if isinstance(item, ConflictError)]
    assert len(successes) == 1, results
    assert len(conflicts) == 1, results
    assert conflicts[0].code == 40901
    db_session.expire_all()
    assignments_after = list(
        db_session.scalars(
            select(ReviewAssignment).where(ReviewAssignment.thesis_id == thesis.id)
        )
    )
    active_after = [row for row in assignments_after if row.status != "cancelled"]
    cancelled_after = [row for row in assignments_after if row.status == "cancelled"]
    assert len(active_after) == 2
    assert {row.status for row in active_after} == {"pending"}
    assert len(cancelled_after) == 1
    assert cancelled_after[0].id == successes[0]["cancelled_assignment_id"]
    winning_replacement_id = successes[0]["new_expert_user_id"]
    losing_replacement_id = (
        replacement4.id if winning_replacement_id == replacement3.id else replacement3.id
    )
    assert losing_replacement_id not in {row.expert_user_id for row in assignments_after}
    audit_actions = [
        row.action
        for row in db_session.scalars(
            select(AuditLog).where(
                AuditLog.resource_type == "thesis",
                AuditLog.resource_id == str(thesis.id),
                AuditLog.action.in_(("supplement_dispatch", "review_reassign")),
            )
        )
    ]
    assert audit_actions == ["review_reassign"]
    assert len(
        list(
            db_session.scalars(
                select(Notification).where(
                    Notification.related_thesis_id == thesis.id,
                    Notification.category == "expert_dispatch",
                )
            )
        )
    ) == 1
    assert len(
        list(
            db_session.scalars(
                select(Notification).where(
                    Notification.related_thesis_id == thesis.id,
                    Notification.category == "assignment_revoked",
                )
            )
        )
    ) == 1


def test_mysql8_concurrent_supplement_vs_reassign_only_one_request_succeeds(
    _mysql_engine: Engine | None,
    db_session: Session,
) -> None:
    if _mysql_engine is None:
        pytest.skip("仅在 TEST_DATABASE_URL 指向 MySQL 8 测试库时执行真实并发事务")
    school, college = _make_org(db_session, "SC-MYSQL-MIXED")
    expert_school, _ = _make_org(db_session, "SC-MYSQL-MIXED-EXP")
    uploader = _admin_uploader(db_session)
    leader1 = _make_user(
        db_session,
        "mysql_mixed_leader_1",
        role=UserRole.EXPERT_LEADER,
        real_name="混合组长一",
        organization="外部评审组",
        is_external=True,
    )
    leader2 = _make_user(
        db_session,
        "mysql_mixed_leader_2",
        role=UserRole.EXPERT_LEADER,
        real_name="混合组长二",
        organization="外部评审组",
        is_external=True,
    )
    pending_expert = _make_user(
        db_session,
        "mysql_mixed_pending",
        school=expert_school,
        real_name="待交原专家",
        organization="混合场景大学",
    )
    cancelled_expert = _make_user(
        db_session,
        "mysql_mixed_cancelled",
        school=expert_school,
        real_name="已撤单专家",
        organization="混合场景大学",
    )
    supplement_candidate = _make_user(
        db_session,
        "mysql_mixed_supplement",
        school=expert_school,
        real_name="补派候选专家",
        organization="混合场景大学",
    )
    reassign_candidate = _make_user(
        db_session,
        "mysql_mixed_reassign",
        school=expert_school,
        real_name="改派候选专家",
        organization="混合场景大学",
    )
    rubric, _ = _make_rubric(db_session)
    thesis = _make_thesis(db_session, school, college, uploader, "MYSQL-MIXED-1", target=2)
    pending_assignment = _make_assignment(
        db_session,
        thesis,
        pending_expert,
        leader1,
        rubric,
        status=AssignmentStatus.PENDING.value,
    )
    _make_assignment(
        db_session,
        thesis,
        cancelled_expert,
        leader1,
        rubric,
        status=AssignmentStatus.CANCELLED.value,
    )
    db_session.commit()

    session_factory = sessionmaker(
        bind=_mysql_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    barrier = threading.Barrier(2)

    def _supplement() -> dict | ConflictError | Exception:
        worker = session_factory()
        try:
            worker.execute(select(Thesis.id).where(Thesis.id == thesis.id))
            barrier.wait(timeout=20)
            return service.supplement_dispatch(
                worker,
                _current_user_for(leader1),
                thesis.id,
                SupplementDispatchRequest(
                    expert_user_ids=[supplement_candidate.id],
                    due_days=7,
                ),
                {"path": "/mixed-concurrent-supplement"},
            )
        except Exception as exc:
            return exc
        finally:
            worker.close()

    def _reassign() -> dict | ConflictError | Exception:
        worker = session_factory()
        try:
            worker.execute(
                select(ReviewAssignment.id).where(
                    ReviewAssignment.id == pending_assignment.id
                )
            )
            barrier.wait(timeout=20)
            return service.reassign_assignment(
                worker,
                _current_user_for(leader2),
                pending_assignment.id,
                ReassignRequest(
                    new_expert_user_id=reassign_candidate.id,
                    reason="补派改派并发验证",
                    due_days=7,
                ),
                {"path": "/mixed-concurrent-reassign"},
            )
        except Exception as exc:
            return exc
        finally:
            worker.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        supplement_future = executor.submit(_supplement)
        reassign_future = executor.submit(_reassign)
        results = [
            supplement_future.result(timeout=30),
            reassign_future.result(timeout=30),
        ]

    successes = [item for item in results if isinstance(item, dict)]
    conflicts = [item for item in results if isinstance(item, ConflictError)]
    assert len(successes) == 1, results
    assert len(conflicts) == 1, results
    assert conflicts[0].code == 40901
    winner = successes[0]
    assert ("added_assignment_ids" in winner) != ("cancelled_assignment_id" in winner)
    db_session.expire_all()
    assignments_after = list(
        db_session.scalars(
            select(ReviewAssignment).where(ReviewAssignment.thesis_id == thesis.id)
        )
    )
    active_after = [row for row in assignments_after if row.status != "cancelled"]
    assert db_session.get(Thesis, thesis.id).status == "REVIEWING"
    audit_actions = [
        row.action
        for row in db_session.scalars(
            select(AuditLog).where(
                AuditLog.resource_type == "thesis",
                AuditLog.resource_id == str(thesis.id),
                AuditLog.action.in_(("supplement_dispatch", "review_reassign")),
            )
        )
    ]
    assert len(audit_actions) == 1

    if "added_assignment_ids" in winner:
        # 补派获胜，改派必须整笔回滚：原任务保持 pending、无新任务、无撤单通知。
        assert len(active_after) == 2
        assert {row.status for row in active_after} == {"pending"}
        assert audit_actions == ["supplement_dispatch"]
        original = db_session.get(ReviewAssignment, pending_assignment.id)
        assert original is not None and original.status == "pending"
        assert original.revoked_at is None
        assert reassign_candidate.id not in {row.expert_user_id for row in assignments_after}
        assert {supplement_candidate.id} <= {row.expert_user_id for row in active_after}
        notes = list(
            db_session.scalars(
                select(Notification).where(Notification.related_thesis_id == thesis.id)
            )
        )
        assert {row.recipient_user_id for row in notes} == {supplement_candidate.id}
    else:
        # 改派获胜，补派必须整笔回滚：无补派任务、无补派通知。
        assert len(active_after) == 1
        assert {row.status for row in active_after} == {"pending"}
        assert audit_actions == ["review_reassign"]
        original = db_session.get(ReviewAssignment, pending_assignment.id)
        assert original is not None and original.status == "cancelled"
        assert supplement_candidate.id not in {row.expert_user_id for row in assignments_after}
        assert {reassign_candidate.id} <= {row.expert_user_id for row in active_after}
        dispatch_notes = list(
            db_session.scalars(
                select(Notification).where(
                    Notification.related_thesis_id == thesis.id,
                    Notification.category == "expert_dispatch",
                )
            )
        )
        assert [row.recipient_user_id for row in dispatch_notes] == [reassign_candidate.id]
        assert supplement_candidate.id not in {
            row.recipient_user_id for row in dispatch_notes
        }
        # 改派不增加有效人数；改派完成后的普通顺序补派应能正常填补剩余 1 个缺额。
        sequential_worker = session_factory()
        try:
            sequential_result = service.supplement_dispatch(
                sequential_worker,
                _current_user_for(leader1),
                thesis.id,
                SupplementDispatchRequest(
                    expert_user_ids=[supplement_candidate.id],
                    due_days=7,
                ),
                {"path": "/sequential-supplement-after-reassign"},
            )
        finally:
            sequential_worker.close()
        assert sequential_result["active_expert_count"] == 2
        db_session.rollback()
        db_session.expire_all()
        final_active = list(
            db_session.scalars(
                select(ReviewAssignment).where(
                    ReviewAssignment.thesis_id == thesis.id,
                    ReviewAssignment.status != "cancelled",
                )
            )
        )
        assert len(final_active) == 2
        assert {row.status for row in final_active} == {"pending"}


def test_mysql8_cross_thesis_concurrent_supplement_both_succeed(
    _mysql_engine: Engine | None,
    db_session: Session,
) -> None:
    if _mysql_engine is None:
        pytest.skip("仅在 TEST_DATABASE_URL 指向 MySQL 8 测试库时执行真实并发事务")
    school, college = _make_org(db_session, "SC-CROSS-SUPP")
    expert_school, _ = _make_org(db_session, "SC-CROSS-SUPP-EXP")
    uploader = _admin_uploader(db_session)
    leader1 = _make_user(
        db_session,
        "cross_supp_leader_1",
        role=UserRole.EXPERT_LEADER,
        real_name="跨论文补派组长一",
        organization="外部评审组",
        is_external=True,
    )
    leader2 = _make_user(
        db_session,
        "cross_supp_leader_2",
        role=UserRole.EXPERT_LEADER,
        real_name="跨论文补派组长二",
        organization="外部评审组",
        is_external=True,
    )
    active_expert = _make_user(
        db_session,
        "cross_supp_active",
        school=expert_school,
        real_name="跨论文已交专家",
        organization="跨论文专家大学",
    )
    cancelled_expert = _make_user(
        db_session,
        "cross_supp_cancelled",
        school=expert_school,
        real_name="跨论文撤单专家",
        organization="跨论文专家大学",
    )
    candidate_a = _make_user(
        db_session,
        "cross_supp_candidate_a",
        school=expert_school,
        real_name="跨论文补派候选甲",
        organization="跨论文专家大学",
    )
    candidate_b = _make_user(
        db_session,
        "cross_supp_candidate_b",
        school=expert_school,
        real_name="跨论文补派候选乙",
        organization="跨论文专家大学",
    )
    rubric, _ = _make_rubric(db_session)
    session_factory = sessionmaker(
        bind=_mysql_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )

    for round_no in range(1, 5):
        thesis_a = _make_thesis(
            db_session,
            school,
            college,
            uploader,
            f"CROSS-SUPP-A-{round_no}",
            target=2,
        )
        thesis_b = _make_thesis(
            db_session,
            school,
            college,
            uploader,
            f"CROSS-SUPP-B-{round_no}",
            target=2,
        )
        for thesis in (thesis_a, thesis_b):
            _make_assignment(
                db_session,
                thesis,
                active_expert,
                leader1,
                rubric,
                status=AssignmentStatus.SUBMITTED.value,
                due_at=utcnow() + timedelta(days=10),
            )
            _make_assignment(
                db_session,
                thesis,
                cancelled_expert,
                leader1,
                rubric,
                status=AssignmentStatus.CANCELLED.value,
                due_at=utcnow() + timedelta(days=10),
            )
        db_session.commit()
        thesis_a_id = thesis_a.id
        thesis_b_id = thesis_b.id
        leader1_current = _current_user_for(leader1)
        leader2_current = _current_user_for(leader2)
        candidate_a_id = candidate_a.id
        candidate_b_id = candidate_b.id
        barrier = threading.Barrier(2)

        def _supplement(
            thesis_id: int,
            leader: CurrentUser,
            candidate_id: int,
        ) -> dict | Exception:
            worker = session_factory()
            try:
                worker.execute(select(Thesis.id).where(Thesis.id == thesis_id))
                barrier.wait(timeout=20)
                return service.supplement_dispatch(
                    worker,
                    leader,
                    thesis_id,
                    SupplementDispatchRequest(
                        expert_user_ids=[candidate_id],
                        due_days=7,
                    ),
                    {"path": f"/cross-supplement/{round_no}"},
                )
            except Exception as exc:
                return exc
            finally:
                worker.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            future_a = executor.submit(
                _supplement, thesis_a_id, leader1_current, candidate_a_id
            )
            future_b = executor.submit(
                _supplement, thesis_b_id, leader2_current, candidate_b_id
            )
            results = [future_a.result(timeout=30), future_b.result(timeout=30)]
        failures = [item for item in results if isinstance(item, Exception)]
        assert failures == [], (round_no, failures)
        assert all(isinstance(item, dict) for item in results)
        db_session.rollback()
        db_session.expire_all()
        for thesis_id in (thesis_a_id, thesis_b_id):
            rows = list(
                db_session.scalars(
                    select(ReviewAssignment).where(
                        ReviewAssignment.thesis_id == thesis_id
                    )
                )
            )
            active = [row for row in rows if row.status != "cancelled"]
            assert len(rows) == 3
            assert len(active) == 2
            assert {row.status for row in active} == {"submitted", "pending"}
            audits = list(
                db_session.scalars(
                    select(AuditLog).where(
                        AuditLog.resource_type == "thesis",
                        AuditLog.resource_id == str(thesis_id),
                        AuditLog.action == "supplement_dispatch",
                    )
                )
            )
            assert len(audits) == 1
            notes = list(
                db_session.scalars(
                    select(Notification).where(
                        Notification.related_thesis_id == thesis_id,
                        Notification.category == "expert_dispatch",
                    )
                )
            )
            assert len(notes) == 1


def test_mysql8_cross_thesis_concurrent_reassign_both_succeed(
    _mysql_engine: Engine | None,
    db_session: Session,
) -> None:
    if _mysql_engine is None:
        pytest.skip("仅在 TEST_DATABASE_URL 指向 MySQL 8 测试库时执行真实并发事务")
    school, college = _make_org(db_session, "SC-CROSS-REASSIGN")
    expert_school, _ = _make_org(db_session, "SC-CROSS-REASSIGN-EXP")
    uploader = _admin_uploader(db_session)
    leader1 = _make_user(
        db_session,
        "cross_reassign_leader_1",
        role=UserRole.EXPERT_LEADER,
        real_name="跨论文改派组长一",
        organization="外部评审组",
        is_external=True,
    )
    leader2 = _make_user(
        db_session,
        "cross_reassign_leader_2",
        role=UserRole.EXPERT_LEADER,
        real_name="跨论文改派组长二",
        organization="外部评审组",
        is_external=True,
    )
    original_a1 = _make_user(
        db_session,
        "cross_reassign_original_a1",
        school=expert_school,
        real_name="论文甲原专家一",
        organization="跨论文专家大学",
    )
    original_a2 = _make_user(
        db_session,
        "cross_reassign_original_a2",
        school=expert_school,
        real_name="论文甲原专家二",
        organization="跨论文专家大学",
    )
    original_b1 = _make_user(
        db_session,
        "cross_reassign_original_b1",
        school=expert_school,
        real_name="论文乙原专家一",
        organization="跨论文专家大学",
    )
    original_b2 = _make_user(
        db_session,
        "cross_reassign_original_b2",
        school=expert_school,
        real_name="论文乙原专家二",
        organization="跨论文专家大学",
    )
    replacement_a = _make_user(
        db_session,
        "cross_reassign_replacement_a",
        school=expert_school,
        real_name="论文甲改派专家",
        organization="跨论文专家大学",
    )
    replacement_b = _make_user(
        db_session,
        "cross_reassign_replacement_b",
        school=expert_school,
        real_name="论文乙改派专家",
        organization="跨论文专家大学",
    )
    rubric, _ = _make_rubric(db_session)
    session_factory = sessionmaker(
        bind=_mysql_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )

    for round_no in range(1, 5):
        thesis_a = _make_thesis(
            db_session,
            school,
            college,
            uploader,
            f"CROSS-REASSIGN-A-{round_no}",
            target=2,
        )
        thesis_b = _make_thesis(
            db_session,
            school,
            college,
            uploader,
            f"CROSS-REASSIGN-B-{round_no}",
            target=2,
        )
        assignment_a1 = _make_assignment(db_session, thesis_a, original_a1, leader1, rubric)
        _make_assignment(db_session, thesis_a, original_a2, leader1, rubric)
        assignment_b1 = _make_assignment(db_session, thesis_b, original_b1, leader1, rubric)
        _make_assignment(db_session, thesis_b, original_b2, leader1, rubric)
        db_session.commit()
        thesis_a_id = thesis_a.id
        thesis_b_id = thesis_b.id
        assignment_a1_id = assignment_a1.id
        assignment_b1_id = assignment_b1.id
        leader1_current = _current_user_for(leader1)
        leader2_current = _current_user_for(leader2)
        replacement_a_id = replacement_a.id
        replacement_b_id = replacement_b.id
        barrier = threading.Barrier(2)

        def _reassign(
            assignment_id: int,
            leader: CurrentUser,
            replacement_id: int,
        ) -> dict | Exception:
            worker = session_factory()
            try:
                worker.execute(
                    select(ReviewAssignment.id).where(
                        ReviewAssignment.id == assignment_id
                    )
                )
                barrier.wait(timeout=20)
                return service.reassign_assignment(
                    worker,
                    leader,
                    assignment_id,
                    ReassignRequest(
                        new_expert_user_id=replacement_id,
                        reason=f"跨论文并发改派-{round_no}",
                        due_days=7,
                    ),
                    {"path": f"/cross-reassign/{round_no}"},
                )
            except Exception as exc:
                return exc
            finally:
                worker.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            future_a = executor.submit(
                _reassign, assignment_a1_id, leader1_current, replacement_a_id
            )
            future_b = executor.submit(
                _reassign, assignment_b1_id, leader2_current, replacement_b_id
            )
            results = [future_a.result(timeout=30), future_b.result(timeout=30)]
        failures = [item for item in results if isinstance(item, Exception)]
        assert failures == [], (round_no, failures)
        assert all(isinstance(item, dict) for item in results)
        db_session.rollback()
        db_session.expire_all()
        for thesis_id in (thesis_a_id, thesis_b_id):
            rows = list(
                db_session.scalars(
                    select(ReviewAssignment).where(
                        ReviewAssignment.thesis_id == thesis_id
                    )
                )
            )
            active = [row for row in rows if row.status != "cancelled"]
            cancelled = [row for row in rows if row.status == "cancelled"]
            assert len(rows) == 3
            assert len(active) == 2
            assert len(cancelled) == 1
            assert {row.status for row in active} == {"pending"}
            audits = list(
                db_session.scalars(
                    select(AuditLog).where(
                        AuditLog.resource_type == "thesis",
                        AuditLog.resource_id == str(thesis_id),
                        AuditLog.action == "review_reassign",
                    )
                )
            )
            assert len(audits) == 1
            dispatch_notes = list(
                db_session.scalars(
                    select(Notification).where(
                        Notification.related_thesis_id == thesis_id,
                        Notification.category == "expert_dispatch",
                    )
                )
            )
            revoked_notes = list(
                db_session.scalars(
                    select(Notification).where(
                        Notification.related_thesis_id == thesis_id,
                        Notification.category == "assignment_revoked",
                    )
                )
            )
            assert len(dispatch_notes) == 1
            assert len(revoked_notes) == 1


def test_mysql8_cross_thesis_concurrent_mixed_operations_both_succeed(
    _mysql_engine: Engine | None,
    db_session: Session,
) -> None:
    if _mysql_engine is None:
        pytest.skip("仅在 TEST_DATABASE_URL 指向 MySQL 8 测试库时执行真实并发事务")
    school, college = _make_org(db_session, "SC-CROSS-MIXED")
    expert_school, _ = _make_org(db_session, "SC-CROSS-MIXED-EXP")
    uploader = _admin_uploader(db_session)
    leader1 = _make_user(
        db_session,
        "cross_mixed_leader_1",
        role=UserRole.EXPERT_LEADER,
        real_name="跨论文混合组长一",
        organization="外部评审组",
        is_external=True,
    )
    leader2 = _make_user(
        db_session,
        "cross_mixed_leader_2",
        role=UserRole.EXPERT_LEADER,
        real_name="跨论文混合组长二",
        organization="外部评审组",
        is_external=True,
    )
    submitted_expert = _make_user(
        db_session,
        "cross_mixed_submitted",
        school=expert_school,
        real_name="跨论文已交专家",
        organization="跨论文专家大学",
    )
    cancelled_expert = _make_user(
        db_session,
        "cross_mixed_cancelled",
        school=expert_school,
        real_name="跨论文撤单专家",
        organization="跨论文专家大学",
    )
    supplement_candidate = _make_user(
        db_session,
        "cross_mixed_supplement",
        school=expert_school,
        real_name="跨论文补派专家",
        organization="跨论文专家大学",
    )
    pending_expert = _make_user(
        db_session,
        "cross_mixed_pending",
        school=expert_school,
        real_name="跨论文待交专家",
        organization="跨论文专家大学",
    )
    second_pending = _make_user(
        db_session,
        "cross_mixed_second_pending",
        school=expert_school,
        real_name="跨论文另一待交专家",
        organization="跨论文专家大学",
    )
    reassign_candidate = _make_user(
        db_session,
        "cross_mixed_reassign",
        school=expert_school,
        real_name="跨论文改派专家",
        organization="跨论文专家大学",
    )
    rubric, _ = _make_rubric(db_session)
    session_factory = sessionmaker(
        bind=_mysql_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )

    for round_no in range(1, 5):
        supplement_thesis = _make_thesis(
            db_session,
            school,
            college,
            uploader,
            f"CROSS-MIX-SUPP-{round_no}",
            target=2,
        )
        reassign_thesis = _make_thesis(
            db_session,
            school,
            college,
            uploader,
            f"CROSS-MIX-REASSIGN-{round_no}",
            target=2,
        )
        _make_assignment(
            db_session,
            supplement_thesis,
            submitted_expert,
            leader1,
            rubric,
            status=AssignmentStatus.SUBMITTED.value,
            due_at=utcnow() + timedelta(days=10),
        )
        _make_assignment(
            db_session,
            supplement_thesis,
            cancelled_expert,
            leader1,
            rubric,
            status=AssignmentStatus.CANCELLED.value,
            due_at=utcnow() + timedelta(days=10),
        )
        reassign_pending = _make_assignment(
            db_session, reassign_thesis, pending_expert, leader1, rubric
        )
        _make_assignment(db_session, reassign_thesis, second_pending, leader1, rubric)
        db_session.commit()
        supplement_thesis_id = supplement_thesis.id
        reassign_thesis_id = reassign_thesis.id
        reassign_pending_id = reassign_pending.id
        leader1_current = _current_user_for(leader1)
        leader2_current = _current_user_for(leader2)
        supplement_candidate_id = supplement_candidate.id
        reassign_candidate_id = reassign_candidate.id
        barrier = threading.Barrier(2)

        def _supplement() -> dict | Exception:
            worker = session_factory()
            try:
                worker.execute(
                    select(Thesis.id).where(Thesis.id == supplement_thesis_id)
                )
                barrier.wait(timeout=20)
                return service.supplement_dispatch(
                    worker,
                    leader1_current,
                    supplement_thesis_id,
                    SupplementDispatchRequest(
                        expert_user_ids=[supplement_candidate_id],
                        due_days=7,
                    ),
                    {"path": f"/cross-mixed-supplement/{round_no}"},
                )
            except Exception as exc:
                return exc
            finally:
                worker.close()

        def _reassign() -> dict | Exception:
            worker = session_factory()
            try:
                worker.execute(
                    select(ReviewAssignment.id).where(
                        ReviewAssignment.id == reassign_pending_id
                    )
                )
                barrier.wait(timeout=20)
                return service.reassign_assignment(
                    worker,
                    leader2_current,
                    reassign_pending_id,
                    ReassignRequest(
                        new_expert_user_id=reassign_candidate_id,
                        reason=f"跨论文混合并发-{round_no}",
                        due_days=7,
                    ),
                    {"path": f"/cross-mixed-reassign/{round_no}"},
                )
            except Exception as exc:
                return exc
            finally:
                worker.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            supplement_future = executor.submit(_supplement)
            reassign_future = executor.submit(_reassign)
            results = [
                supplement_future.result(timeout=30),
                reassign_future.result(timeout=30),
            ]
        failures = [item for item in results if isinstance(item, Exception)]
        assert failures == [], (round_no, failures)
        assert all(isinstance(item, dict) for item in results)
        db_session.rollback()
        db_session.expire_all()
        supplement_rows = list(
            db_session.scalars(
                select(ReviewAssignment).where(
                    ReviewAssignment.thesis_id == supplement_thesis_id
                )
            )
        )
        reassign_rows = list(
            db_session.scalars(
                select(ReviewAssignment).where(
                    ReviewAssignment.thesis_id == reassign_thesis_id
                )
            )
        )
        assert len(supplement_rows) == 3
        assert len([row for row in supplement_rows if row.status != "cancelled"]) == 2
        assert len(reassign_rows) == 3
        assert len([row for row in reassign_rows if row.status == "pending"]) == 2
        assert len([row for row in reassign_rows if row.status == "cancelled"]) == 1
        assert db_session.scalar(
            select(AuditLog.id).where(
                AuditLog.resource_type == "thesis",
                AuditLog.resource_id == str(supplement_thesis_id),
                AuditLog.action == "supplement_dispatch",
            )
        ) is not None
        assert db_session.scalar(
            select(AuditLog.id).where(
                AuditLog.resource_type == "thesis",
                AuditLog.resource_id == str(reassign_thesis_id),
                AuditLog.action == "review_reassign",
            )
        ) is not None
        assert len(
            list(
                db_session.scalars(
                    select(Notification).where(
                        Notification.related_thesis_id == supplement_thesis_id,
                        Notification.category == "expert_dispatch",
                    )
                )
            )
        ) == 1
        assert len(
            list(
                db_session.scalars(
                    select(Notification).where(
                        Notification.related_thesis_id == reassign_thesis_id,
                        Notification.category == "expert_dispatch",
                    )
                )
            )
        ) == 1
        assert len(
            list(
                db_session.scalars(
                    select(Notification).where(
                        Notification.related_thesis_id == reassign_thesis_id,
                        Notification.category == "assignment_revoked",
                    )
                )
            )
        ) == 1


def test_mysql8_cross_thesis_concurrent_first_submit_both_succeed(
    _mysql_engine: Engine | None,
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if _mysql_engine is None:
        pytest.skip("仅在 TEST_DATABASE_URL 指向 MySQL 8 测试库时执行真实并发事务")
    settings = get_settings()
    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "uploads"))
    school, college = _make_org(db_session, "SC-CROSS-FIRST-SUBMIT")
    expert_school, _ = _make_org(db_session, "SC-CROSS-FIRST-SUBMIT-EXP")
    uploader = _admin_uploader(db_session)
    leader = _make_user(
        db_session,
        "cross_first_submit_leader",
        role=UserRole.EXPERT_LEADER,
        real_name="首次交卷组长",
        organization="外部评审组",
        is_external=True,
    )
    expert_a = _make_user(
        db_session,
        "cross_first_submit_expert_a",
        school=expert_school,
        real_name="首次交卷专家甲",
        organization="跨论文专家大学",
    )
    expert_b = _make_user(
        db_session,
        "cross_first_submit_expert_b",
        school=expert_school,
        real_name="首次交卷专家乙",
        organization="跨论文专家大学",
    )
    rubric, items = _make_rubric(db_session)
    item_id = items[0].id
    session_factory = sessionmaker(
        bind=_mysql_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )

    for round_no in range(1, 5):
        thesis_a = _make_thesis(
            db_session,
            school,
            college,
            uploader,
            f"FIRST-SUBMIT-A-{round_no}",
            target=1,
        )
        thesis_b = _make_thesis(
            db_session,
            school,
            college,
            uploader,
            f"FIRST-SUBMIT-B-{round_no}",
            target=1,
        )
        _add_file(db_session, thesis_a, uploader, role="main_thesis", filename="first-a.pdf")
        _add_file(db_session, thesis_b, uploader, role="main_thesis", filename="first-b.pdf")
        assignment_a = _make_assignment(db_session, thesis_a, expert_a, leader, rubric)
        assignment_b = _make_assignment(db_session, thesis_b, expert_b, leader, rubric)
        db_session.commit()
        thesis_a_id, thesis_b_id = thesis_a.id, thesis_b.id
        assignment_a_id, assignment_b_id = assignment_a.id, assignment_b.id
        expert_a_current = _current_user_for(expert_a)
        expert_b_current = _current_user_for(expert_b)
        barrier = threading.Barrier(2)

        def _submit(
            assignment_id: int,
            expert: CurrentUser,
            score: int,
        ) -> dict | Exception:
            worker = session_factory()
            try:
                worker.execute(
                    select(ReviewAssignment.id).where(
                        ReviewAssignment.id == assignment_id
                    )
                )
                barrier.wait(timeout=20)
                return service.submit_review(
                    worker,
                    expert,
                    assignment_id,
                    ReviewDraftRequest(
                        comment="论文结构完整且论证充分，研究方法规范，符合本科毕业论文质量要求。",
                        item_scores=[
                            ReviewItemScoreInput(
                                rubric_item_id=item_id,
                                score=Decimal(score),
                                remark="",
                            )
                        ],
                    ),
                    {"path": f"/cross-first-submit/{round_no}"},
                )
            except Exception as exc:
                return exc
            finally:
                worker.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            future_a = executor.submit(
                _submit, assignment_a_id, expert_a_current, 80
            )
            future_b = executor.submit(
                _submit, assignment_b_id, expert_b_current, 90
            )
            results = [future_a.result(timeout=30), future_b.result(timeout=30)]
        failures = [item for item in results if isinstance(item, Exception)]
        assert failures == [], (round_no, failures)
        assert all(isinstance(item, dict) for item in results)
        db_session.rollback()
        db_session.expire_all()
        expectations = (
            (thesis_a_id, assignment_a_id, Decimal("80.00"), "B"),
            (thesis_b_id, assignment_b_id, Decimal("90.00"), "A"),
        )
        for thesis_id, assignment_id, avg_score, grade in expectations:
            thesis = db_session.get(Thesis, thesis_id)
            assignment = db_session.get(ReviewAssignment, assignment_id)
            assert thesis is not None and thesis.status == "REVIEWED_PENDING"
            assert thesis.avg_score == avg_score
            assert thesis.final_grade == grade
            assert assignment is not None and assignment.status == "submitted"
            records = list(
                db_session.scalars(
                    select(ReviewRecord).where(
                        ReviewRecord.assignment_id == assignment_id
                    )
                )
            )
            assert len(records) == 1
            assert records[0].is_draft is False
            assert records[0].total_score == avg_score
            assert len(
                list(
                    db_session.scalars(
                        select(ReviewItemScore).where(
                            ReviewItemScore.record_id == records[0].id
                        )
                    )
                )
            ) == 1
            assert len(
                list(
                    db_session.scalars(
                        select(AuditLog).where(
                            AuditLog.resource_type == "review_assignment",
                            AuditLog.resource_id == str(assignment_id),
                            AuditLog.action == "review_submit",
                        )
                    )
                )
            ) == 1
            completion_notes = list(
                db_session.scalars(
                    select(Notification).where(
                        Notification.related_thesis_id == thesis_id,
                        Notification.category == "review_completed",
                    )
                )
            )
            assert len(completion_notes) == 1


def test_mysql8_cross_thesis_concurrent_first_draft_both_succeed(
    _mysql_engine: Engine | None,
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if _mysql_engine is None:
        pytest.skip("仅在 TEST_DATABASE_URL 指向 MySQL 8 测试库时执行真实并发事务")
    settings = get_settings()
    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "uploads"))
    school, college = _make_org(db_session, "SC-CROSS-FIRST-DRAFT")
    expert_school, _ = _make_org(db_session, "SC-CROSS-FIRST-DRAFT-EXP")
    uploader = _admin_uploader(db_session)
    leader = _make_user(
        db_session,
        "cross_first_draft_leader",
        role=UserRole.EXPERT_LEADER,
        real_name="首次草稿组长",
        organization="外部评审组",
        is_external=True,
    )
    expert_a = _make_user(
        db_session,
        "cross_first_draft_expert_a",
        school=expert_school,
        real_name="首次草稿专家甲",
        organization="跨论文专家大学",
    )
    expert_b = _make_user(
        db_session,
        "cross_first_draft_expert_b",
        school=expert_school,
        real_name="首次草稿专家乙",
        organization="跨论文专家大学",
    )
    rubric, items = _make_rubric(db_session)
    item_id = items[0].id
    session_factory = sessionmaker(
        bind=_mysql_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )

    for round_no in range(1, 5):
        thesis_a = _make_thesis(
            db_session,
            school,
            college,
            uploader,
            f"FIRST-DRAFT-A-{round_no}",
            target=2,
        )
        thesis_b = _make_thesis(
            db_session,
            school,
            college,
            uploader,
            f"FIRST-DRAFT-B-{round_no}",
            target=2,
        )
        assignment_a = _make_assignment(db_session, thesis_a, expert_a, leader, rubric)
        assignment_b = _make_assignment(db_session, thesis_b, expert_b, leader, rubric)
        db_session.commit()
        assignment_a_id, assignment_b_id = assignment_a.id, assignment_b.id
        thesis_a_id, thesis_b_id = thesis_a.id, thesis_b.id
        expert_a_current = _current_user_for(expert_a)
        expert_b_current = _current_user_for(expert_b)
        barrier = threading.Barrier(2)

        def _save_draft(
            assignment_id: int,
            expert: CurrentUser,
            score: int,
            comment: str,
        ) -> dict | Exception:
            worker = session_factory()
            try:
                worker.execute(
                    select(ReviewAssignment.id).where(
                        ReviewAssignment.id == assignment_id
                    )
                )
                barrier.wait(timeout=20)
                return service.save_draft(
                    worker,
                    expert,
                    assignment_id,
                    ReviewDraftRequest(
                        comment=comment,
                        item_scores=[
                            ReviewItemScoreInput(
                                rubric_item_id=item_id,
                                score=Decimal(score),
                                remark="首存草稿",
                            )
                        ],
                    ),
                    {"path": f"/cross-first-draft/{round_no}"},
                )
            except Exception as exc:
                return exc
            finally:
                worker.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            future_a = executor.submit(
                _save_draft, assignment_a_id, expert_a_current, 11, "论文甲首次草稿"
            )
            future_b = executor.submit(
                _save_draft, assignment_b_id, expert_b_current, 22, "论文乙首次草稿"
            )
            results = [future_a.result(timeout=30), future_b.result(timeout=30)]
        failures = [item for item in results if isinstance(item, Exception)]
        assert failures == [], (round_no, failures)
        assert all(isinstance(item, dict) for item in results)
        db_session.rollback()
        db_session.expire_all()
        expectations = (
            (thesis_a_id, assignment_a_id, Decimal("11.00"), "论文甲首次草稿"),
            (thesis_b_id, assignment_b_id, Decimal("22.00"), "论文乙首次草稿"),
        )
        for thesis_id, assignment_id, score, comment in expectations:
            thesis = db_session.get(Thesis, thesis_id)
            assignment = db_session.get(ReviewAssignment, assignment_id)
            assert thesis is not None and thesis.status == "REVIEWING"
            assert assignment is not None and assignment.status == "draft"
            records = list(
                db_session.scalars(
                    select(ReviewRecord).where(
                        ReviewRecord.assignment_id == assignment_id
                    )
                )
            )
            assert len(records) == 1
            assert records[0].is_draft is True
            assert records[0].comment == comment
            scores = list(
                db_session.scalars(
                    select(ReviewItemScore).where(
                        ReviewItemScore.record_id == records[0].id
                    )
                )
            )
            assert len(scores) == 1 and scores[0].score == score
            assert len(
                list(
                    db_session.scalars(
                        select(AuditLog).where(
                            AuditLog.resource_type == "review_assignment",
                            AuditLog.resource_id == str(assignment_id),
                            AuditLog.action == "review_draft_save",
                        )
                    )
                )
            ) == 1
            assert db_session.scalar(
                select(Notification.id).where(
                    Notification.related_thesis_id == thesis_id
                )
            ) is None


def test_mysql8_cross_thesis_mixed_first_submit_and_first_draft_both_succeed(
    _mysql_engine: Engine | None,
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if _mysql_engine is None:
        pytest.skip("仅在 TEST_DATABASE_URL 指向 MySQL 8 测试库时执行真实并发事务")
    settings = get_settings()
    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "uploads"))
    school, college = _make_org(db_session, "SC-CROSS-MIX-WRITE")
    expert_school, _ = _make_org(db_session, "SC-CROSS-MIX-WRITE-EXP")
    uploader = _admin_uploader(db_session)
    leader = _make_user(
        db_session,
        "cross_mix_write_leader",
        role=UserRole.EXPERT_LEADER,
        real_name="混合写入组长",
        organization="外部评审组",
        is_external=True,
    )
    submit_expert = _make_user(
        db_session,
        "cross_mix_write_submit",
        school=expert_school,
        real_name="混合写入提交专家",
        organization="跨论文专家大学",
    )
    draft_expert = _make_user(
        db_session,
        "cross_mix_write_draft",
        school=expert_school,
        real_name="混合写入草稿专家",
        organization="跨论文专家大学",
    )
    rubric, items = _make_rubric(db_session)
    item_id = items[0].id
    session_factory = sessionmaker(
        bind=_mysql_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )

    for round_no in range(1, 5):
        submit_thesis = _make_thesis(
            db_session,
            school,
            college,
            uploader,
            f"MIX-WRITE-SUBMIT-{round_no}",
            target=1,
        )
        draft_thesis = _make_thesis(
            db_session,
            school,
            college,
            uploader,
            f"MIX-WRITE-DRAFT-{round_no}",
            target=2,
        )
        _add_file(
            db_session,
            submit_thesis,
            uploader,
            role="main_thesis",
            filename="mix-write-submit.pdf",
        )
        submit_assignment = _make_assignment(
            db_session, submit_thesis, submit_expert, leader, rubric
        )
        draft_assignment = _make_assignment(
            db_session, draft_thesis, draft_expert, leader, rubric
        )
        db_session.commit()
        submit_thesis_id = submit_thesis.id
        draft_thesis_id = draft_thesis.id
        submit_assignment_id = submit_assignment.id
        draft_assignment_id = draft_assignment.id
        submit_current = _current_user_for(submit_expert)
        draft_current = _current_user_for(draft_expert)
        barrier = threading.Barrier(2)

        def _submit() -> dict | Exception:
            worker = session_factory()
            try:
                worker.execute(
                    select(ReviewAssignment.id).where(
                        ReviewAssignment.id == submit_assignment_id
                    )
                )
                barrier.wait(timeout=20)
                return service.submit_review(
                    worker,
                    submit_current,
                    submit_assignment_id,
                    ReviewDraftRequest(
                        comment="论文结构完整且论证充分，研究方法规范，符合本科毕业论文质量要求。",
                        item_scores=[
                            ReviewItemScoreInput(
                                rubric_item_id=item_id,
                                score=Decimal("88"),
                                remark="",
                            )
                        ],
                    ),
                    {"path": f"/cross-mix-write-submit/{round_no}"},
                )
            except Exception as exc:
                return exc
            finally:
                worker.close()

        def _draft() -> dict | Exception:
            worker = session_factory()
            try:
                worker.execute(
                    select(ReviewAssignment.id).where(
                        ReviewAssignment.id == draft_assignment_id
                    )
                )
                barrier.wait(timeout=20)
                return service.save_draft(
                    worker,
                    draft_current,
                    draft_assignment_id,
                    ReviewDraftRequest(
                        comment="论文乙仍在阅读中的完整草稿",
                        item_scores=[
                            ReviewItemScoreInput(
                                rubric_item_id=item_id,
                                score=Decimal("33"),
                                remark="首次草稿",
                            )
                        ],
                    ),
                    {"path": f"/cross-mix-write-draft/{round_no}"},
                )
            except Exception as exc:
                return exc
            finally:
                worker.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            submit_future = executor.submit(_submit)
            draft_future = executor.submit(_draft)
            results = [
                submit_future.result(timeout=30),
                draft_future.result(timeout=30),
            ]
        failures = [item for item in results if isinstance(item, Exception)]
        assert failures == [], (round_no, failures)
        assert all(isinstance(item, dict) for item in results)
        db_session.rollback()
        db_session.expire_all()
        submitted_thesis = db_session.get(Thesis, submit_thesis_id)
        draft_thesis_row = db_session.get(Thesis, draft_thesis_id)
        submitted_assignment = db_session.get(
            ReviewAssignment, submit_assignment_id
        )
        draft_assignment_row = db_session.get(
            ReviewAssignment, draft_assignment_id
        )
        assert submitted_thesis is not None
        assert submitted_thesis.status == "REVIEWED_PENDING"
        assert submitted_thesis.avg_score == Decimal("88.00")
        assert submitted_thesis.final_grade == "B"
        assert draft_thesis_row is not None and draft_thesis_row.status == "REVIEWING"
        assert submitted_assignment is not None
        assert submitted_assignment.status == "submitted"
        assert draft_assignment_row is not None
        assert draft_assignment_row.status == "draft"
        submitted_record = db_session.scalar(
            select(ReviewRecord).where(
                ReviewRecord.assignment_id == submit_assignment_id
            )
        )
        draft_record = db_session.scalar(
            select(ReviewRecord).where(
                ReviewRecord.assignment_id == draft_assignment_id
            )
        )
        assert submitted_record is not None and submitted_record.is_draft is False
        assert draft_record is not None
        assert draft_record.is_draft is True
        assert draft_record.comment == "论文乙仍在阅读中的完整草稿"
        assert len(
            list(
                db_session.scalars(
                    select(Notification).where(
                        Notification.related_thesis_id == submit_thesis_id,
                        Notification.category == "review_completed",
                    )
                )
            )
        ) == 1
        assert db_session.scalar(
            select(Notification.id).where(
                Notification.related_thesis_id == draft_thesis_id
            )
        ) is None


def test_mysql8_same_task_concurrent_draft_and_submit_no_duplicate_record(
    _mysql_engine: Engine | None,
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if _mysql_engine is None:
        pytest.skip("仅在 TEST_DATABASE_URL 指向 MySQL 8 测试库时执行真实并发事务")
    settings = get_settings()
    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "uploads"))
    school, college = _make_org(db_session, "SC-SAME-TASK")
    expert_school, _ = _make_org(db_session, "SC-SAME-TASK-EXP")
    uploader = _admin_uploader(db_session)
    leader = _make_user(
        db_session,
        "same_task_leader",
        role=UserRole.EXPERT_LEADER,
        real_name="同任务并发组长",
        organization="外部评审组",
        is_external=True,
    )
    expert = _make_user(
        db_session,
        "same_task_expert",
        school=expert_school,
        real_name="同任务并发专家",
        organization="同任务专家大学",
    )
    rubric, items = _make_rubric(
        db_session,
        item_scores=[Decimal("60.00"), Decimal("40.00")],
    )
    item_ids = [item.id for item in items]
    thesis = _make_thesis(db_session, school, college, uploader, "SAME-TASK-1", target=2)
    _add_file(db_session, thesis, uploader, role="main_thesis", filename="same-task.pdf")
    assignment = _make_assignment(db_session, thesis, expert, leader, rubric)
    db_session.commit()
    assignment_id = assignment.id
    thesis_id = thesis.id
    expert_current = _current_user_for(expert)
    session_factory = sessionmaker(
        bind=_mysql_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )

    draft_barrier = threading.Barrier(2)

    def _save_draft(score: int, comment: str) -> dict | Exception:
        worker = session_factory()
        try:
            worker.execute(
                select(ReviewAssignment.id).where(
                    ReviewAssignment.id == assignment_id
                )
            )
            draft_barrier.wait(timeout=20)
            return service.save_draft(
                worker,
                expert_current,
                assignment_id,
                ReviewDraftRequest(
                    comment=comment,
                    item_scores=[
                        ReviewItemScoreInput(
                            rubric_item_id=item_ids[0],
                            score=Decimal(score),
                            remark="并发草稿",
                        )
                    ],
                ),
                {"path": "/same-task-draft"},
            )
        except Exception as exc:
            return exc
        finally:
            worker.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        draft_future_a = executor.submit(_save_draft, 10, "同任务并发草稿甲")
        draft_future_b = executor.submit(_save_draft, 20, "同任务并发草稿乙")
        draft_results = [
            draft_future_a.result(timeout=30),
            draft_future_b.result(timeout=30),
        ]
    assert all(isinstance(item, dict) for item in draft_results), draft_results
    db_session.rollback()
    db_session.expire_all()
    records_after_draft = list(
        db_session.scalars(
            select(ReviewRecord).where(ReviewRecord.assignment_id == assignment_id)
        )
    )
    assert len(records_after_draft) == 1
    assert records_after_draft[0].is_draft is True
    assert records_after_draft[0].comment in {
        "同任务并发草稿甲",
        "同任务并发草稿乙",
    }
    draft_scores = list(
        db_session.scalars(
            select(ReviewItemScore).where(
                ReviewItemScore.record_id == records_after_draft[0].id
            )
        )
    )
    assert len(draft_scores) == 1

    submit_barrier = threading.Barrier(2)

    def _submit(score_a: int, score_b: int) -> dict | Exception:
        worker = session_factory()
        try:
            worker.execute(
                select(ReviewAssignment.id).where(
                    ReviewAssignment.id == assignment_id
                )
            )
            submit_barrier.wait(timeout=20)
            return service.submit_review(
                worker,
                expert_current,
                assignment_id,
                ReviewDraftRequest(
                    comment="论文结构完整且论证充分，研究方法规范，符合本科毕业论文质量要求。",
                    item_scores=[
                        ReviewItemScoreInput(
                            rubric_item_id=item_ids[0],
                            score=Decimal(score_a),
                            remark="",
                        ),
                        ReviewItemScoreInput(
                            rubric_item_id=item_ids[1],
                            score=Decimal(score_b),
                            remark="",
                        ),
                    ],
                ),
                {"path": "/same-task-submit"},
            )
        except Exception as exc:
            return exc
        finally:
            worker.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        submit_future_a = executor.submit(_submit, 40, 30)
        submit_future_b = executor.submit(_submit, 45, 35)
        submit_results = [
            submit_future_a.result(timeout=30),
            submit_future_b.result(timeout=30),
        ]
    successes = [item for item in submit_results if isinstance(item, dict)]
    conflicts = [item for item in submit_results if isinstance(item, ConflictError)]
    assert len(successes) == 1, submit_results
    assert len(conflicts) == 1, submit_results
    assert conflicts[0].code == 40901
    db_session.rollback()
    db_session.expire_all()
    records_after_submit = list(
        db_session.scalars(
            select(ReviewRecord).where(ReviewRecord.assignment_id == assignment_id)
        )
    )
    assert len(records_after_submit) == 1
    assert records_after_submit[0].is_draft is False
    submit_scores = list(
        db_session.scalars(
            select(ReviewItemScore).where(
                ReviewItemScore.record_id == records_after_submit[0].id
            )
        )
    )
    assert len(submit_scores) == 2
    assert {row.rubric_item_id for row in submit_scores} == set(item_ids)
    refreshed_assignment = db_session.get(ReviewAssignment, assignment_id)
    assert refreshed_assignment is not None
    assert refreshed_assignment.status == "submitted"
    refreshed_thesis = db_session.get(Thesis, thesis_id)
    assert refreshed_thesis is not None and refreshed_thesis.status == "REVIEWING"
    submit_audits = list(
        db_session.scalars(
            select(AuditLog).where(
                AuditLog.resource_type == "review_assignment",
                AuditLog.resource_id == str(assignment_id),
                AuditLog.action == "review_submit",
            )
        )
    )
    assert len(submit_audits) == 1


def test_expert_and_leader_cross_role_endpoints_return_403(
    client: TestClient, db_session: Session
) -> None:
    school, college = _make_org(db_session, "SC-RBAC")
    expert = _make_user(
        db_session,
        "rbac_expert",
        school=school,
        real_name="权限专家",
        organization="权限机构",
    )
    leader = _make_user(
        db_session,
        "rbac_leader",
        role=UserRole.EXPERT_LEADER,
        real_name="权限组长",
        organization="权限机构",
        is_external=True,
    )
    db_session.commit()
    expert_headers = _headers(client, expert.username)
    leader_headers = _headers(client, leader.username)
    assert client.get("/api/v1/expert/leader/results", headers=expert_headers).json()["code"] == 40300
    assert client.get("/api/v1/expert/assignments", headers=leader_headers).json()["code"] == 40300
    assert client.get("/api/v1/expert/assignments").status_code == 401
    assert client.get("/api/v1/expert/leader/results").status_code == 401
    assert college.id != leader.id
