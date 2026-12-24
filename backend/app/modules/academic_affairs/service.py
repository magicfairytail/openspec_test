"""教务处端业务服务：所有写操作在单事务内提交，任一异常完整回滚。"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.audit import record_audit_log, transition_thesis_status
from app.core.deps import CurrentUser
from app.core.enums import (
    REVIEW_GRADE_LABELS,
    RecheckStatus,
    RectificationStatus,
    ReviewType,
    ThesisStatus,
    UserRole,
)
from app.core.exceptions import (
    AppError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    OnboardingRequiredError,
)
from app.core.notifier import notify_user
from app.core.pdf_report import EvaluationPdfPayload, generate_evaluation_pdf
from app.core.security import (
    decrypt_sensitive,
    encrypt_email,
    encrypt_sensitive,
    generate_temp_password,
    hash_password,
    hmac_index,
    mask_email,
    mask_phone,
)
from app.core.storage import (
    LocalFileStorage,
    ZipEntrySpec,
    build_thesis_zip_stream,
    get_storage,
    sanitize_filename,
)
from app.db.base import utcnow
from app.models import (
    College,
    RecheckRequest,
    RectificationRecord,
    School,
    SchoolFeedback,
    SysUser,
    Thesis,
    ThesisFile,
)
from app.modules.academic_affairs.schemas import (
    BatchApproveRequest,
    CollegeAccountCreate,
    CollegeAccountUpdate,
    CollegeCreate,
    CollegeUpdate,
    ReasonRequest,
    RectifyRequest,
    SchoolProfileUpdate,
    VerifyRequest,
)
from app.modules.auth.service import force_logout_user, reset_user_temp_password

logger = logging.getLogger(__name__)

STATUS_CONFLICT = "当前状态或版本已变化，请刷新后重试"
ALLOWED_PREVIEW_ROLES = {"main_thesis", "plagiarism_report", "rectification_thesis"}
SUBMITTED_FILE_ANCHORS = {
    "main_thesis": "last_submitted_main_file_id",
    "plagiarism_report": "last_submitted_plagiarism_file_id",
}


def _role(user: CurrentUser) -> str:
    return user.role.value if hasattr(user.role, "value") else str(user.role)


def _request_meta(request: Any) -> tuple[str, str]:
    if request is None:
        return "", ""
    ip = request.client.host if getattr(request, "client", None) else ""
    path = str(getattr(getattr(request, "url", None), "path", "") or "")
    return ip[:64], path[:255]


def _audit(
    db: Session,
    user: CurrentUser,
    action: str,
    resource_type: str,
    resource_id: Any,
    detail: dict[str, Any] | None = None,
    request: Any = None,
) -> None:
    ip, path = _request_meta(request)
    record_audit_log(
        db,
        actor_user_id=user.id,
        actor_role=_role(user),
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id),
        detail=detail or {},
        ip_address=ip,
        request_path=path,
    )


@contextmanager
def write_tx(db: Session) -> Iterator[None]:
    """成功提交；业务错误/通知失败回滚；唯一键竞争映射为 40900。"""
    try:
        yield
        db.commit()
    except AppError:
        db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("数据编码或唯一标识已存在", code=40900) from exc
    except Exception:
        db.rollback()
        raise


def _school_id(user: CurrentUser) -> int:
    if user.school_id is None:
        raise ForbiddenError("当前账号未归属学校")
    return user.school_id


def _page(total: int, page: int, page_size: int, items: list[Any]) -> dict[str, Any]:
    return {"items": items, "total": int(total), "page": page, "page_size": page_size}


def _keyword_filter(keyword: str | None, *columns: Any) -> list[Any]:
    cleaned = keyword.strip() if isinstance(keyword, str) else ""
    if not cleaned:
        return []
    return [or_(*(column.contains(cleaned, autoescape=True) for column in columns))]


def _get_college(db: Session, college_id: int) -> College:
    college = db.get(College, college_id)
    if college is None:
        raise NotFoundError("学院不存在")
    return college


# ---------------------------------------------------------------------------
# 学校档案
# ---------------------------------------------------------------------------


def get_school_profile(db: Session, user: CurrentUser) -> dict[str, Any]:
    if user.must_change_password:
        raise OnboardingRequiredError(
            "请先修改初始密码", data={"onboarding_required_type": "change_password"}
        )
    school = db.get(School, _school_id(user))
    if school is None:
        raise ForbiddenError("当前账号未归属有效学校")
    return {
        "id": school.id,
        "school_code": school.school_code,
        "school_name": school.school_name,
        "province": school.province,
        "city_code": school.city_code,
        "city_address": school.city_address,
        "student_count": school.student_count,
        "profile_completed": bool(school.profile_completed),
    }


def update_school_profile(
    db: Session, user: CurrentUser, payload: SchoolProfileUpdate, request: Any = None
) -> dict[str, Any]:
    if user.must_change_password:
        raise OnboardingRequiredError(
            "请先修改初始密码", data={"onboarding_required_type": "change_password"}
        )
    sid = _school_id(user)
    with write_tx(db):
        school = db.scalar(select(School).where(School.id == sid).with_for_update())
        if school is None:
            raise ForbiddenError("当前账号未归属有效学校")
        school.school_name = payload.school_name
        school.province = payload.province
        school.city_code = payload.city_code
        school.city_address = payload.city_address
        school.student_count = payload.student_count
        school.profile_completed = True
        _audit(
            db,
            user,
            "school.profile.update",
            "school",
            school.id,
            {
                "fields": [
                    "school_name",
                    "province",
                    "city_code",
                    "city_address",
                    "student_count",
                ]
            },
            request,
        )
        db.flush()
    return get_school_profile(db, user)


# ---------------------------------------------------------------------------
# 学院与学院账号
# ---------------------------------------------------------------------------


def list_colleges(
    db: Session,
    user: CurrentUser,
    page: int,
    page_size: int,
    keyword: str | None = None,
    status: int | None = None,
) -> dict[str, Any]:
    filters: list[Any] = [College.school_id == _school_id(user)]
    if status is not None:
        filters.append(College.status == status)
    filters.extend(_keyword_filter(keyword, College.college_code, College.college_name))
    total = db.scalar(select(func.count()).select_from(College).where(*filters)) or 0
    rows = db.scalars(
        select(College)
        .where(*filters)
        .order_by(College.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    items = [
        {
            "id": c.id,
            "school_id": c.school_id,
            "college_code": c.college_code,
            "college_name": c.college_name,
            "contact_name": c.contact_name,
            "contact_phone": c.contact_phone,
            "status": c.status,
        }
        for c in rows
    ]
    return _page(total, page, page_size, items)


def create_college(
    db: Session, user: CurrentUser, payload: CollegeCreate, request: Any = None
) -> dict[str, Any]:
    sid = _school_id(user)
    with write_tx(db):
        dup = db.scalar(
            select(College.id).where(
                College.school_id == sid, College.college_code == payload.college_code
            )
        )
        if dup is not None:
            raise ConflictError("学院编码已存在", code=40900)
        college = College(
            school_id=sid,
            college_code=payload.college_code,
            college_name=payload.college_name,
            contact_name=payload.contact_name,
            contact_phone=payload.contact_phone,
            status=1,
        )
        db.add(college)
        db.flush()
        _audit(
            db,
            user,
            "college.create",
            "college",
            college.id,
            {"college_code": college.college_code},
            request,
        )
        db.flush()
        result = {
            "id": college.id,
            "school_id": college.school_id,
            "college_code": college.college_code,
            "college_name": college.college_name,
            "contact_name": college.contact_name,
            "contact_phone": college.contact_phone,
            "status": college.status,
        }
    return result


def update_college(
    db: Session,
    user: CurrentUser,
    college_id: int,
    payload: CollegeUpdate,
    request: Any = None,
) -> dict[str, Any]:
    sid = _school_id(user)
    with write_tx(db):
        college = db.scalar(
            select(College).where(College.id == college_id).with_for_update()
        )
        if college is None:
            raise NotFoundError("学院不存在")
        if college.school_id != sid:
            raise ForbiddenError("无权修改其他学校的学院")
        changed: dict[str, Any] = {}
        for field in ("college_name", "contact_name", "contact_phone"):
            if field in payload.model_fields_set:
                value = getattr(payload, field)
                if getattr(college, field) != value:
                    setattr(college, field, value)
                    changed[field] = value
        if "status" in payload.model_fields_set:
            new_status = int(payload.status)  # type: ignore[arg-type]
            if college.status != new_status:
                old_status = college.status
                college.status = new_status
                changed["status"] = {"from": old_status, "to": new_status}
                if old_status == 1 and new_status == 0:
                    accounts = db.scalars(
                        select(SysUser)
                        .where(
                            SysUser.school_id == sid,
                            SysUser.college_id == college.id,
                            SysUser.role == UserRole.COLLEGE.value,
                            SysUser.status == 1,
                        )
                        .order_by(SysUser.id.asc())
                        .with_for_update()
                    ).all()
                    for account in accounts:
                        account.status = 0
                        account.token_version = int(account.token_version or 0) + 1
                        _audit(
                            db,
                            user,
                            "college_account.disable",
                            "college_account",
                            account.id,
                            {"via_college_disable": True, "college_id": college.id},
                            request,
                        )
        if changed:
            _audit(
                db,
                user,
                "college.update",
                "college",
                college.id,
                {"changed_fields": changed},
                request,
            )
        db.flush()
        result = {
            "id": college.id,
            "school_id": college.school_id,
            "college_code": college.college_code,
            "college_name": college.college_name,
            "contact_name": college.contact_name,
            "contact_phone": college.contact_phone,
            "status": college.status,
        }
    return result


def _account_dict(account: SysUser, college_name: str | None) -> dict[str, Any]:
    return {
        "id": account.id,
        "username": account.username,
        "real_name": account.real_name,
        "role": account.role,
        "school_id": account.school_id,
        "college_id": account.college_id,
        "college_name": college_name,
        "status": account.status,
        "must_change_password": bool(account.must_change_password),
        "initial_password_expires_at": account.initial_password_expires_at,
        "phone_masked": mask_phone(decrypt_sensitive(account.phone_enc)),
        "email_masked": mask_email(decrypt_sensitive(account.email_enc)),
        "last_login_at": account.last_login_at,
        "locked_until": account.locked_until,
    }


def list_college_accounts(
    db: Session,
    user: CurrentUser,
    page: int,
    page_size: int,
    college_id: int | None = None,
    status: int | None = None,
    keyword: str | None = None,
) -> dict[str, Any]:
    filters: list[Any] = [
        SysUser.school_id == _school_id(user),
        SysUser.role == UserRole.COLLEGE.value,
    ]
    if college_id is not None:
        filters.append(SysUser.college_id == college_id)
    if status is not None:
        filters.append(SysUser.status == status)
    filters.extend(_keyword_filter(keyword, SysUser.username, SysUser.real_name))
    total = db.scalar(select(func.count()).select_from(SysUser).where(*filters)) or 0
    rows = db.scalars(
        select(SysUser)
        .where(*filters)
        .order_by(SysUser.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    # 本院内一次加载，避免逐行查询。
    cids = {row.college_id for row in rows if row.college_id is not None}
    names: dict[int, str] = {}
    if cids:
        names = {
            cid: name
            for cid, name in db.execute(
                select(College.id, College.college_name).where(
                    College.school_id == _school_id(user), College.id.in_(cids)
                )
            ).all()
        }
    return _page(
        total,
        page,
        page_size,
        [_account_dict(row, names.get(row.college_id or -1)) for row in rows],
    )


def _account_target(db: Session, user: CurrentUser, user_id: int) -> SysUser:
    account = db.get(SysUser, user_id)
    if account is None or account.role != UserRole.COLLEGE.value:
        raise NotFoundError("学院账号不存在")
    if account.school_id != _school_id(user):
        raise ForbiddenError("无权访问其他学校的账号")
    return account


def create_college_account(
    db: Session, user: CurrentUser, payload: CollegeAccountCreate, request: Any = None
) -> dict[str, Any]:
    sid = _school_id(user)
    with write_tx(db):
        # 与停用学院统一加锁顺序：先锁学院行，再校验启用并插入账号，
        # 避免停用学院后并发落入启用账号。
        college = db.scalar(
            select(College).where(College.id == payload.college_id).with_for_update()
        )
        if college is None:
            raise NotFoundError("学院不存在")
        if college.school_id != sid:
            raise ForbiddenError("无权给其他学校的学院创建账号")
        if college.status != 1:
            raise ConflictError("所属学院已停用", code=40901)
        if (
            db.scalar(select(SysUser.id).where(SysUser.username == payload.username))
            is not None
        ):
            raise ConflictError("用户名已存在", code=40900)
        phone_hash: str | None = None
        phone_enc: str | None = None
        email_hash: str | None = None
        email_enc: str | None = None
        if payload.phone:
            phone_hash = hmac_index(payload.phone)
            phone_enc = encrypt_sensitive(payload.phone)
            if (
                db.scalar(select(SysUser.id).where(SysUser.phone_hash == phone_hash))
                is not None
            ):
                raise ConflictError("手机号已被使用", code=40900)
        if payload.email:
            email_enc, email_hash = encrypt_email(payload.email)
            if (
                db.scalar(select(SysUser.id).where(SysUser.email_hash == email_hash))
                is not None
            ):
                raise ConflictError("邮箱已被使用", code=40900)
        temp = generate_temp_password(72)
        account = SysUser(
            username=payload.username,
            real_name=payload.real_name,
            phone_enc=phone_enc,
            phone_hash=phone_hash,
            email_enc=email_enc,
            email_hash=email_hash,
            password_hash=hash_password(temp.password),
            role=UserRole.COLLEGE.value,
            school_id=sid,
            college_id=college.id,
            status=1,
            is_first_login=True,
            must_change_password=True,
            initial_password_expires_at=temp.expires_at,
            token_version=0,
        )
        db.add(account)
        db.flush()
        _audit(
            db,
            user,
            "college_account.create",
            "college_account",
            account.id,
            {"username": account.username, "college_id": account.college_id},
            request,
        )
        db.flush()
        result = _account_dict(account, college.college_name)
        result["temp_password"] = temp.password
        result["initial_password_expires_at"] = account.initial_password_expires_at
    return result


def update_college_account(
    db: Session,
    user: CurrentUser,
    user_id: int,
    payload: CollegeAccountUpdate,
    request: Any = None,
) -> dict[str, Any]:
    with write_tx(db):
        account = db.scalar(
            select(SysUser).where(SysUser.id == user_id).with_for_update()
        )
        if account is None or account.role != UserRole.COLLEGE.value:
            raise NotFoundError("学院账号不存在")
        if account.school_id != _school_id(user):
            raise ForbiddenError("无权修改其他学校的账号")
        changed_fields: list[str] = []
        if (
            "real_name" in payload.model_fields_set
            and account.real_name != payload.real_name
        ):
            account.real_name = payload.real_name  # type: ignore[assignment]
            changed_fields.append("real_name")
        if "status" in payload.model_fields_set and account.status != payload.status:
            new_status = int(payload.status)  # type: ignore[arg-type]
            if new_status == 0:
                account.status = 0
                account.token_version = int(account.token_version or 0) + 1
                changed_fields.append("status")
            else:
                college = db.get(College, account.college_id)
                if (
                    college is None
                    or college.school_id != account.school_id
                    or college.status != 1
                ):
                    raise ConflictError("所属学院未启用，不能启用账号", code=40901)
                account.status = 1
                account.failed_login_count = 0
                account.locked_until = None
                changed_fields.append("status")
        if changed_fields:
            changed: dict[str, Any] = {"fields": changed_fields}
            if "status" in changed_fields:
                changed["status"] = account.status
            _audit(
                db,
                user,
                "college_account.update",
                "college_account",
                account.id,
                changed,
                request,
            )
        db.flush()
        college = (
            db.get(College, account.college_id)
            if account.college_id is not None
            else None
        )
        result = _account_dict(account, college.college_name if college else None)
    return result


def reset_college_account_password(
    db: Session, user: CurrentUser, user_id: int
) -> dict[str, Any]:
    _account_target(db, user, user_id)
    try:
        result = reset_user_temp_password(db, user, user_id, ttl_hours=72)
    except AppError:
        db.rollback()
        raise
    return {
        "reset": True,
        "user_id": result["user_id"],
        "temp_password": result["temp_password"],
        "initial_password_expires_at": result["expires_at"],
        "token_version": result["token_version"],
    }


def force_logout_college_account(
    db: Session, user: CurrentUser, user_id: int
) -> dict[str, Any]:
    _account_target(db, user, user_id)
    try:
        return force_logout_user(db, user, user_id)
    except AppError:
        db.rollback()
        raise


# ---------------------------------------------------------------------------
# 校审队列、文件与审核流转
# ---------------------------------------------------------------------------


def _get_thesis(
    db: Session, user: CurrentUser, thesis_id: int, *, lock: bool = False
) -> Thesis:
    stmt = select(Thesis).where(Thesis.id == thesis_id)
    if lock:
        stmt = stmt.with_for_update()
    thesis = db.scalar(stmt)
    if thesis is None or thesis.is_deleted:
        raise NotFoundError("论文不存在")
    if thesis.school_id != _school_id(user):
        raise ForbiddenError("无权访问其他学校的论文")
    return thesis


def _result_filters(
    user: CurrentUser,
    graduation_year: int | None,
    college_id: int | None,
    discipline_category: str | None,
    status: Any = None,
    keyword: str | None = None,
) -> list[Any]:
    filters: list[Any] = [
        Thesis.school_id == _school_id(user),
        Thesis.is_deleted.is_(False),
    ]
    if graduation_year is not None:
        filters.append(Thesis.graduation_year == graduation_year)
    if college_id is not None:
        filters.append(Thesis.college_id == college_id)
    if discipline_category:
        filters.append(Thesis.discipline_category == discipline_category.strip())
    if status is not None:
        filters.append(
            Thesis.status == (status.value if hasattr(status, "value") else str(status))
        )
    filters.extend(
        _keyword_filter(
            keyword,
            Thesis.thesis_code,
            Thesis.title,
            Thesis.student_name,
            Thesis.student_no,
        )
    )
    return filters


def list_audit_queue(
    db: Session,
    user: CurrentUser,
    page: int,
    page_size: int,
    graduation_year: int | None = None,
    college_id: int | None = None,
    discipline_category: str | None = None,
    keyword: str | None = None,
) -> dict[str, Any]:
    filters = _result_filters(
        user, graduation_year, college_id, discipline_category, keyword=keyword
    )
    filters.extend([Thesis.status == ThesisStatus.PENDING_SCHOOL.value])
    total = db.scalar(select(func.count()).select_from(Thesis).where(*filters)) or 0
    rows = db.execute(
        select(Thesis, College.college_name)
        .join(College, College.id == Thesis.college_id)
        .where(*filters)
        .order_by(Thesis.submitted_at.asc(), Thesis.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    items = [
        {
            "thesis_id": t.id,
            "thesis_code": t.thesis_code,
            "title": t.title,
            "school_id": t.school_id,
            "college_id": t.college_id,
            "college_name": name,
            "graduation_year": t.graduation_year,
            "discipline_category": t.discipline_category,
            "department": t.department,
            "major": t.major,
            "student_name": t.student_name,
            "student_no": t.student_no,
            "supervisor": t.supervisor,
            "plagiarism_rate": t.plagiarism_rate,
            "submission_version": t.submission_version,
            "submitted_at": t.submitted_at,
            "last_submitted_main_file_id": t.last_submitted_main_file_id,
            "last_submitted_plagiarism_file_id": t.last_submitted_plagiarism_file_id,
        }
        for t, name in rows
    ]
    return _page(total, page, page_size, items)


def _is_pdf_file(file: ThesisFile) -> bool:
    return isinstance(file.original_name, str) and file.original_name.lower().endswith(
        ".pdf"
    )


def _submitted_material(
    db: Session, thesis: Thesis, file_role: str
) -> ThesisFile | None:
    """取该次送审锚定的文件；不是学院后来上传但尚未送审的 current 文件。"""
    anchor_id = getattr(thesis, SUBMITTED_FILE_ANCHORS[file_role])
    if not anchor_id:
        return None
    file = db.get(ThesisFile, anchor_id)
    if (
        file is None
        or file.thesis_id != thesis.id
        or file.file_role != file_role
        or not file.is_current
        or not _is_pdf_file(file)
    ):
        return None
    return file


def _submitted_rectification_material(
    db: Session, thesis: Thesis
) -> tuple[RectificationRecord | None, ThesisFile | None]:
    """定位最新整改单，并按该单 submit_version 绑定整改稿。"""
    rectification = db.scalar(
        select(RectificationRecord)
        .where(RectificationRecord.thesis_id == thesis.id)
        .order_by(RectificationRecord.id.desc())
        .limit(1)
    )
    if (
        rectification is None
        or rectification.status != RectificationStatus.SUBMITTED.value
        or rectification.submit_version <= 0
    ):
        return rectification, None
    file = db.scalar(
        select(ThesisFile)
        .where(
            ThesisFile.thesis_id == thesis.id,
            ThesisFile.file_role == "rectification_thesis",
            ThesisFile.version == rectification.submit_version,
            ThesisFile.is_current.is_(True),
        )
        .order_by(ThesisFile.id.desc())
        .limit(1)
    )
    if file is None or not _is_pdf_file(file):
        return rectification, None
    return rectification, file


def preview_pdf(
    db: Session, user: CurrentUser, thesis_id: int, file_role: str = "main_thesis"
) -> tuple[Any, str]:
    if file_role not in ALLOWED_PREVIEW_ROLES:
        raise AppError("不支持的文件角色", http_status=422, code=42200)
    thesis = _get_thesis(db, user, thesis_id)
    if file_role == "rectification_thesis":
        if thesis.status != ThesisStatus.RECTIFIED.value:
            raise ConflictError("仅整改稿已提交、待验收时可预览", code=40901)
        rectification, file = _submitted_rectification_material(db, thesis)
        if (
            rectification is None
            or rectification.status != RectificationStatus.SUBMITTED.value
        ):
            raise ConflictError(STATUS_CONFLICT, code=40901)
        if file is None:
            raise NotFoundError("本次提交版本的整改论文 PDF 缺失")
    else:
        if thesis.status != ThesisStatus.PENDING_SCHOOL.value:
            raise ConflictError("仅待校审论文可预览送审材料", code=40901)
        file = _submitted_material(db, thesis, file_role)
        if file is None:
            raise NotFoundError("本次送审版本的主文档或查重报告 PDF 缺失")
    try:
        stream = get_storage().open_stream(file.object_key)
    except FileNotFoundError as exc:
        raise NotFoundError("送审文件对象缺失") from exc
    return stream, file.original_name


def download_bundle(db: Session, user: CurrentUser, thesis_id: int) -> tuple[Any, str]:
    thesis = _get_thesis(db, user, thesis_id)
    if thesis.status != ThesisStatus.PENDING_SCHOOL.value:
        raise ConflictError("仅待校审论文可下载送审材料包", code=40901)
    main = _submitted_material(db, thesis, "main_thesis")
    report = _submitted_material(db, thesis, "plagiarism_report")
    if main is None or report is None:
        raise NotFoundError("本次送审版本的主文档或查重报告缺失，无法打包")
    files = db.scalars(
        select(ThesisFile)
        .where(
            ThesisFile.thesis_id == thesis.id,
            ThesisFile.file_role == "attachment",
            ThesisFile.is_current.is_(True),
        )
        .order_by(ThesisFile.id.asc())
    ).all()
    attachments = list(files)
    storage = get_storage()
    if not isinstance(storage, LocalFileStorage):
        raise AppError("当前存储后端不支持打包", http_status=503, code=50300)
    entries: list[ZipEntrySpec] = []
    used: set[str] = set()
    for f in [main, report, *attachments]:
        safe_name, _ = sanitize_filename(f.original_name)
        arcname = safe_name
        if arcname in used:
            arcname = f"{f.file_role}_{f.id}_{safe_name}"
        used.add(arcname)
        entries.append(
            ZipEntrySpec(
                object_key=f.object_key, arcname=arcname, file_role=f.file_role
            )
        )
    stream = build_thesis_zip_stream(
        storage, entries, blind_mode=False, thesis_code=thesis.thesis_code
    )
    return stream, f"{thesis.thesis_code}_校审材料.zip"


def batch_approve(
    db: Session, user: CurrentUser, payload: BatchApproveRequest, request: Any = None
) -> dict[str, Any]:
    ids = sorted(item.thesis_id for item in payload.items)
    with write_tx(db):
        rows = db.scalars(
            select(Thesis)
            .where(Thesis.id.in_(ids))
            .order_by(Thesis.id.asc())
            .with_for_update()
        ).all()
        by_id = {row.id: row for row in rows}
        for item in payload.items:
            thesis = by_id.get(item.thesis_id)
            if thesis is None or thesis.is_deleted:
                raise NotFoundError("论文不存在")
            if thesis.school_id != _school_id(user):
                raise ForbiddenError("无权审核其他学校的论文")
            if (
                thesis.status != ThesisStatus.PENDING_SCHOOL.value
                or thesis.submission_version != item.expected_submission_version
            ):
                raise ConflictError(STATUS_CONFLICT, code=40901)
            # 不可把缺少送审锚点或锚点已失效的论文上报评估院。
            for role in SUBMITTED_FILE_ANCHORS:
                if _submitted_material(db, thesis, role) is None:
                    raise ConflictError(
                        "送审主文档或查重报告缺失或版本已变化，请学院重新提交",
                        code=40901,
                    )
        # 所有校验通过后才产生业务写入、审计与通知。
        for item in payload.items:
            thesis = by_id[item.thesis_id]
            transition_thesis_status(
                db,
                thesis,
                ThesisStatus.SUBMITTED.value,
                user,
                reason="教务处校审通过",
                request=request,
            )
            thesis.submitted_at = utcnow()
        admins = db.scalars(
            select(SysUser)
            .where(SysUser.role == UserRole.INSTITUTE_ADMIN.value, SysUser.status == 1)
            .order_by(SysUser.id.asc())
        ).all()
        for admin in admins:
            notify_user(
                db,
                user=admin,
                category="school_approval",
                title="学院论文已通过校审",
                content=f"本校共 {len(payload.items)} 篇论文已通过校审并上报，请安排抽检。",
                channels=("in_app",),
                commit=False,
            )
        db.flush()
    return {
        "approved_count": len(payload.items),
        "thesis_ids": [item.thesis_id for item in payload.items],
    }


def return_thesis(
    db: Session,
    user: CurrentUser,
    thesis_id: int,
    payload: ReasonRequest,
    request: Any = None,
) -> dict[str, Any]:
    with write_tx(db):
        thesis = _get_thesis(db, user, thesis_id, lock=True)
        if thesis.status != ThesisStatus.PENDING_SCHOOL.value:
            raise ConflictError(STATUS_CONFLICT, code=40901)
        uploader = db.get(SysUser, thesis.uploader_user_id)
        if uploader is None:
            raise NotFoundError("论文上传人不存在")
        thesis.school_review_comment = payload.reason
        transition_thesis_status(
            db,
            thesis,
            ThesisStatus.RETURNED.value,
            user,
            reason=payload.reason,
            request=request,
        )
        notify_user(
            db,
            user=uploader,
            category="school_return",
            title="论文校审退回",
            content=f"论文 {thesis.thesis_code} 被退回：{payload.reason}",
            related_thesis_id=thesis.id,
            channels=("in_app", "email"),
            commit=False,
        )
        db.flush()
    return {"thesis_id": thesis.id, "status": ThesisStatus.RETURNED.value}


# ---------------------------------------------------------------------------
# 统计、结果与导出
# ---------------------------------------------------------------------------


def results_summary(
    db: Session,
    user: CurrentUser,
    graduation_year: int | None = None,
    college_id: int | None = None,
    discipline_category: str | None = None,
) -> dict[str, int]:
    filters = _result_filters(user, graduation_year, college_id, discipline_category)
    submitted_institute = (
        ThesisStatus.SUBMITTED,
        ThesisStatus.NOT_SAMPLED,
        ThesisStatus.SAMPLED,
        ThesisStatus.REVIEWING,
        ThesisStatus.REVIEWED_PENDING,
        ThesisStatus.PASSED,
        ThesisStatus.FAILED,
        ThesisStatus.RECHECK_APPLIED,
        ThesisStatus.RECTIFYING,
        ThesisStatus.RECTIFIED,
        ThesisStatus.RECTIFIED_CLOSED,
    )
    sampled = submitted_institute[2:]
    feedback_exists = exists(
        select(SchoolFeedback.id).where(SchoolFeedback.thesis_id == Thesis.id)
    )

    def count_case(condition: Any) -> Any:
        return func.coalesce(func.sum(case((condition, 1), else_=0)), 0)

    row = db.execute(
        select(
            count_case(Thesis.status == ThesisStatus.DRAFT.value).label("draft_total"),
            count_case(Thesis.status != ThesisStatus.DRAFT.value).label(
                "submitted_to_school_total"
            ),
            count_case(Thesis.status.in_([s.value for s in submitted_institute])).label(
                "submitted_to_institute_total"
            ),
            count_case(Thesis.status.in_([s.value for s in sampled])).label(
                "sampled_total"
            ),
            count_case(Thesis.status == ThesisStatus.NOT_SAMPLED.value).label(
                "not_sampled_total"
            ),
            count_case(feedback_exists).label("reviewed_total"),
            count_case(
                and_(
                    Thesis.review_type == ReviewType.RECHECK.value,
                    Thesis.status.in_(
                        [
                            ThesisStatus.SAMPLED.value,
                            ThesisStatus.REVIEWING.value,
                            ThesisStatus.REVIEWED_PENDING.value,
                        ]
                    ),
                )
            ).label("rechecking_total"),
        ).where(*filters)
    ).one()
    return {
        key: int(row._mapping[key] or 0)
        for key in (
            "draft_total",
            "submitted_to_school_total",
            "submitted_to_institute_total",
            "sampled_total",
            "not_sampled_total",
            "reviewed_total",
            "rechecking_total",
        )
    }


def _passed_from_snapshot(status_snapshot: str | None) -> bool | None:
    if status_snapshot == ThesisStatus.PASSED.value:
        return True
    if status_snapshot == ThesisStatus.FAILED.value:
        return False
    return None


def _feedback_summary(fb: SchoolFeedback) -> dict[str, Any]:
    grade = fb.grade_snapshot
    return {
        "round_no": fb.round_no,
        "avg_score": fb.avg_score_snapshot,
        "grade": grade,
        "grade_label": REVIEW_GRADE_LABELS.get(grade) if grade is not None else None,
        "is_passed": _passed_from_snapshot(fb.status_snapshot),
        "published_at": fb.pushed_at,
    }


def _opinion_text(item: dict[str, Any], key: str, max_len: int) -> str | None:
    value = item.get(key)
    if isinstance(value, str) and len(value) <= max_len:
        return value
    return None


def _opinion_number(item: dict[str, Any], key: str) -> int | float | None:
    value = item.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return value if math.isfinite(value) else None
    except (OverflowError, ValueError):
        return None


def _opinion_bool(item: dict[str, Any], key: str) -> bool | None:
    value = item.get(key)
    return value if type(value) is bool else None


def _allowed_expert_opinions(
    raw_json: str | None, thesis_id: int
) -> list[dict[str, Any]]:
    if raw_json is None or not str(raw_json).strip():
        return []
    try:
        parsed = json.loads(raw_json)
    except (TypeError, ValueError):
        logger.warning(
            "Invalid expert opinion snapshot for thesis_id=%s; using empty list",
            thesis_id,
        )
        return []
    if not isinstance(parsed, list):
        logger.warning(
            "Non-list expert opinion snapshot for thesis_id=%s; using empty list",
            thesis_id,
        )
        return []
    projected: list[dict[str, Any]] = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        projected.append(
            {
                "expert_alias": _opinion_text(item, "expert_alias", 32),
                "total_score": _opinion_number(item, "total_score"),
                "grade": _opinion_text(item, "grade", 32),
                "grade_label": _opinion_text(item, "grade_label", 64),
                "is_passed": _opinion_bool(item, "is_passed"),
                "veto_triggered": _opinion_bool(item, "veto_triggered"),
                "veto_reason": _opinion_text(item, "veto_reason", 2000),
                "comment": _opinion_text(item, "comment", 5000),
            }
        )
    return projected


def _published_feedback(fb: SchoolFeedback, thesis_id: int) -> dict[str, Any]:
    grade = fb.grade_snapshot
    return {
        "round_no": fb.round_no,
        "summary_comment": fb.summary_comment,
        "avg_score": fb.avg_score_snapshot,
        "grade": grade,
        "grade_label": REVIEW_GRADE_LABELS.get(grade) if grade is not None else None,
        "is_passed": _passed_from_snapshot(fb.status_snapshot),
        "published_at": fb.pushed_at,
        "expert_opinions": _allowed_expert_opinions(
            fb.expert_opinions_snapshot_json, thesis_id
        ),
    }


def _thesis_result_base(thesis: Thesis, college_name: str) -> dict[str, Any]:
    return {
        "thesis_id": thesis.id,
        "thesis_code": thesis.thesis_code,
        "title": thesis.title,
        "school_id": thesis.school_id,
        "college_id": thesis.college_id,
        "college_name": college_name,
        "graduation_year": thesis.graduation_year,
        "discipline_category": thesis.discipline_category,
        "major": thesis.major,
        "student_name": thesis.student_name,
        "student_no": thesis.student_no,
        "supervisor": thesis.supervisor,
        "status": thesis.status,
        "review_type": thesis.review_type,
        "submission_version": thesis.submission_version,
        "submitted_at": thesis.submitted_at,
    }


def list_results(
    db: Session,
    user: CurrentUser,
    page: int,
    page_size: int,
    graduation_year: int | None = None,
    college_id: int | None = None,
    discipline_category: str | None = None,
    status: Any = None,
    keyword: str | None = None,
) -> dict[str, Any]:
    filters = _result_filters(
        user, graduation_year, college_id, discipline_category, status, keyword
    )
    total = db.scalar(select(func.count()).select_from(Thesis).where(*filters)) or 0
    # 每篇论文只取 max(round_no) 的已发布快照，一次查询分页，无逐行查询。
    max_round = (
        select(func.max(SchoolFeedback.round_no))
        .where(SchoolFeedback.thesis_id == Thesis.id)
        .correlate(Thesis)
        .scalar_subquery()
    )
    rows = db.execute(
        select(Thesis, College.college_name, SchoolFeedback)
        .join(College, College.id == Thesis.college_id)
        .outerjoin(
            SchoolFeedback,
            and_(
                SchoolFeedback.thesis_id == Thesis.id,
                SchoolFeedback.round_no == max_round,
            ),
        )
        .where(*filters)
        .order_by(Thesis.updated_at.desc(), Thesis.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    items = []
    for thesis, college_name, feedback in rows:
        base = _thesis_result_base(thesis, college_name)
        base["latest_feedback"] = (
            _feedback_summary(feedback) if feedback is not None else None
        )
        items.append(base)
    return _page(total, page, page_size, items)


def get_result_detail(db: Session, user: CurrentUser, thesis_id: int) -> dict[str, Any]:
    thesis = _get_thesis(db, user, thesis_id)
    college = db.get(College, thesis.college_id)
    result = _thesis_result_base(thesis, college.college_name if college else "")
    files = db.scalars(
        select(ThesisFile)
        .where(ThesisFile.thesis_id == thesis.id)
        .order_by(
            ThesisFile.file_role.asc(),
            ThesisFile.version.asc(),
            ThesisFile.id.asc(),
        )
    ).all()
    feedbacks = db.scalars(
        select(SchoolFeedback)
        .where(SchoolFeedback.thesis_id == thesis.id)
        .order_by(SchoolFeedback.round_no.asc(), SchoolFeedback.id.asc())
    ).all()
    published = [_published_feedback(fb, thesis.id) for fb in feedbacks]
    rechecks = db.scalars(
        select(RecheckRequest)
        .where(RecheckRequest.thesis_id == thesis.id)
        .order_by(RecheckRequest.created_at.asc(), RecheckRequest.id.asc())
    ).all()
    rectifications = db.scalars(
        select(RectificationRecord)
        .where(RectificationRecord.thesis_id == thesis.id)
        .order_by(RectificationRecord.created_at.asc(), RectificationRecord.id.asc())
    ).all()
    result.update(
        {
            "files": [
                {
                    "id": f.id,
                    "file_role": f.file_role,
                    "original_name": f.original_name,
                    "mime_type": f.mime_type,
                    "file_size": f.file_size,
                    "version": f.version,
                    "is_current": bool(f.is_current),
                    "created_at": f.created_at,
                }
                for f in files
            ],
            "latest_feedback": published[-1] if published else None,
            "published_feedback_history": published,
            "recheck_requests": [
                {
                    "id": r.id,
                    "reason": r.reason,
                    "status": r.status,
                    "decision_comment": r.decision_comment,
                    "decided_at": r.decided_at,
                    "created_at": r.created_at,
                }
                for r in rechecks
            ],
            "rectifications": [
                {
                    "id": r.id,
                    "status": r.status,
                    "issue_note": r.issue_note,
                    "response_note": r.response_note,
                    "submitted_at": r.submitted_at,
                    "submit_version": r.submit_version,
                    "closed_at": r.closed_at,
                    "verify_comment": r.verify_comment,
                    "created_at": r.created_at,
                }
                for r in rectifications
            ],
        }
    )
    return result


def export_result_pdf(
    db: Session, user: CurrentUser, thesis_id: int
) -> tuple[bytes, str]:
    thesis = _get_thesis(db, user, thesis_id)
    latest = db.scalar(
        select(SchoolFeedback)
        .where(SchoolFeedback.thesis_id == thesis.id)
        .order_by(SchoolFeedback.round_no.desc(), SchoolFeedback.id.desc())
        .limit(1)
    )
    if latest is None:
        raise ConflictError("尚无已发布评议结果，暂不能导出 PDF", code=40901)
    school = db.get(School, thesis.school_id)
    college = db.get(College, thesis.college_id)
    grade = latest.grade_snapshot
    payload = EvaluationPdfPayload(
        thesis_code=thesis.thesis_code,
        title=thesis.title,
        school_name=school.school_name if school else "",
        college_name=college.college_name if college else "",
        major=thesis.major,
        student_name=thesis.student_name,
        student_no=thesis.student_no,
        supervisor=thesis.supervisor,
        graduation_year=thesis.graduation_year,
        thesis_type=thesis.thesis_type,
        discipline_category=thesis.discipline_category,
        round_no=latest.round_no,
        avg_score=latest.avg_score_snapshot,
        grade=grade or "",
        grade_label=REVIEW_GRADE_LABELS.get(grade, "") if grade else "",
        is_passed=_passed_from_snapshot(latest.status_snapshot),
        summary_comment=latest.summary_comment,
        expert_opinions=_allowed_expert_opinions(
            latest.expert_opinions_snapshot_json, thesis.id
        ),
    )
    content = generate_evaluation_pdf(payload)
    return content, f"{thesis.thesis_code}_评议报告.pdf"


# ---------------------------------------------------------------------------
# 复审、整改下发与验收
# ---------------------------------------------------------------------------


def _active_institute_admins(db: Session) -> list[SysUser]:
    return db.scalars(
        select(SysUser)
        .where(SysUser.role == UserRole.INSTITUTE_ADMIN.value, SysUser.status == 1)
        .order_by(SysUser.id.asc())
    ).all()


def apply_recheck(
    db: Session,
    user: CurrentUser,
    thesis_id: int,
    payload: ReasonRequest,
    request: Any = None,
) -> dict[str, Any]:
    with write_tx(db):
        thesis = _get_thesis(db, user, thesis_id, lock=True)
        historical_count = int(
            db.scalar(
                select(func.count())
                .select_from(RecheckRequest)
                .where(RecheckRequest.thesis_id == thesis.id)
            )
            or 0
        )
        if thesis.status != ThesisStatus.FAILED.value or historical_count >= 1:
            raise ConflictError(STATUS_CONFLICT, code=40901)
        record = RecheckRequest(
            thesis_id=thesis.id,
            school_id=thesis.school_id,
            applicant_user_id=user.id,
            reason=payload.reason,
            status=RecheckStatus.PENDING.value,
        )
        db.add(record)
        db.flush()
        thesis.recheck_count = historical_count + 1
        transition_thesis_status(
            db,
            thesis,
            ThesisStatus.RECHECK_APPLIED.value,
            user,
            reason=payload.reason,
            request=request,
        )
        for admin in _active_institute_admins(db):
            notify_user(
                db,
                user=admin,
                category="recheck_applied",
                title="教务处复审申请",
                content="某校提交1篇复审申请，请及时审批。",
                related_thesis_id=thesis.id,
                channels=("in_app", "email"),
                commit=False,
            )
        db.flush()
    return {
        "recheck_id": record.id,
        "thesis_status": ThesisStatus.RECHECK_APPLIED.value,
    }


def issue_rectification(
    db: Session,
    user: CurrentUser,
    thesis_id: int,
    payload: RectifyRequest,
    request: Any = None,
) -> dict[str, Any]:
    with write_tx(db):
        thesis = _get_thesis(db, user, thesis_id, lock=True)
        if thesis.status != ThesisStatus.FAILED.value:
            raise ConflictError(STATUS_CONFLICT, code=40901)
        uploader = db.get(SysUser, thesis.uploader_user_id)
        if uploader is None:
            raise NotFoundError("论文上传人不存在")
        record = RectificationRecord(
            thesis_id=thesis.id,
            school_id=thesis.school_id,
            college_id=thesis.college_id,
            issued_by=user.id,
            issue_note=payload.issue_note,
            status=RectificationStatus.PENDING.value,
            submit_version=0,
        )
        db.add(record)
        db.flush()
        transition_thesis_status(
            db,
            thesis,
            ThesisStatus.RECTIFYING.value,
            user,
            reason=payload.issue_note,
            request=request,
        )
        notify_user(
            db,
            user=uploader,
            category="rectification_issued",
            title="论文整改通知",
            content=f"论文 {thesis.thesis_code} 被要求整改：{payload.issue_note}",
            related_thesis_id=thesis.id,
            channels=("in_app", "email"),
            commit=False,
        )
        db.flush()
    return {
        "rectification_id": record.id,
        "thesis_status": ThesisStatus.RECTIFYING.value,
    }


def list_rectifications(
    db: Session,
    user: CurrentUser,
    page: int,
    page_size: int,
    status: str | None = None,
    college_id: int | None = None,
    graduation_year: int | None = None,
) -> dict[str, Any]:
    filters: list[Any] = [
        RectificationRecord.school_id == _school_id(user),
        Thesis.is_deleted.is_(False),
    ]
    if status is not None:
        filters.append(RectificationRecord.status == status)
    if college_id is not None:
        filters.append(Thesis.college_id == college_id)
    if graduation_year is not None:
        filters.append(Thesis.graduation_year == graduation_year)
    base = (
        select(func.count())
        .select_from(RectificationRecord)
        .join(Thesis, Thesis.id == RectificationRecord.thesis_id)
    )
    total = db.scalar(base.where(*filters)) or 0
    rows = db.execute(
        select(RectificationRecord, Thesis, College.college_name)
        .join(Thesis, Thesis.id == RectificationRecord.thesis_id)
        .join(College, College.id == RectificationRecord.college_id)
        .where(*filters)
        .order_by(RectificationRecord.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    items = [
        {
            "rectification_id": r.id,
            "thesis_id": t.id,
            "thesis_code": t.thesis_code,
            "title": t.title,
            "college_id": r.college_id,
            "college_name": cname,
            "graduation_year": t.graduation_year,
            "student_name": t.student_name,
            "student_no": t.student_no,
            "status": r.status,
            "issue_note": r.issue_note,
            "response_note": r.response_note,
            "submitted_at": r.submitted_at,
            "submit_version": r.submit_version,
            "verify_comment": r.verify_comment,
            "closed_at": r.closed_at,
            "created_at": r.created_at,
        }
        for r, t, cname in rows
    ]
    return _page(total, page, page_size, items)


def verify_rectification(
    db: Session,
    user: CurrentUser,
    rectification_id: int,
    payload: VerifyRequest,
    request: Any = None,
) -> dict[str, Any]:
    with write_tx(db):
        snapshot = db.get(RectificationRecord, rectification_id)
        if snapshot is None:
            raise NotFoundError("整改记录不存在")
        if snapshot.school_id != _school_id(user):
            raise ForbiddenError("无权验收其他学校的整改记录")
        stmt = select(Thesis).where(Thesis.id == snapshot.thesis_id)
        # SQLite 忽略 FOR UPDATE；MySQL 中按约定先锁论文，再重读整改单。
        thesis = db.scalar(stmt.with_for_update())
        if thesis is None or thesis.is_deleted:
            raise NotFoundError("论文不存在")
        if thesis.school_id != _school_id(user):
            raise ForbiddenError("无权验收其他学校的论文")
        record = db.scalar(
            select(RectificationRecord)
            .where(RectificationRecord.id == rectification_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        if record is None:
            raise NotFoundError("整改记录不存在")
        if (
            record.status != RectificationStatus.SUBMITTED.value
            or thesis.status != ThesisStatus.RECTIFIED.value
            or record.submit_version != payload.expected_submit_version
        ):
            raise ConflictError("整改材料状态或版本已变化，请刷新后重试", code=40901)
        uploader = db.get(SysUser, thesis.uploader_user_id)
        if uploader is None:
            raise NotFoundError("论文上传人不存在")
        if payload.decision == "approved":
            record.status = RectificationStatus.CLOSED.value
            record.closed_by = user.id
            record.closed_at = utcnow()
            record.verify_comment = payload.verify_comment
            transition_thesis_status(
                db,
                thesis,
                ThesisStatus.RECTIFIED_CLOSED.value,
                user,
                reason=payload.verify_comment,
                request=request,
            )
            category = "rectification_closed"
            title = "论文整改验收通过"
            verb = "已通过验收"
        else:
            record.status = RectificationStatus.PENDING.value
            record.verify_comment = payload.verify_comment
            record.closed_by = None
            record.closed_at = None
            transition_thesis_status(
                db,
                thesis,
                ThesisStatus.RECTIFYING.value,
                user,
                reason=payload.verify_comment,
                request=request,
            )
            category = "rectification_returned"
            title = "论文整改被退回"
            verb = "验收退回，请继续整改"
        notify_user(
            db,
            user=uploader,
            category=category,
            title=title,
            content=f"论文 {thesis.thesis_code} {verb}：{payload.verify_comment}",
            related_thesis_id=thesis.id,
            channels=("in_app", "email"),
            commit=False,
        )
        db.flush()
        result = {
            "rectification_id": record.id,
            "status": record.status,
            "thesis_status": thesis.status,
            "submit_version": record.submit_version,
        }
    return result
