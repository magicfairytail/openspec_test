"""YYY-28 foundation-amendment 后续修补回归测试（Reviewer 重要项 1–4 + T2 规格缺口 + 建议项）。"""

from __future__ import annotations

import io
import json
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.core.audit import transition_thesis_status
from app.core.config import get_settings
from app.core.enums import ThesisStatus, UserRole
from app.core.exceptions import BadRequestError, ConflictError, ForbiddenError, NotFoundError, ServiceUnavailableError
from app.core.notifier import (
    notify_expert_leaders,
    resolve_leader_notification_recipients,
    resolve_round_dispatch_leaders,
    scan_overdue_failed_theses,
)
from app.core.review_dispatch import create_review_assignment
from app.core.security import hash_password, hmac_index, verify_password
from app.core.state_machine import SYSTEM_ACTOR_ROLE, assert_thesis_transition
from app.core.storage import (
    LocalFileStorage,
    ZipEntrySpec,
    build_thesis_sensitive_keywords,
    strip_docx_metadata,
    strip_pdf_metadata,
)
from app.core.verification import get_verification_provider, issue_verification_code
from app.db.seed import DEFAULT_DEV_PASSWORD, seed_database
from app.models.governance import AccessLog, AuditLog, Notification, SchoolFeedback
from app.models.org_user import College, School, SysUser, VerificationCode
from app.models.review import ReviewAssignment
from app.models.thesis import Thesis
from app.modules.auth.schemas import ForgotPasswordResetRequest
from app.modules.auth.service import reset_forgot_password

BACKEND_DIR = Path(__file__).resolve().parents[1]


# ---------------- helpers ----------------


def _login(tc: TestClient, account: str, password: str = DEFAULT_DEV_PASSWORD):
    return tc.post("/api/v1/auth/login", json={"account": account, "password": password, "remember_me": False})


def _run_alembic(db_url: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", "-x", f"url={db_url}", *args],
        cwd=str(BACKEND_DIR),
        capture_output=True,
        text=True,
        check=False,
    )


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
        supervisor="李老师",
        status=status,
        **extra,
    )
    db.add(thesis)
    db.flush()
    return thesis


def _make_pdf(text_content: str = "sample", author: str | None = None, title: str | None = None) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    if author:
        c.setAuthor(author)
    if title:
        c.setTitle(title)
    c.drawString(72, 720, text_content)
    c.save()
    return buf.getvalue()


def _make_zip(name_to_content: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in name_to_content.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _make_docx_with_identity_parts() -> bytes:
    core_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<dc:creator>张三</dc:creator><cp:lastModifiedBy>李四</cp:lastModifiedBy>"
        "<dc:title>秘密标题</dc:title></cp:coreProperties>"
    )
    app_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
        "<Application>Microsoft Office Word</Application><Company>示例大学</Company><Manager>王五</Manager>"
        "</Properties>"
    )
    custom_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/custom-properties" '
        'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
        '<property fmtid="{D5CDD505-2E9C-101B-9397-08002B2CF9AE}" pid="2" name="Author">'
        "<vt:lpwstr>赵六</vt:lpwstr></property></Properties>"
    )
    comments_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:comments xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:comment w:id="0" w:author="张三" w:initials="张"><w:p><w:r><w:t>批注正文</w:t></w:r></w:p></w:comment>'
        "</w:comments>"
    )
    people_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w15:people xmlns:w15="http://schemas.microsoft.com/office/word/2012/wordml">'
        '<w15:person w15:author="李四"><w15:presenceInfo w15:userId="李四"/></w15:person>'
        "</w15:people>"
    )
    return _make_zip(
        {
            "word/document.xml": b"<w:document>\xe6\xad\xa3\xe6\x96\x87</w:document>",
            "docProps/core.xml": core_xml.encode("utf-8"),
            "docProps/app.xml": app_xml.encode("utf-8"),
            "docProps/custom.xml": custom_xml.encode("utf-8"),
            "word/comments.xml": comments_xml.encode("utf-8"),
            "word/people.xml": people_xml.encode("utf-8"),
        }
    )


