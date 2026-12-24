"""学校二级学院端业务服务：草稿、文件版本、提交重报、CSV、统计与整改。"""

from __future__ import annotations

import csv
import io
import json
import logging
import uuid
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from pydantic import ValidationError
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from app.core.audit import transition_thesis_status
from app.core.deps import CurrentUser, assert_college_scope
from app.core.enums import (
    DISCIPLINE_CATEGORIES,
    REVIEW_GRADE_LABELS,
    THESIS_STATUS_LABELS,
    FileRole,
    RectificationStatus,
    ThesisStatus,
    UserRole,
)
from app.core.exceptions import AppError, BadRequestError, ConflictError, NotFoundError
from app.core.notifier import notify_user
from app.core.pdf_report import generate_evaluation_pdf
from app.core.storage import (
    build_thesis_sensitive_keywords,
    create_thesis_file_record,
    get_storage,
    scan_zip_sensitive_names,
    strip_pdf_metadata,
)
from app.db.base import utcnow
from app.models.governance import Notification, RectificationRecord, SchoolFeedback
from app.models.org_user import SysUser
from app.models.thesis import Thesis, ThesisFile
from app.modules.college.schemas import (
    CollegeThesisDetail,
    CollegeThesisItem,
    CsvFailedRow,
    CsvImportResponse,
    DeleteResponse,
    ExpertOpinionItem,
    PublishedFeedbackItem,
    RectificationItem,
    RectificationRespondResponse,
    ResultSummary,
    SubmissionResponse,
    ThesisCreateRequest,
    ThesisFileItem,
    ThesisUpdateRequest,
)
from app.schemas.common import PageData


@dataclass(frozen=True)
class IncomingFile:
    filename: str
    content: bytes
    content_type: str | None = None


DRAFT_EDITABLE_STATUSES: frozenset[str] = frozenset(
    {ThesisStatus.DRAFT.value, ThesisStatus.RETURNED.value}
)
SAMPLED_STATUSES: frozenset[str] = frozenset(
    {
        ThesisStatus.SAMPLED.value,
        ThesisStatus.REVIEWING.value,
        ThesisStatus.REVIEWED_PENDING.value,
        ThesisStatus.PASSED.value,
        ThesisStatus.FAILED.value,
        ThesisStatus.RECHECK_APPLIED.value,
        ThesisStatus.RECTIFYING.value,
        ThesisStatus.RECTIFIED.value,
        ThesisStatus.RECTIFIED_CLOSED.value,
    }
)
GROUP_STATUSES: dict[str, frozenset[str]] = {
    "group:reviewing": frozenset(
        {
            ThesisStatus.SAMPLED.value,
            ThesisStatus.REVIEWING.value,
            ThesisStatus.REVIEWED_PENDING.value,
            ThesisStatus.RECHECK_APPLIED.value,
        }
    ),
    "group:reviewed": frozenset(
        {
            ThesisStatus.PASSED.value,
            ThesisStatus.FAILED.value,
            ThesisStatus.RECTIFYING.value,
            ThesisStatus.RECTIFIED.value,
            ThesisStatus.RECTIFIED_CLOSED.value,
        }
    ),
    "group:failed": frozenset(
        {
            ThesisStatus.FAILED.value,
            ThesisStatus.RECHECK_APPLIED.value,
            ThesisStatus.RECTIFYING.value,
            ThesisStatus.RECTIFIED.value,
            ThesisStatus.RECTIFIED_CLOSED.value,
        }
    ),
    "group:not_sampled": frozenset({ThesisStatus.NOT_SAMPLED.value}),
}
RECHECKING_STATUSES: frozenset[str] = frozenset(
    {
        ThesisStatus.SAMPLED.value,
        ThesisStatus.REVIEWING.value,
        ThesisStatus.REVIEWED_PENDING.value,
    }
)
ALLOWED_UPLOAD_ROLES: frozenset[str] = frozenset(
    {
        FileRole.MAIN_THESIS.value,
        FileRole.PLAGIARISM_REPORT.value,
        FileRole.ATTACHMENT.value,
    }
)
REQUIRED_SUBMIT_FIELDS: tuple[str, ...] = (
    "graduation_year",
    "thesis_type",
    "discipline_category",
    "department",
    "major",
    "class_name",
    "student_name",
    "student_no",
    "supervisor",
    "title",
    "abstract",
    "plagiarism_rate",
    "blind_confirmed",
)
CSV_HEADER_ALIASES: dict[str, str] = {
    "graduation_year": "graduation_year",
    "毕业届别": "graduation_year",
    "届别": "graduation_year",
    "thesis_type": "thesis_type",
    "论文类型": "thesis_type",
    "discipline_category": "discipline_category",
    "学科门类": "discipline_category",
    "department": "department",
    "院系": "department",
    "院系名称": "department",
    "major": "major",
    "专业": "major",
    "class_name": "class_name",
    "班级": "class_name",
    "student_name": "student_name",
    "姓名": "student_name",
    "学生姓名": "student_name",
    "student_no": "student_no",
    "学号": "student_no",
    "supervisor": "supervisor",
    "指导教师": "supervisor",
    "title": "title",
    "论文题目": "title",
    "题目": "title",
    "abstract": "abstract",
    "摘要": "abstract",
    "论文简介": "abstract",
    "plagiarism_rate": "plagiarism_rate",
    "查重率": "plagiarism_rate",
}
CSV_REQUIRED_HEADERS: frozenset[str] = frozenset(
    {
        "graduation_year",
        "discipline_category",
        "major",
        "class_name",
        "student_name",
        "student_no",
        "supervisor",
        "title",
    }
)
ALLOWED_OPINION_FIELDS: tuple[str, ...] = (
    "expert_alias",
    "total_score",
    "grade",
    "grade_label",
    "is_passed",
    "veto_triggered",
    "veto_reason",
    "comment",
)
DISCIPLINE_CATEGORY_VALUES: frozenset[str] = frozenset(
    item["value"] for item in DISCIPLINE_CATEGORIES
)
logger = logging.getLogger(__name__)


