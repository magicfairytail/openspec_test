"""Track 3 二级学院端 `/api/v1/college` 契约测试。"""

from __future__ import annotations

import io
import json
import logging
import zipfile
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.enums import ThesisStatus, UserRole
from app.core.storage import LocalFileStorage
from app.db.seed import DEFAULT_DEV_PASSWORD, seed_database
from app.models.governance import (
    AuditLog,
    Notification,
    RectificationRecord,
    SchoolFeedback,
)
from app.models.org_user import SysUser
from app.models.thesis import Thesis, ThesisFile


@pytest.fixture(autouse=True)
def _isolated_college_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "uploads"))


def _login(client: TestClient, account: str) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login",
        json={
            "account": account,
            "password": DEFAULT_DEV_PASSWORD,
            "remember_me": False,
        },
    )
    assert response.status_code == 200, response.text
    token = response.json()["data"]["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _make_pdf(
    marker: str = "sample",
    *,
    author: str | None = None,
    title: str | None = None,
) -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    metadata = {"/Subject": marker}
    if author:
        metadata["/Author"] = author
    if title:
        metadata["/Title"] = title
    writer.add_metadata(metadata)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _make_zip(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return buffer.getvalue()


def _make_docx_with_identity(name: str, title: str) -> bytes:
    core = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:creator>{name}</dc:creator><cp:lastModifiedBy>{name}</cp:lastModifiedBy>"
        f"<dc:title>{title}</dc:title></cp:coreProperties>"
    ).encode()
    return _make_zip(
        {
            "[Content_Types].xml": b"<Types xmlns='http://schemas.openxmlformats.org/package/2006/content-types'/>",
            "docProps/core.xml": core,
            "word/document.xml": b"<w:document xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'/>",
        }
    )


def _complete_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "graduation_year": 2026,
        "thesis_type": "毕业论文",
        "discipline_category": "工学",
        "department": "计算机学院",
        "major": "计算机科学与技术",
        "class_name": "计科2201",
        "student_name": "张三",
        "student_no": "20220001",
        "supervisor": "李老师",
        "title": "基于契约的论文抽检系统研究",
        "abstract": "本文研究高校本科论文抽检流程。",
        "plagiarism_rate": 8.5,
        "blind_confirmed": True,
    }
    payload.update(overrides)
    return payload


def _seed(client: TestClient, db: Session) -> dict[str, dict[str, str]]:
    seed_database(db)
    return {
        "college": _login(client, "cs_scu"),
        "other_college": _login(client, "ee_scu"),
        "academic": _login(client, "jwc_scu"),
    }