# ---------------- 1. 0002 迁移：存量 verification_codes 明文邮箱目标哈希刷新 ----------------


def test_0002_migration_hashes_legacy_email_verification_targets(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'legacy_codes.db').as_posix()}"
    p = _run_alembic(db_url, "upgrade", "0001_initial_schema")
    assert p.returncode == 0, p.stderr

    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO verification_codes (channel, target, purpose, code_hash, expires_at, used_at, "
                "created_at, updated_at) VALUES "
                "('email', 'Legacy.User@Example.COM', 'reset_pwd', 'codehash-1', '2026-01-01 00:05:00', NULL, "
                "'2026-01-01 00:00:00', '2026-01-01 00:00:00'), "
                "('sms', '13800001111', 'bind_phone', 'codehash-2', '2026-01-01 00:05:00', NULL, "
                "'2026-01-01 00:00:00', '2026-01-01 00:00:00')"
            )
        )

    p_up = _run_alembic(db_url, "upgrade", "head")
    assert p_up.returncode == 0, p_up.stderr

    with engine.begin() as conn:
        rows = conn.execute(
            text("SELECT channel, target FROM verification_codes ORDER BY id")
        ).fetchall()
    assert len(rows) == 2
    email_target = rows[0][1]
    assert "@" not in email_target
    assert email_target == hmac_index("legacy.user@example.com")
    assert rows[0][1] != "Legacy.User@Example.COM"
    # 手机通道存量目标不属于本次邮箱明文迁移范围
    assert rows[1][1] == "13800001111"
    engine.dispose()


# ---------------- 2. 双盲元数据剥离 fail-closed 与覆盖补全 ----------------


def test_storage_pdf_fail_closed_and_docx_full_identity_stripping(tmp_path: Path) -> None:
    storage = LocalFileStorage(root_dir=tmp_path / "uploads", max_size_bytes=5 * 1024 * 1024)

    # 无法解析的 PDF 不得原样放行：函数与上传入口均返回 40002
    with pytest.raises(BadRequestError) as raw_pdf_exc:
        strip_pdf_metadata(b"%PDF-1.4 broken")
    assert raw_pdf_exc.value.code == 40002
    with pytest.raises(BadRequestError) as upload_pdf_exc:
        storage.save("损坏论文.pdf", b"%PDF-1.4 broken", file_role="main_thesis")
    assert upload_pdf_exc.value.code == 40002

    # .docx 同步清理 core/app/custom 属性与批注作者/people 名单
    docx = _make_docx_with_identity_parts()
    meta = storage.save("附件说明.docx", docx, file_role="attachment")
    with storage.open_stream(meta.object_key) as stream:
        stored_docx = stream.read()
    with zipfile.ZipFile(io.BytesIO(stored_docx)) as zf:
        names = set(zf.namelist())
        assert {"docProps/core.xml", "docProps/app.xml", "docProps/custom.xml", "word/comments.xml", "word/people.xml"} <= names
        for part_name in ("docProps/core.xml", "docProps/app.xml", "docProps/custom.xml", "word/comments.xml", "word/people.xml"):
            content = zf.read(part_name).decode("utf-8")
            for sensitive in ("张三", "李四", "王五", "赵六", "示例大学"):
                assert sensitive not in content, (part_name, sensitive)
        # 非身份字段保持
        assert "Microsoft Office Word" in zf.read("docProps/app.xml").decode("utf-8")
        assert "批注正文" in zf.read("word/comments.xml").decode("utf-8")
    stripped = strip_docx_metadata(docx)
    with zipfile.ZipFile(io.BytesIO(stripped)) as zf:
        assert "张三" not in zf.read("word/comments.xml").decode("utf-8")
        assert "示例大学" not in zf.read("docProps/app.xml").decode("utf-8")
        assert "赵六" not in zf.read("docProps/custom.xml").decode("utf-8")