def _scope_ids(user: CurrentUser) -> tuple[int, int]:
    if user.school_id is None or user.college_id is None:
        raise AppError("二级学院账号未绑定学校或学院", http_status=403, code=40300)
    assert_college_scope(user, user.school_id, user.college_id)
    return user.school_id, user.college_id


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _normalize_rate(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        rate = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise AppError("查重率必须是数字", http_status=422, code=42200) from exc
    if rate < Decimal(0) or rate > Decimal(100):
        raise AppError("查重率必须在 0.00 到 100.00 之间", http_status=422, code=42200)
    quantized = rate.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if quantized != rate:
        raise AppError("查重率最多保留两位小数", http_status=422, code=42200)
    return quantized


def _validate_discipline_category(value: Any) -> str:
    cleaned = _clean_text(value)
    if cleaned and cleaned not in DISCIPLINE_CATEGORY_VALUES:
        raise AppError(
            "学科门类必须取自系统冻结的学科门类字典",
            http_status=422,
            code=42200,
        )
    return cleaned


def _new_thesis_code(graduation_year: int) -> str:
    year_part = (
        f"{graduation_year % 100:02d}" if 1900 <= graduation_year <= 2100 else "00"
    )
    return f"SC{year_part}{uuid.uuid4().hex[:10].upper()}"


def _check_duplicate_student(
    db: Session,
    *,
    college_id: int,
    graduation_year: int,
    student_no: str,
    exclude_thesis_id: int | None = None,
) -> None:
    if not (1900 <= graduation_year <= 2100) or not student_no:
        return
    stmt = select(Thesis.id).where(
        Thesis.college_id == college_id,
        Thesis.graduation_year == graduation_year,
        Thesis.student_no == student_no,
        Thesis.is_deleted.is_(False),
    )
    if exclude_thesis_id is not None:
        stmt = stmt.where(Thesis.id != exclude_thesis_id)
    if db.scalar(stmt.limit(1)) is not None:
        raise ConflictError(
            f"本院 {graduation_year} 届学号 {student_no} 已存在未删除论文",
            code=40900,
        )


def _load_thesis(
    db: Session,
    user: CurrentUser,
    thesis_id: int,
    *,
    lock: bool = False,
    include_deleted: bool = False,
) -> Thesis:
    stmt = select(Thesis).where(Thesis.id == thesis_id)
    if lock:
        stmt = stmt.with_for_update()
    thesis = db.scalar(stmt)
    if thesis is None:
        raise NotFoundError("论文不存在")
    assert_college_scope(user, thesis.school_id, thesis.college_id)
    if thesis.is_deleted and not include_deleted:
        raise NotFoundError("论文不存在")
    return thesis


def _active_file(db: Session, thesis_id: int, file_role: str) -> ThesisFile | None:
    return db.scalar(
        select(ThesisFile)
        .where(
            ThesisFile.thesis_id == thesis_id,
            ThesisFile.file_role == file_role,
            ThesisFile.is_current.is_(True),
        )
        .order_by(ThesisFile.version.desc(), ThesisFile.id.desc())
        .limit(1)
    )


def _file_item(record: ThesisFile) -> ThesisFileItem:
    return ThesisFileItem.model_validate(record)


def _resolve_storage(storage: Any | None) -> Any:
    return storage if storage is not None else get_storage()


def _save_upload(
    storage: Any,
    *,
    filename: str,
    content: bytes,
    content_type: str | None,
    file_role: str,
    sensitive_keywords: list[str],
) -> Any:
    return storage.save(
        filename,
        content,
        content_type,
        file_role=file_role,
        sensitive_keywords=sensitive_keywords,
    )


def _notify_school_academic_affairs(
    db: Session,
    user: CurrentUser,
    thesis: Thesis,
    *,
    category: str,
    title: str,
    content: str,
) -> list[Notification]:
    if user.school_id is None:
        return []
    recipients = list(
        db.scalars(
            select(SysUser)
            .where(
                SysUser.role == UserRole.ACADEMIC_AFFAIRS.value,
                SysUser.school_id == user.school_id,
                SysUser.status == 1,
            )
            .order_by(SysUser.id)
        )
    )
    return [
        notify_user(
            db,
            recipient,
            category=category,
            title=title,
            content=content,
            related_thesis_id=thesis.id,
            commit=False,
        )
        for recipient in recipients
    ]


def create_thesis(
    db: Session, user: CurrentUser, payload: ThesisCreateRequest
) -> CollegeThesisDetail:
    school_id, college_id = _scope_ids(user)
    data = payload.model_dump(exclude_unset=True)
    graduation_year = int(data.get("graduation_year") or 0)
    student_no = _clean_text(data.get("student_no"))
    _check_duplicate_student(
        db,
        college_id=college_id,
        graduation_year=graduation_year,
        student_no=student_no,
    )
    thesis = Thesis(
        thesis_code=_new_thesis_code(graduation_year),
        school_id=school_id,
        college_id=college_id,
        uploader_user_id=user.id,
        title=_clean_text(data.get("title")),
        department=_clean_text(data.get("department")),
        major=_clean_text(data.get("major")),
        class_name=_clean_text(data.get("class_name")),
        student_name=_clean_text(data.get("student_name")),
        student_no=student_no,
        abstract=_clean_text(data.get("abstract")),
        plagiarism_rate=_normalize_rate(data.get("plagiarism_rate")),
        status=ThesisStatus.DRAFT.value,
        graduation_year=graduation_year,
        thesis_type=_clean_text(data.get("thesis_type")),
        discipline_category=_validate_discipline_category(
            data.get("discipline_category")
        ),
        supervisor=_clean_text(data.get("supervisor")),
        blind_confirmed=bool(data.get("blind_confirmed") or False),
    )
    db.add(thesis)
    db.commit()
    db.refresh(thesis)
    return _build_thesis_detail(db, thesis, feedback_rows=None)


def update_thesis(
    db: Session,
    user: CurrentUser,
    thesis_id: int,
    payload: ThesisUpdateRequest,
) -> CollegeThesisDetail:
    thesis = _load_thesis(db, user, thesis_id, lock=True, include_deleted=True)
    if thesis.is_deleted or thesis.status not in DRAFT_EDITABLE_STATUSES:
        raise ConflictError("仅未删除的草稿或退回论文允许编辑", code=40901)

    data = payload.model_dump(exclude_unset=True)
    if "graduation_year" in data or "student_no" in data:
        effective_year = (
            int(data["graduation_year"] or 0)
            if "graduation_year" in data
            else int(thesis.graduation_year or 0)
        )
        effective_no = (
            _clean_text(data["student_no"])
            if "student_no" in data
            else thesis.student_no
        )
        _check_duplicate_student(
            db,
            college_id=thesis.college_id,
            graduation_year=effective_year,
            student_no=effective_no,
            exclude_thesis_id=thesis.id,
        )

    if "discipline_category" in data:
        thesis.discipline_category = _validate_discipline_category(
            data["discipline_category"]
        )
    for field in (
        "thesis_type",
        "department",
        "major",
        "class_name",
        "student_name",
        "student_no",
        "supervisor",
        "title",
        "abstract",
    ):
        if field in data:
            setattr(thesis, field, _clean_text(data[field]))
    if "graduation_year" in data:
        previous_year = int(thesis.graduation_year or 0)
        new_year = int(data["graduation_year"] or 0)
        thesis.graduation_year = new_year
        if (
            not (1900 <= previous_year <= 2100)
            and 1900 <= new_year <= 2100
            and thesis.thesis_code.upper().startswith("SC00")
        ):
            thesis.thesis_code = _new_thesis_code(new_year)
    if "plagiarism_rate" in data:
        thesis.plagiarism_rate = _normalize_rate(data["plagiarism_rate"])
    if "blind_confirmed" in data:
        thesis.blind_confirmed = bool(data["blind_confirmed"] or False)

    db.add(thesis)
    db.commit()
    db.refresh(thesis)
    return _build_thesis_detail(db, thesis, feedback_rows=None)


def soft_delete_thesis(
    db: Session, user: CurrentUser, thesis_id: int
) -> DeleteResponse:
    thesis = _load_thesis(db, user, thesis_id, lock=True, include_deleted=True)
    if (
        thesis.is_deleted
        or thesis.status != ThesisStatus.DRAFT.value
        or int(thesis.submission_version or 0) > 0
    ):
        raise ConflictError("仅从未提交过的草稿允许删除", code=40901)
    thesis.is_deleted = True
    db.add(thesis)
    db.commit()
    return DeleteResponse(deleted=True)


def upload_thesis_file(
    db: Session,
    user: CurrentUser,
    thesis_id: int,
    *,
    file_role: str,
    filename: str,
    content: bytes,
    content_type: str | None = None,
    storage: Any | None = None,
) -> ThesisFileItem:
    role = (file_role or "").strip()
    if role not in ALLOWED_UPLOAD_ROLES:
        raise BadRequestError(
            "上传 file_role 仅允许 main_thesis、plagiarism_report 或 attachment",
            code=40002,
        )

    thesis = _load_thesis(db, user, thesis_id, lock=True, include_deleted=True)
    if thesis.is_deleted or thesis.status not in DRAFT_EDITABLE_STATUSES:
        raise ConflictError("仅未删除的草稿或退回论文允许上传材料", code=40901)

    storage_backend = _resolve_storage(storage)
    keywords = build_thesis_sensitive_keywords(
        thesis,
        school_name=user.school_name,
        college_name=user.college_name,
    )
    saved_object_key: str | None = None
    committed = False
    try:
        meta = _save_upload(
            storage_backend,
            filename=filename,
            content=content,
            content_type=content_type,
            file_role=role,
            sensitive_keywords=keywords,
        )
        saved_object_key = meta.object_key
        record = create_thesis_file_record(
            db,
            thesis=thesis,
            file_role=role,
            meta=meta,
            uploaded_by=user.id,
            mime_type=content_type,
        )
        if role == FileRole.MAIN_THESIS.value:
            thesis.blind_confirmed = False
            db.add(thesis)
        db.commit()
        committed = True
        db.refresh(record)
        return _file_item(record)
    except Exception:
        if not committed:
            db.rollback()
            if saved_object_key:
                storage_backend.delete(saved_object_key)
        raise


def delete_thesis_file(
    db: Session,
    user: CurrentUser,
    thesis_id: int,
    file_id: int,
) -> DeleteResponse:
    thesis = _load_thesis(db, user, thesis_id, lock=True, include_deleted=True)
    if thesis.is_deleted or thesis.status not in DRAFT_EDITABLE_STATUSES:
        raise ConflictError("仅未删除的草稿或退回论文允许删除附件", code=40901)
    file_record = db.scalar(
        select(ThesisFile).where(
            ThesisFile.id == file_id, ThesisFile.thesis_id == thesis.id
        )
    )
    if file_record is None:
        raise NotFoundError("文件不存在")
    if file_record.file_role != FileRole.ATTACHMENT.value or not file_record.is_current:
        raise ConflictError("仅当前生效的 attachment 补充附件允许软删除", code=40901)
    file_record.is_current = False
    db.add(file_record)
    db.commit()
    return DeleteResponse(deleted=True)


def _missing_submit_fields(thesis: Thesis) -> list[str]:
    missing: list[str] = []
    if not isinstance(thesis.graduation_year, int) or not (
        1900 <= thesis.graduation_year <= 2100
    ):
        missing.append("graduation_year")
    for field in (
        "thesis_type",
        "discipline_category",
        "department",
        "major",
        "class_name",
        "student_name",
        "student_no",
        "supervisor",
        "title",
        "abstract",
    ):
        value = _clean_text(getattr(thesis, field, ""))
        if (
            field == "discipline_category"
            and value
            and value not in DISCIPLINE_CATEGORY_VALUES
        ):
            value = ""
        if not value:
            missing.append(field)
    if thesis.plagiarism_rate is None or not (
        Decimal(0) <= Decimal(str(thesis.plagiarism_rate)) <= Decimal(100)
    ):
        missing.append("plagiarism_rate")
    if thesis.blind_confirmed is not True:
        missing.append("blind_confirmed")
    return [field for field in REQUIRED_SUBMIT_FIELDS if field in missing]


def _rescan_current_zip_attachments(
    db: Session,
    user: CurrentUser,
    thesis: Thesis,
    *,
    storage: Any | None = None,
) -> None:
    attachments = list(
        db.scalars(
            select(ThesisFile)
            .where(
                ThesisFile.thesis_id == thesis.id,
                ThesisFile.file_role == FileRole.ATTACHMENT.value,
                ThesisFile.is_current.is_(True),
            )
            .order_by(ThesisFile.id.asc())
        )
    )
    zip_attachments = [
        item for item in attachments if item.original_name.lower().endswith(".zip")
    ]
    if not zip_attachments:
        return

    keywords = build_thesis_sensitive_keywords(
        thesis,
        school_name=user.school_name,
        college_name=user.college_name,
    )
    storage_backend = _resolve_storage(storage)
    for zip_file in zip_attachments:
        with storage_backend.open_stream(zip_file.object_key) as stream:
            scan_zip_sensitive_names(stream.read(), keywords)


def submit_thesis_for_school(
    db: Session,
    user: CurrentUser,
    thesis_id: int,
    *,
    request: Any = None,
    storage: Any | None = None,
) -> SubmissionResponse:
    thesis = _load_thesis(db, user, thesis_id, lock=True, include_deleted=True)
    if thesis.is_deleted or thesis.status not in DRAFT_EDITABLE_STATUSES:
        raise ConflictError("仅草稿或退回论文允许提交校审", code=40901)

    missing_fields = _missing_submit_fields(thesis)
    if missing_fields:
        raise AppError(
            "提交校审缺少必填字段",
            http_status=422,
            code=42200,
            data={"missing_fields": missing_fields},
        )

    # 草稿允许先传附件后补身份字段；提交时用最终身份关键词复扫已存 ZIP 条目名。
    _rescan_current_zip_attachments(db, user, thesis, storage=storage)

    main_file = _active_file(db, thesis.id, FileRole.MAIN_THESIS.value)
    report_file = _active_file(db, thesis.id, FileRole.PLAGIARISM_REPORT.value)
    missing_files: list[str] = []
    if main_file is None:
        missing_files.append(FileRole.MAIN_THESIS.value)
    if report_file is None:
        missing_files.append(FileRole.PLAGIARISM_REPORT.value)
    if missing_files:
        raise BadRequestError(
            "提交校审必须同时上传盲审主文档 PDF 与查重报告 PDF",
            code=40000,
            data={"missing_files": missing_files},
        )
    assert main_file is not None and report_file is not None

    if (
        thesis.last_submitted_main_file_id is not None
        and main_file.id != thesis.last_submitted_main_file_id
        and report_file.id == thesis.last_submitted_plagiarism_file_id
    ):
        raise BadRequestError(
            "更换盲审主文档后必须上传新版查重报告，不能复用上一次配对报告",
            code=40000,
            data={"reason": "main_thesis_changed_requires_new_plagiarism_report"},
        )

    was_returned = thesis.status == ThesisStatus.RETURNED.value
    thesis.submission_version = int(thesis.submission_version or 0) + 1
    thesis.last_submitted_main_file_id = main_file.id
    thesis.last_submitted_plagiarism_file_id = report_file.id
    db.add(thesis)
    transition_thesis_status(
        db,
        thesis,
        ThesisStatus.PENDING_SCHOOL,
        user,
        reason="学院重新提交校审" if was_returned else "学院提交校审",
        request=request,
    )
    _notify_school_academic_affairs(
        db,
        user,
        thesis,
        category="college_submission",
        title="二级学院重新提交校审" if was_returned else "二级学院提交校审",
        content=(
            f"{thesis.student_name}（{thesis.student_no}）的论文《{thesis.title}》"
            f"已提交校审，送审版本 v{thesis.submission_version}。"
        ),
    )
    db.commit()
    db.refresh(thesis)
    return SubmissionResponse(
        thesis_id=thesis.id,
        submission_version=thesis.submission_version,
        status=thesis.status,
    )


def _canonical_csv_header(raw: str) -> str | None:
    cleaned = raw.strip()
    return CSV_HEADER_ALIASES.get(cleaned) or CSV_HEADER_ALIASES.get(cleaned.lower())


def import_theses_csv(
    db: Session,
    user: CurrentUser,
    *,
    filename: str,
    content: bytes,
) -> CsvImportResponse:
    school_id, college_id = _scope_ids(user)
    if not filename or not filename.lower().endswith(".csv"):
        raise BadRequestError("批量导入仅支持 .csv 文件", code=40000)
    if not content:
        raise BadRequestError("CSV 文件内容不能为空", code=40000)
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise BadRequestError("CSV 文件必须使用 UTF-8 编码", code=40000) from exc

    reader = csv.DictReader(io.StringIO(text))
    raw_headers = reader.fieldnames or []
    canonical_headers = {_canonical_csv_header(item or "") for item in raw_headers}
    canonical_headers.discard(None)
    missing_headers = sorted(CSV_REQUIRED_HEADERS - canonical_headers)
    if missing_headers:
        raise BadRequestError(
            "CSV 缺少必要表头",
            code=40000,
            data={"missing_headers": missing_headers},
        )

    existing_keys = {
        (int(year), student_no)
        for year, student_no in db.execute(
            select(Thesis.graduation_year, Thesis.student_no).where(
                Thesis.college_id == college_id,
                Thesis.is_deleted.is_(False),
            )
        )
    }
    failed_rows: list[CsvFailedRow] = []
    imported_count = 0

    for row in reader:
        if not any(
            (value or "").strip() for value in row.values() if isinstance(value, str)
        ):
            continue
        row_no = reader.line_num
        canonical: dict[str, str] = {}
        for raw_header, value in row.items():
            if raw_header is None:
                continue
            key = _canonical_csv_header(raw_header)
            if key is not None:
                canonical[key] = _clean_text(value)

        try:
            graduation_year = int(canonical.get("graduation_year", ""))
            if not (1900 <= graduation_year <= 2100):
                raise ValueError("毕业届别必须在 1900 到 2100 之间")
        except ValueError:
            failed_rows.append(
                CsvFailedRow(row_no=row_no, reason="毕业届别不是合法四位年份")
            )
            continue

        empty_required = [
            field for field in sorted(CSV_REQUIRED_HEADERS) if not canonical.get(field)
        ]
        if empty_required:
            failed_rows.append(
                CsvFailedRow(
                    row_no=row_no, reason=f"必填字段为空: {', '.join(empty_required)}"
                )
            )
            continue

        if canonical["discipline_category"] not in DISCIPLINE_CATEGORY_VALUES:
            failed_rows.append(
                CsvFailedRow(
                    row_no=row_no, reason="学科门类不在系统冻结的学科门类字典中"
                )
            )
            continue

        try:
            plagiarism_rate = _normalize_rate(canonical.get("plagiarism_rate"))
        except AppError as exc:
            failed_rows.append(CsvFailedRow(row_no=row_no, reason=exc.message))
            continue

        student_no = canonical["student_no"]
        key = (graduation_year, student_no)
        if key in existing_keys:
            failed_rows.append(
                CsvFailedRow(
                    row_no=row_no,
                    reason=f"本院 {graduation_year} 届学号 {student_no} 已存在",
                )
            )
            continue

        thesis = Thesis(
            thesis_code=_new_thesis_code(graduation_year),
            school_id=school_id,
            college_id=college_id,
            uploader_user_id=user.id,
            title=canonical["title"],
            department=canonical.get("department", ""),
            major=canonical["major"],
            class_name=canonical["class_name"],
            student_name=canonical["student_name"],
            student_no=student_no,
            abstract=canonical.get("abstract", ""),
            plagiarism_rate=plagiarism_rate,
            status=ThesisStatus.DRAFT.value,
            graduation_year=graduation_year,
            thesis_type=canonical.get("thesis_type") or "毕业论文",
            discipline_category=canonical["discipline_category"],
            supervisor=canonical["supervisor"],
            blind_confirmed=False,
        )
        db.add(thesis)
        existing_keys.add(key)
        imported_count += 1

    db.commit()
    return CsvImportResponse(imported_count=imported_count, failed_rows=failed_rows)


def _base_thesis_conditions(
    user: CurrentUser,
    *,
    graduation_year: int | None = None,
) -> list[Any]:
    school_id, college_id = _scope_ids(user)
    conditions: list[Any] = [
        Thesis.school_id == school_id,
        Thesis.college_id == college_id,
        Thesis.is_deleted.is_(False),
    ]
    if graduation_year is not None:
        conditions.append(Thesis.graduation_year == graduation_year)
    return conditions


def _count(db: Session, conditions: list[Any]) -> int:
    return int(
        db.scalar(select(func.count()).select_from(Thesis).where(*conditions)) or 0
    )


def get_result_summary(
    db: Session,
    user: CurrentUser,
    *,
    graduation_year: int | None = None,
) -> ResultSummary:
    base = _base_thesis_conditions(user, graduation_year=graduation_year)
    draft_total = _count(db, [*base, Thesis.status == ThesisStatus.DRAFT.value])
    submitted_to_school_total = _count(
        db, [*base, Thesis.status != ThesisStatus.DRAFT.value]
    )
    sampled_total = _count(db, [*base, Thesis.status.in_(sorted(SAMPLED_STATUSES))])
    not_sampled_total = _count(
        db, [*base, Thesis.status == ThesisStatus.NOT_SAMPLED.value]
    )
    reviewed_total = _count(
        db,
        [
            *base,
            exists(
                select(SchoolFeedback.id).where(SchoolFeedback.thesis_id == Thesis.id)
            ),
        ],
    )
    rechecking_total = _count(
        db,
        [
            *base,
            Thesis.review_type == "recheck",
            Thesis.status.in_(sorted(RECHECKING_STATUSES)),
        ],
    )
    returned_total = _count(db, [*base, Thesis.status == ThesisStatus.RETURNED.value])
    rectifying_total = _count(
        db, [*base, Thesis.status == ThesisStatus.RECTIFYING.value]
    )
    return ResultSummary(
        draft_total=draft_total,
        submitted_to_school_total=submitted_to_school_total,
        sampled_total=sampled_total,
        not_sampled_total=not_sampled_total,
        reviewed_total=reviewed_total,
        rechecking_total=rechecking_total,
        returned_total=returned_total,
        rectifying_total=rectifying_total,
    )


def _sanitize_opinions(
    snapshot_json: str | None,
    *,
    feedback_id: int | None = None,
) -> list[ExpertOpinionItem]:
    if not snapshot_json:
        return []
    try:
        raw = json.loads(snapshot_json)
    except (TypeError, ValueError) as exc:
        logger.warning(
            "invalid expert_opinions_snapshot_json JSON feedback_id=%s error_type=%s",
            feedback_id,
            type(exc).__name__,
        )
        return []
    if not isinstance(raw, list):
        logger.warning(
            "invalid expert_opinions_snapshot_json structure feedback_id=%s root_type=%s",
            feedback_id,
            type(raw).__name__,
        )
        return []
    opinions: list[ExpertOpinionItem] = []
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            logger.warning(
                "invalid expert opinion entry feedback_id=%s index=%s item_type=%s",
                feedback_id,
                index,
                type(item).__name__,
            )
            continue
        normalized = {key: item.get(key) for key in ALLOWED_OPINION_FIELDS}
        if not normalized.get("expert_alias"):
            normalized["expert_alias"] = f"专家{index}"
        if normalized.get("veto_triggered") is None:
            normalized["veto_triggered"] = False
        if normalized.get("comment") is None:
            normalized["comment"] = ""
        try:
            opinions.append(ExpertOpinionItem.model_validate(normalized))
        except ValidationError as exc:
            logger.warning(
                "invalid expert opinion fields feedback_id=%s index=%s error_count=%s",
                feedback_id,
                index,
                len(exc.errors()),
            )
    return opinions


def _grade_label(grade: str | None) -> str | None:
    if not grade:
        return None
    return REVIEW_GRADE_LABELS.get(grade)


def _feedback_is_passed(grade: str | None, status_snapshot: str | None) -> bool | None:
    if grade in {"A", "B", "C"}:
        return True
    if grade == "D":
        return False
    if status_snapshot:
        return status_snapshot in {
            ThesisStatus.PASSED.value,
            ThesisStatus.RECTIFIED.value,
            ThesisStatus.RECTIFIED_CLOSED.value,
        }
    return None


def _feedback_item(feedback: SchoolFeedback) -> PublishedFeedbackItem:
    grade = feedback.grade_snapshot
    avg_score = (
        float(feedback.avg_score_snapshot)
        if feedback.avg_score_snapshot is not None
        else None
    )
    return PublishedFeedbackItem(
        round_no=feedback.round_no,
        summary_comment=feedback.summary_comment,
        avg_score=avg_score,
        grade=grade,
        grade_label=_grade_label(grade),
        is_passed=_feedback_is_passed(grade, feedback.status_snapshot),
        status_snapshot=feedback.status_snapshot,
        expert_opinions=_sanitize_opinions(
            feedback.expert_opinions_snapshot_json,
            feedback_id=feedback.id,
        ),
        pushed_at=feedback.pushed_at,
    )


def _latest_feedback_map(
    db: Session,
    thesis_ids: list[int],
) -> dict[int, SchoolFeedback]:
    if not thesis_ids:
        return {}
    rows = db.scalars(
        select(SchoolFeedback)
        .where(SchoolFeedback.thesis_id.in_(thesis_ids))
        .order_by(
            SchoolFeedback.thesis_id,
            SchoolFeedback.round_no.desc(),
            SchoolFeedback.id.desc(),
        )
    )
    result: dict[int, SchoolFeedback] = {}
    for feedback in rows:
        result.setdefault(feedback.thesis_id, feedback)
    return result


def _build_thesis_item(
    thesis: Thesis,
    feedback: SchoolFeedback | None,
) -> CollegeThesisItem:
    feedback_item = _feedback_item(feedback) if feedback is not None else None
    return CollegeThesisItem(
        id=thesis.id,
        thesis_code=thesis.thesis_code,
        title=thesis.title,
        graduation_year=thesis.graduation_year,
        thesis_type=thesis.thesis_type,
        discipline_category=thesis.discipline_category,
        department=thesis.department,
        major=thesis.major,
        class_name=thesis.class_name,
        student_name=thesis.student_name,
        student_no=thesis.student_no,
        supervisor=thesis.supervisor,
        plagiarism_rate=(
            float(thesis.plagiarism_rate)
            if thesis.plagiarism_rate is not None
            else None
        ),
        status=thesis.status,
        status_label=THESIS_STATUS_LABELS.get(
            ThesisStatus(thesis.status), thesis.status
        ),
        review_type=thesis.review_type,
        submission_version=int(thesis.submission_version or 0),
        avg_score=feedback_item.avg_score if feedback_item else None,
        grade=feedback_item.grade if feedback_item else None,
        grade_label=feedback_item.grade_label if feedback_item else None,
        is_passed=feedback_item.is_passed if feedback_item else None,
        latest_feedback_round_no=feedback_item.round_no if feedback_item else None,
        created_at=thesis.created_at,
        updated_at=thesis.updated_at,
    )


def _rectification_item(rect: RectificationRecord, thesis: Thesis) -> RectificationItem:
    return RectificationItem(
        id=rect.id,
        thesis_id=thesis.id,
        thesis_code=thesis.thesis_code,
        title=thesis.title,
        student_name=thesis.student_name,
        student_no=thesis.student_no,
        major=thesis.major,
        graduation_year=thesis.graduation_year,
        thesis_status=thesis.status,
        school_id=rect.school_id,
        college_id=rect.college_id,
        issue_note=rect.issue_note,
        status=rect.status,
        response_note=rect.response_note,
        submit_version=int(rect.submit_version or 0),
        submitted_by=rect.submitted_by,
        submitted_at=rect.submitted_at,
        closed_by=rect.closed_by,
        closed_at=rect.closed_at,
        verify_comment=rect.verify_comment,
        created_at=rect.created_at,
        updated_at=rect.updated_at,
    )


def _build_thesis_detail(
    db: Session,
    thesis: Thesis,
    *,
    feedback_rows: list[SchoolFeedback] | None,
) -> CollegeThesisDetail:
    if feedback_rows is None:
        feedback_rows = list(
            db.scalars(
                select(SchoolFeedback)
                .where(SchoolFeedback.thesis_id == thesis.id)
                .order_by(SchoolFeedback.round_no.desc(), SchoolFeedback.id.desc())
            )
        )
    else:
        feedback_rows = sorted(
            feedback_rows,
            key=lambda item: (item.round_no, item.id),
            reverse=True,
        )
    feedback_items = [_feedback_item(item) for item in feedback_rows]
    latest_feedback = feedback_items[0] if feedback_items else None
    history = feedback_items[1:]

    files = list(
        db.scalars(
            select(ThesisFile)
            .where(ThesisFile.thesis_id == thesis.id)
            .order_by(ThesisFile.id.asc())
        )
    )
    rectifications = list(
        db.scalars(
            select(RectificationRecord)
            .where(RectificationRecord.thesis_id == thesis.id)
            .order_by(RectificationRecord.id.desc())
        )
    )
    item = _build_thesis_item(thesis, feedback_rows[0] if feedback_rows else None)
    return CollegeThesisDetail(
        **item.model_dump(),
        abstract=thesis.abstract,
        blind_confirmed=bool(thesis.blind_confirmed),
        school_review_comment=thesis.school_review_comment,
        last_submitted_main_file_id=thesis.last_submitted_main_file_id,
        last_submitted_plagiarism_file_id=thesis.last_submitted_plagiarism_file_id,
        submitted_at=thesis.submitted_at,
        files=[_file_item(item) for item in files],
        latest_feedback=latest_feedback,
        published_feedback_history=history,
        rectifications=[_rectification_item(rect, thesis) for rect in rectifications],
    )


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_results(
    db: Session,
    user: CurrentUser,
    *,
    graduation_year: int | None = None,
    keyword: str | None = None,
    status: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PageData[CollegeThesisItem]:
    conditions = _base_thesis_conditions(user, graduation_year=graduation_year)
    if status:
        status_value = status.strip()
        allowed_exact = {item.value for item in ThesisStatus}
        if status_value in GROUP_STATUSES:
            conditions.append(Thesis.status.in_(sorted(GROUP_STATUSES[status_value])))
        elif status_value in allowed_exact:
            conditions.append(Thesis.status == status_value)
        else:
            raise AppError(
                "不支持的结果状态或快捷分组",
                http_status=422,
                code=42200,
                data={
                    "field": "status",
                    "allowed_groups": sorted(GROUP_STATUSES),
                    "allowed_statuses": sorted(allowed_exact),
                },
            )
    if keyword and keyword.strip():
        pattern = f"%{_escape_like(keyword.strip())}%"
        conditions.append(
            or_(
                Thesis.title.ilike(pattern, escape="\\"),
                Thesis.student_name.ilike(pattern, escape="\\"),
                Thesis.student_no.ilike(pattern, escape="\\"),
                Thesis.major.ilike(pattern, escape="\\"),
                Thesis.thesis_code.ilike(pattern, escape="\\"),
            )
        )

    total = _count(db, conditions)
    offset = (page - 1) * page_size
    rows = list(
        db.scalars(
            select(Thesis)
            .where(*conditions)
            .order_by(Thesis.updated_at.desc(), Thesis.id.desc())
            .offset(offset)
            .limit(page_size)
        )
    )
    feedback_map = _latest_feedback_map(db, [item.id for item in rows])
    return PageData[CollegeThesisItem](
        items=[_build_thesis_item(item, feedback_map.get(item.id)) for item in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_result_detail(
    db: Session,
    user: CurrentUser,
    thesis_id: int,
) -> CollegeThesisDetail:
    thesis = _load_thesis(db, user, thesis_id)
    return _build_thesis_detail(db, thesis, feedback_rows=None)


def export_result_pdf(
    db: Session,
    user: CurrentUser,
    thesis_id: int,
) -> tuple[bytes, str]:
    thesis = _load_thesis(db, user, thesis_id)
    feedback = db.scalar(
        select(SchoolFeedback)
        .where(SchoolFeedback.thesis_id == thesis.id)
        .order_by(SchoolFeedback.round_no.desc(), SchoolFeedback.id.desc())
        .limit(1)
    )
    if feedback is None:
        raise ConflictError("该论文尚未发布学校反馈，暂不可导出 PDF", code=40901)
    published = _feedback_item(feedback)
    payload = {
        "thesis_code": thesis.thesis_code,
        "title": thesis.title,
        "school_name": user.school_name or "",
        "college_name": user.college_name or "",
        "major": thesis.major,
        "student_name": thesis.student_name,
        "student_no": thesis.student_no,
        "supervisor": thesis.supervisor,
        "graduation_year": thesis.graduation_year,
        "thesis_type": thesis.thesis_type,
        "discipline_category": thesis.discipline_category,
        "round_no": published.round_no,
        "avg_score": published.avg_score,
        "grade": published.grade or "",
        "grade_label": published.grade_label or "",
        "is_passed": published.is_passed,
        "summary_comment": published.summary_comment,
        "expert_opinions": [item.model_dump() for item in published.expert_opinions],
    }
    return generate_evaluation_pdf(payload), thesis.thesis_code


def list_rectifications(
    db: Session,
    user: CurrentUser,
    *,
    status: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PageData[RectificationItem]:
    school_id, college_id = _scope_ids(user)
    conditions: list[Any] = [
        RectificationRecord.school_id == school_id,
        RectificationRecord.college_id == college_id,
        RectificationRecord.thesis_id == Thesis.id,
        Thesis.is_deleted.is_(False),
    ]
    if status:
        status_value = status.strip()
        allowed = {item.value for item in RectificationStatus}
        if status_value not in allowed:
            raise AppError(
                "不支持的整改状态",
                http_status=422,
                code=42200,
                data={"field": "status", "allowed_statuses": sorted(allowed)},
            )
        conditions.append(RectificationRecord.status == status_value)

    total = int(
        db.scalar(
            select(func.count())
            .select_from(RectificationRecord)
            .join(Thesis, Thesis.id == RectificationRecord.thesis_id)
            .where(*conditions)
        )
        or 0
    )
    offset = (page - 1) * page_size
    pairs = list(
        db.execute(
            select(RectificationRecord, Thesis)
            .join(Thesis, Thesis.id == RectificationRecord.thesis_id)
            .where(*conditions)
            .order_by(
                RectificationRecord.created_at.desc(), RectificationRecord.id.desc()
            )
            .offset(offset)
            .limit(page_size)
        ).all()
    )
    return PageData[RectificationItem](
        items=[_rectification_item(rect, thesis) for rect, thesis in pairs],
        total=total,
        page=page,
        page_size=page_size,
    )


def respond_rectification(
    db: Session,
    user: CurrentUser,
    rectification_id: int,
    *,
    response_note: str,
    rectification_thesis: IncomingFile | None,
    rectification_attachments: list[IncomingFile] | None = None,
    request: Any = None,
    storage: Any | None = None,
) -> RectificationRespondResponse:
    rect = db.scalar(
        select(RectificationRecord)
        .where(RectificationRecord.id == rectification_id)
        .with_for_update()
    )
    if rect is None:
        raise NotFoundError("整改任务不存在")
    assert_college_scope(user, rect.school_id, rect.college_id)

    thesis = db.scalar(
        select(Thesis).where(Thesis.id == rect.thesis_id).with_for_update()
    )
    if thesis is None or thesis.is_deleted:
        raise NotFoundError("整改关联论文不存在")
    assert_college_scope(user, thesis.school_id, thesis.college_id)
    if (
        rect.status != RectificationStatus.PENDING.value
        or thesis.status != ThesisStatus.RECTIFYING.value
    ):
        raise ConflictError("仅待整改的 RECTIFYING 论文允许提交整改材料", code=40901)

    note = _clean_text(response_note)
    if not note:
        raise AppError(
            "整改说明不能为空",
            http_status=422,
            code=42200,
            data={"missing_fields": ["response_note"]},
        )
    if rectification_thesis is None or not rectification_thesis.filename:
        raise BadRequestError("必须上传新版整改论文 PDF", code=40002)

    # 整改论文与主文档同为对校交付的 PDF：落盘前解析并剥离元数据，
    # 无法解析时保持 fail-closed，拒绝提交且保持整改单/论文状态不变。
    primary_content = strip_pdf_metadata(rectification_thesis.content)

    attachments = [
        item
        for item in (rectification_attachments or [])
        if item.filename or item.content
    ]
    storage_backend = _resolve_storage(storage)
    keywords = build_thesis_sensitive_keywords(
        thesis,
        school_name=user.school_name,
        college_name=user.college_name,
    )
    saved_keys: list[str] = []
    committed = False
    try:
        primary_meta = _save_upload(
            storage_backend,
            filename=rectification_thesis.filename,
            content=primary_content,
            content_type=rectification_thesis.content_type,
            file_role=FileRole.RECTIFICATION_THESIS.value,
            sensitive_keywords=keywords,
        )
        saved_keys.append(primary_meta.object_key)
        create_thesis_file_record(
            db,
            thesis=thesis,
            file_role=FileRole.RECTIFICATION_THESIS.value,
            meta=primary_meta,
            uploaded_by=user.id,
            mime_type=rectification_thesis.content_type,
        )

        for attachment in attachments:
            attachment_meta = _save_upload(
                storage_backend,
                filename=attachment.filename,
                content=attachment.content,
                content_type=attachment.content_type,
                file_role=FileRole.RECTIFICATION_ATTACHMENT.value,
                sensitive_keywords=keywords,
            )
            saved_keys.append(attachment_meta.object_key)
            create_thesis_file_record(
                db,
                thesis=thesis,
                file_role=FileRole.RECTIFICATION_ATTACHMENT.value,
                meta=attachment_meta,
                uploaded_by=user.id,
                mime_type=attachment.content_type,
            )

        rect.response_note = note
        rect.submitted_by = user.id
        rect.submitted_at = utcnow()
        rect.submit_version = int(rect.submit_version or 0) + 1
        rect.status = RectificationStatus.SUBMITTED.value
        db.add(rect)
        transition_thesis_status(
            db,
            thesis,
            ThesisStatus.RECTIFIED,
            user,
            reason="二级学院提交整改材料",
            request=request,
        )
        _notify_school_academic_affairs(
            db,
            user,
            thesis,
            category="rectification_submitted",
            title="二级学院提交整改材料",
            content=(
                f"{thesis.student_name}（{thesis.student_no}）的论文《{thesis.title}》"
                f"已提交整改材料，整改提交版本 v{rect.submit_version}。"
            ),
        )
        db.commit()
        committed = True
        db.refresh(rect)
        db.refresh(thesis)
        return RectificationRespondResponse(
            rectification_id=rect.id,
            submit_version=rect.submit_version,
            status=rect.status,
            thesis_status=thesis.status,
        )
    except Exception:
        if not committed:
            db.rollback()
            for object_key in saved_keys:
                storage_backend.delete(object_key)
        raise