def _create_thesis(
    client: TestClient,
    headers: dict[str, str],
    payload: dict[str, object] | None = None,
) -> dict:
    response = client.post(
        "/api/v1/college/theses",
        headers=headers,
        json=payload or _complete_payload(),
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


def _upload(
    client: TestClient,
    headers: dict[str, str],
    thesis_id: int,
    role: str,
    filename: str,
    content: bytes,
    *,
    mime: str = "application/octet-stream",
):
    return client.post(
        f"/api/v1/college/theses/{thesis_id}/files",
        headers=headers,
        data={"file_role": role},
        files={"file": (filename, content, mime)},
    )


def _fresh_thesis(db: Session, thesis_id: int) -> Thesis:
    db.expire_all()
    thesis = db.get(Thesis, thesis_id)
    assert thesis is not None
    return thesis


def test_draft_update_duplicate_and_soft_delete_guards(
    client: TestClient, db_session: Session
) -> None:
    auth = _seed(client, db_session)
    headers = auth["college"]

    draft_response = client.post(
        "/api/v1/college/theses",
        headers=headers,
        json={"title": "暂存草稿"},
    )
    assert draft_response.status_code == 200, draft_response.text
    draft = draft_response.json()["data"]
    assert draft["status"] == "DRAFT"
    assert draft["thesis_code"].startswith("SC00")

    update = client.put(
        f"/api/v1/college/theses/{draft['id']}",
        headers=headers,
        json=_complete_payload(),
    )
    assert update.status_code == 200, update.text
    updated = update.json()["data"]
    assert updated["status"] == "DRAFT"
    assert updated["supervisor"] == "李老师"
    assert updated["thesis_code"].startswith("SC26")
    assert updated["thesis_code"] != draft["thesis_code"]
    assert _fresh_thesis(db_session, draft["id"]).thesis_code == updated["thesis_code"]

    duplicate = client.post(
        "/api/v1/college/theses",
        headers=headers,
        json=_complete_payload(student_name="李四"),
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == 40900

    bad_discipline = client.post(
        "/api/v1/college/theses",
        headers=headers,
        json=_complete_payload(
            student_no="20220091", discipline_category="不存在的门类"
        ),
    )
    assert bad_discipline.status_code == 422
    assert bad_discipline.json()["code"] == 42200

    bad_rate = client.post(
        "/api/v1/college/theses",
        headers=headers,
        json=_complete_payload(student_no="20220092", plagiarism_rate=8.555),
    )
    assert bad_rate.status_code == 422
    assert bad_rate.json()["code"] == 42200

    deleted = client.delete(f"/api/v1/college/theses/{draft['id']}", headers=headers)
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["data"] == {"deleted": True}
    assert _fresh_thesis(db_session, draft["id"]).is_deleted is True

    recreated = _create_thesis(client, headers)
    assert recreated["status"] == "DRAFT"
    visible = client.get("/api/v1/college/results?status=DRAFT", headers=headers)
    assert visible.status_code == 200
    assert [item["id"] for item in visible.json()["data"]["items"]] == [recreated["id"]]

    thesis = _fresh_thesis(db_session, recreated["id"])
    thesis.status = ThesisStatus.RETURNED.value
    db_session.commit()
    rejected = client.delete(
        f"/api/v1/college/theses/{recreated['id']}", headers=headers
    )
    assert rejected.status_code == 409
    assert rejected.json()["code"] == 40901


def test_submit_validates_13_fields_file_roles_audit_and_notifies_school(
    client: TestClient,
    db_session: Session,
) -> None:
    auth = _seed(client, db_session)
    headers = auth["college"]
    thesis = _create_thesis(client, headers)
    thesis_id = thesis["id"]

    incomplete = client.put(
        f"/api/v1/college/theses/{thesis_id}",
        headers=headers,
        json={"supervisor": "", "blind_confirmed": False},
    )
    assert incomplete.status_code == 200, incomplete.text

    # 先传查重报告、后传主文档，同一秒内仍以文件 ID 配对。
    report = _upload(
        client,
        headers,
        thesis_id,
        "plagiarism_report",
        "查重报告.pdf",
        _make_pdf("report-v1"),
        mime="application/pdf",
    )
    assert report.status_code == 200, report.text
    main = _upload(
        client,
        headers,
        thesis_id,
        "main_thesis",
        "盲审论文.pdf",
        _make_pdf("main-v1", author="张三", title="实名题目"),
        mime="application/pdf",
    )
    assert main.status_code == 200, main.text
    assert main.json()["data"]["version"] == 1
    assert main.json()["data"]["is_current"] is True

    attachment_ids: list[int] = []
    for index in (1, 2):
        attachment = _upload(
            client,
            headers,
            thesis_id,
            "attachment",
            f"补充材料{index}.pdf",
            _make_pdf(f"attachment-{index}"),
            mime="application/pdf",
        )
        assert attachment.status_code == 200, attachment.text
        assert attachment.json()["data"]["version"] == 1
        assert attachment.json()["data"]["is_current"] is True
        attachment_ids.append(attachment.json()["data"]["id"])

    missing = client.post(f"/api/v1/college/theses/{thesis_id}/submit", headers=headers)
    assert missing.status_code == 422
    missing_body = missing.json()
    assert missing_body["code"] == 42200
    assert set(missing_body["data"]["missing_fields"]) == {
        "supervisor",
        "blind_confirmed",
    }

    completed = client.put(
        f"/api/v1/college/theses/{thesis_id}",
        headers=headers,
        json={"supervisor": "李老师", "blind_confirmed": True},
    )
    assert completed.status_code == 200, completed.text
    submitted = client.post(
        f"/api/v1/college/theses/{thesis_id}/submit", headers=headers
    )
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["data"] == {
        "thesis_id": thesis_id,
        "submission_version": 1,
        "status": "PENDING_SCHOOL",
    }

    thesis_row = _fresh_thesis(db_session, thesis_id)
    assert thesis_row.last_submitted_main_file_id == main.json()["data"]["id"]
    assert thesis_row.last_submitted_plagiarism_file_id == report.json()["data"]["id"]
    active_attachments = list(
        db_session.scalars(
            select(ThesisFile).where(
                ThesisFile.thesis_id == thesis_id,
                ThesisFile.file_role == "attachment",
                ThesisFile.is_current.is_(True),
            )
        )
    )
    assert {item.id for item in active_attachments} == set(attachment_ids)

    audit = db_session.scalar(
        select(AuditLog)
        .where(
            AuditLog.resource_type == "thesis", AuditLog.resource_id == str(thesis_id)
        )
        .order_by(AuditLog.id.desc())
    )
    assert audit is not None
    assert audit.actor_role == "college"
    assert json.loads(audit.detail_json)["to_status"] == "PENDING_SCHOOL"

    jwc = db_session.scalar(select(SysUser).where(SysUser.username == "jwc_scu"))
    assert jwc is not None
    notice = db_session.scalar(
        select(Notification).where(
            Notification.recipient_user_id == jwc.id,
            Notification.related_thesis_id == thesis_id,
            Notification.category == "college_submission",
        )
    )
    assert notice is not None
    delivery = json.loads(notice.channel_delivery_json)
    assert delivery["in_app"]["status"] == "created"
    assert "email" in delivery
    assert delivery["email"]["status"] in {"mock", "sent", "failed"}

    repeated = client.post(
        f"/api/v1/college/theses/{thesis_id}/submit", headers=headers
    )
    assert repeated.status_code == 409
    assert repeated.json()["code"] == 40901


def test_submit_rescans_existing_zip_attachments_with_final_identity(
    client: TestClient,
    db_session: Session,
) -> None:
    auth = _seed(client, db_session)
    headers = auth["college"]
    draft = client.post(
        "/api/v1/college/theses",
        headers=headers,
        json={"title": "先传附件后补身份字段"},
    )
    assert draft.status_code == 200, draft.text
    draft_id = draft.json()["data"]["id"]
    assert draft.json()["data"]["thesis_code"].startswith("SC00")

    # 上传时尚无学生姓名，含“张三”的条目名不会被上传时扫描拦截。
    zip_upload = _upload(
        client,
        headers,
        draft_id,
        "attachment",
        "代码附件.zip",
        _make_zip({"张三_数据.csv": b"1,2,3"}),
        mime="application/zip",
    )
    assert zip_upload.status_code == 200, zip_upload.text
    zip_file_id = zip_upload.json()["data"]["id"]

    updated = client.put(
        f"/api/v1/college/theses/{draft_id}",
        headers=headers,
        json=_complete_payload(),
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["data"]["thesis_code"].startswith("SC26")

    main = _upload(
        client,
        headers,
        draft_id,
        "main_thesis",
        "盲审正文.pdf",
        _make_pdf("main-zip-rescan"),
        mime="application/pdf",
    )
    assert main.status_code == 200, main.text
    report = _upload(
        client,
        headers,
        draft_id,
        "plagiarism_report",
        "查重报告.pdf",
        _make_pdf("report-zip-rescan"),
        mime="application/pdf",
    )
    assert report.status_code == 200, report.text
    confirmed = client.put(
        f"/api/v1/college/theses/{draft_id}",
        headers=headers,
        json={"blind_confirmed": True},
    )
    assert confirmed.status_code == 200, confirmed.text

    blocked = client.post(f"/api/v1/college/theses/{draft_id}/submit", headers=headers)
    assert blocked.status_code == 400
    assert blocked.json()["code"] == 40002
    thesis_row = _fresh_thesis(db_session, draft_id)
    assert thesis_row.status == "DRAFT"
    assert thesis_row.submission_version == 0

    # 删除命中附件后，同一篇论文可正常提交校审。
    removed = client.delete(
        f"/api/v1/college/theses/{draft_id}/files/{zip_file_id}", headers=headers
    )
    assert removed.status_code == 200, removed.text
    submitted = client.post(
        f"/api/v1/college/theses/{draft_id}/submit", headers=headers
    )
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["data"]["status"] == "PENDING_SCHOOL"


def test_pending_school_rejects_edit_upload_and_attachment_delete(
    client: TestClient,
    db_session: Session,
) -> None:
    auth = _seed(client, db_session)
    headers = auth["college"]
    thesis_id = _create_thesis(client, headers)["id"]
    attachment = _upload(
        client,
        headers,
        thesis_id,
        "attachment",
        "已传附件.pdf",
        _make_pdf("existing-attachment"),
        mime="application/pdf",
    )
    assert attachment.status_code == 200, attachment.text
    attachment_id = attachment.json()["data"]["id"]

    thesis = _fresh_thesis(db_session, thesis_id)
    thesis.status = ThesisStatus.PENDING_SCHOOL.value
    db_session.commit()

    update = client.put(
        f"/api/v1/college/theses/{thesis_id}",
        headers=headers,
        json={"title": "非可编辑态修改"},
    )
    upload = _upload(
        client,
        headers,
        thesis_id,
        "attachment",
        "非可编辑态附件.pdf",
        _make_pdf("not-editable"),
        mime="application/pdf",
    )
    delete_attachment = client.delete(
        f"/api/v1/college/theses/{thesis_id}/files/{attachment_id}", headers=headers
    )
    for response in (update, upload, delete_attachment):
        assert response.status_code == 409, response.text
        assert response.json()["code"] == 40901


def test_returned_metadata_only_resubmit_and_changed_main_requires_new_report(
    client: TestClient,
    db_session: Session,
) -> None:
    auth = _seed(client, db_session)
    headers = auth["college"]
    thesis_id = _create_thesis(client, headers)["id"]
    main_v1 = _upload(
        client,
        headers,
        thesis_id,
        "main_thesis",
        "main-v1.pdf",
        _make_pdf("main-v1"),
        mime="application/pdf",
    ).json()["data"]
    report_v1 = _upload(
        client,
        headers,
        thesis_id,
        "plagiarism_report",
        "report-v1.pdf",
        _make_pdf("report-v1"),
        mime="application/pdf",
    ).json()["data"]
    confirmed_v1 = client.put(
        f"/api/v1/college/theses/{thesis_id}",
        headers=headers,
        json={"blind_confirmed": True},
    )
    assert confirmed_v1.status_code == 200, confirmed_v1.text
    first_submit = client.post(
        f"/api/v1/college/theses/{thesis_id}/submit", headers=headers
    )
    assert first_submit.status_code == 200, first_submit.text

    thesis = _fresh_thesis(db_session, thesis_id)
    thesis.status = ThesisStatus.RETURNED.value
    thesis.school_review_comment = "仅需完善摘要"
    db_session.commit()

    edited = client.put(
        f"/api/v1/college/theses/{thesis_id}",
        headers=headers,
        json={"abstract": "补充了研究方法与数据来源。"},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["data"]["status"] == "RETURNED"
    resubmit = client.post(
        f"/api/v1/college/theses/{thesis_id}/submit", headers=headers
    )
    assert resubmit.status_code == 200, resubmit.text
    assert resubmit.json()["data"]["submission_version"] == 2

    thesis = _fresh_thesis(db_session, thesis_id)
    thesis.status = ThesisStatus.RETURNED.value
    db_session.commit()

    main_v2 = _upload(
        client,
        headers,
        thesis_id,
        "main_thesis",
        "main-v2.pdf",
        _make_pdf("main-v2"),
        mime="application/pdf",
    ).json()["data"]
    assert main_v2["version"] == 2
    assert _fresh_thesis(db_session, thesis_id).blind_confirmed is False
    confirmed = client.put(
        f"/api/v1/college/theses/{thesis_id}",
        headers=headers,
        json={"blind_confirmed": True},
    )
    assert confirmed.status_code == 200, confirmed.text

    old_report_rejected = client.post(
        f"/api/v1/college/theses/{thesis_id}/submit", headers=headers
    )
    assert old_report_rejected.status_code == 400
    assert old_report_rejected.json()["code"] == 40000
    assert old_report_rejected.json()["data"]["reason"] == (
        "main_thesis_changed_requires_new_plagiarism_report"
    )

    report_v2 = _upload(
        client,
        headers,
        thesis_id,
        "plagiarism_report",
        "report-v2.pdf",
        _make_pdf("report-v2"),
        mime="application/pdf",
    ).json()["data"]
    assert report_v2["version"] == 2
    final_submit = client.post(
        f"/api/v1/college/theses/{thesis_id}/submit", headers=headers
    )
    assert final_submit.status_code == 200, final_submit.text
    assert final_submit.json()["data"]["submission_version"] == 3

    db_session.expire_all()
    main_v1_row = db_session.get(ThesisFile, main_v1["id"])
    report_v1_row = db_session.get(ThesisFile, report_v1["id"])
    assert main_v1_row is not None and main_v1_row.is_current is False
    assert report_v1_row is not None and report_v1_row.is_current is False
    assert main_v1_row.replaced_by_id == main_v2["id"]
    assert report_v1_row.replaced_by_id == report_v2["id"]
    assert (
        _fresh_thesis(db_session, thesis_id).last_submitted_main_file_id
        == main_v2["id"]
    )
    assert (
        _fresh_thesis(db_session, thesis_id).last_submitted_plagiarism_file_id
        == report_v2["id"]
    )


def test_file_security_metadata_strip_zip_scan_and_attachment_soft_delete(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
) -> None:
    auth = _seed(client, db_session)
    headers = auth["college"]
    thesis_id = _create_thesis(client, headers)["id"]

    main = _upload(
        client,
        headers,
        thesis_id,
        "main_thesis",
        "盲审正文.pdf",
        _make_pdf("main", author="张三", title="秘密论文题目"),
        mime="application/pdf",
    )
    assert main.status_code == 200, main.text
    main_id = main.json()["data"]["id"]
    main_row = db_session.get(ThesisFile, main_id)
    assert main_row is not None
    settings = get_settings()
    storage = LocalFileStorage(settings.storage_root, settings.max_upload_size_bytes)
    with storage.open_stream(main_row.object_key) as stream:
        metadata = PdfReader(io.BytesIO(stream.read())).metadata
    assert metadata is None or (
        not metadata.get("/Author") and not metadata.get("/Title")
    )

    docx_upload = _upload(
        client,
        headers,
        thesis_id,
        "attachment",
        "附件说明.docx",
        _make_docx_with_identity("张三", "秘密标题"),
        mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert docx_upload.status_code == 200, docx_upload.text
    docx_id = docx_upload.json()["data"]["id"]
    docx_row = db_session.get(ThesisFile, docx_id)
    assert docx_row is not None
    with (
        storage.open_stream(docx_row.object_key) as stream,
        zipfile.ZipFile(io.BytesIO(stream.read())) as archive,
    ):
        core_xml = archive.read("docProps/core.xml").decode("utf-8")
    assert "张三" not in core_xml and "秘密标题" not in core_xml

    sensitive_zip = _upload(
        client,
        headers,
        thesis_id,
        "attachment",
        "附件.zip",
        _make_zip({"张三_实验数据.csv": b"1,2,3"}),
        mime="application/zip",
    )
    assert sensitive_zip.status_code == 400
    assert sensitive_zip.json()["code"] == 40002

    corrupt_zip = _upload(
        client,
        headers,
        thesis_id,
        "attachment",
        "损坏.zip",
        b"not-a-valid-zip",
        mime="application/zip",
    )
    assert corrupt_zip.status_code == 400
    assert corrupt_zip.json()["code"] == 40002

    wrong_role = _upload(
        client,
        headers,
        thesis_id,
        "main_thesis",
        "伪装正文.docx",
        _make_docx_with_identity("张三", "隐藏"),
    )
    assert wrong_role.status_code == 400
    assert wrong_role.json()["code"] == 40002

    deleted = client.delete(
        f"/api/v1/college/theses/{thesis_id}/files/{docx_id}", headers=headers
    )
    assert deleted.status_code == 200, deleted.text
    db_session.expire_all()
    docx_row = db_session.get(ThesisFile, docx_id)
    assert docx_row is not None and docx_row.is_current is False
    with storage.open_stream(docx_row.object_key) as stream:
        assert stream.read().startswith(b"PK")

    main_delete = client.delete(
        f"/api/v1/college/theses/{thesis_id}/files/{main_id}", headers=headers
    )
    assert main_delete.status_code == 409
    assert main_delete.json()["code"] == 40901


def test_csv_import_is_idempotent_and_ignores_soft_deleted_drafts(
    client: TestClient,
    db_session: Session,
) -> None:
    auth = _seed(client, db_session)
    headers = auth["college"]
    header = (
        "graduation_year,discipline_category,department,major,class_name,student_name,"
        "student_no,supervisor,title,abstract,plagiarism_rate\n"
    )
    first_csv = header + (
        "2026,工学,计算机学院,软件工程,软工2201,王小明,20220011,赵老师,论文一,摘要一,5.20\n"
        "2026,工学,计算机学院,软件工程,软工2201,陈小红,20220012,钱老师,论文二,摘要二,\n"
    )
    first = client.post(
        "/api/v1/college/theses/import-csv",
        headers=headers,
        files={"file": ("students.csv", first_csv.encode("utf-8"), "text/csv")},
    )
    assert first.status_code == 200, first.text
    assert first.json()["data"] == {"imported_count": 2, "failed_rows": []}

    second_csv = header + (
        "2026,工学,计算机学院,软件工程,软工2201,王小明,20220011,赵老师,重复导入,摘要,5.20\n"
        "2026,工学,计算机学院,软件工程,软工2201,周小蓝,20220013,孙老师,论文三,摘要三,2\n"
    )
    second = client.post(
        "/api/v1/college/theses/import-csv",
        headers=headers,
        files={"file": ("students.csv", second_csv.encode("utf-8"), "text/csv")},
    )
    assert second.status_code == 200, second.text
    second_data = second.json()["data"]
    assert second_data["imported_count"] == 1
    assert len(second_data["failed_rows"]) == 1
    assert second_data["failed_rows"][0]["row_no"] == 2
    assert "20220011" in second_data["failed_rows"][0]["reason"]

    first_thesis = db_session.scalar(
        select(Thesis).where(
            Thesis.college_id
            == _fresh_thesis_by_username(db_session, "cs_scu").college_id,
            Thesis.student_no == "20220011",
            Thesis.is_deleted.is_(False),
        )
    )
    assert first_thesis is not None
    deleted = client.delete(
        f"/api/v1/college/theses/{first_thesis.id}", headers=headers
    )
    assert deleted.status_code == 200, deleted.text

    reimport = client.post(
        "/api/v1/college/theses/import-csv",
        headers=headers,
        files={
            "file": (
                "reimport.csv",
                (
                    header
                    + "2026,工学,计算机学院,软件工程,软工2201,王小明,20220011,赵老师,重建草稿,摘要,5.20\n"
                ).encode("utf-8"),
                "text/csv",
            )
        },
    )
    assert reimport.status_code == 200, reimport.text
    assert reimport.json()["data"] == {"imported_count": 1, "failed_rows": []}

    bad_header = client.post(
        "/api/v1/college/theses/import-csv",
        headers=headers,
        files={"file": ("bad.csv", b"student_no,title\n20220099,x\n", "text/csv")},
    )
    assert bad_header.status_code == 400
    assert bad_header.json()["code"] == 40000

    bad_rows = client.post(
        "/api/v1/college/theses/import-csv",
        headers=headers,
        files={
            "file": (
                "bad_rows.csv",
                (
                    header
                    + "2026,未知门类,计算机学院,软件工程,软工2201,甲,20220071,赵老师,论文,摘要,1.00\n"
                    + "2026,工学,计算机学院,软件工程,软工2201,乙,20220072,赵老师,论文,摘要,1.234\n"
                ).encode("utf-8"),
                "text/csv",
            )
        },
    )
    assert bad_rows.status_code == 200, bad_rows.text
    assert bad_rows.json()["data"]["imported_count"] == 0
    assert [row["row_no"] for row in bad_rows.json()["data"]["failed_rows"]] == [2, 3]

    same_file_duplicates = header + (
        "2026,工学,计算机学院,软件工程,软工2201,甲,20220999,赵老师,首行,摘要,1.00\n"
        "2026,工学,计算机学院,软件工程,软工2201,乙,20220999,钱老师,重复一,摘要,1.00\n"
        "2026,工学,计算机学院,软件工程,软工2201,丙,20220999,孙老师,重复二,摘要,1.00\n"
        "2026,工学,计算机学院,软件工程,软工2201,丁,20220999,周老师,重复三,摘要,1.00\n"
    )
    duplicate_result = client.post(
        "/api/v1/college/theses/import-csv",
        headers=headers,
        files={
            "file": (
                "same_file_duplicates.csv",
                same_file_duplicates.encode("utf-8"),
                "text/csv",
            )
        },
    )
    assert duplicate_result.status_code == 200, duplicate_result.text
    duplicate_data = duplicate_result.json()["data"]
    assert duplicate_data["imported_count"] == 1
    assert [row["row_no"] for row in duplicate_data["failed_rows"]] == [3, 4, 5]
    assert all("20220999" in row["reason"] for row in duplicate_data["failed_rows"])


def _fresh_thesis_by_username(db: Session, username: str) -> SysUser:
    db.expire_all()
    user = db.scalar(select(SysUser).where(SysUser.username == username))
    assert user is not None
    return user


def test_cross_college_and_role_scope_are_denied(
    client: TestClient, db_session: Session
) -> None:
    auth = _seed(client, db_session)
    thesis_id = _create_thesis(client, auth["college"])["id"]
    own_file = _upload(
        client,
        auth["college"],
        thesis_id,
        "attachment",
        "本院待删附件.pdf",
        _make_pdf("own-file"),
        mime="application/pdf",
    )
    assert own_file.status_code == 200, own_file.text
    own_file_id = own_file.json()["data"]["id"]
    thesis = _fresh_thesis(db_session, thesis_id)
    jwc = _fresh_thesis_by_username(db_session, "jwc_scu")
    rect = RectificationRecord(
        thesis_id=thesis_id,
        school_id=thesis.school_id,
        college_id=thesis.college_id,
        issued_by=jwc.id,
        issue_note="跨院写权限测试",
        status="pending",
    )
    db_session.add(rect)
    db_session.commit()

    for response in (
        client.get(
            f"/api/v1/college/results/{thesis_id}", headers=auth["other_college"]
        ),
        client.put(
            f"/api/v1/college/theses/{thesis_id}",
            headers=auth["other_college"],
            json={"title": "越权修改"},
        ),
        client.delete(
            f"/api/v1/college/theses/{thesis_id}", headers=auth["other_college"]
        ),
        client.delete(
            f"/api/v1/college/theses/{thesis_id}/files/{own_file_id}",
            headers=auth["other_college"],
        ),
        client.post(
            f"/api/v1/college/theses/{thesis_id}/submit", headers=auth["other_college"]
        ),
        client.get(
            f"/api/v1/college/results/{thesis_id}/export-pdf",
            headers=auth["other_college"],
        ),
        _upload(
            client,
            auth["other_college"],
            thesis_id,
            "attachment",
            "越权附件.pdf",
            _make_pdf("forbidden"),
            mime="application/pdf",
        ),
        client.post(
            f"/api/v1/college/rectifications/{rect.id}/respond",
            headers=auth["other_college"],
            data={"response_note": "越权提交"},
            files={
                "rectification_thesis": (
                    "越权整改.pdf",
                    _make_pdf("forbidden-rectification"),
                    "application/pdf",
                )
            },
        ),
    ):
        assert response.status_code == 403, response.text
        assert response.json()["code"] == 40300

    academic = client.get("/api/v1/college/results", headers=auth["academic"])
    assert academic.status_code == 403
    assert academic.json()["code"] == 40300


def test_summary_quick_groups_latest_published_snapshot_and_redaction(
    client: TestClient,
    db_session: Session,
) -> None:
    auth = _seed(client, db_session)
    headers = auth["college"]
    college_user = _fresh_thesis_by_username(db_session, "cs_scu")
    other_user = _fresh_thesis_by_username(db_session, "ee_scu")
    leader = _fresh_thesis_by_username(db_session, "leader_01")
    assert college_user.school_id and college_user.college_id
    assert other_user.school_id and other_user.college_id

    by_status: dict[str, Thesis] = {}
    for index, status in enumerate(ThesisStatus, start=1):
        thesis = Thesis(
            thesis_code=f"T3-{index:02d}",
            school_id=college_user.school_id,
            college_id=college_user.college_id,
            uploader_user_id=college_user.id,
            title=f"论文-{status.value}",
            department="计算机学院",
            major="计算机科学与技术",
            class_name="计科2201",
            student_name=f"学生-{status.value}",
            student_no=f"2022{index:04d}",
            abstract="摘要",
            plagiarism_rate=Decimal("6.00"),
            status=status.value,
            graduation_year=2026,
            thesis_type="毕业论文",
            discipline_category="工学",
            supervisor="李老师",
            review_type="recheck" if status == ThesisStatus.REVIEWING else "initial",
            blind_confirmed=True,
        )
        db_session.add(thesis)
        by_status[status.value] = thesis
    for index, status in enumerate((ThesisStatus.DRAFT, ThesisStatus.PASSED), start=1):
        db_session.add(
            Thesis(
                thesis_code=f"EE-{index}",
                school_id=other_user.school_id,
                college_id=other_user.college_id,
                uploader_user_id=other_user.id,
                title=f"他院论文-{status.value}",
                student_name="他院学生",
                student_no=f"EE2022{index:04d}",
                status=status.value,
                graduation_year=2026,
            )
        )
    db_session.flush()

    db_session.add_all(
        [
            SchoolFeedback(
                thesis_id=by_status[ThesisStatus.PASSED.value].id,
                leader_user_id=leader.id,
                round_no=1,
                summary_comment="首轮反馈总结",
                avg_score_snapshot=Decimal("59.00"),
                grade_snapshot="D",
                status_snapshot="FAILED",
                expert_opinions_snapshot_json="[]",
                pushed_at=datetime(2026, 3, 1, 9, 0),
            ),
            SchoolFeedback(
                thesis_id=by_status[ThesisStatus.PASSED.value].id,
                leader_user_id=leader.id,
                round_no=2,
                summary_comment="最新轮反馈总结",
                avg_score_snapshot=Decimal("88.00"),
                grade_snapshot="B",
                status_snapshot="PASSED",
                expert_opinions_snapshot_json=json.dumps(
                    [
                        {
                            "expert_alias": "专家1",
                            "total_score": 88,
                            "grade": "B",
                            "grade_label": "良好",
                            "is_passed": True,
                            "veto_triggered": False,
                            "veto_reason": None,
                            "comment": "论证充分，建议通过。",
                            "real_name": "实名教授甲",
                            "organization": "保密单位",
                            "email": "secret@example.com",
                        }
                    ],
                    ensure_ascii=False,
                ),
                pushed_at=datetime(2026, 3, 10, 9, 0),
            ),
            SchoolFeedback(
                thesis_id=by_status[ThesisStatus.FAILED.value].id,
                leader_user_id=leader.id,
                round_no=1,
                summary_comment="未通过",
                avg_score_snapshot=Decimal("55.00"),
                grade_snapshot="D",
                status_snapshot="FAILED",
                expert_opinions_snapshot_json="[]",
                pushed_at=datetime(2026, 3, 2, 9, 0),
            ),
            SchoolFeedback(
                thesis_id=by_status[ThesisStatus.REVIEWING.value].id,
                leader_user_id=leader.id,
                round_no=1,
                summary_comment="复审期间仍展示首轮快照",
                avg_score_snapshot=Decimal("61.00"),
                grade_snapshot="C",
                status_snapshot="PASSED",
                expert_opinions_snapshot_json="[]",
                pushed_at=datetime(2026, 3, 3, 9, 0),
            ),
        ]
    )
    db_session.commit()

    summary = client.get(
        "/api/v1/college/results/summary?graduation_year=2026", headers=headers
    )
    assert summary.status_code == 200, summary.text
    assert summary.json()["data"] == {
        "draft_total": 1,
        "submitted_to_school_total": 13,
        "sampled_total": 9,
        "not_sampled_total": 1,
        "reviewed_total": 3,
        "rechecking_total": 1,
        "returned_total": 1,
        "rectifying_total": 1,
    }

    expected_groups = {
        "group:reviewing": {
            "SAMPLED",
            "REVIEWING",
            "REVIEWED_PENDING",
            "RECHECK_APPLIED",
        },
        "group:reviewed": {
            "PASSED",
            "FAILED",
            "RECTIFYING",
            "RECTIFIED",
            "RECTIFIED_CLOSED",
        },
        "group:failed": {
            "FAILED",
            "RECHECK_APPLIED",
            "RECTIFYING",
            "RECTIFIED",
            "RECTIFIED_CLOSED",
        },
        "group:not_sampled": {"NOT_SAMPLED"},
    }
    college_ids = {thesis.id for thesis in by_status.values()}
    for alias, expected_statuses in expected_groups.items():
        response = client.get(
            f"/api/v1/college/results?page_size=100&status={alias}", headers=headers
        )
        assert response.status_code == 200, response.text
        items = response.json()["data"]["items"]
        assert {item["status"] for item in items} == expected_statuses
        assert {item["id"] for item in items}.issubset(college_ids)
        assert response.json()["data"]["total"] == len(expected_statuses)

    exact = client.get("/api/v1/college/results?status=FAILED", headers=headers)
    assert exact.status_code == 200
    assert exact.json()["data"]["total"] == 1
    assert exact.json()["data"]["items"][0]["status"] == "FAILED"

    invalid = client.get(
        "/api/v1/college/results?status=group:unknown", headers=headers
    )
    assert invalid.status_code == 422
    assert invalid.json()["code"] == 42200

    passed_id = by_status[ThesisStatus.PASSED.value].id
    detail = client.get(f"/api/v1/college/results/{passed_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    data = detail.json()["data"]
    assert data["avg_score"] == 88.0
    assert data["grade"] == "B"
    assert data["latest_feedback"]["round_no"] == 2
    assert [row["round_no"] for row in data["published_feedback_history"]] == [1]
    assert set(data["latest_feedback"]["expert_opinions"][0]) == {
        "expert_alias",
        "total_score",
        "grade",
        "grade_label",
        "is_passed",
        "veto_triggered",
        "veto_reason",
        "comment",
    }
    serialized = json.dumps(data, ensure_ascii=False)
    assert "实名教授甲" not in serialized
    assert "保密单位" not in serialized
    assert "secret@example.com" not in serialized

    listed = client.get("/api/v1/college/results?keyword=论文-PASSED", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["data"]["total"] == 1
    assert listed.json()["data"]["items"][0]["avg_score"] == 88.0
    assert listed.json()["data"]["items"][0]["latest_feedback_round_no"] == 2


def test_snapshot_json_anomalies_log_warning_and_return_safe_detail(
    client: TestClient,
    db_session: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    auth = _seed(client, db_session)
    headers = auth["college"]
    thesis_id = _create_thesis(client, headers)["id"]
    leader = _fresh_thesis_by_username(db_session, "leader_01")

    invalid_json = SchoolFeedback(
        thesis_id=thesis_id,
        leader_user_id=leader.id,
        round_no=1,
        summary_comment="首轮异常快照",
        avg_score_snapshot=Decimal("60.00"),
        grade_snapshot="C",
        status_snapshot="PASSED",
        expert_opinions_snapshot_json="{broken-json",
        pushed_at=datetime(2026, 3, 1, 9, 0),
    )
    invalid_structure = SchoolFeedback(
        thesis_id=thesis_id,
        leader_user_id=leader.id,
        round_no=2,
        summary_comment="次轮结构异常快照",
        avg_score_snapshot=Decimal("70.00"),
        grade_snapshot="C",
        status_snapshot="PASSED",
        expert_opinions_snapshot_json='{"unexpected": true}',
        pushed_at=datetime(2026, 3, 2, 9, 0),
    )
    db_session.add_all([invalid_json, invalid_structure])
    db_session.commit()

    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="app.modules.college.service"):
        detail = client.get(f"/api/v1/college/results/{thesis_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    data = detail.json()["data"]
    assert data["latest_feedback"]["round_no"] == 2
    assert data["latest_feedback"]["expert_opinions"] == []
    assert data["published_feedback_history"][0]["round_no"] == 1
    assert data["published_feedback_history"][0]["expert_opinions"] == []

    messages = [
        record.getMessage()
        for record in caplog.records
        if record.name == "app.modules.college.service"
    ]
    assert any(
        "invalid expert_opinions_snapshot_json JSON" in message
        and f"feedback_id={invalid_json.id}" in message
        for message in messages
    )
    assert any(
        "invalid expert_opinions_snapshot_json structure" in message
        and f"feedback_id={invalid_structure.id}" in message
        for message in messages
    )
    assert not any(
        raw in message
        for raw in ("{broken-json", '{"unexpected": true}')
        for message in messages
    )


def test_snapshot_non_object_entries_are_skipped_with_warning(
    client: TestClient,
    db_session: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    auth = _seed(client, db_session)
    headers = auth["college"]
    thesis_id = _create_thesis(client, headers)["id"]
    leader = _fresh_thesis_by_username(db_session, "leader_01")

    feedback = SchoolFeedback(
        thesis_id=thesis_id,
        leader_user_id=leader.id,
        round_no=1,
        summary_comment="含非对象条目的快照",
        avg_score_snapshot=Decimal("80.00"),
        grade_snapshot="B",
        status_snapshot="PASSED",
        expert_opinions_snapshot_json=json.dumps(
            [
                {
                    "expert_alias": "专家1",
                    "total_score": 82.5,
                    "grade": "B",
                    "grade_label": "良好",
                    "is_passed": True,
                    "veto_triggered": False,
                    "veto_reason": None,
                    "comment": "结构完整",
                },
                "非对象条目原文标记",
                42,
            ],
            ensure_ascii=False,
        ),
        pushed_at=datetime(2026, 3, 3, 9, 0),
    )
    db_session.add(feedback)
    db_session.commit()

    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="app.modules.college.service"):
        detail = client.get(f"/api/v1/college/results/{thesis_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    opinions = detail.json()["data"]["latest_feedback"]["expert_opinions"]
    assert [item["expert_alias"] for item in opinions] == ["专家1"]
    assert opinions[0]["total_score"] == 82.5

    messages = [
        record.getMessage()
        for record in caplog.records
        if record.name == "app.modules.college.service"
    ]
    assert any(
        "invalid expert opinion entry" in message
        and f"feedback_id={feedback.id}" in message
        and "index=2" in message
        and "item_type=str" in message
        for message in messages
    )
    assert any(
        "invalid expert opinion entry" in message
        and f"feedback_id={feedback.id}" in message
        and "index=3" in message
        and "item_type=int" in message
        for message in messages
    )
    assert all("非对象条目原文标记" not in message for message in messages)


def test_snapshot_invalid_field_types_are_skipped_with_warning(
    client: TestClient,
    db_session: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    auth = _seed(client, db_session)
    headers = auth["college"]
    thesis_id = _create_thesis(client, headers)["id"]
    leader = _fresh_thesis_by_username(db_session, "leader_01")

    feedback = SchoolFeedback(
        thesis_id=thesis_id,
        leader_user_id=leader.id,
        round_no=1,
        summary_comment="含字段类型非法条目的快照",
        avg_score_snapshot=Decimal("78.00"),
        grade_snapshot="C",
        status_snapshot="PASSED",
        expert_opinions_snapshot_json=json.dumps(
            [
                {
                    "expert_alias": "专家1",
                    "total_score": "非法分值原文标记",
                    "comment": "类型非法",
                },
                {
                    "expert_alias": "专家2",
                    "total_score": 78.0,
                    "comment": "结构完整",
                },
            ],
            ensure_ascii=False,
        ),
        pushed_at=datetime(2026, 3, 4, 9, 0),
    )
    db_session.add(feedback)
    db_session.commit()

    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="app.modules.college.service"):
        detail = client.get(f"/api/v1/college/results/{thesis_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    opinions = detail.json()["data"]["latest_feedback"]["expert_opinions"]
    assert [item["expert_alias"] for item in opinions] == ["专家2"]
    assert opinions[0]["total_score"] == 78.0

    messages = [
        record.getMessage()
        for record in caplog.records
        if record.name == "app.modules.college.service"
    ]
    assert any(
        "invalid expert opinion fields" in message
        and f"feedback_id={feedback.id}" in message
        and "index=1" in message
        and "error_count=1" in message
        for message in messages
    )
    assert all("非法分值原文标记" not in message for message in messages)


def test_export_pdf_requires_feedback_and_excludes_expert_identity(
    client: TestClient,
    db_session: Session,
) -> None:
    auth = _seed(client, db_session)
    headers = auth["college"]
    thesis_id = _create_thesis(client, headers)["id"]

    missing = client.get(
        f"/api/v1/college/results/{thesis_id}/export-pdf", headers=headers
    )
    assert missing.status_code == 409
    assert missing.json()["code"] == 40901

    user = _fresh_thesis_by_username(db_session, "cs_scu")
    leader = _fresh_thesis_by_username(db_session, "leader_01")
    db_session.add(
        SchoolFeedback(
            thesis_id=thesis_id,
            leader_user_id=leader.id,
            round_no=1,
            summary_comment="组长反馈总结：请完善研究方法。",
            avg_score_snapshot=Decimal("78.50"),
            grade_snapshot="B",
            status_snapshot="PASSED",
            expert_opinions_snapshot_json=json.dumps(
                [
                    {
                        "expert_alias": "专家1",
                        "total_score": 78.5,
                        "grade": "B",
                        "grade_label": "良好",
                        "is_passed": True,
                        "veto_triggered": False,
                        "veto_reason": None,
                        "comment": "匿名评审意见",
                        "real_name": "实名教授甲",
                        "organization": "保密单位",
                        "email": "secret@example.com",
                    }
                ],
                ensure_ascii=False,
            ),
            pushed_at=datetime(2026, 3, 10, 9, 0),
        )
    )
    db_session.commit()
    assert user.college_id is not None

    exported = client.get(
        f"/api/v1/college/results/{thesis_id}/export-pdf", headers=headers
    )
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"].startswith("application/pdf")
    assert exported.content.startswith(b"%PDF-")
    reader = PdfReader(io.BytesIO(exported.content))
    text = "\n".join((page.extract_text() or "") for page in reader.pages)
    compacted = text.replace("\n", "")
    assert "基于契约的论文抽检系统研究" in text
    assert "组长反馈总结" in compacted
    assert "匿名评审意见" in compacted
    assert "实名教授甲" not in text
    assert "保密单位" not in text
    assert "secret@example.com" not in text


def test_rectification_list_respond_versions_preserve_main_and_notify(
    client: TestClient,
    db_session: Session,
) -> None:
    auth = _seed(client, db_session)
    headers = auth["college"]
    thesis_id = _create_thesis(client, headers)["id"]
    main = _upload(
        client,
        headers,
        thesis_id,
        "main_thesis",
        "原始盲审论文.pdf",
        _make_pdf("original-main"),
        mime="application/pdf",
    )
    assert main.status_code == 200, main.text
    main_id = main.json()["data"]["id"]

    jwc = _fresh_thesis_by_username(db_session, "jwc_scu")
    thesis = _fresh_thesis(db_session, thesis_id)
    thesis.status = ThesisStatus.RECTIFYING.value
    rect = RectificationRecord(
        thesis_id=thesis_id,
        school_id=thesis.school_id,
        college_id=thesis.college_id,
        issued_by=jwc.id,
        issue_note="请补充新版论文与整改说明",
        status="pending",
    )
    db_session.add(rect)
    db_session.commit()
    rect_id = rect.id

    listed = client.get(
        "/api/v1/college/rectifications?status=pending", headers=headers
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["data"]["total"] == 1
    item = listed.json()["data"]["items"][0]
    assert item["id"] == rect_id
    assert item["thesis_id"] == thesis_id
    assert item["submit_version"] == 0

    missing_file = client.post(
        f"/api/v1/college/rectifications/{rect_id}/respond",
        headers=headers,
        data={"response_note": "已整改"},
    )
    assert missing_file.status_code == 422
    assert missing_file.json()["code"] == 42200

    non_pdf = client.post(
        f"/api/v1/college/rectifications/{rect_id}/respond",
        headers=headers,
        data={"response_note": "已整改"},
        files={
            "rectification_thesis": (
                "整改论文.docx",
                _make_docx_with_identity("张三", "整改"),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert non_pdf.status_code == 400
    assert non_pdf.json()["code"] == 40002

    blank_note = client.post(
        f"/api/v1/college/rectifications/{rect_id}/respond",
        headers=headers,
        data={"response_note": "   "},
        files={
            "rectification_thesis": (
                "整改论文.pdf",
                _make_pdf("rect-v1"),
                "application/pdf",
            )
        },
    )
    assert blank_note.status_code == 422
    assert blank_note.json()["code"] == 42200

    multipart_files = [
        (
            "rectification_thesis",
            ("整改论文v1.pdf", _make_pdf("rect-v1"), "application/pdf"),
        ),
        (
            "rectification_attachments",
            ("整改佐证1.pdf", _make_pdf("note-1"), "application/pdf"),
        ),
        (
            "rectification_attachments",
            ("整改佐证2.pdf", _make_pdf("note-2"), "application/pdf"),
        ),
    ]
    responded = client.post(
        f"/api/v1/college/rectifications/{rect_id}/respond",
        headers=headers,
        data={"response_note": "已按整改要求更新论文。"},
        files=multipart_files,
    )
    assert responded.status_code == 200, responded.text
    assert responded.json()["data"] == {
        "rectification_id": rect_id,
        "submit_version": 1,
        "status": "submitted",
        "thesis_status": "RECTIFIED",
    }

    db_session.expire_all()
    rect_row = db_session.get(RectificationRecord, rect_id)
    assert rect_row is not None
    assert rect_row.submit_version == 1 and rect_row.status == "submitted"
    assert _fresh_thesis(db_session, thesis_id).status == "RECTIFIED"
    main_row = db_session.get(ThesisFile, main_id)
    assert main_row is not None and main_row.is_current is True
    rect_files = list(
        db_session.scalars(
            select(ThesisFile)
            .where(
                ThesisFile.thesis_id == thesis_id,
                ThesisFile.file_role == "rectification_thesis",
            )
            .order_by(ThesisFile.version)
        )
    )
    assert len(rect_files) == 1
    assert rect_files[0].version == 1 and rect_files[0].is_current is True
    attachment_rows = list(
        db_session.scalars(
            select(ThesisFile).where(
                ThesisFile.thesis_id == thesis_id,
                ThesisFile.file_role == "rectification_attachment",
            )
        )
    )
    assert len(attachment_rows) == 2
    assert all(row.is_current for row in attachment_rows)

    notices = list(
        db_session.scalars(
            select(Notification).where(
                Notification.recipient_user_id == jwc.id,
                Notification.related_thesis_id == thesis_id,
                Notification.category == "rectification_submitted",
            )
        )
    )
    assert len(notices) == 1
    audit = db_session.scalar(
        select(AuditLog)
        .where(
            AuditLog.resource_type == "thesis", AuditLog.resource_id == str(thesis_id)
        )
        .order_by(AuditLog.id.desc())
    )
    assert audit is not None
    assert audit.actor_role == "college"
    assert json.loads(audit.detail_json)["from_status"] == "RECTIFYING"
    assert json.loads(audit.detail_json)["to_status"] == "RECTIFIED"

    # 教务处退回重改后，提交版本递增且保留上一版整改论文。
    thesis_redo = _fresh_thesis(db_session, thesis_id)
    rect_row.status = "pending"
    thesis_redo.status = ThesisStatus.RECTIFYING.value
    db_session.commit()
    second = client.post(
        f"/api/v1/college/rectifications/{rect_id}/respond",
        headers=headers,
        data={"response_note": "补充新版整改论文。"},
        files={
            "rectification_thesis": (
                "整改论文v2.pdf",
                _make_pdf("rect-v2"),
                "application/pdf",
            )
        },
    )
    assert second.status_code == 200, second.text
    assert second.json()["data"]["submit_version"] == 2

    db_session.expire_all()
    rect_files = list(
        db_session.scalars(
            select(ThesisFile)
            .where(
                ThesisFile.thesis_id == thesis_id,
                ThesisFile.file_role == "rectification_thesis",
            )
            .order_by(ThesisFile.version)
        )
    )
    assert [row.version for row in rect_files] == [1, 2]
    assert rect_files[0].is_current is False
    assert rect_files[0].replaced_by_id == rect_files[1].id
    assert rect_files[1].is_current is True
    assert db_session.get(ThesisFile, main_id).is_current is True

    replay = client.post(
        f"/api/v1/college/rectifications/{rect_id}/respond",
        headers=headers,
        data={"response_note": "重复提交"},
        files={
            "rectification_thesis": (
                "整改论文v3.pdf",
                _make_pdf("rect-v3"),
                "application/pdf",
            )
        },
    )
    assert replay.status_code == 409
    assert replay.json()["code"] == 40901


def test_college_main_pdf_fail_closed_rejects_unparseable_without_file(
    client: TestClient,
    db_session: Session,
) -> None:
    auth = _seed(client, db_session)
    headers = auth["college"]
    thesis_id = _create_thesis(client, headers)["id"]

    rejected = _upload(
        client,
        headers,
        thesis_id,
        "main_thesis",
        "损坏盲审论文.pdf",
        b"%PDF-1.4 broken",
        mime="application/pdf",
    )
    assert rejected.status_code == 400
    assert rejected.json()["code"] == 40002

    db_session.expire_all()
    thesis = _fresh_thesis(db_session, thesis_id)
    assert thesis.blind_confirmed is True
    assert list(db_session.scalars(select(ThesisFile))) == []
    stored_files = [
        item for item in Path(get_settings().storage_root).rglob("*") if item.is_file()
    ]
    assert stored_files == []


def test_rectification_pdf_fail_closed_and_zip_scan_rollback(
    client: TestClient,
    db_session: Session,
) -> None:
    auth = _seed(client, db_session)
    headers = auth["college"]
    thesis_id = _create_thesis(client, headers)["id"]
    jwc = _fresh_thesis_by_username(db_session, "jwc_scu")
    thesis = _fresh_thesis(db_session, thesis_id)
    thesis.status = ThesisStatus.RECTIFYING.value
    rect = RectificationRecord(
        thesis_id=thesis_id,
        school_id=thesis.school_id,
        college_id=thesis.college_id,
        issued_by=jwc.id,
        issue_note="请提交可解析的新版整改论文与合规佐证",
        status="pending",
    )
    db_session.add(rect)
    db_session.commit()
    rect_id = rect.id

    # 不可解析 PDF 在落盘和状态变更前即被拒绝。
    broken = client.post(
        f"/api/v1/college/rectifications/{rect_id}/respond",
        headers=headers,
        data={"response_note": "已整改"},
        files={
            "rectification_thesis": (
                "损坏整改论文.pdf",
                b"%PDF-1.4 broken",
                "application/pdf",
            )
        },
    )
    assert broken.status_code == 400
    assert broken.json()["code"] == 40002

    # 佐证 ZIP 命中最终身份关键词，整个整改事务回滚并清理已写文件。
    sensitive_zip = client.post(
        f"/api/v1/college/rectifications/{rect_id}/respond",
        headers=headers,
        data={"response_note": "已整改"},
        files=[
            (
                "rectification_thesis",
                ("新版整改论文.pdf", _make_pdf("rect-clean"), "application/pdf"),
            ),
            (
                "rectification_attachments",
                (
                    "整改佐证.zip",
                    _make_zip({"张三_整改佐证.txt": b"proof"}),
                    "application/zip",
                ),
            ),
        ],
    )
    assert sensitive_zip.status_code == 400
    assert sensitive_zip.json()["code"] == 40002

    # ZIP 内路径穿越同属 fail-closed，且不影响此前状态。
    traversal_zip = client.post(
        f"/api/v1/college/rectifications/{rect_id}/respond",
        headers=headers,
        data={"response_note": "已整改"},
        files=[
            (
                "rectification_thesis",
                ("新版整改论文.pdf", _make_pdf("rect-clean-2"), "application/pdf"),
            ),
            (
                "rectification_attachments",
                (
                    "整改佐证-穿越.zip",
                    _make_zip({"../evil.txt": b"x"}),
                    "application/zip",
                ),
            ),
        ],
    )
    assert traversal_zip.status_code == 400
    assert traversal_zip.json()["code"] == 40002

    db_session.expire_all()
    rect_row = db_session.get(RectificationRecord, rect_id)
    assert rect_row is not None
    assert rect_row.status == "pending"
    assert rect_row.submit_version == 0
    assert _fresh_thesis(db_session, thesis_id).status == "RECTIFYING"
    assert list(db_session.scalars(select(ThesisFile))) == []
    assert [
        item for item in Path(get_settings().storage_root).rglob("*") if item.is_file()
    ] == []

    # 合法整改 PDF 提交成功，且落盘副本已清除文档属性元数据。
    accepted = client.post(
        f"/api/v1/college/rectifications/{rect_id}/respond",
        headers=headers,
        data={"response_note": "已提交合规新版整改论文"},
        files={
            "rectification_thesis": (
                "新版整改论文.pdf",
                _make_pdf("rect-clean-final", author="张三", title="秘密标题"),
                "application/pdf",
            )
        },
    )
    assert accepted.status_code == 200, accepted.text
    db_session.expire_all()
    stored_row = db_session.scalar(
        select(ThesisFile).where(
            ThesisFile.thesis_id == thesis_id,
            ThesisFile.file_role == "rectification_thesis",
        )
    )
    assert stored_row is not None
    stored_pdf = PdfReader(
        io.BytesIO(
            (Path(get_settings().storage_root) / stored_row.object_key).read_bytes()
        )
    )
    assert stored_pdf.metadata is None or not stored_pdf.metadata.get("/Author")


def test_college_submit_notifies_all_enabled_academic_affairs_and_audits_college(
    client: TestClient,
    db_session: Session,
) -> None:
    auth = _seed(client, db_session)
    headers = auth["college"]
    thesis_id = _create_thesis(client, headers)["id"]
    thesis = _fresh_thesis(db_session, thesis_id)
    jwc = _fresh_thesis_by_username(db_session, "jwc_scu")
    jwc_second = SysUser(
        username="jwc_scu_second",
        password_hash="h",
        role=UserRole.ACADEMIC_AFFAIRS.value,
        school_id=thesis.school_id,
        real_name="教务处第二账号",
        must_change_password=False,
        status=1,
    )
    jwc_disabled = SysUser(
        username="jwc_scu_disabled",
        password_hash="h",
        role=UserRole.ACADEMIC_AFFAIRS.value,
        school_id=thesis.school_id,
        real_name="教务处停用账号",
        must_change_password=False,
        status=0,
    )
    db_session.add_all([jwc_second, jwc_disabled])
    db_session.commit()

    assert (
        _upload(
            client, headers, thesis_id, "main_thesis", "盲审论文.pdf", _make_pdf("main")
        ).status_code
        == 200
    )
    assert (
        _upload(
            client,
            headers,
            thesis_id,
            "plagiarism_report",
            "查重报告.pdf",
            _make_pdf("report"),
        ).status_code
        == 200
    )
    confirmed = client.put(
        f"/api/v1/college/theses/{thesis_id}",
        headers=headers,
        json={"blind_confirmed": True},
    )
    assert confirmed.status_code == 200, confirmed.text
    submitted = client.post(
        f"/api/v1/college/theses/{thesis_id}/submit", headers=headers
    )
    assert submitted.status_code == 200, submitted.text

    db_session.expire_all()
    notices = list(
        db_session.scalars(
            select(Notification).where(
                Notification.related_thesis_id == thesis_id,
                Notification.category == "college_submission",
            )
        )
    )
    assert {notice.recipient_user_id for notice in notices} == {jwc.id, jwc_second.id}
    assert jwc_disabled.id not in {notice.recipient_user_id for notice in notices}
    audit = db_session.scalar(
        select(AuditLog).where(
            AuditLog.resource_type == "thesis",
            AuditLog.resource_id == str(thesis_id),
            AuditLog.action == "thesis_status_transition",
        )
    )
    assert audit is not None
    assert audit.actor_role == "college"
    assert audit.actor_user_id is not None
    assert json.loads(audit.detail_json)["from_status"] == "DRAFT"
    assert json.loads(audit.detail_json)["to_status"] == "PENDING_SCHOOL"