def test_blind_zip_strips_metadata_from_all_pdf_and_docx_entries(tmp_path: Path) -> None:
    storage = LocalFileStorage(root_dir=tmp_path / "uploads", max_size_bytes=5 * 1024 * 1024)

    # 附件 PDF 落盘不剥离；双盲打包时统一二次剥离
    att_pdf_meta = storage.save(
        "附件一.pdf",
        _make_pdf("attachment pdf", author="张三", title="秘密附件"),
        "application/pdf",
        file_role="attachment",
    )
    with storage.open_stream(att_pdf_meta.object_key) as stream:
        assert PdfReader(io.BytesIO(stream.read())).metadata.get("/Author") == "张三"

    # 手工写入带身份元数据的 .docx（模拟历史存量/绕过落盘入口），双盲打包必须二次剥离
    raw_docx = _make_docx_with_identity_parts()
    manual_path = storage.root_dir / "legacy_attachment.docx"
    manual_path.write_bytes(raw_docx)

    entries = [
        ZipEntrySpec(object_key=att_pdf_meta.object_key, arcname="附件一.pdf", file_role="attachment"),
        ZipEntrySpec(object_key="legacy_attachment.docx", arcname="说明.docx", file_role="attachment"),
    ]
    blind_stream = storage.build_thesis_zip_stream(entries, blind_mode=True, thesis_code="ANON-Y28")
    with zipfile.ZipFile(blind_stream) as zf:
        names = zf.namelist()
        assert len(names) == 2
        assert all(name.startswith("ANON-Y28") for name in names)
        pdf_name = [name for name in names if name.endswith(".pdf")][0]
        docx_name = [name for name in names if name.endswith(".docx")][0]
        blind_pdf_meta = PdfReader(io.BytesIO(zf.read(pdf_name))).metadata
        assert blind_pdf_meta is None or not blind_pdf_meta.get("/Author")
        with zipfile.ZipFile(io.BytesIO(zf.read(docx_name))) as docx_zip:
            assert "张三" not in docx_zip.read("docProps/core.xml").decode("utf-8")
            assert "示例大学" not in docx_zip.read("docProps/app.xml").decode("utf-8")
            assert "张三" not in docx_zip.read("word/comments.xml").decode("utf-8")

    # 非盲打包保持原样
    full_stream = storage.build_thesis_zip_stream(entries, blind_mode=False)
    with zipfile.ZipFile(full_stream) as zf:
        assert PdfReader(io.BytesIO(zf.read("附件一.pdf"))).metadata.get("/Author") == "张三"


# ---------------- 3. .zip 敏感词扫描禁止跳过 ----------------


def test_zip_sensitive_scan_requires_keywords_and_thesis_keyword_helper(tmp_path: Path, db_session: Session) -> None:
    storage = LocalFileStorage(root_dir=tmp_path / "uploads", max_size_bytes=5 * 1024 * 1024)
    payload = _make_zip({"data.txt": b"ok"})

    # 未提供关键词 / 空关键词：直接拒绝，不允许跳过扫描
    with pytest.raises(BadRequestError) as none_exc:
        storage.save("附件.zip", payload, file_role="attachment")
    assert none_exc.value.code == 40002
    with pytest.raises(BadRequestError) as empty_exc:
        storage.save("附件.zip", payload, file_role="attachment", sensitive_keywords=["  ", ""])
    assert empty_exc.value.code == 40002

    # 由论文身份字段默认组装关键词
    school, college, user = _make_org(db_session, "kw")
    thesis = _make_thesis(db_session, school, college, user, "KW-1", status="SAMPLED")
    keywords = build_thesis_sensitive_keywords(
        thesis, school_name=school.school_name, college_name=college.college_name
    )
    assert {"张三", "20220001", "李老师", school.school_name, college.college_name} <= set(keywords)

    hit_payload = _make_zip({"张三_实验数据.csv": b"1,2,3"})
    with pytest.raises(BadRequestError) as hit_exc:
        storage.save("附件.zip", hit_payload, file_role="attachment", sensitive_keywords=keywords)
    assert hit_exc.value.code == 40002
    stored = storage.save("附件.zip", payload, file_role="attachment", sensitive_keywords=keywords)
    assert stored.file_size > 0


