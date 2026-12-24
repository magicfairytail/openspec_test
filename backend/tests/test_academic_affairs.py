"""academic-affairs-management：教务处端 HTTP 契约、隔离、事务与闭环测试。"""

from __future__ import annotations

import io
import json
import threading
import zipfile
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.deps import build_current_user
from app.core.enums import (
    RecheckStatus,
    RectificationStatus,
    ReviewType,
    ThesisStatus,
    UserRole,
)
from app.core.exceptions import ConflictError
from app.core.security import decrypt_sensitive
from app.core.storage import LocalFileStorage, StoredFileMeta, create_thesis_file_record
from app.db.base import utcnow
from app.db.seed import DEFAULT_DEV_PASSWORD, seed_database
from app.models import (
    AuditLog,
    College,
    Notification,
    RecheckRequest,
    RectificationRecord,
    School,
    SchoolFeedback,
    SysUser,
    Thesis,
    ThesisFile,
)
from app.modules.academic_affairs import service
from app.modules.academic_affairs.schemas import (
    BatchApproveRequest,
    CollegeAccountCreate,
    CollegeUpdate,
    ReasonRequest,
    RectifyRequest,
    VerifyRequest,
)

PREFIX = "/api/v1/academic-affairs"


def _login(
    client: TestClient, account: str, password: str = DEFAULT_DEV_PASSWORD
) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"account": account, "password": password, "remember_me": False},
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['data']['access_token']}"}


def _user(db: Session, username: str) -> SysUser:
    user = db.scalar(select(SysUser).where(SysUser.username == username))
    assert user is not None
    return user


def _make_thesis(
    db: Session,
    school: School,
    college: College,
    uploader: SysUser,
    code: str,
    status: ThesisStatus | str = ThesisStatus.PENDING_SCHOOL,
    **extra,
) -> Thesis:
    value = status.value if isinstance(status, ThesisStatus) else status
    year = extra.pop("graduation_year", 2026)
    thesis = Thesis(
        thesis_code=code,
        school_id=school.id,
        college_id=college.id,
        uploader_user_id=uploader.id,
        title=f"论文-{code}",
        student_name="张同学",
        student_no=f"S{code}",
        status=value,
        graduation_year=year,
        discipline_category="计算机科学与技术",
        **extra,
    )
    db.add(thesis)
    db.commit()
    return thesis


def _feedback(
    db: Session,
    thesis: Thesis,
    leader_id: int,
    round_no: int = 1,
    *,
    status_snapshot: str = "PASSED",
    opinions: str | None = None,
) -> SchoolFeedback:
    item = SchoolFeedback(
        thesis_id=thesis.id,
        leader_user_id=leader_id,
        round_no=round_no,
        summary_comment=f"第{round_no}轮评议总结",
        avg_score_snapshot=Decimal("88.50"),
        grade_snapshot="B",
        status_snapshot=status_snapshot,
        expert_opinions_snapshot_json=opinions,
        pushed_at=utcnow(),
    )
    db.add(item)
    db.commit()
    return item


def _attach_submission_anchors(
    db: Session, thesis: Thesis, uploader: SysUser
) -> tuple[ThesisFile, ThesisFile]:
    """模拟学院已送审：两文件已落库，且论文锚定本次送审的版本。"""

    def meta(role: str, name: str) -> StoredFileMeta:
        return StoredFileMeta(
            object_key=f"test/{thesis.thesis_code}/{role}.pdf",
            original_name=name,
            mime_type="application/pdf",
            file_size=5,
            sha256="0" * 64,
        )

    main = create_thesis_file_record(
        db,
        thesis=thesis,
        file_role="main_thesis",
        meta=meta("main_thesis", "送审论文.pdf"),
        uploaded_by=uploader.id,
    )
    report = create_thesis_file_record(
        db,
        thesis=thesis,
        file_role="plagiarism_report",
        meta=meta("plagiarism_report", "送审查重报告.pdf"),
        uploaded_by=uploader.id,
    )
    thesis.last_submitted_main_file_id = main.id
    thesis.last_submitted_plagiarism_file_id = report.id
    db.commit()
    return main, report