# ---------------- 4. review_assignments 重复派发服务守卫 ----------------


def test_review_assignment_dispatch_guard_blocks_duplicate_active_and_allows_after_cancel(
    db_session: Session,
) -> None:
    school, college, user = _make_org(db_session, "disp")
    thesis = _make_thesis(db_session, school, college, user, "DISP-1", status="SAMPLED")
    expert = SysUser(
        username="expert_disp",
        password_hash="h",
        role=UserRole.EXPERT.value,
        must_change_password=False,
    )
    leader = SysUser(
        username="leader_disp",
        password_hash="h",
        role=UserRole.EXPERT_LEADER.value,
        must_change_password=False,
    )
    db_session.add_all([expert, leader])
    db_session.flush()

    first = create_review_assignment(
        db_session,
        thesis_id=thesis.id,
        expert_user_id=expert.id,
        assigned_by=leader.id,
        round_no=1,
    )
    db_session.commit()
    assert first.status == "pending"

    # 同一 (thesis, expert, round) 非 cancelled 记录存在时禁止重复派发
    with pytest.raises(ConflictError) as dup_exc:
        create_review_assignment(
            db_session,
            thesis_id=thesis.id,
            expert_user_id=expert.id,
            assigned_by=leader.id,
            round_no=1,
        )
    assert dup_exc.value.code == 40901
    db_session.rollback()
    all_rows = list(db_session.scalars(select(ReviewAssignment).where(ReviewAssignment.thesis_id == thesis.id)))
    assert len(all_rows) == 1

    # 不同轮次 / 不同专家允许
    round2 = create_review_assignment(
        db_session, thesis_id=thesis.id, expert_user_id=expert.id, assigned_by=leader.id, round_no=2
    )
    other_expert = SysUser(
        username="expert_disp_2", password_hash="h", role=UserRole.EXPERT.value, must_change_password=False
    )
    db_session.add(other_expert)
    db_session.flush()
    same_round_other = create_review_assignment(
        db_session, thesis_id=thesis.id, expert_user_id=other_expert.id, assigned_by=leader.id, round_no=1
    )
    db_session.commit()
    assert round2.round_no == 2 and same_round_other.expert_user_id == other_expert.id

    # 原记录 cancelled 后允许重新派发
    first.status = "cancelled"
    db_session.add(first)
    db_session.commit()
    replacement = create_review_assignment(
        db_session, thesis_id=thesis.id, expert_user_id=expert.id, assigned_by=leader.id, round_no=1
    )
    db_session.commit()
    assert replacement.id != first.id and replacement.status == "pending"
    active_rows = list(
        db_session.scalars(
            select(ReviewAssignment).where(
                ReviewAssignment.thesis_id == thesis.id,
                ReviewAssignment.expert_user_id == expert.id,
                ReviewAssignment.round_no == 1,
                ReviewAssignment.status != "cancelled",
            )
        )
    )
    assert len(active_rows) == 1

    # 论文不存在 -> 40400
    with pytest.raises(NotFoundError) as missing_exc:
        create_review_assignment(
            db_session, thesis_id=999999, expert_user_id=expert.id, assigned_by=leader.id, round_no=1
        )
    assert missing_exc.value.code == 40400


# ---------------- 5. 多组长通知路由 ----------------


def test_multi_leader_notification_routing_broadcast_and_round_fallback(db_session: Session) -> None:
    school, college, uploader = _make_org(db_session, "lead")
    leader_a = SysUser(
        username="leader_a", password_hash="h", role=UserRole.EXPERT_LEADER.value,
        must_change_password=False, status=1,
    )
    leader_b = SysUser(
        username="leader_b", password_hash="h", role=UserRole.EXPERT_LEADER.value,
        must_change_password=False, status=1,
    )
    leader_disabled = SysUser(
        username="leader_disabled", password_hash="h", role=UserRole.EXPERT_LEADER.value,
        must_change_password=False, status=0,
    )
    expert = SysUser(
        username="expert_route", password_hash="h", role=UserRole.EXPERT.value,
        must_change_password=False, status=1,
    )
    db_session.add_all([leader_a, leader_b, leader_disabled, expert])
    db_session.flush()

    # 新批次 / 复审获批：通知全体启用组长（排除禁用组长与其他角色）
    for scenario in ("new_batch", "recheck_approved"):
        recipients = resolve_leader_notification_recipients(db_session, scenario)
        assert {u.id for u in recipients} == {leader_a.id, leader_b.id}
        created = notify_expert_leaders(
            db_session,
            scenario,
            category=scenario,
            title=f"场景-{scenario}",
            content="通知内容",
            channels=("in_app",),
        )
        assert {n.recipient_user_id for n in created} == {leader_a.id, leader_b.id}

    # 在途撤单 / 全员交卷：优先当轮派发组长
    thesis = _make_thesis(db_session, school, college, uploader, "LEAD-R1", status="REVIEWING")
    db_session.add(
        ReviewAssignment(
            thesis_id=thesis.id, expert_user_id=expert.id, assigned_by=leader_a.id, round_no=1, status="submitted"
        )
    )
    db_session.flush()
    assert {u.id for u in resolve_round_dispatch_leaders(db_session, thesis.id, 1)} == {leader_a.id}
    for scenario in ("in_transit_cancel", "all_submitted"):
        recipients = resolve_leader_notification_recipients(
            db_session, scenario, thesis_id=thesis.id, round_no=1
        )
        assert {u.id for u in recipients} == {leader_a.id}

    # 当轮派发组长被禁用 / 不存在启用组长时兜底全体启用组长
    thesis_fallback = _make_thesis(db_session, school, college, uploader, "LEAD-R2", status="REVIEWING")
    db_session.add(
        ReviewAssignment(
            thesis_id=thesis_fallback.id,
            expert_user_id=expert.id,
            assigned_by=leader_disabled.id,
            round_no=1,
            status="pending",
        )
    )
    # 已取消派发不计入当轮派发组长
    db_session.add(
        ReviewAssignment(
            thesis_id=thesis_fallback.id,
            expert_user_id=expert.id,
            assigned_by=leader_b.id,
            round_no=1,
            status="cancelled",
        )
    )
    db_session.flush()
    fallback = resolve_leader_notification_recipients(
        db_session, "in_transit_cancel", thesis_id=thesis_fallback.id, round_no=1
    )
    assert {u.id for u in fallback} == {leader_a.id, leader_b.id}
    fallback_created = notify_expert_leaders(
        db_session,
        "all_submitted",
        category="all_submitted",
        title="全员交卷兜底",
        content="通知内容",
        thesis_id=thesis_fallback.id,
        round_no=1,
        channels=("in_app",),
    )
    assert {n.recipient_user_id for n in fallback_created} == {leader_a.id, leader_b.id}

    # 轮次类场景缺少 thesis_id/round_no、未知场景均返回 40000
    with pytest.raises(BadRequestError):
        resolve_leader_notification_recipients(db_session, "in_transit_cancel")
    with pytest.raises(BadRequestError):
        resolve_leader_notification_recipients(db_session, "unknown_scenario")


# ---------------- 6. 登录写入 access_logs ----------------


def test_login_writes_access_log_with_ip_hash_without_audit_pollution(
    client: TestClient, db_session: Session
) -> None:
    seed_database(db_session)
    user = db_session.scalar(select(SysUser).where(SysUser.username == "jwc_scu"))
    assert user is not None

    audit_before = len(list(db_session.scalars(select(AuditLog))))
    access_before = len(list(db_session.scalars(select(AccessLog))))

    # 登录失败不写访问日志
    bad = _login(client, "jwc_scu", "WrongPass@123")
    assert bad.status_code == 401
    assert len(list(db_session.scalars(select(AccessLog)))) == access_before

    resp = _login(client, "jwc_scu")
    assert resp.status_code == 200
    logs = list(db_session.scalars(select(AccessLog)))
    assert len(logs) == access_before + 1
    login_log = logs[-1]
    assert login_log.user_id == user.id
    assert login_log.role == UserRole.ACADEMIC_AFFAIRS.value
    assert login_log.event_type == "login"
    assert login_log.path == "/api/v1/auth/login"
    assert login_log.ip_hash == hmac_index("testclient")
    assert login_log.ip_hash != "testclient"
    assert len(login_log.ip_hash) == 64
    # 不污染 audit_logs
    assert len(list(db_session.scalars(select(AuditLog)))) == audit_before