def test_school_profile_college_and_account_lifecycle(
    client: TestClient, db_session: Session
) -> None:
    seed_database(db_session)
    jwc = _login(client, "jwc_scu")
    _user(db_session, "cs_scu")

    assert client.get(f"{PREFIX}/school-profile").status_code == 401
    assert (
        client.get(
            f"{PREFIX}/school-profile", headers=_login(client, "cs_scu")
        ).status_code
        == 403
    )

    profile = client.get(f"{PREFIX}/school-profile", headers=jwc).json()["data"]
    assert profile["school_code"] == "SC10610"
    updated = client.put(
        f"{PREFIX}/school-profile",
        headers=jwc,
        json={
            "school_name": "四川示例大学（已更新）",
            "city_code": "510100",
            "city_address": "成都市武侯区",
            "student_count": 39000,
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["data"]["student_count"] == 39000

    created = client.post(
        f"{PREFIX}/colleges",
        headers=jwc,
        json={
            "college_code": "SE01",
            "college_name": "软件学院",
            "contact_name": "李老师",
            "contact_phone": "028-88886666",
        },
    )
    assert created.status_code == 200, created.text
    college = created.json()["data"]
    assert college["status"] == 1
    dup = client.post(
        f"{PREFIX}/colleges",
        headers=jwc,
        json={"college_code": "SE01", "college_name": "重复学院"},
    )
    assert dup.status_code == 409
    assert dup.json()["code"] == 40900
    renamed = client.put(
        f"{PREFIX}/colleges/{college['id']}",
        headers=jwc,
        json={"college_name": "软件与人工智能学院"},
    )
    assert renamed.json()["data"]["college_name"] == "软件与人工智能学院"
    assert (
        client.put(
            f"{PREFIX}/colleges/{college['id']}", headers=jwc, json={"status": True}
        ).status_code
        == 422
    )

    account_resp = client.post(
        f"{PREFIX}/college-accounts",
        headers=jwc,
        json={
            "username": "se_admin",
            "real_name": "王秘书",
            "college_id": college["id"],
            "phone": "13900001234",
            "email": "se.admin@scu.example.cn",
        },
    )
    assert account_resp.status_code == 200, account_resp.text
    account = account_resp.json()["data"]
    assert account["temp_password"]
    assert account["must_change_password"] is True
    assert account["initial_password_expires_at"]
    assert account["phone_masked"] == "139****1234"
    assert account["college_name"] == "软件与人工智能学院"
    row = _user(db_session, "se_admin")
    assert row.phone_enc and "13900001234" not in row.phone_enc
    assert decrypt_sensitive(row.phone_enc) == "13900001234"
    assert row.email_enc and "se.admin@scu.example.cn" not in row.email_enc
    assert row.password_hash != account["temp_password"]
    assert row.token_version == 0

    first_login = client.post(
        "/api/v1/auth/login",
        json={
            "account": "se_admin",
            "password": account["temp_password"],
            "remember_me": False,
        },
    )
    assert first_login.status_code == 200, first_login.text
    assert first_login.json()["data"]["user"]["must_change_password"] is True
    first_token = first_login.json()["data"]["access_token"]
    listed = client.get(
        f"{PREFIX}/college-accounts",
        headers=jwc,
        params={"college_id": college["id"], "keyword": "王秘书"},
    )
    assert listed.status_code == 200
    assert listed.json()["data"]["total"] == 1
    assert "password_hash" not in listed.json()["data"]["items"][0]

    reset = client.post(
        f"{PREFIX}/college-accounts/{row.id}/reset-password", headers=jwc
    )
    assert reset.status_code == 200, reset.text
    reset_data = reset.json()["data"]
    assert (
        reset_data["reset"] is True
        and reset_data["temp_password"] != account["temp_password"]
    )
    assert reset_data["token_version"] == 1
    db_session.expire_all()
    assert (
        client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {first_token}"}
        ).status_code
        == 401
    )
    assert (
        client.post(
            f"{PREFIX}/college-accounts/{row.id}/reset-password",
            headers=_login(client, "cs_scu"),
        ).status_code
        == 403
    )

    forced = client.post(
        f"{PREFIX}/college-accounts/{row.id}/force-logout", headers=jwc
    )
    assert forced.status_code == 200
    assert forced.json()["data"]["token_version"] == 2
    relogin = client.post(
        "/api/v1/auth/login",
        json={
            "account": "se_admin",
            "password": reset_data["temp_password"],
            "remember_me": False,
        },
    )
    assert relogin.status_code == 200, relogin.text
    pre_disable_headers = {
        "Authorization": f"Bearer {relogin.json()['data']['access_token']}"
    }
    assert client.get("/api/v1/auth/me", headers=pre_disable_headers).status_code == 200
    updated_account = client.put(
        f"{PREFIX}/college-accounts/{row.id}", headers=jwc, json={"status": 0}
    )
    assert updated_account.status_code == 200
    assert updated_account.json()["data"]["status"] == 0
    db_session.expire_all()
    assert db_session.get(SysUser, row.id).token_version == 3
    disabled_me = client.get("/api/v1/auth/me", headers=pre_disable_headers)
    assert disabled_me.status_code == 403
    assert disabled_me.json()["code"] == 40300
    disabled_college = client.put(
        f"{PREFIX}/colleges/{college['id']}", headers=jwc, json={"status": 0}
    )
    assert disabled_college.status_code == 200
    db_session.expire_all()
    assert db_session.get(SysUser, row.id).token_version == 3
    disabled_college_me = client.get("/api/v1/auth/me", headers=pre_disable_headers)
    assert disabled_college_me.status_code == 403
    assert disabled_college_me.json()["code"] == 40300
    # 停用学院下不能恢复账号；学院重新启用后账号仍需显式恢复。
    assert (
        client.put(
            f"{PREFIX}/college-accounts/{row.id}", headers=jwc, json={"status": 1}
        ).status_code
        == 409
    )
    assert (
        client.put(
            f"{PREFIX}/colleges/{college['id']}", headers=jwc, json={"status": 1}
        ).status_code
        == 200
    )
    db_session.expire_all()
    still_disabled = db_session.get(SysUser, row.id)
    assert still_disabled.status == 0 and still_disabled.token_version == 3
    college_reenabled_me = client.get("/api/v1/auth/me", headers=pre_disable_headers)
    assert college_reenabled_me.status_code == 403
    assert college_reenabled_me.json()["code"] == 40300
    assert (
        client.put(
            f"{PREFIX}/college-accounts/{row.id}", headers=jwc, json={"status": 1}
        ).status_code
        == 200
    )
    db_session.expire_all()
    restored = db_session.get(SysUser, row.id)
    assert restored.status == 1 and restored.token_version == 3
    account_reenabled_me = client.get("/api/v1/auth/me", headers=pre_disable_headers)
    assert account_reenabled_me.status_code == 401
    assert account_reenabled_me.json()["code"] == 40100


def test_audit_queue_batch_approve_and_return_atomicity(
    client: TestClient, db_session: Session
) -> None:
    seed_database(db_session)
    cs = _user(db_session, "cs_scu")
    jwc = _login(client, "jwc_scu")
    school = db_session.get(School, cs.school_id)
    college = db_session.get(College, cs.college_id)
    assert school is not None and college is not None
    ee = db_session.scalar(
        select(College).where(
            College.school_id == school.id, College.college_code == "EE01"
        )
    )
    other_school = db_session.scalar(
        select(School).where(School.school_code == "SC10616")
    )
    other_staff = _user(db_session, "jwc_new")
    other_college = College(
        school_id=other_school.id, college_code="OT01", college_name="外校学院"
    )
    db_session.add(other_college)
    db_session.commit()

    a = _make_thesis(db_session, school, college, cs, "AA-1", submission_version=3)
    b = _make_thesis(db_session, school, ee, cs, "BB-2", submission_version=4)
    c = _make_thesis(db_session, school, college, cs, "CC-3", submission_version=2)
    foreign = _make_thesis(
        db_session,
        other_school,
        other_college,
        other_staff,
        "DD-4",
        submission_version=1,
    )
    draft = _make_thesis(
        db_session,
        school,
        college,
        cs,
        "EE-5",
        ThesisStatus.DRAFT,
        submission_version=1,
    )
    _attach_submission_anchors(db_session, a, cs)
    _attach_submission_anchors(db_session, b, cs)

    queue = client.get(
        f"{PREFIX}/theses/audit-queue", headers=jwc, params={"page_size": 100}
    )
    assert queue.status_code == 200, queue.text
    ids = [item["thesis_id"] for item in queue.json()["data"]["items"]]
    assert ids == sorted([a.id, b.id, c.id])
    assert foreign.id not in ids and draft.id not in ids
    assert (
        client.get(
            f"{PREFIX}/theses/audit-queue", headers=jwc, params={"college_id": ee.id}
        ).json()["data"]["total"]
        == 1
    )
    assert (
        client.get(
            f"{PREFIX}/theses/audit-queue", headers=jwc, params={"keyword": "BB-2"}
        ).json()["data"]["total"]
        == 1
    )

    bad_flag = client.post(
        f"{PREFIX}/theses/batch-approve",
        headers=jwc,
        json={
            "items": [{"thesis_id": a.id, "expected_submission_version": 3}],
            "anonymity_verified": False,
        },
    )
    assert bad_flag.status_code == 422
    stale = client.post(
        f"{PREFIX}/theses/batch-approve",
        headers=jwc,
        json={
            "items": [
                {"thesis_id": a.id, "expected_submission_version": 3},
                {"thesis_id": b.id, "expected_submission_version": 99},
            ],
            "anonymity_verified": True,
        },
    )
    assert stale.status_code == 409 and stale.json()["code"] == 40901
    db_session.expire_all()
    assert db_session.get(Thesis, a.id).status == "PENDING_SCHOOL"
    approved = client.post(
        f"{PREFIX}/theses/batch-approve",
        headers=jwc,
        json={
            "items": [
                {"thesis_id": b.id, "expected_submission_version": 4},
                {"thesis_id": a.id, "expected_submission_version": 3},
            ],
            "anonymity_verified": True,
        },
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["data"] == {"approved_count": 2, "thesis_ids": [b.id, a.id]}
    db_session.expire_all()
    assert (
        db_session.get(Thesis, a.id).status == "SUBMITTED"
        and db_session.get(Thesis, a.id).submitted_at is not None
    )
    assert db_session.get(Thesis, b.id).status == "SUBMITTED"
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.category == "school_approval")
        )
        >= 1
    )

    returned = client.post(
        f"{PREFIX}/theses/{c.id}/return", headers=jwc, json={"reason": "匿名信息需处理"}
    )
    assert returned.status_code == 200, returned.text
    assert returned.json()["data"]["status"] == "RETURNED"
    db_session.expire_all()
    assert db_session.get(Thesis, c.id).school_review_comment == "匿名信息需处理"
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(Notification)
            .where(
                Notification.recipient_user_id == cs.id,
                Notification.category == "school_return",
            )
        )
        == 1
    )
    assert (
        client.post(
            f"{PREFIX}/theses/{foreign.id}/return", headers=jwc, json={"reason": "x"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"{PREFIX}/theses/{foreign.id}/return", headers=jwc, json={"reason": ""}
        ).status_code
        == 422
    )


def test_preview_and_bundle_stream_real_local_files(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    seed_database(db_session)
    cs = _user(db_session, "cs_scu")
    jwc = _login(client, "jwc_scu")
    school = db_session.get(School, cs.school_id)
    college = db_session.get(College, cs.college_id)
    thesis = _make_thesis(
        db_session,
        school,
        college,
        cs,
        "FILES-1",
        ThesisStatus.PENDING_SCHOOL,
        submission_version=2,
    )
    storage = LocalFileStorage(
        root_dir=tmp_path / "uploads", max_size_bytes=10 * 1024 * 1024
    )
    monkeypatch.setattr(service, "get_storage", lambda: storage)
    from pypdf import PdfWriter

    buffer = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.write(buffer)
    pdf = buffer.getvalue()
    main_meta = storage.save("毕业论文正文.pdf", pdf, file_role="main_thesis")
    report_meta = storage.save("查重报告.pdf", pdf, file_role="plagiarism_report")
    note_meta = storage.save("匿名说明.pdf", pdf, file_role="attachment")
    create_thesis_file_record(
        db_session,
        thesis=thesis,
        file_role="main_thesis",
        meta=main_meta,
        uploaded_by=cs.id,
    )
    create_thesis_file_record(
        db_session,
        thesis=thesis,
        file_role="plagiarism_report",
        meta=report_meta,
        uploaded_by=cs.id,
    )
    create_thesis_file_record(
        db_session,
        thesis=thesis,
        file_role="attachment",
        meta=note_meta,
        uploaded_by=cs.id,
    )
    db_session.flush()
    anchored = db_session.scalars(
        select(ThesisFile)
        .where(ThesisFile.thesis_id == thesis.id)
        .order_by(ThesisFile.id)
    ).all()
    thesis.last_submitted_main_file_id = anchored[0].id
    thesis.last_submitted_plagiarism_file_id = anchored[1].id
    db_session.commit()

    preview = client.get(
        f"{PREFIX}/theses/{thesis.id}/preview-pdf",
        headers=jwc,
        params={"file_role": "main_thesis"},
    )
    assert preview.status_code == 200, preview.text
    assert preview.headers["content-type"].startswith("application/pdf")
    assert preview.headers["content-disposition"].startswith(
        "inline; filename*=UTF-8''"
    )
    assert preview.content.startswith(b"%PDF-")
    assert len(preview.content) > 100
    assert (
        client.get(
            f"{PREFIX}/theses/{thesis.id}/preview-pdf",
            headers=jwc,
            params={"file_role": "attachment"},
        ).status_code
        == 422
    )
    assert (
        client.get(f"{PREFIX}/theses/{thesis.id}/preview-pdf", headers=jwc).status_code
        == 200
    )

    bundle = client.get(f"{PREFIX}/theses/{thesis.id}/download-bundle", headers=jwc)
    assert bundle.status_code == 200, bundle.text
    assert bundle.headers["content-type"].startswith("application/zip")
    assert bundle.headers["content-disposition"].startswith(
        "attachment; filename*=UTF-8''"
    )
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as zf:
        assert len(zf.namelist()) == 3
        assert "毕业论文正文.pdf" in zf.namelist()
        assert zf.read("毕业论文正文.pdf") == preview.content
    assert (
        client.get(
            f"{PREFIX}/theses/{thesis.id}/download-bundle",
            headers=_login(client, "cs_scu"),
        ).status_code
        == 403
    )
    empty = _make_thesis(
        db_session, school, college, cs, "FILES-2", ThesisStatus.PENDING_SCHOOL
    )
    assert (
        client.get(
            f"{PREFIX}/theses/{empty.id}/download-bundle", headers=jwc
        ).status_code
        == 404
    )
    assert (
        client.get(f"{PREFIX}/theses/999999/preview-pdf", headers=jwc).status_code
        == 404
    )


def test_results_summary_snapshot_detail_and_pdf_export(
    client: TestClient, db_session: Session
) -> None:
    seed_database(db_session)
    cs = _user(db_session, "cs_scu")
    leader = _user(db_session, "leader_01")
    jwc = _login(client, "jwc_scu")
    school = db_session.get(School, cs.school_id)
    college = db_session.get(College, cs.college_id)
    rows: dict[str, Thesis] = {}
    rows["draft"] = _make_thesis(
        db_session, school, college, cs, "R-01", ThesisStatus.DRAFT
    )
    rows["pending"] = _make_thesis(
        db_session, school, college, cs, "R-02", ThesisStatus.PENDING_SCHOOL
    )
    rows["submitted"] = _make_thesis(
        db_session, school, college, cs, "R-03", ThesisStatus.SUBMITTED
    )
    rows["not_sampled"] = _make_thesis(
        db_session,
        school,
        college,
        cs,
        "R-04",
        ThesisStatus.NOT_SAMPLED,
        graduation_year=2025,
    )
    rows["sampled"] = _make_thesis(
        db_session, school, college, cs, "R-05", ThesisStatus.SAMPLED
    )
    rows["reviewing"] = _make_thesis(
        db_session, school, college, cs, "R-06", ThesisStatus.REVIEWING
    )
    rows["failed"] = _make_thesis(
        db_session, school, college, cs, "R-07", ThesisStatus.FAILED
    )
    rows["passed"] = _make_thesis(
        db_session, school, college, cs, "R-08", ThesisStatus.PASSED
    )
    rows["rechecking"] = _make_thesis(
        db_session,
        school,
        college,
        cs,
        "R-09",
        ThesisStatus.SAMPLED,
        review_type=ReviewType.RECHECK.value,
    )
    rows["latest"] = _make_thesis(
        db_session, school, college, cs, "R-10", ThesisStatus.FAILED
    )

    _feedback(
        db_session,
        rows["failed"],
        leader.id,
        opinions=json.dumps(
            [
                {
                    "expert_alias": "专家A",
                    "total_score": 88.5,
                    "grade": "B",
                    "grade_label": "良好",
                    "is_passed": True,
                    "veto_triggered": False,
                    "veto_reason": None,
                    "comment": "结构清晰",
                    "real_name": "王教授",
                    "phone": "13800000004",
                }
            ],
            ensure_ascii=False,
        ),
    )
    _feedback(
        db_session, rows["latest"], leader.id, round_no=1, status_snapshot="FAILED"
    )
    _feedback(
        db_session,
        rows["latest"],
        leader.id,
        round_no=2,
        status_snapshot="PASSED",
        opinions="{malformed",
    )

    summary = client.get(
        f"{PREFIX}/results/summary", headers=jwc, params={"graduation_year": 2026}
    )
    assert summary.status_code == 200, summary.text
    assert summary.json()["data"] == {
        "draft_total": 1,
        "submitted_to_school_total": 8,
        "submitted_to_institute_total": 7,
        "sampled_total": 6,
        "not_sampled_total": 0,
        "reviewed_total": 2,
        "rechecking_total": 1,
    }
    only_2025 = client.get(
        f"{PREFIX}/results/summary", headers=jwc, params={"graduation_year": 2025}
    )
    assert only_2025.json()["data"] == {
        "draft_total": 0,
        "submitted_to_school_total": 1,
        "submitted_to_institute_total": 1,
        "sampled_total": 0,
        "not_sampled_total": 1,
        "reviewed_total": 0,
        "rechecking_total": 0,
    }
    listing = client.get(f"{PREFIX}/results", headers=jwc, params={"page_size": 100})
    assert listing.status_code == 200, listing.text
    assert listing.json()["data"]["total"] == 10
    by_id = {item["thesis_id"]: item for item in listing.json()["data"]["items"]}
    assert by_id[rows["latest"].id]["latest_feedback"]["round_no"] == 2
    assert by_id[rows["latest"].id]["latest_feedback"]["is_passed"] is True
    assert by_id[rows["draft"].id]["latest_feedback"] is None
    failed_list = client.get(
        f"{PREFIX}/results", headers=jwc, params={"status": "FAILED"}
    )
    assert failed_list.json()["data"]["total"] == 2

    detail = client.get(f"{PREFIX}/results/{rows['failed'].id}", headers=jwc)
    assert detail.status_code == 200, detail.text
    feedback = detail.json()["data"]["latest_feedback"]
    assert feedback["round_no"] == 1
    assert feedback["is_passed"] is True
    assert feedback["grade_label"]
    opinion = feedback["expert_opinions"][0]
    assert opinion["expert_alias"] == "专家A"
    assert "real_name" not in opinion and "phone" not in opinion
    bad_detail = client.get(
        f"{PREFIX}/results/{rows['latest'].id}", headers=jwc
    ).json()["data"]
    assert [x["round_no"] for x in bad_detail["published_feedback_history"]] == [1, 2]
    assert bad_detail["latest_feedback"]["round_no"] == 2
    assert bad_detail["latest_feedback"]["expert_opinions"] == []

    pdf = client.get(f"{PREFIX}/results/{rows['latest'].id}/export-pdf", headers=jwc)
    assert pdf.status_code == 200, pdf.text
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert pdf.headers["content-disposition"].startswith(
        "attachment; filename*=UTF-8''"
    )
    assert pdf.content.startswith(b"%PDF-")
    assert len(pdf.content) > 1000
    no_feedback = client.get(
        f"{PREFIX}/results/{rows['sampled'].id}/export-pdf", headers=jwc
    )
    assert no_feedback.status_code == 409 and no_feedback.json()["code"] == 40901
    assert (
        client.get(
            f"{PREFIX}/results/{rows['latest'].id}", headers=_login(client, "cs_scu")
        ).status_code
        == 403
    )
    assert client.get(f"{PREFIX}/results/999999", headers=jwc).status_code == 404


def test_recheck_and_rectification_verify_lifecycle(
    client: TestClient, db_session: Session
) -> None:
    seed_database(db_session)
    cs = _user(db_session, "cs_scu")
    admin = _user(db_session, "admin")
    jwc_user = _user(db_session, "jwc_scu")
    jwc = _login(client, "jwc_scu")
    school = db_session.get(School, cs.school_id)
    college = db_session.get(College, cs.college_id)
    failed = _make_thesis(
        db_session, school, college, cs, "ACT-01", ThesisStatus.FAILED
    )
    passed = _make_thesis(
        db_session, school, college, cs, "ACT-02", ThesisStatus.PASSED
    )
    other_school = db_session.scalar(
        select(School).where(School.school_code == "SC10616")
    )
    other_user = _user(db_session, "jwc_new")
    other_college = College(
        school_id=other_school.id, college_code="OT02", college_name="外校学院二"
    )
    db_session.add(other_college)
    db_session.commit()

    recheck = client.post(
        f"{PREFIX}/theses/{failed.id}/recheck",
        headers=jwc,
        json={"reason": "评分与事实不符，申请复审"},
    )
    assert recheck.status_code == 200, recheck.text
    data = recheck.json()["data"]
    assert data["thesis_status"] == "RECHECK_APPLIED"
    record = db_session.get(RecheckRequest, data["recheck_id"])
    assert (
        record.status == RecheckStatus.PENDING.value
        and record.applicant_user_id == jwc_user.id
    )
    db_session.expire_all()
    after = db_session.get(Thesis, failed.id)
    assert after.status == "RECHECK_APPLIED" and after.recheck_count == 1
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(Notification)
            .where(
                Notification.recipient_user_id == admin.id,
                Notification.category == "recheck_applied",
            )
        )
        >= 1
    )
    again = client.post(
        f"{PREFIX}/theses/{failed.id}/recheck", headers=jwc, json={"reason": "重复申请"}
    )
    assert again.status_code == 409 and again.json()["code"] == 40901
    assert (
        client.post(
            f"{PREFIX}/theses/{passed.id}/recheck",
            headers=jwc,
            json={"reason": "不通过资格"},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"{PREFIX}/theses/{failed.id}/recheck", headers=jwc, json={"reason": ""}
        ).status_code
        == 422
    )

    rectify = client.post(
        f"{PREFIX}/theses/{passed.id}/rectify",
        headers=jwc,
        json={"issue_note": "请补充整改材料"},
    )
    assert rectify.status_code == 409
    rectify = client.post(
        f"{PREFIX}/theses/{failed.id}/rectify",
        headers=jwc,
        json={"issue_note": "请补充整改材料"},
    )
    assert rectify.status_code == 409  # 已申请复审，不是 FAILED
    another = _make_thesis(
        db_session, school, college, cs, "ACT-03", ThesisStatus.FAILED
    )
    created = client.post(
        f"{PREFIX}/theses/{another.id}/rectify",
        headers=jwc,
        json={"issue_note": "请补充整改材料"},
    )
    assert created.status_code == 200, created.text
    rid = created.json()["data"]["rectification_id"]
    record2 = db_session.get(RectificationRecord, rid)
    assert (
        record2.status == RectificationStatus.PENDING.value
        and record2.submit_version == 0
        and record2.issued_by == jwc_user.id
    )
    assert db_session.get(Thesis, another.id).status == "RECTIFYING"
    early = client.post(
        f"{PREFIX}/rectifications/{rid}/verify",
        headers=jwc,
        json={
            "decision": "approved",
            "expected_submit_version": 1,
            "verify_comment": "通过",
        },
    )
    assert early.status_code == 409 and early.json()["code"] == 40901

    # 模拟学院端提交整改（学院端实现独立开发，本测试只构造其持久化结果）。
    record2.status = "submitted"
    record2.response_note = "已修改并重新上传"
    record2.submitted_by = cs.id
    record2.submitted_at = utcnow()
    record2.submit_version = 1
    db_session.get(Thesis, another.id).status = "RECTIFIED"
    db_session.commit()
    listed = client.get(
        f"{PREFIX}/rectifications",
        headers=jwc,
        params={"status": "submitted", "college_id": college.id},
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["data"]["total"] == 1
    assert listed.json()["data"]["items"][0]["rectification_id"] == rid
    stale = client.post(
        f"{PREFIX}/rectifications/{rid}/verify",
        headers=jwc,
        json={
            "decision": "approved",
            "expected_submit_version": 2,
            "verify_comment": "通过",
        },
    )
    assert stale.status_code == 409 and stale.json()["code"] == 40901
    returned = client.post(
        f"{PREFIX}/rectifications/{rid}/verify",
        headers=jwc,
        json={
            "decision": "returned",
            "expected_submit_version": 1,
            "verify_comment": "附件仍不完整",
        },
    )
    assert returned.status_code == 200, returned.text
    assert returned.json()["data"] == {
        "rectification_id": rid,
        "status": "pending",
        "thesis_status": "RECTIFYING",
        "submit_version": 1,
    }
    db_session.expire_all()
    row = db_session.get(RectificationRecord, rid)
    assert (
        row.status == "pending"
        and row.submit_version == 1
        and row.closed_by is None
        and row.closed_at is None
    )
    assert (
        row.verify_comment == "附件仍不完整"
        and db_session.get(Thesis, another.id).status == "RECTIFYING"
    )
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(Notification)
            .where(
                Notification.recipient_user_id == cs.id,
                Notification.category == "rectification_returned",
            )
        )
        == 1
    )

    row = db_session.get(RectificationRecord, rid)
    row.status = "submitted"
    row.response_note = "已补齐"
    row.submitted_at = utcnow()
    row.submit_version = 2
    db_session.get(Thesis, another.id).status = "RECTIFIED"
    db_session.commit()
    approved = client.post(
        f"{PREFIX}/rectifications/{rid}/verify",
        headers=jwc,
        json={
            "decision": "approved",
            "expected_submit_version": 2,
            "verify_comment": "验收通过",
        },
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["data"] == {
        "rectification_id": rid,
        "status": "closed",
        "thesis_status": "RECTIFIED_CLOSED",
        "submit_version": 2,
    }
    db_session.expire_all()
    row = db_session.get(RectificationRecord, rid)
    assert (
        row.status == "closed"
        and row.closed_by == jwc_user.id
        and row.closed_at is not None
    )
    assert row.verify_comment == "验收通过"
    assert db_session.get(Thesis, another.id).status == "RECTIFIED_CLOSED"
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(Notification)
            .where(
                Notification.recipient_user_id == cs.id,
                Notification.category == "rectification_closed",
            )
        )
        == 1
    )
    assert (
        client.post(
            f"{PREFIX}/rectifications/{rid}/verify",
            headers=jwc,
            json={
                "decision": "approved",
                "expected_submit_version": 2,
                "verify_comment": "重复验收",
            },
        ).status_code
        == 409
    )

    foreign = _make_thesis(
        db_session,
        other_school,
        other_college,
        other_user,
        "ACT-04",
        ThesisStatus.FAILED,
    )
    assert (
        client.post(
            f"{PREFIX}/theses/{foreign.id}/recheck",
            headers=jwc,
            json={"reason": "越权"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"{PREFIX}/theses/{foreign.id}/rectify",
            headers=jwc,
            json={"issue_note": "越权"},
        ).status_code
        == 403
    )


def test_preview_and_bundle_follow_anchors_and_rectification_version(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """送审锚点优先于未送审新稿；整改预览只认后端已验收提交的版本。"""
    seed_database(db_session)
    cs = _user(db_session, "cs_scu")
    jwc = _login(client, "jwc_scu")
    school = db_session.get(School, cs.school_id)
    college = db_session.get(College, cs.college_id)
    thesis = _make_thesis(
        db_session,
        school,
        college,
        cs,
        "ANCHOR-1",
        ThesisStatus.PENDING_SCHOOL,
        submission_version=2,
    )
    storage = LocalFileStorage(
        root_dir=tmp_path / "uploads", max_size_bytes=10 * 1024 * 1024
    )
    monkeypatch.setattr(service, "get_storage", lambda: storage)
    from pypdf import PdfWriter

    def pdf_bytes(n: int) -> bytes:
        writer = PdfWriter()
        writer.add_blank_page(width=200 + 10 * n, height=200 + 10 * n)
        writer.add_metadata({"/Title": f"marker-{n}"})
        out = io.BytesIO()
        writer.write(out)
        return out.getvalue()

    def stored_content(file: ThesisFile) -> bytes:
        with storage.open_stream(file.object_key) as stream:
            return stream.read()

    p1, p2, p3, p4 = (pdf_bytes(n) for n in range(1, 5))
    main1 = create_thesis_file_record(
        db_session,
        thesis=thesis,
        file_role="main_thesis",
        meta=storage.save("送审主稿.pdf", p1, file_role="main_thesis"),
        uploaded_by=cs.id,
    )
    report1 = create_thesis_file_record(
        db_session,
        thesis=thesis,
        file_role="plagiarism_report",
        meta=storage.save("送查重报告.pdf", p2, file_role="plagiarism_report"),
        uploaded_by=cs.id,
    )
    for name in ("附件一.pdf", "附件二.pdf"):
        create_thesis_file_record(
            db_session,
            thesis=thesis,
            file_role="attachment",
            meta=storage.save(name, p1, file_role="attachment"),
            uploaded_by=cs.id,
        )
    thesis.last_submitted_main_file_id = main1.id
    thesis.last_submitted_plagiarism_file_id = report1.id
    db_session.commit()

    # 真实上传 v2 会撤销 v1 的 current；此时锚点陈旧，既不能取新稿也不能取旧稿。
    main_v2 = create_thesis_file_record(
        db_session,
        thesis=thesis,
        file_role="main_thesis",
        meta=storage.save("退稿后未送审新主稿.pdf", p2, file_role="main_thesis"),
        uploaded_by=cs.id,
    )
    create_thesis_file_record(
        db_session,
        thesis=thesis,
        file_role="plagiarism_report",
        meta=storage.save(
            "退稿后未送审查重报告.pdf", p1, file_role="plagiarism_report"
        ),
        uploaded_by=cs.id,
    )
    db_session.commit()
    stored_p1, stored_p2 = stored_content(main1), stored_content(main_v2)
    assert stored_p1 != stored_p2
    stale = client.get(
        f"{PREFIX}/theses/{thesis.id}/preview-pdf",
        headers=jwc,
        params={"file_role": "main_thesis"},
    )
    assert stale.status_code == 404 and stale.json()["code"] == 40400

    # 即使存在角色相同、is_current=True 的未送审新稿，也只投影锚点且仍要 current。
    db_session.get(ThesisFile, main1.id).is_current = True
    db_session.get(ThesisFile, report1.id).is_current = True
    db_session.commit()
    main_preview = client.get(
        f"{PREFIX}/theses/{thesis.id}/preview-pdf",
        headers=jwc,
        params={"file_role": "main_thesis"},
    )
    assert main_preview.status_code == 200, main_preview.text
    assert main_preview.headers["content-type"].startswith("application/pdf")
    assert main_preview.content == stored_p1 and main_preview.content != stored_p2
    report_preview = client.get(
        f"{PREFIX}/theses/{thesis.id}/preview-pdf",
        headers=jwc,
        params={"file_role": "plagiarism_report"},
    )
    assert report_preview.status_code == 200, report_preview.text
    assert report_preview.content == p2 and report_preview.content != p1

    bundle = client.get(f"{PREFIX}/theses/{thesis.id}/download-bundle", headers=jwc)
    assert bundle.status_code == 200, bundle.text
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as zf:
        assert set(zf.namelist()) == {
            "送审主稿.pdf",
            "送查重报告.pdf",
            "附件一.pdf",
            "附件二.pdf",
        }
        assert zf.read("送审主稿.pdf") == stored_p1 and zf.read("送查重报告.pdf") == p2
        assert all("新" not in name and "整改" not in name for name in zf.namelist())

    anchored_report = db_session.get(ThesisFile, report1.id)
    anchored_report.original_name = "伪造扩展名.txt"
    db_session.commit()
    non_pdf = client.get(
        f"{PREFIX}/theses/{thesis.id}/preview-pdf",
        headers=jwc,
        params={"file_role": "plagiarism_report"},
    )
    assert non_pdf.status_code == 404 and non_pdf.json()["code"] == 40400
    anchored_report.original_name = "送查重报告.pdf"
    db_session.commit()

    # 模拟存储对象丢失（数据库仍有文件记录，但 object_key 已无对应对象）。
    anchored_main = db_session.get(ThesisFile, main1.id)
    anchored_main.object_key = "missing/object-not-found.pdf"
    db_session.commit()
    for path in (
        f"{PREFIX}/theses/{thesis.id}/preview-pdf?file_role=main_thesis",
        f"{PREFIX}/theses/{thesis.id}/download-bundle",
    ):
        failed = client.get(path, headers=jwc)
        assert failed.status_code == 404 and failed.json()["code"] == 40400

    # 非 RECTIFIED 状态一律拒绝；整改稿按最新整改单的 submit_version 查找。
    early = client.get(
        f"{PREFIX}/theses/{thesis.id}/preview-pdf",
        headers=jwc,
        params={"file_role": "rectification_thesis"},
    )
    assert early.status_code == 409 and early.json()["code"] == 40901
    record = RectificationRecord(
        thesis_id=thesis.id,
        school_id=thesis.school_id,
        college_id=thesis.college_id,
        issued_by=_user(db_session, "jwc_scu").id,
        issue_note="补充整改说明",
        status="submitted",
        submitted_by=cs.id,
        submitted_at=utcnow(),
        submit_version=1,
    )
    db_session.add(record)
    thesis.status = ThesisStatus.RECTIFIED.value
    db_session.commit()
    rect1 = create_thesis_file_record(
        db_session,
        thesis=thesis,
        file_role="rectification_thesis",
        meta=storage.save(
            "已验收提交整改稿v1.pdf", p3, file_role="rectification_thesis"
        ),
        uploaded_by=cs.id,
    )
    # 同一角色存在更高版本 current 诱饵；submit_version=1 时必须仍取 v1。
    db_session.add(
        ThesisFile(
            thesis_id=thesis.id,
            file_role="rectification_thesis",
            original_name="未验收诱饵整改稿v2.pdf",
            object_key=storage.save(
                "未验收诱饵整改稿v2.pdf", p4, file_role="rectification_thesis"
            ).object_key,
            mime_type="application/pdf",
            file_size=len(p4),
            sha256="1" * 64,
            uploaded_by=cs.id,
            version=rect1.version + 1,
            is_current=True,
        )
    )
    db_session.commit()
    rect_preview = client.get(
        f"{PREFIX}/theses/{thesis.id}/preview-pdf",
        headers=jwc,
        params={"file_role": "rectification_thesis"},
    )
    assert rect_preview.status_code == 200, rect_preview.text
    assert p3 != p4
    assert rect_preview.content == stored_content(rect1) and rect_preview.content != p4
    for role in ("main_thesis", "plagiarism_report"):
        blocked = client.get(
            f"{PREFIX}/theses/{thesis.id}/preview-pdf",
            headers=jwc,
            params={"file_role": role},
        )
        assert blocked.status_code == 409 and blocked.json()["code"] == 40901
    assert (
        client.get(
            f"{PREFIX}/theses/{thesis.id}/download-bundle", headers=jwc
        ).status_code
        == 409
    )

    returned = client.post(
        f"{PREFIX}/rectifications/{record.id}/verify",
        headers=jwc,
        json={
            "decision": "returned",
            "expected_submit_version": 1,
            "verify_comment": "继续修改",
        },
    )
    assert returned.status_code == 200, returned.text
    rejected = client.get(
        f"{PREFIX}/theses/{thesis.id}/preview-pdf",
        headers=jwc,
        params={"file_role": "rectification_thesis"},
    )
    assert rejected.status_code == 409 and rejected.json()["code"] == 40901

    # 模拟学院重新提交 v2（持久化结果）；新提交版本经验收前不可预览，RECTIFIED 后取 v2。
    db_session.expire_all()
    record = db_session.get(RectificationRecord, record.id)
    record.status = "submitted"
    record.submit_version = 2
    record.submitted_at = utcnow()
    thesis = db_session.get(Thesis, thesis.id)
    thesis.status = ThesisStatus.RECTIFIED.value
    db_session.commit()
    rect_preview2 = client.get(
        f"{PREFIX}/theses/{thesis.id}/preview-pdf",
        headers=jwc,
        params={"file_role": "rectification_thesis"},
    )
    assert rect_preview2.status_code == 200, rect_preview2.text
    assert rect_preview2.content == p4 and rect_preview2.content != stored_content(
        rect1
    )
    approved = client.post(
        f"{PREFIX}/rectifications/{record.id}/verify",
        headers=jwc,
        json={
            "decision": "approved",
            "expected_submit_version": 2,
            "verify_comment": "验收通过",
        },
    )
    assert approved.status_code == 200, approved.text
    closed = client.get(
        f"{PREFIX}/theses/{thesis.id}/preview-pdf",
        headers=jwc,
        params={"file_role": "rectification_thesis"},
    )
    assert closed.status_code == 409 and closed.json()["code"] == 40901


def test_result_expert_projection_rejects_nested_and_wrong_types(
    client: TestClient, db_session: Session
) -> None:
    seed_database(db_session)
    cs = _user(db_session, "cs_scu")
    leader = _user(db_session, "leader_01")
    jwc = _login(client, "jwc_scu")
    school = db_session.get(School, cs.school_id)
    college = db_session.get(College, cs.college_id)
    thesis = _make_thesis(
        db_session, school, college, cs, "TYPES-1", ThesisStatus.FAILED
    )
    hidden = "HIDDEN-EXPERT-PII-9384"
    opinions = [
        {
            "expert_alias": "专家乙",
            "total_score": 90,
            "grade": "A",
            "grade_label": "优秀",
            "is_passed": True,
            "veto_triggered": False,
            "veto_reason": None,
            "comment": "结构清晰",
            "expert_user_id": 999,
            "real_name": hidden,
            "nested": {"phone": hidden},
        },
        "invalid-list-item",
        {
            "expert_alias": {"real_name": hidden},
            "total_score": True,
            "grade": ["A"],
            "grade_label": 7,
            "is_passed": 1,
            "veto_triggered": "true",
            "veto_reason": {"secret": hidden},
            "comment": ["x"],
            "extra": hidden,
        },
        {
            "expert_alias": "超" * 33,
            "total_score": float("nan"),
            "grade": "B",
            "grade_label": "良" * 65,
            "is_passed": True,
            "veto_triggered": False,
            "veto_reason": "学" * 2001,
            "comment": "评" * 5001,
        },
    ]
    _feedback(
        db_session,
        thesis,
        leader.id,
        1,
        opinions=json.dumps({"items": opinions}, ensure_ascii=False),
    )
    # 顶层是字典而非 list 必须降级为空明细；下面的合法 list 才能读出严格投影。
    empty = client.get(f"{PREFIX}/results/{thesis.id}", headers=jwc)
    assert empty.status_code == 200, empty.text
    assert empty.json()["data"]["latest_feedback"]["expert_opinions"] == []
    feedback = db_session.scalar(
        select(SchoolFeedback).where(SchoolFeedback.thesis_id == thesis.id)
    )
    feedback.expert_opinions_snapshot_json = json.dumps(opinions, ensure_ascii=False)
    db_session.commit()

    detail = client.get(f"{PREFIX}/results/{thesis.id}", headers=jwc)
    assert detail.status_code == 200, detail.text
    assert hidden not in detail.text
    projected = detail.json()["data"]["latest_feedback"]["expert_opinions"]
    assert len(projected) == 3
    keys = {
        "expert_alias",
        "total_score",
        "grade",
        "grade_label",
        "is_passed",
        "veto_triggered",
        "veto_reason",
        "comment",
    }
    assert all(set(item) == keys for item in projected)
    assert projected[0] == {
        "expert_alias": "专家乙",
        "total_score": 90,
        "grade": "A",
        "grade_label": "优秀",
        "is_passed": True,
        "veto_triggered": False,
        "veto_reason": None,
        "comment": "结构清晰",
    }
    assert all(value is None for value in projected[1].values())
    assert projected[2] == {
        "expert_alias": None,
        "total_score": None,
        "grade": "B",
        "grade_label": None,
        "is_passed": True,
        "veto_triggered": False,
        "veto_reason": None,
        "comment": None,
    }
    pdf = client.get(f"{PREFIX}/results/{thesis.id}/export-pdf", headers=jwc)
    assert pdf.status_code == 200, pdf.text
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert pdf.content.startswith(b"%PDF-") and len(pdf.content) > 1000


def test_batch_approve_missing_materials_rolls_back_whole_batch(
    client: TestClient, db_session: Session
) -> None:
    seed_database(db_session)
    cs = _user(db_session, "cs_scu")
    jwc = _login(client, "jwc_scu")
    school = db_session.get(School, cs.school_id)
    college = db_session.get(College, cs.college_id)
    ready = _make_thesis(
        db_session,
        school,
        college,
        cs,
        "BATCH-ANCHORED",
        ThesisStatus.PENDING_SCHOOL,
        submission_version=3,
    )
    _attach_submission_anchors(db_session, ready, cs)
    missing = _make_thesis(
        db_session,
        school,
        college,
        cs,
        "BATCH-MISSING",
        ThesisStatus.PENDING_SCHOOL,
        submission_version=3,
    )
    ready_before = db_session.get(Thesis, ready.id).submitted_at

    def count(model, *where) -> int:
        return (
            db_session.scalar(select(func.count()).select_from(model).where(*where))
            or 0
        )

    audit_before = count(AuditLog)
    notices_before = count(Notification, Notification.category == "school_approval")
    rejected = client.post(
        f"{PREFIX}/theses/batch-approve",
        headers=jwc,
        json={
            "items": [
                {"thesis_id": ready.id, "expected_submission_version": 3},
                {"thesis_id": missing.id, "expected_submission_version": 3},
            ],
            "anonymity_verified": True,
        },
    )
    assert rejected.status_code == 409 and rejected.json()["code"] == 40901
    db_session.expire_all()
    assert db_session.get(Thesis, ready.id).status == "PENDING_SCHOOL"
    assert db_session.get(Thesis, ready.id).submitted_at == ready_before
    assert db_session.get(Thesis, missing.id).status == "PENDING_SCHOOL"
    assert count(AuditLog) == audit_before
    assert (
        count(Notification, Notification.category == "school_approval")
        == notices_before
    )


def test_mysql_batch_approve_row_lock_serializes_concurrent_versions(
    db_session: Session,
    _mysql_engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """仅在真实 MySQL 运行：首请求持锁未提交时，同版本二请求必须等待并最终 409。"""
    if _mysql_engine is None:
        pytest.skip("需要 TEST_DATABASE_URL 指向真实 MySQL；SQLite 不能证明行锁")
    import threading

    from sqlalchemy.orm import sessionmaker

    from app.core.deps import build_current_user
    from app.core.exceptions import ConflictError
    from app.modules.academic_affairs.schemas import BatchApproveRequest

    seed_database(db_session)
    cs = _user(db_session, "cs_scu")
    jwc = _user(db_session, "jwc_scu")
    actor = build_current_user(jwc)
    school = db_session.get(School, cs.school_id)
    college = db_session.get(College, cs.college_id)
    thesis = _make_thesis(
        db_session,
        school,
        college,
        cs,
        "MYSQL-RACE-1",
        ThesisStatus.PENDING_SCHOOL,
        submission_version=3,
    )
    _attach_submission_anchors(db_session, thesis, cs)
    thesis_id = thesis.id
    payload = BatchApproveRequest(
        items=[{"thesis_id": thesis_id, "expected_submission_version": 3}],
        anonymity_verified=True,
    )

    def count(model, *where) -> int:
        return (
            db_session.scalar(select(func.count()).select_from(model).where(*where))
            or 0
        )

    audit_before = count(AuditLog)
    notices_before = count(Notification, Notification.category == "school_approval")
    session_factory = sessionmaker(
        bind=_mysql_engine, autocommit=False, autoflush=False, expire_on_commit=False
    )
    first_holds_lock = threading.Event()
    release_first = threading.Event()
    original_notify = service.notify_user

    def gated_notify(db, **kwargs):
        if kwargs.get("category") == "school_approval":
            first_holds_lock.set()
            if not release_first.wait(20):
                raise RuntimeError("并发测试门闩超时")
        return original_notify(db=db, **kwargs)

    monkeypatch.setattr(service, "notify_user", gated_notify)
    outcomes: dict[str, tuple] = {}

    def approve(label: str) -> None:
        with session_factory() as db:
            try:
                outcomes[label] = ("ok", service.batch_approve(db, actor, payload))
            except Exception as exc:  # noqa: BLE001 - 跨线程收集，由主线程断言
                outcomes[label] = (
                    "error",
                    type(exc),
                    getattr(exc, "code", None),
                    str(exc),
                )

    first = threading.Thread(target=approve, args=("first",), daemon=True)
    second = threading.Thread(target=approve, args=("second",), daemon=True)
    try:
        first.start()
        assert first_holds_lock.wait(15), "首请求未进入事务末段"
        # 此刻首请求已经 SELECT ... FOR UPDATE 并写入状态/审计/通知，但尚未 commit。
        second.start()
        second.join(1.0)
        assert second.is_alive() and "second" not in outcomes, "第二请求未等待行锁"
    finally:
        release_first.set()
    first.join(15)
    second.join(15)
    assert not first.is_alive() and not second.is_alive()
    assert outcomes["first"] == ("ok", {"approved_count": 1, "thesis_ids": [thesis_id]})
    assert outcomes["second"][:3] == ("error", ConflictError, 40901)
    # 前面的计数读已在 REPEATABLE READ 建立旧快照；结束它再核对两个连接提交的结果。
    db_session.rollback()
    assert db_session.get(Thesis, thesis_id).status == "SUBMITTED"
    assert count(AuditLog) == audit_before + 1
    assert (
        count(Notification, Notification.category == "school_approval")
        == notices_before + 1
    )


def test_school_profile_student_count_bounds(
    client: TestClient, db_session: Session
) -> None:
    seed_database(db_session)
    jwc = _login(client, "jwc_scu")
    jwc_user = _user(db_session, "jwc_scu")
    payload = {
        "school_name": "四川示例大学",
        "city_code": "510100",
        "city_address": "成都市武侯区",
    }

    for value in (0, -1, -100, 2_147_483_648):
        rejected = client.put(
            f"{PREFIX}/school-profile",
            headers=jwc,
            json={**payload, "student_count": value},
        )
        assert rejected.status_code == 422, (value, rejected.text)
        assert rejected.json()["code"] == 42200
    for value in (True, 1.5, "1"):
        rejected = client.put(
            f"{PREFIX}/school-profile",
            headers=jwc,
            json={**payload, "student_count": value},
        )
        assert rejected.status_code == 422, (value, rejected.text)
        assert rejected.json()["code"] == 42200

    readonly = client.put(
        f"{PREFIX}/school-profile",
        headers=jwc,
        json={**payload, "student_count": 1, "school_code": "HACKED"},
    )
    assert readonly.status_code == 422 and readonly.json()["code"] == 42200

    db_session.rollback()
    assert db_session.get(School, jwc_user.school_id).student_count == 38000
    for value in (1, 2_147_483_647):
        accepted = client.put(
            f"{PREFIX}/school-profile",
            headers=jwc,
            json={**payload, "student_count": value},
        )
        assert accepted.status_code == 200, accepted.text
        data = accepted.json()["data"]
        assert data["student_count"] == value
        assert data["profile_completed"] is True


def test_contract_readonly_fields_and_college_account_target_boundaries(
    client: TestClient, db_session: Session
) -> None:
    seed_database(db_session)
    jwc = _login(client, "jwc_scu")
    jwc_user = _user(db_session, "jwc_scu")
    cs = _user(db_session, "cs_scu")
    school = db_session.get(School, cs.school_id)
    college = db_session.get(College, cs.college_id)
    other_school = db_session.scalar(
        select(School).where(School.school_code == "SC10616")
    )

    for body in ({"college_code": "CS99"}, {"school_id": other_school.id}):
        rejected = client.put(f"{PREFIX}/colleges/{college.id}", headers=jwc, json=body)
        assert rejected.status_code == 422, rejected.text
        assert rejected.json()["code"] == 42200
    db_session.rollback()
    db_session.expire_all()
    assert db_session.get(College, college.id).college_code == "CS01"

    created = client.post(
        f"{PREFIX}/college-accounts",
        headers=jwc,
        json={
            "username": "contract_secretary",
            "real_name": "契约测试秘书",
            "college_id": college.id,
        },
    )
    assert created.status_code == 200, created.text
    account_id = created.json()["data"]["id"]
    for body in (
        {"college_id": college.id + 1},
        {"username": "renamed_secretary"},
        {"role": "academic_affairs"},
        {"school_id": other_school.id},
        {"password": "Hacked12345"},
        {"email": "changed@example.cn"},
    ):
        rejected = client.put(
            f"{PREFIX}/college-accounts/{account_id}", headers=jwc, json=body
        )
        assert rejected.status_code == 422, (body, rejected.text)
        assert rejected.json()["code"] == 42200
    db_session.rollback()
    db_session.expire_all()
    account = db_session.get(SysUser, account_id)
    assert account is not None
    assert account.role == UserRole.COLLEGE.value
    assert account.school_id == school.id
    assert account.college_id == college.id
    assert account.username == "contract_secretary"

    for suffix in ("reset-password", "force-logout"):
        non_college = client.post(
            f"{PREFIX}/college-accounts/{jwc_user.id}/{suffix}", headers=jwc
        )
        assert non_college.status_code == 404, non_college.text
        assert non_college.json()["code"] == 40400
        missing = client.post(
            f"{PREFIX}/college-accounts/99999999/{suffix}", headers=jwc
        )
        assert missing.status_code == 404 and missing.json()["code"] == 40400

    other_college = College(
        school_id=other_school.id,
        college_code="OT-FOREIGN",
        college_name="外校账号学院",
        status=1,
    )
    db_session.add(other_college)
    db_session.flush()
    other_account = SysUser(
        username="foreign_college_secretary",
        password_hash=jwc_user.password_hash,
        role=UserRole.COLLEGE.value,
        school_id=other_school.id,
        college_id=other_college.id,
        real_name="外校秘书",
        is_first_login=False,
        must_change_password=False,
        status=1,
        token_version=0,
    )
    db_session.add(other_account)
    db_session.commit()
    for suffix in ("reset-password", "force-logout"):
        foreign = client.post(
            f"{PREFIX}/college-accounts/{other_account.id}/{suffix}", headers=jwc
        )
        assert foreign.status_code == 403, foreign.text
        assert foreign.json()["code"] == 40300

    foreign_create = client.post(
        f"{PREFIX}/college-accounts",
        headers=jwc,
        json={
            "username": "foreign_college_created",
            "real_name": "越权建档",
            "college_id": other_college.id,
        },
    )
    assert foreign_create.status_code == 403
    assert foreign_create.json()["code"] == 40300

    own_college = db_session.get(College, college.id)
    own_college.status = 0
    db_session.commit()
    own_disabled_create = client.post(
        f"{PREFIX}/college-accounts",
        headers=jwc,
        json={
            "username": "own_disabled_college_created",
            "real_name": "本校停用学院建档",
            "college_id": college.id,
        },
    )
    assert own_disabled_create.status_code == 409
    assert own_disabled_create.json()["code"] == 40901


def test_mysql_create_college_account_locks_college_against_disable(
    db_session: Session,
    _mysql_engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真实 MySQL：建档先锁学院行；并发停用必须等待，并在提交后级联停用新账号。"""
    if _mysql_engine is None:
        pytest.skip("需要 TEST_DATABASE_URL 指向真实 MySQL；SQLite 不能证明行锁")

    seed_database(db_session)
    jwc = _user(db_session, "jwc_scu")
    cs = _user(db_session, "cs_scu")
    actor = build_current_user(jwc)
    college = db_session.get(College, cs.college_id)
    college_id = college.id
    payload = CollegeAccountCreate(
        username="mysql_race_new_account",
        real_name="并发建档账号",
        college_id=college_id,
    )
    session_factory = sessionmaker(
        bind=_mysql_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    create_holds_lock = threading.Event()
    release_create = threading.Event()
    original_generate = service.generate_temp_password

    def gated_generate(ttl_hours: int):
        # 此时学院行锁已持有（修复前这里只有非锁定读取）。
        create_holds_lock.set()
        if not release_create.wait(20):
            raise RuntimeError("并发测试门闩超时")
        return original_generate(ttl_hours)

    monkeypatch.setattr(service, "generate_temp_password", gated_generate)
    outcomes: dict[str, tuple] = {}

    def create_worker() -> None:
        with session_factory() as db:
            try:
                outcomes["create"] = (
                    "ok",
                    service.create_college_account(db, actor, payload),
                )
            except Exception as exc:  # noqa: BLE001 - 跨线程收集，由主线程断言
                outcomes["create"] = (
                    "error",
                    type(exc),
                    getattr(exc, "code", None),
                    str(exc),
                )

    def disable_worker() -> None:
        with session_factory() as db:
            try:
                outcomes["disable"] = (
                    "ok",
                    service.update_college(
                        db, actor, college_id, CollegeUpdate(status=0)
                    ),
                )
            except Exception as exc:  # noqa: BLE001 - 跨线程收集，由主线程断言
                outcomes["disable"] = (
                    "error",
                    type(exc),
                    getattr(exc, "code", None),
                    str(exc),
                )

    create_thread = threading.Thread(target=create_worker, daemon=True)
    disable_thread = threading.Thread(target=disable_worker, daemon=True)
    disable_started = False
    try:
        create_thread.start()
        assert create_holds_lock.wait(15), "建档请求未到达插入前门闩"
        disable_thread.start()
        disable_started = True
        disable_thread.join(1.0)
        assert disable_thread.is_alive() and "disable" not in outcomes, (
            "停用学院请求未等待学院行锁"
        )
    finally:
        release_create.set()
        create_thread.join(20)
        if disable_started:
            disable_thread.join(20)

    assert not create_thread.is_alive() and not disable_thread.is_alive()
    assert outcomes["create"][0] == "ok", outcomes
    assert outcomes["disable"][0] == "ok", outcomes
    db_session.rollback()
    db_session.expire_all()
    assert db_session.get(College, college_id).status == 0
    account = db_session.scalar(
        select(SysUser).where(SysUser.username == "mysql_race_new_account")
    )
    assert account is not None
    assert account.status == 0
    assert account.token_version == 1
    active_accounts = db_session.scalar(
        select(func.count())
        .select_from(SysUser)
        .where(
            SysUser.college_id == college_id,
            SysUser.role == UserRole.COLLEGE.value,
            SysUser.status == 1,
        )
    )
    assert active_accounts == 0
    disable_audits = db_session.scalar(
        select(func.count())
        .select_from(AuditLog)
        .where(
            AuditLog.action == "college_account.disable",
            AuditLog.resource_id == str(account.id),
        )
    )
    assert disable_audits == 1


@pytest.mark.parametrize("first_op", ["recheck", "rectify"])
def test_mysql_recheck_and_rectify_lock_serializes(
    db_session: Session,
    _mysql_engine,
    monkeypatch: pytest.MonkeyPatch,
    first_op: str,
) -> None:
    """真实 MySQL：复审对整改争同一 FAILED 论文，仅先到者成功且后到者无残留。"""
    if _mysql_engine is None:
        pytest.skip("需要 TEST_DATABASE_URL 指向真实 MySQL；SQLite 不能证明行锁")

    seed_database(db_session)
    jwc = _user(db_session, "jwc_scu")
    cs = _user(db_session, "cs_scu")
    actor = build_current_user(jwc)
    school = db_session.get(School, cs.school_id)
    college = db_session.get(College, cs.college_id)
    thesis = _make_thesis(
        db_session,
        school,
        college,
        cs,
        f"MYSQL-RR-{first_op}",
        ThesisStatus.FAILED,
    )
    thesis_id = thesis.id
    session_factory = sessionmaker(
        bind=_mysql_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    first_holds_lock = threading.Event()
    release_first = threading.Event()
    original_notify = service.notify_user
    first_category = (
        "recheck_applied" if first_op == "recheck" else "rectification_issued"
    )

    def gated_notify(db, **kwargs):
        if kwargs.get("category") == first_category:
            first_holds_lock.set()
            if not release_first.wait(20):
                raise RuntimeError("并发测试门闩超时")
        return original_notify(db=db, **kwargs)

    monkeypatch.setattr(service, "notify_user", gated_notify)
    outcomes: dict[str, tuple] = {}

    def recheck_worker() -> None:
        with session_factory() as db:
            try:
                outcomes["recheck"] = (
                    "ok",
                    service.apply_recheck(
                        db,
                        actor,
                        thesis_id,
                        ReasonRequest(reason="并发复审申请"),
                    ),
                )
            except Exception as exc:  # noqa: BLE001 - 跨线程收集，由主线程断言
                outcomes["recheck"] = (
                    "error",
                    type(exc),
                    getattr(exc, "code", None),
                    str(exc),
                )

    def rectify_worker() -> None:
        with session_factory() as db:
            try:
                outcomes["rectify"] = (
                    "ok",
                    service.issue_rectification(
                        db,
                        actor,
                        thesis_id,
                        RectifyRequest(issue_note="并发整改要求"),
                    ),
                )
            except Exception as exc:  # noqa: BLE001 - 跨线程收集，由主线程断言
                outcomes["rectify"] = (
                    "error",
                    type(exc),
                    getattr(exc, "code", None),
                    str(exc),
                )

    workers = {"recheck": recheck_worker, "rectify": rectify_worker}
    other_op = "rectify" if first_op == "recheck" else "recheck"
    first_thread = threading.Thread(target=workers[first_op], daemon=True)
    second_thread = threading.Thread(target=workers[other_op], daemon=True)
    second_started = False
    try:
        first_thread.start()
        assert first_holds_lock.wait(15), "先到请求未进入事务末段"
        second_thread.start()
        second_started = True
        second_thread.join(1.0)
        assert second_thread.is_alive() and other_op not in outcomes, (
            "后到请求未等待论文行锁"
        )
    finally:
        release_first.set()
        first_thread.join(20)
        if second_started:
            second_thread.join(20)

    assert not first_thread.is_alive() and not second_thread.is_alive()
    assert outcomes[first_op][0] == "ok", outcomes
    assert outcomes[other_op][:3] == ("error", ConflictError, 40901), outcomes
    db_session.rollback()
    db_session.expire_all()
    fresh = db_session.get(Thesis, thesis_id)
    expected_status = (
        ThesisStatus.RECHECK_APPLIED.value
        if first_op == "recheck"
        else ThesisStatus.RECTIFYING.value
    )
    assert fresh.status == expected_status
    recheck_count = db_session.scalar(
        select(func.count())
        .select_from(RecheckRequest)
        .where(RecheckRequest.thesis_id == thesis_id)
    )
    rectification_count = db_session.scalar(
        select(func.count())
        .select_from(RectificationRecord)
        .where(RectificationRecord.thesis_id == thesis_id)
    )
    assert recheck_count == (1 if first_op == "recheck" else 0)
    assert rectification_count == (1 if first_op == "rectify" else 0)
    for category in ("recheck_applied", "rectification_issued"):
        notices = db_session.scalar(
            select(func.count())
            .select_from(Notification)
            .where(
                Notification.category == category,
                Notification.related_thesis_id == thesis_id,
            )
        )
        if category == first_category:
            assert notices >= 1
        else:
            assert notices == 0
    transition_audits = db_session.scalar(
        select(func.count())
        .select_from(AuditLog)
        .where(
            AuditLog.action == "thesis_status_transition",
            AuditLog.resource_id == str(thesis_id),
        )
    )
    assert transition_audits == 1


@pytest.mark.parametrize("first_op", ["approve", "return"])
def test_mysql_batch_approve_and_return_lock_serializes(
    db_session: Session,
    _mysql_engine,
    monkeypatch: pytest.MonkeyPatch,
    first_op: str,
) -> None:
    """真实 MySQL：批通过与退回争同一 PENDING_SCHOOL 论文，后到者 409 且无副作用。"""
    if _mysql_engine is None:
        pytest.skip("需要 TEST_DATABASE_URL 指向真实 MySQL；SQLite 不能证明行锁")

    seed_database(db_session)
    jwc = _user(db_session, "jwc_scu")
    cs = _user(db_session, "cs_scu")
    actor = build_current_user(jwc)
    school = db_session.get(School, cs.school_id)
    college = db_session.get(College, cs.college_id)
    thesis = _make_thesis(
        db_session,
        school,
        college,
        cs,
        f"MYSQL-APPROVE-RETURN-{first_op}",
        ThesisStatus.PENDING_SCHOOL,
        submission_version=3,
    )
    _attach_submission_anchors(db_session, thesis, cs)
    thesis_id = thesis.id
    approve_payload = BatchApproveRequest(
        items=[{"thesis_id": thesis_id, "expected_submission_version": 3}],
        anonymity_verified=True,
    )
    return_payload = ReasonRequest(reason="并发退回原因")
    active_admins = db_session.scalar(
        select(func.count())
        .select_from(SysUser)
        .where(
            SysUser.role == UserRole.INSTITUTE_ADMIN.value,
            SysUser.status == 1,
        )
    )
    session_factory = sessionmaker(
        bind=_mysql_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    first_holds_lock = threading.Event()
    release_first = threading.Event()
    original_notify = service.notify_user
    first_category = "school_approval" if first_op == "approve" else "school_return"

    def gated_notify(db, **kwargs):
        if kwargs.get("category") == first_category:
            first_holds_lock.set()
            if not release_first.wait(20):
                raise RuntimeError("并发测试门闩超时")
        return original_notify(db=db, **kwargs)

    monkeypatch.setattr(service, "notify_user", gated_notify)
    outcomes: dict[str, tuple] = {}

    def approve_worker() -> None:
        with session_factory() as db:
            try:
                outcomes["approve"] = (
                    "ok",
                    service.batch_approve(db, actor, approve_payload),
                )
            except Exception as exc:  # noqa: BLE001 - 跨线程收集，由主线程断言
                outcomes["approve"] = (
                    "error",
                    type(exc),
                    getattr(exc, "code", None),
                    str(exc),
                )

    def return_worker() -> None:
        with session_factory() as db:
            try:
                outcomes["return"] = (
                    "ok",
                    service.return_thesis(db, actor, thesis_id, return_payload),
                )
            except Exception as exc:  # noqa: BLE001 - 跨线程收集，由主线程断言
                outcomes["return"] = (
                    "error",
                    type(exc),
                    getattr(exc, "code", None),
                    str(exc),
                )

    workers = {"approve": approve_worker, "return": return_worker}
    other_op = "return" if first_op == "approve" else "approve"
    first_thread = threading.Thread(target=workers[first_op], daemon=True)
    second_thread = threading.Thread(target=workers[other_op], daemon=True)
    second_started = False
    try:
        first_thread.start()
        assert first_holds_lock.wait(15), "先到请求未进入事务末段"
        second_thread.start()
        second_started = True
        second_thread.join(1.0)
        assert second_thread.is_alive() and other_op not in outcomes, (
            "后到请求未等待论文行锁"
        )
    finally:
        release_first.set()
        first_thread.join(20)
        if second_started:
            second_thread.join(20)

    assert not first_thread.is_alive() and not second_thread.is_alive()
    assert outcomes[first_op][0] == "ok", outcomes
    assert outcomes[other_op][:3] == ("error", ConflictError, 40901), outcomes
    db_session.rollback()
    db_session.expire_all()
    fresh = db_session.get(Thesis, thesis_id)
    if first_op == "approve":
        assert fresh.status == ThesisStatus.SUBMITTED.value
        assert fresh.school_review_comment is None
        assert fresh.submitted_at is not None
        expected_approval, expected_return = active_admins, 0
    else:
        assert fresh.status == ThesisStatus.RETURNED.value
        assert fresh.school_review_comment == "并发退回原因"
        expected_approval, expected_return = 0, 1
    approval_notices = db_session.scalar(
        select(func.count())
        .select_from(Notification)
        .where(Notification.category == "school_approval")
    )
    return_notices = db_session.scalar(
        select(func.count())
        .select_from(Notification)
        .where(
            Notification.category == "school_return",
            Notification.related_thesis_id == thesis_id,
        )
    )
    assert approval_notices == expected_approval
    assert return_notices == expected_return
    transition_audits = db_session.scalar(
        select(func.count())
        .select_from(AuditLog)
        .where(
            AuditLog.action == "thesis_status_transition",
            AuditLog.resource_id == str(thesis_id),
        )
    )
    assert transition_audits == 1


@pytest.mark.parametrize("first_op", ["verify", "resubmit"])
def test_mysql_verify_rectification_and_college_resubmit_lock_serializes(
    db_session: Session,
    _mysql_engine,
    monkeypatch: pytest.MonkeyPatch,
    first_op: str,
) -> None:
    """真实 MySQL：验收与学院重提按“先锁论文行”串行；验收必须重读最新整改版本。"""
    if _mysql_engine is None:
        pytest.skip("需要 TEST_DATABASE_URL 指向真实 MySQL；SQLite 不能证明行锁")

    seed_database(db_session)
    jwc = _user(db_session, "jwc_scu")
    cs = _user(db_session, "cs_scu")
    jwc_actor = build_current_user(jwc)
    school = db_session.get(School, cs.school_id)
    college = db_session.get(College, cs.college_id)
    thesis = _make_thesis(
        db_session,
        school,
        college,
        cs,
        f"MYSQL-RECT-VERIFY-{first_op}",
        ThesisStatus.RECTIFIED,
    )
    record = RectificationRecord(
        thesis_id=thesis.id,
        school_id=thesis.school_id,
        college_id=thesis.college_id,
        issued_by=jwc.id,
        issue_note="请补充整改材料",
        status=RectificationStatus.SUBMITTED.value,
        response_note="学院已提交 v1",
        submitted_by=cs.id,
        submitted_at=utcnow(),
        submit_version=1,
    )
    db_session.add(record)
    db_session.commit()
    thesis_id = thesis.id
    record_id = record.id
    verify_payload = VerifyRequest(
        decision="approved",
        expected_submit_version=1,
        verify_comment="验收通过",
    )
    session_factory = sessionmaker(
        bind=_mysql_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    first_holds_lock = threading.Event()
    release_first = threading.Event()
    original_notify = service.notify_user

    def gated_notify(db, **kwargs):
        if kwargs.get("category") == "rectification_closed":
            first_holds_lock.set()
            if not release_first.wait(20):
                raise RuntimeError("并发测试门闩超时")
        return original_notify(db=db, **kwargs)

    monkeypatch.setattr(service, "notify_user", gated_notify)
    outcomes: dict[str, tuple] = {}

    def verify_worker() -> None:
        with session_factory() as db:
            try:
                outcomes["verify"] = (
                    "ok",
                    service.verify_rectification(
                        db, jwc_actor, record_id, verify_payload
                    ),
                )
            except Exception as exc:  # noqa: BLE001 - 跨线程收集，由主线程断言
                outcomes["verify"] = (
                    "error",
                    type(exc),
                    getattr(exc, "code", None),
                    str(exc),
                )

    def resubmit_worker() -> None:
        # 模拟学院端整改重提：按集成约定先锁论文行，再重读并更新整改单版本。
        with session_factory() as db:
            try:
                locked_thesis = db.scalar(
                    select(Thesis).where(Thesis.id == thesis_id).with_for_update()
                )
                locked_record = db.scalar(
                    select(RectificationRecord)
                    .where(RectificationRecord.id == record_id)
                    .execution_options(populate_existing=True)
                    .with_for_update()
                )
                if (
                    locked_thesis is None
                    or locked_record is None
                    or locked_thesis.status != ThesisStatus.RECTIFIED.value
                    or locked_record.status != RectificationStatus.SUBMITTED.value
                ):
                    raise ConflictError("整改状态或版本已变化", code=40901)
                locked_record.response_note = "学院重提 v2"
                locked_record.submitted_at = utcnow()
                locked_record.submit_version = int(locked_record.submit_version) + 1
                db.flush()
                if first_op == "resubmit":
                    first_holds_lock.set()
                    if not release_first.wait(20):
                        raise RuntimeError("并发测试门闩超时")
                db.commit()
                outcomes["resubmit"] = (
                    "ok",
                    {"submit_version": locked_record.submit_version},
                )
            except Exception as exc:  # noqa: BLE001 - 跨线程收集，由主线程断言
                outcomes["resubmit"] = (
                    "error",
                    type(exc),
                    getattr(exc, "code", None),
                    str(exc),
                )

    workers = {"verify": verify_worker, "resubmit": resubmit_worker}
    other_op = "resubmit" if first_op == "verify" else "verify"
    first_thread = threading.Thread(target=workers[first_op], daemon=True)
    second_thread = threading.Thread(target=workers[other_op], daemon=True)
    second_started = False
    try:
        first_thread.start()
        assert first_holds_lock.wait(15), "先到请求未持有论文行锁"
        second_thread.start()
        second_started = True
        second_thread.join(1.0)
        assert second_thread.is_alive() and other_op not in outcomes, (
            "后到请求未等待论文行锁"
        )
    finally:
        release_first.set()
        first_thread.join(20)
        if second_started:
            second_thread.join(20)

    assert not first_thread.is_alive() and not second_thread.is_alive()
    assert outcomes[first_op][0] == "ok", outcomes
    assert outcomes[other_op][:3] == ("error", ConflictError, 40901), outcomes
    db_session.rollback()
    db_session.expire_all()
    fresh_thesis = db_session.get(Thesis, thesis_id)
    fresh_record = db_session.get(RectificationRecord, record_id)
    closed_notices = db_session.scalar(
        select(func.count())
        .select_from(Notification)
        .where(
            Notification.category == "rectification_closed",
            Notification.related_thesis_id == thesis_id,
        )
    )
    if first_op == "verify":
        assert outcomes["verify"][1] == {
            "rectification_id": record_id,
            "status": "closed",
            "thesis_status": "RECTIFIED_CLOSED",
            "submit_version": 1,
        }
        assert fresh_thesis.status == ThesisStatus.RECTIFIED_CLOSED.value
        assert fresh_record.status == RectificationStatus.CLOSED.value
        assert fresh_record.submit_version == 1
        assert fresh_record.closed_by == jwc.id
        assert fresh_record.closed_at is not None
        assert fresh_record.verify_comment == "验收通过"
        assert closed_notices == 1
    else:
        assert fresh_thesis.status == ThesisStatus.RECTIFIED.value
        assert fresh_record.status == RectificationStatus.SUBMITTED.value
        assert fresh_record.submit_version == 2
        assert fresh_record.closed_by is None
        assert fresh_record.closed_at is None
        assert fresh_record.verify_comment is None
        assert closed_notices == 0
    transition_audits = db_session.scalar(
        select(func.count())
        .select_from(AuditLog)
        .where(
            AuditLog.action == "thesis_status_transition",
            AuditLog.resource_id == str(thesis_id),
        )
    )
    assert transition_audits == (1 if first_op == "verify" else 0)