# ---------------- 7. 逾期催办收窄为站内 + 邮件 ----------------


def test_overdue_notification_channels_are_in_app_and_email_only(db_session: Session) -> None:
    seed_database(db_session)
    school = db_session.scalar(select(School).where(School.school_code == "SC10610"))
    jwc_user = db_session.scalar(select(SysUser).where(SysUser.username == "jwc_scu"))
    cs_user = db_session.scalar(select(SysUser).where(SysUser.username == "cs_scu"))
    assert school and jwc_user and cs_user
    college = db_session.scalar(select(College).where(College.school_id == school.id, College.college_code == "CS01"))
    assert college is not None
    thesis = _make_thesis(db_session, school, college, cs_user, "OVERDUE-CH", status="FAILED")
    db_session.add(
        SchoolFeedback(
            thesis_id=thesis.id,
            leader_user_id=jwc_user.id,
            round_no=1,
            summary_comment="未通过",
            status_snapshot="FAILED",
            pushed_at=datetime(2026, 3, 2, 9, 0),
        )
    )
    db_session.commit()

    triggered = scan_overdue_failed_theses(db_session, business_days=15, now=datetime(2026, 3, 24, 9, 0))
    assert triggered == [thesis.id]
    notifications = list(
        db_session.scalars(
            select(Notification).where(
                Notification.related_thesis_id == thesis.id,
                Notification.category == "overdue_failed",
            )
        )
    )
    assert len(notifications) == 1
    delivery = json.loads(notifications[0].channel_delivery_json)
    assert delivery["in_app"]["status"] == "created"
    assert "email" in delivery
    assert "sms" not in delivery


# ---------------- 8. REVIEWING -> REVIEWED_PENDING 系统自动流转 ----------------


def test_system_actor_reviewing_to_reviewed_pending_and_unknown_role_40300(db_session: Session) -> None:
    # 系统行动者允许合法自动流转
    assert_thesis_transition(ThesisStatus.REVIEWING, ThesisStatus.REVIEWED_PENDING, SYSTEM_ACTOR_ROLE)
    assert_thesis_transition(ThesisStatus.REVIEWING, ThesisStatus.REVIEWED_PENDING, "system")
    assert_thesis_transition(ThesisStatus.REVIEWING, ThesisStatus.REVIEWED_PENDING, None)
    # 专家/组长显式触发能力保持不变
    assert_thesis_transition(ThesisStatus.REVIEWING, ThesisStatus.REVIEWED_PENDING, UserRole.EXPERT)
    assert_thesis_transition(ThesisStatus.REVIEWING, ThesisStatus.REVIEWED_PENDING, UserRole.EXPERT_LEADER)

    # 系统行动者不能越权执行其他边
    with pytest.raises(ForbiddenError) as sys_exc:
        assert_thesis_transition(ThesisStatus.PENDING_SCHOOL, ThesisStatus.SUBMITTED, SYSTEM_ACTOR_ROLE)
    assert sys_exc.value.code == 40300

    # 未知角色字符串返回 40300 而非 ValueError
    with pytest.raises(ForbiddenError) as unknown_exc:
        assert_thesis_transition(ThesisStatus.REVIEWING, ThesisStatus.REVIEWED_PENDING, "ghost_role")
    assert unknown_exc.value.code == 40300

    school, college, user = _make_org(db_session, "sys")
    thesis = _make_thesis(db_session, school, college, user, "SYS-1", status="REVIEWING")
    transition_thesis_status(db_session, thesis, ThesisStatus.REVIEWED_PENDING, {"role": "system"})
    db_session.commit()
    assert thesis.status == "REVIEWED_PENDING"
    log = db_session.scalar(
        select(AuditLog).where(AuditLog.resource_id == str(thesis.id)).order_by(AuditLog.id.desc())
    )
    assert log is not None
    assert log.actor_role == "system"
    assert log.actor_user_id is None

    # 未知角色通过审计入口流转：返回 40300 且不写审计、不改状态
    second = _make_thesis(db_session, school, college, user, "SYS-2", status="REVIEWING")
    audit_before = len(list(db_session.scalars(select(AuditLog))))
    with pytest.raises(ForbiddenError) as audit_exc:
        transition_thesis_status(db_session, second, ThesisStatus.REVIEWED_PENDING, {"role": "ghost"})
    assert audit_exc.value.code == 40300
    assert second.status == "REVIEWING"
    assert len(list(db_session.scalars(select(AuditLog)))) == audit_before


# ---------------- 9. 生产 verification_provider=mock 映射 50300 与校验顺序 ----------------


def test_production_mock_verification_provider_maps_50300_and_channel_validation_first(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_database(db_session)
    settings = get_settings()
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "verification_provider", "mock")

    with pytest.raises(ServiceUnavailableError) as provider_exc:
        get_verification_provider()
    assert provider_exc.value.code == 50300

    # 通道/目标校验先于网关配置检查：空目标仍返回 40000 而非 50300
    before_codes = len(list(db_session.scalars(select(VerificationCode))))
    with pytest.raises(BadRequestError) as target_exc:
        issue_verification_code(
            db_session, channel="sms", target="   ", purpose="bind_phone", user_id=1
        )
    assert target_exc.value.code == 40000
    assert len(list(db_session.scalars(select(VerificationCode)))) == before_codes

    # 合法请求：配置异常经全局异常处理映射 503 / 50300，不返回 50000，且不落验证码记录
    resp = client.post(
        "/api/v1/auth/forgot-password/send-code",
        json={"channel": "email", "target": "expert01@expert.demo.cn"},
    )
    assert resp.status_code == 503
    assert resp.json()["code"] == 50300
    assert len(list(db_session.scalars(select(VerificationCode)))) == before_codes


# ---------------- 10. reset_forgot_password 校验账号启用状态 ----------------


def test_reset_forgot_password_rejects_disabled_account(db_session: Session) -> None:
    seed_database(db_session)
    user = db_session.scalar(select(SysUser).where(SysUser.username == "expert_01"))
    assert user is not None
    code, _ttl = issue_verification_code(
        db_session,
        channel="email",
        target="expert01@expert.demo.cn",
        purpose="reset_pwd",
        user_id=user.id,
    )
    old_hash = user.password_hash

    # 发码后账号被禁用：重置阶段必须拒绝，不改密码且不消耗验证码
    user.status = 0
    db_session.commit()
    with pytest.raises(ForbiddenError) as exc:
        reset_forgot_password(
            db_session,
            ForgotPasswordResetRequest(
                channel="email",
                target="expert01@expert.demo.cn",
                code=code,
                new_password="ResetOk#2026",
                confirm_password="ResetOk#2026",
            ),
        )
    assert exc.value.code == 40300
    db_session.refresh(user)
    assert user.status == 0
    assert user.password_hash == old_hash
    assert verify_password(DEFAULT_DEV_PASSWORD, user.password_hash)
    latest_code = db_session.scalar(select(VerificationCode).order_by(VerificationCode.id.desc()))
    assert latest_code is not None and latest_code.used_at is None

    # 启用后重置成功
    user.status = 1
    db_session.commit()
    result = reset_forgot_password(
        db_session,
        ForgotPasswordResetRequest(
            channel="email",
            target="expert01@expert.demo.cn",
            code=code,
            new_password="ResetOk#2026",
            confirm_password="ResetOk#2026",
        ),
    )
    assert result == {"reset": True}
