"""专家与专家组组长端领域服务。"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from fastapi import Response
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session, joinedload

from app.core.audit import record_audit_log, transition_thesis_status
from app.core.deps import CurrentUser
from app.core.enums import (
    AssignmentStatus,
    DispatchMode,
    FileRole,
    ReviewGrade,
    ThesisStatus,
    UserRole,
    evaluate_rubric_grade,
    parse_grade_thresholds,
)
from app.core.exceptions import (
    AppError,
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.core.notifier import notify_expert_leaders, notify_user
from app.core.security import (
    decrypt_sensitive,
    email_hash_for,
    encrypt_email,
    encrypt_sensitive,
    hmac_index,
    mask_bank_card,
    mask_email,
    mask_id_card,
    mask_phone,
)
from app.core.state_machine import SYSTEM_ACTOR_ROLE
from app.core.storage import (
    ZipEntrySpec,
    build_thesis_zip_stream,
    get_storage,
    strip_pdf_metadata,
)
from app.core.verification import issue_verification_code, verify_and_consume_code
from app.db.base import utcnow
from app.models.governance import SchoolFeedback
from app.models.org_user import ExpertProfile, School, SysUser
from app.models.review import (
    ReviewAssignment,
    ReviewItemScore,
    ReviewRecord,
    ReviewRubric,
    ReviewRubricItem,
)
from app.models.thesis import Thesis, ThesisFile
from app.modules.expert.schemas import (
    BindContactRequest,
    DispatchRequest,
    ExpertProfileRequest,
    FeedbackRequest,
    ReassignRequest,
    ReviewDraftRequest,
    SendBindCodeRequest,
    SupplementDispatchRequest,
)

TWO_PLACES = Decimal("0.01")
LEADER_VISIBLE_STATUSES = frozenset(
    {
        ThesisStatus.REVIEWING.value,
        ThesisStatus.REVIEWED_PENDING.value,
        ThesisStatus.PASSED.value,
        ThesisStatus.FAILED.value,
    }
)
LEADER_ALWAYS_BLOCKED_STATUSES = frozenset(
    {
        ThesisStatus.DRAFT.value,
        ThesisStatus.PENDING_SCHOOL.value,
        ThesisStatus.RETURNED.value,
        ThesisStatus.SUBMITTED.value,
        ThesisStatus.NOT_SAMPLED.value,
        ThesisStatus.SAMPLED.value,
    }
)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^1[3-9]\d{9}$")


def _invalid(message: str, data: Any = None) -> AppError:
    return AppError(message, http_status=422, code=42200, data=data)


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _decimal(value: Any, field: str = "数值") -> Decimal:
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise _invalid(f"{field}必须为合法数值") from exc


def _page(items: list[dict[str, Any]], total: int, page: int, page_size: int) -> dict[str, Any]:
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def _request_meta(request: Any) -> tuple[str, str]:
    if request is None:
        return "", ""
    path = ""
    ip = ""
    url = getattr(request, "url", None)
    if url is not None and hasattr(url, "path"):
        path = str(url.path)
    elif hasattr(request, "path"):
        path = str(request.path)
    client = getattr(request, "client", None)
    if client is not None and getattr(client, "host", None):
        ip = str(client.host)
    if isinstance(request, dict):
        path = str(request.get("path", request.get("request_path", path)))
        ip = str(request.get("ip", request.get("ip_address", ip)))
    return path[:255], ip[:64]


def _audit(
    db: Session,
    operator: CurrentUser | None,
    action: str,
    resource_type: str,
    resource_id: str = "",
    detail: dict[str, Any] | None = None,
    request: Any = None,
) -> None:
    path, ip = _request_meta(request)
    record_audit_log(
        db,
        actor_user_id=operator.id if operator is not None else None,
        actor_role=(
            operator.role.value
            if operator is not None and isinstance(operator.role, UserRole)
            else str(operator.role) if operator is not None else SYSTEM_ACTOR_ROLE
        ),
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        detail=detail or {},
        ip_address=ip,
        request_path=path,
    )


def _load_user(db: Session, user_id: int) -> SysUser:
    user = db.scalar(
        select(SysUser)
        .options(
            joinedload(SysUser.school),
            joinedload(SysUser.college),
            joinedload(SysUser.expert_profile),
        )
        .where(SysUser.id == user_id)
    )
    if user is None:
        raise NotFoundError("用户不存在")
    return user


def _school_name_map(db: Session, school_ids: Iterable[int | None]) -> dict[int, str]:
    ids = {int(item) for item in school_ids if item is not None}
    if not ids:
        return {}
    return {
        school.id: school.school_name
        for school in db.scalars(select(School).where(School.id.in_(ids)))
    }


def _mask_username(username: str | None) -> str:
    value = (username or "").strip()
    if not value:
        return "***"
    if len(value) == 1:
        return "***"
    if len(value) == 2:
        return f"{value[0]}***"
    return f"{value[0]}***{value[-1]}"


def _serialize_profile(db: Session, user: SysUser) -> dict[str, Any]:
    profile = user.expert_profile
    is_leader = user.role == UserRole.EXPERT_LEADER.value
    school_id = profile.school_id if profile is not None else user.school_id
    school_name = user.school.school_name if user.school is not None else None
    if school_id is not None and school_name is None:
        school_name = _school_name_map(db, [school_id]).get(school_id)
    bank_plain = decrypt_sensitive(profile.bank_card_enc) if profile and not is_leader else None
    id_plain = decrypt_sensitive(profile.id_card_enc) if profile and not is_leader else None
    return {
        "id": user.id,
        "username_masked": _mask_username(user.username),
        "role": user.role,
        "real_name": (profile.real_name if profile else user.real_name) or "",
        "organization": (profile.organization if profile else "") or "",
        "title": (profile.title if profile else "") or "",
        "major_field": (profile.major_field if profile else "") or "",
        "school_id": school_id,
        "school_name": school_name,
        "is_external": bool(profile.is_external) if profile is not None else False,
        "bank_name": None if is_leader else ((profile.bank_name if profile else "") or ""),
        "bank_card_masked": None if is_leader else mask_bank_card(bank_plain),
        "id_card_masked": None if is_leader else mask_id_card(id_plain),
        "phone_masked": mask_phone(decrypt_sensitive(user.phone_enc)),
        "email_masked": mask_email(decrypt_sensitive(user.email_enc)),
        "profile_completed": bool(profile.profile_completed) if profile is not None else False,
    }


def get_profile(db: Session, current_user: CurrentUser) -> dict[str, Any]:
    user = _load_user(db, current_user.id)
    return _serialize_profile(db, user)


def _save_profile(
    db: Session,
    current_user: CurrentUser,
    req: ExpertProfileRequest,
    *,
    initial: bool,
    request: Any = None,
) -> dict[str, Any]:
    user = _load_user(db, current_user.id)
    is_leader = user.role == UserRole.EXPERT_LEADER.value
    profile = user.expert_profile
    if profile is None:
        profile = ExpertProfile(
            user_id=user.id,
            school_id=user.school_id,
            is_external=bool(user.school_id is None and is_leader),
        )
        db.add(profile)
        db.flush()

    fields = set(req.model_fields_set)
    if "school_id" in fields and req.school_id != profile.school_id:
        raise _invalid("school_id 由评估院建号设定，本人只读不可修改", {"field": "school_id"})
    if "is_external" in fields and bool(req.is_external) != bool(profile.is_external):
        raise _invalid("is_external 由评估院建号设定，本人只读不可修改", {"field": "is_external"})

    settlement_fields = fields & {"bank_card", "bank_name", "id_card"}
    if is_leader and settlement_fields:
        raise _invalid(
            "专家组组长严禁采集银行卡、开户行与身份证信息",
            {"forbidden_fields": sorted(settlement_fields)},
        )

    values = {
        "real_name": (req.real_name if "real_name" in fields else profile.real_name).strip(),
        "organization": (
            req.organization if "organization" in fields else profile.organization
        ).strip(),
        "title": (req.title if "title" in fields else profile.title).strip(),
        "major_field": (
            req.major_field if "major_field" in fields else profile.major_field
        ).strip(),
    }
    for key, value in values.items():
        if not value:
            raise _invalid(f"{key} 不能为空", {"field": key})

    if is_leader:
        profile.bank_card_enc = None
        profile.bank_name = ""
        profile.id_card_enc = None
        profile.id_card_hash = None
    else:
        existing_bank = decrypt_sensitive(profile.bank_card_enc)
        existing_id = decrypt_sensitive(profile.id_card_enc)
        existing_bank_name = (profile.bank_name or "").strip()
        bank_card = (
            (req.bank_card or "").strip()
            if "bank_card" in fields
            else (existing_bank or "").strip()
        )
        submitted_bank_name = (req.bank_name or "").strip() if "bank_name" in fields else ""
        bank_name = submitted_bank_name or (
            existing_bank_name
            if bool(profile.profile_completed) and not initial
            else ""
        )
        id_card = (
            (req.id_card or "").strip().upper()
            if "id_card" in fields
            else (existing_id or "").strip().upper()
        )
        missing = [
            name
            for name, value in (
                ("bank_card", bank_card),
                ("bank_name", bank_name),
                ("id_card", id_card),
            )
            if not value
        ]
        if missing:
            raise _invalid(
                "普通评审专家必须填写完整结算三项（银行卡、开户行、身份证）",
                {"missing_fields": missing},
            )
        id_hash = hmac_index(id_card)
        duplicate = db.scalar(
            select(ExpertProfile.id).where(
                ExpertProfile.id_card_hash == id_hash,
                ExpertProfile.id != profile.id,
            )
        )
        if duplicate is not None:
            raise ConflictError("身份证号已被其他专家档案使用", code=40900)
        profile.bank_card_enc = encrypt_sensitive(bank_card)
        profile.bank_name = bank_name
        profile.id_card_enc = encrypt_sensitive(id_card)
        profile.id_card_hash = id_hash

    profile.real_name = values["real_name"]
    profile.organization = values["organization"]
    profile.title = values["title"]
    profile.major_field = values["major_field"]
    profile.profile_completed = True
    user.real_name = values["real_name"]
    user.is_first_login = False
    db.add(profile)
    db.add(user)
    _audit(
        db,
        current_user,
        "expert_onboarding" if initial else "expert_profile_update",
        "expert_profile",
        str(profile.id),
        {
            "role": user.role,
            "profile_completed": True,
            "self_modified_school": False,
        },
        request,
    )
    db.commit()
    db.refresh(user)
    return _serialize_profile(db, user)


def complete_onboarding(
    db: Session,
    current_user: CurrentUser,
    req: ExpertProfileRequest,
    request: Any = None,
) -> dict[str, Any]:
    return _save_profile(db, current_user, req, initial=True, request=request)


def update_profile(
    db: Session,
    current_user: CurrentUser,
    req: ExpertProfileRequest,
    request: Any = None,
) -> dict[str, Any]:
    return _save_profile(db, current_user, req, initial=False, request=request)


def send_bind_code(
    db: Session,
    current_user: CurrentUser,
    req: SendBindCodeRequest,
) -> dict[str, Any]:
    target = req.target.strip()
    if req.channel == "sms":
        if not PHONE_RE.fullmatch(target):
            raise _invalid("手机号格式不正确")
        target_hash = hmac_index(target)
        duplicate = db.scalar(
            select(SysUser.id).where(
                SysUser.phone_hash == target_hash,
                SysUser.id != current_user.id,
            )
        )
        purpose = "bind_phone"
    else:
        target = target.lower()
        if len(target) > 254 or not EMAIL_RE.fullmatch(target):
            raise _invalid("邮箱格式不正确")
        target_hash = email_hash_for(target)
        duplicate = db.scalar(
            select(SysUser.id).where(
                SysUser.email_hash == target_hash,
                SysUser.id != current_user.id,
            )
        )
        purpose = "bind_email"
    if duplicate is not None:
        raise ConflictError("该联系方式已被其他账号绑定", code=40900)
    _, ttl = issue_verification_code(
        db,
        channel=req.channel,
        target=target,
        purpose=purpose,
        user_id=current_user.id,
    )
    return {"sent": True, "ttl_seconds": ttl}


def bind_contact(
    db: Session,
    current_user: CurrentUser,
    req: BindContactRequest,
) -> dict[str, Any]:
    user = _load_user(db, current_user.id)
    target = req.target.strip()
    try:
        if req.channel == "sms":
            if not PHONE_RE.fullmatch(target):
                raise _invalid("手机号格式不正确")
            purpose = "bind_phone"
            target_hash = hmac_index(target)
            duplicate = db.scalar(
                select(SysUser.id).where(
                    SysUser.phone_hash == target_hash,
                    SysUser.id != user.id,
                )
            )
            if duplicate is not None:
                raise ConflictError("该手机号已被其他账号绑定", code=40900)
            verify_and_consume_code(
                db,
                channel="sms",
                target=target,
                purpose=purpose,
                code=req.code,
            )
            user.phone_enc = encrypt_sensitive(target)
            user.phone_hash = target_hash
        else:
            target = target.lower()
            if len(target) > 254 or not EMAIL_RE.fullmatch(target):
                raise _invalid("邮箱格式不正确")
            purpose = "bind_email"
            target_hash = email_hash_for(target)
            duplicate = db.scalar(
                select(SysUser.id).where(
                    SysUser.email_hash == target_hash,
                    SysUser.id != user.id,
                )
            )
            if duplicate is not None:
                raise ConflictError("该邮箱已被其他账号绑定", code=40900)
            verify_and_consume_code(
                db,
                channel="email",
                target=target,
                purpose=purpose,
                code=req.code,
            )
            user.email_enc, user.email_hash = encrypt_email(target)
        db.add(user)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(user)
    return {
        "bound": True,
        "channel": req.channel,
        "phone_masked": mask_phone(decrypt_sensitive(user.phone_enc)),
        "email_masked": mask_email(decrypt_sensitive(user.email_enc)),
    }


# ---------------- 双盲评审任务 ----------------


def _current_thesis_file(db: Session, thesis_id: int, role: str) -> ThesisFile | None:
    return db.scalar(
        select(ThesisFile)
        .where(
            ThesisFile.thesis_id == thesis_id,
            ThesisFile.file_role == role,
            ThesisFile.is_current.is_(True),
        )
        .order_by(ThesisFile.version.desc(), ThesisFile.id.desc())
        .limit(1)
    )


def _load_active_assignment(
    db: Session, assignment_id: int, current_user: CurrentUser
) -> tuple[ReviewAssignment, Thesis]:
    assignment = db.scalar(select(ReviewAssignment).where(ReviewAssignment.id == assignment_id))
    if assignment is None:
        raise NotFoundError("评审任务不存在")
    if assignment.expert_user_id != current_user.id or assignment.status == AssignmentStatus.CANCELLED.value:
        raise ForbiddenError("无权访问该评审任务或任务已被收回")
    thesis = db.scalar(select(Thesis).where(Thesis.id == assignment.thesis_id))
    if thesis is None or thesis.is_deleted:
        raise ForbiddenError("无权访问该评审任务")
    return assignment, thesis


def _assignment_record(db: Session, assignment_id: int) -> ReviewRecord | None:
    return db.scalar(
        select(ReviewRecord)
        .options(joinedload(ReviewRecord.item_scores))
        .where(ReviewRecord.assignment_id == assignment_id)
    )


def _assignment_score_fields(record: ReviewRecord | None) -> tuple[Any, str | None, str | None, bool]:
    if record is None:
        return None, None, None, False
    submitted = not bool(record.is_draft)
    return (
        record.total_score if submitted else None,
        record.grade if submitted else None,
        _iso(record.submitted_at) if submitted else None,
        submitted,
    )


def _anonymous_code(thesis: Thesis) -> str:
    return f"ANON-{thesis.id:06d}"


def _rubric_payload(db: Session, rubric_id: int | None) -> dict[str, Any] | None:
    if rubric_id is None:
        return None
    rubric = db.scalar(
        select(ReviewRubric)
        .options(joinedload(ReviewRubric.items))
        .where(ReviewRubric.id == rubric_id)
    )
    if rubric is None:
        return None
    try:
        thresholds = {
            key: float(value)
            for key, value in parse_grade_thresholds(rubric.grade_thresholds_json).items()
        }
    except AppError:
        thresholds = {}
    return {
        "id": rubric.id,
        "rubric_name": rubric.rubric_name,
        "discipline_category": rubric.discipline_category,
        "version": rubric.version,
        "max_score": float(rubric.max_score),
        "pass_score": float(rubric.pass_score),
        "grade_thresholds": thresholds,
        "items": [
            {
                "id": item.id,
                "level1_name": item.level1_name,
                "level1_weight": float(item.level1_weight),
                "level2_name": item.level2_name,
                "level2_description": item.level2_description,
                "max_score": float(item.max_score),
                "sort_order": item.sort_order,
            }
            for item in sorted(rubric.items, key=lambda row: (row.sort_order, row.id))
        ],
    }


def list_assignments(
    db: Session,
    current_user: CurrentUser,
    *,
    title: str | None = None,
    major: str | None = None,
    status: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    filters: list[Any] = [
        ReviewAssignment.expert_user_id == current_user.id,
        ReviewAssignment.status != AssignmentStatus.CANCELLED.value,
        Thesis.is_deleted.is_(False),
    ]
    if title and title.strip():
        filters.append(Thesis.title.ilike(f"%{title.strip()}%"))
    if major and major.strip():
        filters.append(Thesis.major.ilike(f"%{major.strip()}%"))
    if status:
        filters.append(ReviewAssignment.status == status)
    base = (
        select(ReviewAssignment, Thesis)
        .join(Thesis, ReviewAssignment.thesis_id == Thesis.id)
        .where(*filters)
    )
    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    rows = db.execute(
        base.order_by(ReviewAssignment.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    items: list[dict[str, Any]] = []
    for assignment, thesis in rows:
        record = _assignment_record(db, assignment.id)
        total_score, grade, submitted_at, submitted = _assignment_score_fields(record)
        items.append(
            {
                "assignment_id": assignment.id,
                "anonymous_code": _anonymous_code(thesis),
                "title": thesis.title,
                "major": thesis.major,
                "discipline_category": thesis.discipline_category,
                "review_type": assignment.review_type,
                "status": assignment.status,
                "rubric_id": assignment.rubric_id,
                "assigned_at": _iso(assignment.assigned_at),
                "due_at": _iso(assignment.due_at),
                "submitted_at": submitted_at,
                "total_score": float(total_score) if total_score is not None else None,
                "grade": grade,
                "is_submitted": submitted,
            }
        )
    return _page(items, total, page, page_size)


def get_assignment_detail(
    db: Session, current_user: CurrentUser, assignment_id: int
) -> dict[str, Any]:
    assignment, thesis = _load_active_assignment(db, assignment_id, current_user)
    record = _assignment_record(db, assignment.id)
    total_score, grade, submitted_at, _ = _assignment_score_fields(record)
    main_file = _current_thesis_file(db, thesis.id, FileRole.MAIN_THESIS.value)
    scores: list[dict[str, Any]] = []
    if record is not None:
        for item in record.item_scores:
            scores.append(
                {
                    "rubric_item_id": item.rubric_item_id,
                    "score": float(item.score),
                    "remark": item.remark,
                }
            )
    return {
        "assignment_id": assignment.id,
        "anonymous_code": _anonymous_code(thesis),
        "title": thesis.title,
        "major": thesis.major,
        "discipline_category": thesis.discipline_category,
        "thesis_type": thesis.thesis_type,
        "review_type": assignment.review_type,
        "status": assignment.status,
        "assigned_at": _iso(assignment.assigned_at),
        "due_at": _iso(assignment.due_at),
        "rubric_id": assignment.rubric_id,
        "rubric": _rubric_payload(db, assignment.rubric_id),
        "has_main_thesis": main_file is not None,
        "draft": {
            "veto_political": bool(record.veto_political) if record else False,
            "veto_academic": bool(record.veto_academic) if record else False,
            "veto_reason": record.veto_reason if record else None,
            "comment": record.comment if record else "",
            "item_scores": scores,
            "is_draft": bool(record.is_draft) if record else False,
            "submitted_at": submitted_at,
            "total_score": float(total_score) if total_score is not None else None,
            "grade": grade,
        },
    }


def preview_assignment_pdf(
    db: Session, current_user: CurrentUser, assignment_id: int
) -> Response:
    _, thesis = _load_active_assignment(db, assignment_id, current_user)
    file_row = _current_thesis_file(db, thesis.id, FileRole.MAIN_THESIS.value)
    if file_row is None:
        raise NotFoundError("当前版本主文档不存在")
    with get_storage().open_stream(file_row.object_key) as stream:
        raw = stream.read()
    try:
        safe_pdf = strip_pdf_metadata(raw)
    except BadRequestError as exc:
        raise BadRequestError("主文档不是可预览的合法 PDF", code=40002) from exc
    filename = f"{_anonymous_code(thesis)}_main.pdf"
    return Response(
        content=safe_pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


def _download_response_from_entries(
    entries: list[ZipEntrySpec],
    *,
    filename: str,
    inline: bool = False,
    blind_mode: bool = False,
    thesis_code: str | None = None,
) -> Response:
    storage = get_storage()
    if blind_mode:
        zip_buffer = build_thesis_zip_stream(
            storage,
            entries,
            blind_mode=True,
            thesis_code=thesis_code,
        )
    else:
        zip_buffer = storage.build_zip_stream(entries)
    zip_buffer.seek(0)

    def _iter_chunks():
        while True:
            chunk = zip_buffer.read(64 * 1024)
            if not chunk:
                break
            yield chunk

    disposition = "inline" if inline else "attachment"
    return StreamingResponse(
        _iter_chunks(),
        media_type="application/zip",
        headers={"Content-Disposition": f'{disposition}; filename="{filename}"'},
    )


def download_assignment_bundle(
    db: Session, current_user: CurrentUser, assignment_id: int
) -> Response:
    _, thesis = _load_active_assignment(db, assignment_id, current_user)
    rows = list(
        db.scalars(
            select(ThesisFile)
            .where(
                ThesisFile.thesis_id == thesis.id,
                ThesisFile.is_current.is_(True),
                ThesisFile.file_role.in_(
                    (FileRole.MAIN_THESIS.value, FileRole.ATTACHMENT.value)
                ),
            )
            .order_by(ThesisFile.file_role.asc(), ThesisFile.id.asc())
        )
    )
    entries: list[ZipEntrySpec] = []
    attachment_index = 0
    for file_row in rows:
        ext = Path(file_row.original_name).suffix.lower()
        if file_row.file_role == FileRole.MAIN_THESIS.value:
            arcname = f"{_anonymous_code(thesis)}_main.pdf"
        else:
            attachment_index += 1
            arcname = f"{_anonymous_code(thesis)}_attachment_{attachment_index}{ext}"
        entries.append(ZipEntrySpec(file_row.object_key, arcname, file_row.file_role))
    if not entries:
        raise NotFoundError("无可打包的盲审文件")
    return _download_response_from_entries(
        entries,
        filename=f"{_anonymous_code(thesis)}_blind_bundle.zip",
        blind_mode=True,
        thesis_code=_anonymous_code(thesis),
    )


def _validate_item_scores(
    rubric_id: int,
    inputs: list[Any],
    db: Session,
    *,
    require_all: bool,
) -> list[tuple[ReviewRubricItem, Decimal, str]]:
    rubric_items = list(
        db.scalars(
            select(ReviewRubricItem)
            .where(ReviewRubricItem.rubric_id == rubric_id)
            .order_by(ReviewRubricItem.sort_order.asc(), ReviewRubricItem.id.asc())
        )
    )
    item_map = {item.id: item for item in rubric_items}
    seen: set[int] = set()
    normalized: list[tuple[ReviewRubricItem, Decimal, str]] = []
    for item_input in inputs:
        item_id = int(item_input.rubric_item_id)
        if item_id in seen:
            raise _invalid(
                "同一二级指标不可重复填写",
                {"field": "item_scores", "rubric_item_id": item_id},
            )
        seen.add(item_id)
        item = item_map.get(item_id)
        if item is None:
            raise _invalid(
                "评分项不属于该任务锁定的评审模板",
                {"field": "item_scores", "rubric_item_id": item_id},
            )
        score = _decimal(item_input.score, "score")
        if score < Decimal("0") or score > _decimal(item.max_score, "max_score"):
            raise _invalid(
                "二级指标评分超出允许范围",
                {
                    "field": "item_scores",
                    "rubric_item_id": item_id,
                    "min": 0,
                    "max": float(item.max_score),
                },
            )
        normalized.append(
            (item, score.quantize(TWO_PLACES, rounding=ROUND_HALF_UP), item_input.remark or "")
        )
    if require_all:
        missing = sorted(set(item_map) - seen)
        if missing:
            raise _invalid(
                "未勾选一票否决时必须完整填写全部二级评议要素",
                {"field": "item_scores", "missing_rubric_item_ids": missing},
            )
    return normalized


def _upsert_review_record(
    db: Session,
    *,
    assignment: ReviewAssignment,
    rubric: ReviewRubric,
    payload: ReviewDraftRequest,
    normalized_scores: list[tuple[ReviewRubricItem, Decimal, str]],
    is_draft: bool,
    total_score: Decimal | None = None,
    grade: str | None = None,
    thesis_file_id: int | None = None,
) -> ReviewRecord:
    record = db.scalar(
        select(ReviewRecord)
        .where(ReviewRecord.assignment_id == assignment.id)
        .execution_options(populate_existing=True)
    )
    if record is None:
        record = ReviewRecord(assignment_id=assignment.id, rubric_id=rubric.id)
        db.add(record)
        db.flush()
    else:
        old_scores = list(
            db.scalars(select(ReviewItemScore).where(ReviewItemScore.record_id == record.id))
        )
        for old_score in old_scores:
            db.delete(old_score)
        db.flush()

    record.rubric_id = rubric.id
    record.thesis_file_id = thesis_file_id
    record.veto_political = bool(payload.veto_political)
    record.veto_academic = bool(payload.veto_academic)
    record.veto_reason = (payload.veto_reason or "").strip() or None
    record.comment = (payload.comment or "").strip()
    record.total_score = total_score
    record.grade = grade
    record.is_draft = is_draft
    record.submitted_at = None if is_draft else utcnow()
    db.add(record)
    db.flush()

    for item, score, remark in normalized_scores:
        db.add(
            ReviewItemScore(
                record_id=record.id,
                rubric_item_id=item.id,
                score=score,
                remark=remark,
                max_score_snapshot=_decimal(item.max_score).quantize(
                    TWO_PLACES, rounding=ROUND_HALF_UP
                ),
                weight_snapshot=_decimal(item.level1_weight).quantize(
                    TWO_PLACES, rounding=ROUND_HALF_UP
                ),
            )
        )
    db.flush()
    return record


def _identity_terms_for_users(
    db: Session, users: Iterable[SysUser]
) -> list[str]:
    user_list = list(users)
    school_names = _school_name_map(
        db,
        [
            item.expert_profile.school_id if item.expert_profile else item.school_id
            for item in user_list
        ],
    )
    terms: list[str] = []
    seen: set[str] = set()
    for user in user_list:
        profile = user.expert_profile
        candidates: list[Any] = [
            user.username,
            profile.real_name if profile else user.real_name,
            profile.organization if profile else None,
            profile.bank_name if profile else None,
            decrypt_sensitive(user.phone_enc),
            decrypt_sensitive(user.email_enc),
            decrypt_sensitive(profile.id_card_enc) if profile else None,
            decrypt_sensitive(profile.bank_card_enc) if profile else None,
        ]
        school_id = profile.school_id if profile else user.school_id
        if school_id is not None:
            candidates.append(school_names.get(school_id))
        for candidate in candidates:
            text = str(candidate or "").strip()
            if len(text) >= 2 and text.casefold() not in seen:
                seen.add(text.casefold())
                terms.append(text)
    return sorted(terms, key=len, reverse=True)


def _identity_hit(text: str, terms: Iterable[str]) -> str | None:
    haystack = (text or "").casefold()
    for term in terms:
        if term.casefold() in haystack:
            return term
    return None


def save_draft(
    db: Session,
    current_user: CurrentUser,
    assignment_id: int,
    req: ReviewDraftRequest,
    request: Any = None,
) -> dict[str, Any]:
    meta = db.execute(
        select(ReviewAssignment.thesis_id, ReviewAssignment.expert_user_id).where(
            ReviewAssignment.id == assignment_id
        )
    ).one_or_none()
    if meta is None:
        raise NotFoundError("评审任务不存在")
    thesis_id, owner_id = int(meta.thesis_id), int(meta.expert_user_id)
    if owner_id != current_user.id:
        raise ForbiddenError("无权访问该评审任务")
    _enable_mysql_read_committed(db)
    try:
        # 与正式提交采用一致的 theses -> review_assignments 锁顺序，避免草稿与提交竞态覆盖。
        thesis = db.scalar(
            select(Thesis)
            .where(Thesis.id == thesis_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if thesis is None or thesis.is_deleted:
            raise ForbiddenError("无权访问该评审任务")
        assignment = db.scalar(
            select(ReviewAssignment)
            .where(ReviewAssignment.id == assignment_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if assignment is None or assignment.expert_user_id != current_user.id:
            raise ForbiddenError("无权访问该评审任务")
        if assignment.status == AssignmentStatus.CANCELLED.value:
            raise ForbiddenError("评审任务已被收回")
        if assignment.status == AssignmentStatus.SUBMITTED.value:
            raise ConflictError("任务已正式提交，不可再修改草稿", code=40901)
        if assignment.rubric_id is None:
            raise ConflictError("任务未锁定评审模板", code=40901)
        rubric = db.get(ReviewRubric, assignment.rubric_id)
        if rubric is None:
            raise ConflictError("锁定的评审模板不存在", code=40901)
        normalized = _validate_item_scores(
            assignment.rubric_id, req.item_scores, db, require_all=False
        )
        _upsert_review_record(
            db,
            assignment=assignment,
            rubric=rubric,
            payload=req,
            normalized_scores=normalized,
            is_draft=True,
        )
        assignment.status = AssignmentStatus.DRAFT.value
        db.add(assignment)
        _audit(
            db,
            current_user,
            "review_draft_save",
            "review_assignment",
            str(assignment.id),
            {"item_count": len(normalized)},
            request,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"assignment_status": AssignmentStatus.DRAFT.value, "saved": True}


def _maybe_settle_submission(
    db: Session,
    thesis: Thesis,
    rubric: ReviewRubric,
    round_no: int,
) -> bool:
    """论文行锁持有期间重新统计并原子汇总；返回本次是否完成结算。"""
    assignments = list(
        db.scalars(
            select(ReviewAssignment)
            .where(
                ReviewAssignment.thesis_id == thesis.id,
                ReviewAssignment.round_no == round_no,
                ReviewAssignment.status != AssignmentStatus.CANCELLED.value,
            )
            .order_by(ReviewAssignment.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    active_assignments = [
        item for item in assignments if item.status != AssignmentStatus.CANCELLED.value
    ]
    submitted_assignments = [
        item for item in active_assignments if item.status == AssignmentStatus.SUBMITTED.value
    ]
    has_open_tasks = any(
        item.status in (AssignmentStatus.PENDING.value, AssignmentStatus.DRAFT.value)
        for item in active_assignments
    )
    target = max(1, int(thesis.current_round_target_experts or 2))
    if (
        thesis.status != ThesisStatus.REVIEWING.value
        or has_open_tasks
        or len(submitted_assignments) < target
    ):
        return False

    assignment_ids = [item.id for item in submitted_assignments]
    records = list(
        db.scalars(
            select(ReviewRecord)
            .where(
                ReviewRecord.assignment_id.in_(assignment_ids),
                ReviewRecord.is_draft.is_(False),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    if len(records) != len(submitted_assignments):
        raise ConflictError("提交记录与已提交任务数量不一致，已中止汇总", code=40901)
    veto_triggered = any(item.veto_political or item.veto_academic for item in records)
    if veto_triggered:
        _, grade, _, rounded = evaluate_rubric_grade(
            Decimal("0"), rubric, veto_triggered=True
        )
    else:
        score_values = [
            _decimal(item.total_score)
            for item in records
            if item.total_score is not None
        ]
        if not score_values:
            raise ConflictError("提交记录缺少权威评分", code=40901)
        raw_average = sum(score_values, Decimal("0")) / Decimal(len(score_values))
        _, grade, _, rounded = evaluate_rubric_grade(raw_average, rubric)

    thesis.avg_score = rounded.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    thesis.final_grade = grade
    db.add(thesis)
    transition_thesis_status(
        db,
        thesis,
        ThesisStatus.REVIEWED_PENDING,
        actor=None,
        reason="当轮有效专家全部提交自动汇总",
    )
    notify_expert_leaders(
        db,
        "all_submitted",
        category="review_completed",
        title="论文当轮评审已全部提交，请核对结果并反馈高校",
        content=(
            f"论文《{thesis.title}》（{thesis.thesis_code}）第 {round_no} 轮评审已全员提交，"
            f"平均分 {float(thesis.avg_score):.2f}，等级 {thesis.final_grade}。"
        ),
        thesis_id=thesis.id,
        round_no=round_no,
        channels=("in_app", "email", "sms"),
        priority="normal",
        metadata={
            "round_no": round_no,
            "submitted_count": len(submitted_assignments),
            "avg_score": float(thesis.avg_score),
            "final_grade": thesis.final_grade,
        },
        dedupe_key=f"all_submitted:{thesis.id}:{round_no}",
        commit=False,
    )
    return True


def submit_review(
    db: Session,
    current_user: CurrentUser,
    assignment_id: int,
    req: ReviewDraftRequest,
    request: Any = None,
) -> dict[str, Any]:
    # 仅先取论文 ID；真正的任务状态与统计均在拿到 theses 行锁后重新读取。
    meta = db.execute(
        select(ReviewAssignment.thesis_id, ReviewAssignment.expert_user_id).where(
            ReviewAssignment.id == assignment_id
        )
    ).one_or_none()
    if meta is None:
        raise NotFoundError("评审任务不存在")
    thesis_id, owner_id = int(meta.thesis_id), int(meta.expert_user_id)
    if owner_id != current_user.id:
        raise ForbiddenError("无权访问该评审任务")
    _enable_mysql_read_committed(db)

    try:
        thesis = db.scalar(
            select(Thesis)
            .where(Thesis.id == thesis_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if thesis is None:
            raise NotFoundError("论文不存在")
        assignment = db.scalar(
            select(ReviewAssignment)
            .where(ReviewAssignment.id == assignment_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if assignment is None or assignment.expert_user_id != current_user.id:
            raise ForbiddenError("无权访问该评审任务")
        if assignment.status == AssignmentStatus.CANCELLED.value:
            raise ForbiddenError("评审任务已被收回")
        if assignment.status == AssignmentStatus.SUBMITTED.value:
            raise ConflictError("评审任务已提交，禁止重复提交", code=40901)
        if thesis.status != ThesisStatus.REVIEWING.value:
            raise ConflictError("论文当前不在评审阶段", code=40901)
        if assignment.rubric_id is None:
            raise ConflictError("评审任务未锁定评分模板", code=40901)

        expert_user = _load_user(db, current_user.id)
        profile = expert_user.expert_profile
        if profile is None:
            raise _invalid("专家档案尚未完善")
        if not profile.is_external:
            if profile.school_id is None or profile.school_id == thesis.school_id:
                raise _invalid(
                    "提交前同校回避校验失败，不能评审本校或归属高校未确认的论文",
                    {"field": "school_id"},
                )
        elif profile.school_id is not None and profile.school_id == thesis.school_id:
            raise _invalid("提交前同校回避校验失败，不能评审本校论文", {"field": "school_id"})

        rubric = db.scalar(
            select(ReviewRubric)
            .options(joinedload(ReviewRubric.items))
            .where(ReviewRubric.id == assignment.rubric_id)
            .execution_options(populate_existing=True)
        )
        if rubric is None:
            raise ConflictError("锁定的评分模板不存在", code=40901)
        main_file = _current_thesis_file(db, thesis.id, FileRole.MAIN_THESIS.value)
        if main_file is None:
            raise BadRequestError("当前版本主文档不存在，无法提交", code=40000)

        comment = (req.comment or "").strip()
        if len(comment) < 20:
            raise _invalid(
                "正式提交评语不能少于 20 字",
                {"field": "comment", "min_length": 20, "actual_length": len(comment)},
            )
        veto_triggered = bool(req.veto_political or req.veto_academic)
        veto_reason = (req.veto_reason or "").strip()
        if veto_triggered and not veto_reason:
            raise _invalid("勾选一票否决时必须填写否决原因", {"field": "veto_reason"})

        identity_terms = _identity_terms_for_users(db, [expert_user])
        hit = _identity_hit(comment, identity_terms)
        if hit is not None:
            raise _invalid(
                "评语包含专家本人实名、所属机构或账号信息，请修改为匿名表述",
                {"field": "comment"},
            )
        if veto_reason:
            hit = _identity_hit(veto_reason, identity_terms)
            if hit is not None:
                raise _invalid(
                    "否决原因包含专家本人实名、所属机构或账号信息，请修改为匿名表述",
                    {"field": "veto_reason"},
                )

        normalized_scores = _validate_item_scores(
            rubric.id,
            req.item_scores,
            db,
            require_all=not veto_triggered,
        )
        if veto_triggered:
            _, grade, _, total_score = evaluate_rubric_grade(
                Decimal("0"), rubric, veto_triggered=True
            )
        else:
            raw_total = sum((item[1] for item in normalized_scores), Decimal("0"))
            _, grade, _, total_score = evaluate_rubric_grade(raw_total, rubric)

        _upsert_review_record(
            db,
            assignment=assignment,
            rubric=rubric,
            payload=req,
            normalized_scores=normalized_scores,
            is_draft=False,
            total_score=total_score,
            grade=grade,
            thesis_file_id=main_file.id,
        )
        assignment.status = AssignmentStatus.SUBMITTED.value
        assignment.assigned_at = assignment.assigned_at or utcnow()
        db.add(assignment)
        _audit(
            db,
            current_user,
            "review_submit",
            "review_assignment",
            str(assignment.id),
            {
                "thesis_id": thesis.id,
                "round_no": assignment.round_no,
                "rubric_id": rubric.id,
                "thesis_file_id": main_file.id,
                "total_score": float(total_score),
                "grade": grade,
                "veto_triggered": veto_triggered,
            },
            request,
        )
        db.flush()
        _maybe_settle_submission(db, thesis, rubric, assignment.round_no)
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.expire_all()
    refreshed_thesis = db.get(Thesis, thesis_id)
    assert refreshed_thesis is not None
    grade_value = str(grade)
    return {
        "assignment_status": AssignmentStatus.SUBMITTED.value,
        "total_score": float(total_score),
        "grade": grade_value,
        "is_passed": grade_value in {
            ReviewGrade.A.value,
            ReviewGrade.B.value,
            ReviewGrade.C.value,
        },
        "thesis_status": refreshed_thesis.status,
        "avg_score": (
            float(refreshed_thesis.avg_score)
            if refreshed_thesis.avg_score is not None
            else None
        ),
        "final_grade": refreshed_thesis.final_grade,
    }


# ---------------- 专家组组长协同派发 ----------------


def _serialize_available_expert(user: SysUser, school_name: str | None) -> dict[str, Any]:
    profile = user.expert_profile
    return {
        "user_id": user.id,
        "real_name": profile.real_name if profile else user.real_name,
        "organization": profile.organization if profile else "",
        "title": profile.title if profile else "",
        "major_field": profile.major_field if profile else "",
        "school_id": profile.school_id if profile else user.school_id,
        "school_name": school_name,
        "is_external": bool(profile.is_external) if profile else False,
    }


def _eligible_experts_query(
    db: Session,
    thesis: Thesis,
    *,
    major: str | None = None,
    cross_major: bool = False,
):
    filters: list[Any] = [
        SysUser.role == UserRole.EXPERT.value,
        SysUser.status == 1,
        ExpertProfile.profile_completed.is_(True),
        or_(
            ExpertProfile.is_external.is_(True),
            ExpertProfile.school_id.is_not(None),
        ),
        or_(
            ExpertProfile.school_id.is_(None),
            ExpertProfile.school_id != thesis.school_id,
        ),
    ]
    target_major = (major or thesis.major or "").strip()
    if not cross_major and target_major:
        filters.append(ExpertProfile.major_field == target_major)
    return (
        select(SysUser)
        .join(ExpertProfile, ExpertProfile.user_id == SysUser.id)
        .where(*filters)
        .options(joinedload(SysUser.expert_profile), joinedload(SysUser.school))
    )


def _eligible_experts(
    db: Session,
    thesis: Thesis,
    *,
    major: str | None = None,
    cross_major: bool = False,
) -> list[SysUser]:
    return list(db.scalars(_eligible_experts_query(db, thesis, major=major, cross_major=cross_major).order_by(SysUser.id.asc())).unique())


def list_dispatch_pool(
    db: Session,
    *,
    title: str | None = None,
    major: str | None = None,
    discipline_category: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    filters: list[Any] = [
        Thesis.status == ThesisStatus.SAMPLED.value,
        Thesis.is_deleted.is_(False),
    ]
    if title and title.strip():
        filters.append(Thesis.title.ilike(f"%{title.strip()}%"))
    if major and major.strip():
        filters.append(Thesis.major.ilike(f"%{major.strip()}%"))
    if discipline_category and discipline_category.strip():
        filters.append(Thesis.discipline_category == discipline_category.strip())
    base = select(Thesis).where(*filters)
    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    rows = list(
        db.scalars(
            base.order_by(Thesis.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    school_names = _school_name_map(db, [item.school_id for item in rows])
    items = [
        {
            "thesis_id": item.id,
            "thesis_code": item.thesis_code,
            "title": item.title,
            "school_id": item.school_id,
            "school_name": school_names.get(item.school_id),
            "major": item.major,
            "discipline_category": item.discipline_category,
            "review_type": item.review_type,
            "round_no": int(item.feedback_version or 0) + 1,
            "submitted_at": _iso(item.submitted_at),
        }
        for item in rows
    ]
    return _page(items, total, page, page_size)


def list_available_experts(
    db: Session,
    *,
    thesis_id: int,
    major: str | None = None,
    cross_major: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    thesis = db.get(Thesis, thesis_id)
    if thesis is None or thesis.is_deleted:
        raise NotFoundError("论文不存在")
    query = _eligible_experts_query(db, thesis, major=major, cross_major=cross_major)
    total = int(db.scalar(select(func.count()).select_from(query.subquery())) or 0)
    rows = list(
        db.scalars(
            query.order_by(SysUser.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).unique()
    )
    school_names = _school_name_map(
        db, [item.expert_profile.school_id if item.expert_profile else item.school_id for item in rows]
    )
    items = [
        _serialize_available_expert(
            item,
            school_names.get(
                item.expert_profile.school_id if item.expert_profile else item.school_id
            ),
        )
        for item in rows
    ]
    return _page(items, total, page, page_size)


def _validate_experts_for_thesis(
    db: Session, thesis: Thesis, expert_ids: list[int]
) -> list[SysUser]:
    if len(expert_ids) != len(set(expert_ids)):
        raise BadRequestError("同一派发请求中专家不能重复", code=40000)
    users: list[SysUser] = []
    for expert_id in expert_ids:
        user = db.scalar(
            select(SysUser)
            .options(joinedload(SysUser.expert_profile), joinedload(SysUser.school))
            .where(SysUser.id == expert_id)
        )
        profile = user.expert_profile if user is not None else None
        if (
            user is None
            or user.role != UserRole.EXPERT.value
            or user.status != 1
            or profile is None
            or not profile.profile_completed
        ):
            raise BadRequestError(f"专家 {expert_id} 不存在、已禁用或档案未完善", code=40000)
        if profile.school_id == thesis.school_id:
            raise BadRequestError(f"专家 {expert_id} 与论文属于同一高校，必须回避", code=40000)
        if not profile.is_external and profile.school_id is None:
            raise BadRequestError(
                f"校内专家 {expert_id} 未绑定高校，不能派发", code=40000
            )
        users.append(user)
    return users


def _active_rubric_for_thesis(db: Session, thesis: Thesis) -> ReviewRubric:
    rubric = db.scalar(
        select(ReviewRubric)
        .where(
            ReviewRubric.discipline_category == thesis.discipline_category,
            ReviewRubric.status == 1,
        )
        .order_by(
            ReviewRubric.is_default.desc(),
            ReviewRubric.version.desc(),
            ReviewRubric.id.desc(),
        )
        .limit(1)
    )
    if rubric is None:
        raise BadRequestError(
            f"学科门类 {thesis.discipline_category} 未配置启用评审模板", code=40000
        )
    return rubric


def _current_round_no(db: Session, thesis_id: int) -> int:
    value = db.scalar(
        select(func.max(ReviewAssignment.round_no)).where(
            ReviewAssignment.thesis_id == thesis_id
        )
    )
    return int(value) if value is not None else 1


def _enable_mysql_read_committed(db: Session) -> None:
    """结束只读请求事务，并仅为本次新事务启用无范围 gap-lock 的读已提交。"""
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "mysql":
        # 认证依赖可能已建立 REPEATABLE READ 快照；回滚只读事务后，仅为本次新事务
        # 设置 READ COMMITTED，避免不存在的子记录范围锁住全表 supremum。
        db.rollback()
        db.execute(text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED"))


def _begin_review_mutation(db: Session, thesis_id: int) -> datetime | None:
    """读取请求快照中的论文代际，并切换为无范围 gap-lock 的 MySQL 读已提交事务。"""
    baseline = db.scalar(
        select(Thesis.updated_at).where(Thesis.id == thesis_id)
    )
    _enable_mysql_read_committed(db)
    return baseline


def _assert_thesis_mutation_baseline(
    thesis: Thesis, baseline: datetime | None
) -> None:
    """持有 theses 精确行锁后，以当前行代际识别与先前请求重叠的补派/改派。"""
    if baseline is None or thesis.updated_at != baseline:
        raise ConflictError(
            "检测到同一论文的并发补派或改派，当前请求未生效，请刷新后重试",
            code=40901,
        )


def _mark_thesis_round_mutated(thesis: Thesis) -> None:
    """提交成功时推进论文行代际；秒级 DATETIME 也保证至少前进一秒。"""
    now = utcnow().replace(microsecond=0)
    current = (
        thesis.updated_at.replace(microsecond=0)
        if thesis.updated_at is not None
        else now
    )
    thesis.updated_at = now if now > current else current + timedelta(seconds=1)


def _reactivate_or_create_assignment(
    db: Session,
    *,
    thesis_id: int,
    expert_user_id: int,
    assigned_by: int,
    round_no: int,
    dispatch_mode: str,
    review_type: str,
    rubric_id: int,
    due_at: Any,
) -> ReviewAssignment:
    existing = db.scalar(
        select(ReviewAssignment)
        .where(
            ReviewAssignment.thesis_id == thesis_id,
            ReviewAssignment.expert_user_id == expert_user_id,
            ReviewAssignment.round_no == round_no,
        )
        .order_by(ReviewAssignment.id.desc())
        .limit(1)
    )
    if existing is not None and existing.status != AssignmentStatus.CANCELLED.value:
        raise ConflictError("该专家本轮已有有效评审任务", code=40901)
    if existing is not None:
        old_record = db.scalar(
            select(ReviewRecord).where(ReviewRecord.assignment_id == existing.id)
        )
        if old_record is not None:
            for score in db.scalars(
                select(ReviewItemScore).where(ReviewItemScore.record_id == old_record.id)
            ):
                db.delete(score)
            db.flush()
            db.delete(old_record)
            db.flush()
        existing.assigned_by = assigned_by
        existing.dispatch_mode = dispatch_mode
        existing.review_type = review_type
        existing.rubric_id = rubric_id
        existing.due_at = due_at
        existing.status = AssignmentStatus.PENDING.value
        existing.assigned_at = utcnow()
        existing.revoked_at = None
        existing.revoked_reason = None
        db.add(existing)
        db.flush()
        return existing
    assignment = ReviewAssignment(
        thesis_id=thesis_id,
        expert_user_id=expert_user_id,
        assigned_by=assigned_by,
        dispatch_mode=dispatch_mode,
        review_type=review_type,
        round_no=round_no,
        status=AssignmentStatus.PENDING.value,
        assigned_at=utcnow(),
        rubric_id=rubric_id,
        due_at=due_at,
    )
    db.add(assignment)
    db.flush()
    return assignment


def _notify_dispatch(
    db: Session,
    thesis: Thesis,
    user: SysUser,
    assignment: ReviewAssignment,
) -> None:
    notify_user(
        db,
        user,
        category="expert_dispatch",
        title="您有新的匿名论文评审任务",
        content=(
            f"匿名评审任务 {_anonymous_code(thesis)} 已派发，请在 "
            f"{_iso(assignment.due_at) or '截止时间'} 前完成评审。"
        ),
        related_thesis_id=thesis.id,
        channels=("in_app", "email", "sms"),
        metadata={
            "assignment_id": assignment.id,
            "round_no": assignment.round_no,
            "rubric_id": assignment.rubric_id,
        },
        dedupe_key=f"dispatch:{assignment.id}",
        commit=False,
    )


def dispatch_thesis(
    db: Session,
    current_user: CurrentUser,
    req: DispatchRequest,
    request: Any = None,
) -> dict[str, Any]:
    try:
        thesis = db.scalar(
            select(Thesis)
            .where(Thesis.id == req.thesis_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if thesis is None or thesis.is_deleted:
            raise NotFoundError("论文不存在")
        if thesis.status != ThesisStatus.SAMPLED.value:
            raise ConflictError("论文当前不在待派发阶段", code=40901)
        rubric = _active_rubric_for_thesis(db, thesis)
        round_no = int(thesis.feedback_version or 0) + 1

        if req.dispatch_mode == DispatchMode.AUTO.value:
            candidates = _eligible_experts(db, thesis)
            target_count = int(req.auto_count)
            if len(candidates) < target_count:
                candidate_school_names = _school_name_map(
                    db,
                    [
                        item.expert_profile.school_id
                        if item.expert_profile
                        else item.school_id
                        for item in candidates
                    ],
                )
                raise BadRequestError(
                    f"同专业且非同校的可用专家仅 {len(candidates)} 人，少于目标 {target_count} 人；"
                    "请切换为手动派发并跨专业选择",
                    code=40000,
                    data={
                        "mode": "auto",
                        "available_count": len(candidates),
                        "requested_count": target_count,
                        "fallback_mode": "manual",
                        "cross_major": True,
                        "available_experts": [
                            _serialize_available_expert(
                                item,
                                candidate_school_names.get(
                                    item.expert_profile.school_id
                                    if item.expert_profile
                                    else item.school_id
                                ),
                            )
                            for item in candidates
                        ],
                    },
                )
            selected_users = candidates[:target_count]
        else:
            selected_ids = list(req.expert_user_ids)
            if not selected_ids:
                raise BadRequestError("手动派发必须至少选择一位专家", code=40000)
            selected_users = _validate_experts_for_thesis(db, thesis, selected_ids)
            target_count = len(selected_users)

        due_at = utcnow() + timedelta(days=req.due_days)
        created: list[ReviewAssignment] = []
        for user in selected_users:
            assignment = _reactivate_or_create_assignment(
                db,
                thesis_id=thesis.id,
                expert_user_id=user.id,
                assigned_by=current_user.id,
                round_no=round_no,
                dispatch_mode=req.dispatch_mode,
                review_type=thesis.review_type,
                rubric_id=rubric.id,
                due_at=due_at,
            )
            created.append(assignment)
            _notify_dispatch(db, thesis, user, assignment)

        thesis.current_round_target_experts = target_count
        db.add(thesis)
        transition_thesis_status(
            db,
            thesis,
            ThesisStatus.REVIEWING,
            actor=current_user,
            reason=f"第 {round_no} 轮派发 {target_count} 位专家",
            request=request,
        )
        _audit(
            db,
            current_user,
            "expert_dispatch",
            "thesis",
            str(thesis.id),
            {
                "round_no": round_no,
                "dispatch_mode": req.dispatch_mode,
                "rubric_id": rubric.id,
                "target_expert_count": target_count,
                "expert_user_ids": [item.id for item in selected_users],
            },
            request,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {
        "thesis_id": thesis.id,
        "round_no": round_no,
        "rubric_id": rubric.id,
        "due_at": _iso(due_at),
        "target_expert_count": target_count,
        "assigned_expert_ids": [item.expert_user_id for item in created],
        "thesis_status": ThesisStatus.REVIEWING.value,
    }


def supplement_dispatch(
    db: Session,
    current_user: CurrentUser,
    thesis_id: int,
    req: SupplementDispatchRequest,
    request: Any = None,
) -> dict[str, Any]:
    expert_ids = list(req.expert_user_ids)
    if len(expert_ids) != len(set(expert_ids)):
        raise BadRequestError("补充派发专家不能重复", code=40000)
    mutation_baseline = _begin_review_mutation(db, thesis_id)
    try:
        # 必须先获得论文行锁，再统计缺额，禁止使用锁前快照。
        thesis = db.scalar(
            select(Thesis)
            .where(Thesis.id == thesis_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if thesis is None or thesis.is_deleted:
            raise NotFoundError("论文不存在")
        if thesis.status != ThesisStatus.REVIEWING.value:
            raise ConflictError("仅评审中的论文允许缺额补派", code=40901)
        _assert_thesis_mutation_baseline(thesis, mutation_baseline)
        round_no = _current_round_no(db, thesis.id)
        round_assignments = list(
            db.scalars(
                select(ReviewAssignment)
                .where(
                    ReviewAssignment.thesis_id == thesis.id,
                    ReviewAssignment.round_no == round_no,
                )
                .execution_options(populate_existing=True)
            )
        )
        active = [
            item
            for item in round_assignments
            if item.status != AssignmentStatus.CANCELLED.value
        ]
        target = max(1, int(thesis.current_round_target_experts or 2))
        remaining = target - len(active)
        if remaining <= 0:
            raise ConflictError("当前轮次已无评审缺额", code=40901)
        if len(expert_ids) > remaining:
            raise ConflictError(
                f"补派人数 {len(expert_ids)} 超过剩余缺额 {remaining}",
                code=40901,
            )
        active_ids = {item.expert_user_id for item in active}
        if active_ids & set(expert_ids):
            raise ConflictError("所选专家已在本轮有效任务中", code=40901)
        users = _validate_experts_for_thesis(db, thesis, expert_ids)
        max_due = max(
            (item.due_at for item in round_assignments if item.due_at is not None),
            default=None,
        )
        requested_due = utcnow() + timedelta(days=req.due_days)
        due_at = max(max_due, requested_due) if max_due is not None else requested_due
        rubric_id = next(
            (
                item.rubric_id
                for item in sorted(
                    active or round_assignments,
                    key=lambda row: row.id,
                    reverse=True,
                )
                if item.rubric_id is not None
            ),
            None,
        )
        if rubric_id is None:
            rubric_id = _active_rubric_for_thesis(db, thesis).id
        created: list[ReviewAssignment] = []
        for user in users:
            assignment = _reactivate_or_create_assignment(
                db,
                thesis_id=thesis.id,
                expert_user_id=user.id,
                assigned_by=current_user.id,
                round_no=round_no,
                dispatch_mode=DispatchMode.MANUAL.value,
                review_type=thesis.review_type,
                rubric_id=int(rubric_id),
                due_at=due_at,
            )
            created.append(assignment)
            _notify_dispatch(db, thesis, user, assignment)
        active_count = len(active) + len(created)
        _audit(
            db,
            current_user,
            "supplement_dispatch",
            "thesis",
            str(thesis.id),
            {
                "round_no": round_no,
                "added_assignment_ids": [item.id for item in created],
                "active_expert_count": active_count,
                "target_expert_count": target,
            },
            request,
        )
        _mark_thesis_round_mutated(thesis)
        db.add(thesis)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {
        "thesis_id": thesis.id,
        "added_assignment_ids": [item.id for item in created],
        "active_expert_count": active_count,
        "target_expert_count": target,
        "due_at": _iso(due_at),
    }


def urge_assignment(
    db: Session,
    current_user: CurrentUser,
    assignment_id: int,
    request: Any = None,
) -> dict[str, Any]:
    assignment = db.scalar(
        select(ReviewAssignment)
        .where(ReviewAssignment.id == assignment_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if assignment is None:
        raise NotFoundError("评审任务不存在")
    if assignment.status not in (
        AssignmentStatus.PENDING.value,
        AssignmentStatus.DRAFT.value,
    ):
        raise ConflictError("仅未提交任务允许催办", code=40901)
    thesis = db.get(Thesis, assignment.thesis_id)
    if thesis is None:
        raise NotFoundError("论文不存在")
    expert = db.get(SysUser, assignment.expert_user_id)
    if expert is None:
        raise NotFoundError("评审专家不存在")
    notify_user(
        db,
        expert,
        category="review_urge",
        title="匿名论文评审任务催办",
        content=(
            f"匿名评审任务 {_anonymous_code(thesis)} 尚未提交，请在 "
            f"{_iso(assignment.due_at) or '截止时间'} 前尽快完成。"
        ),
        related_thesis_id=thesis.id,
        channels=("in_app", "email"),
        priority="high",
        metadata={"assignment_id": assignment.id, "round_no": assignment.round_no},
        dedupe_key=f"urge:{assignment.id}:{utcnow().isoformat()}",
        commit=False,
    )
    _audit(
        db,
        current_user,
        "review_urge",
        "review_assignment",
        str(assignment.id),
        {"thesis_id": thesis.id, "round_no": assignment.round_no},
        request,
    )
    db.commit()
    return {"urged": True}


def reassign_assignment(
    db: Session,
    current_user: CurrentUser,
    assignment_id: int,
    req: ReassignRequest,
    request: Any = None,
) -> dict[str, Any]:
    meta = db.execute(
        select(ReviewAssignment.thesis_id).where(ReviewAssignment.id == assignment_id)
    ).one_or_none()
    if meta is None:
        raise NotFoundError("评审任务不存在")
    thesis_id = int(meta.thesis_id)
    mutation_baseline = _begin_review_mutation(db, thesis_id)
    try:
        thesis = db.scalar(
            select(Thesis)
            .where(Thesis.id == thesis_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if thesis is None or thesis.is_deleted:
            raise NotFoundError("论文不存在")
        if thesis.status != ThesisStatus.REVIEWING.value:
            raise ConflictError("仅评审中的论文允许收回改派", code=40901)
        _assert_thesis_mutation_baseline(thesis, mutation_baseline)
        old_assignment = db.scalar(
            select(ReviewAssignment)
            .where(ReviewAssignment.id == assignment_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if old_assignment is None:
            raise NotFoundError("评审任务不存在")
        if old_assignment.status not in (
            AssignmentStatus.PENDING.value,
            AssignmentStatus.DRAFT.value,
        ):
            raise ConflictError("仅未提交任务允许收回改派", code=40901)
        if old_assignment.expert_user_id == req.new_expert_user_id:
            raise BadRequestError("改派专家不能与原任务专家相同", code=40000)
        users = _validate_experts_for_thesis(db, thesis, [req.new_expert_user_id])
        new_user = users[0]
        round_assignments = list(
            db.scalars(
                select(ReviewAssignment)
                .where(
                    ReviewAssignment.thesis_id == thesis.id,
                    ReviewAssignment.round_no == old_assignment.round_no,
                )
                .execution_options(populate_existing=True)
            )
        )
        max_due = max(
            (item.due_at for item in round_assignments if item.due_at is not None),
            default=None,
        )
        requested_due = utcnow() + timedelta(days=req.due_days)
        due_at = max(max_due, requested_due) if max_due is not None else requested_due
        rubric_id = old_assignment.rubric_id or _active_rubric_for_thesis(db, thesis).id

        now = utcnow()
        old_assignment.status = AssignmentStatus.CANCELLED.value
        old_assignment.revoked_at = now
        old_assignment.revoked_reason = (req.reason or "组长收回改派").strip()[:255]
        db.add(old_assignment)
        db.flush()

        new_assignment = _reactivate_or_create_assignment(
            db,
            thesis_id=thesis.id,
            expert_user_id=new_user.id,
            assigned_by=current_user.id,
            round_no=old_assignment.round_no,
            dispatch_mode=DispatchMode.MANUAL.value,
            review_type=old_assignment.review_type,
            rubric_id=rubric_id,
            due_at=due_at,
        )
        _notify_dispatch(db, thesis, new_user, new_assignment)
        old_expert = db.get(SysUser, old_assignment.expert_user_id)
        if old_expert is not None:
            notify_user(
                db,
                old_expert,
                category="assignment_revoked",
                title="评审任务已收回",
                content=f"匿名评审任务 {_anonymous_code(thesis)} 已由组长收回。",
                related_thesis_id=thesis.id,
                channels=("in_app",),
                metadata={
                    "assignment_id": old_assignment.id,
                    "round_no": old_assignment.round_no,
                    "reason": old_assignment.revoked_reason,
                },
                dedupe_key=f"revoked:{old_assignment.id}",
                commit=False,
            )
        _audit(
            db,
            current_user,
            "review_reassign",
            "thesis",
            str(thesis.id),
            {
                "thesis_id": thesis.id,
                "round_no": old_assignment.round_no,
                "cancelled_assignment_id": old_assignment.id,
                "new_assignment_id": new_assignment.id,
                "new_expert_user_id": new_user.id,
                "due_at": _iso(due_at),
            },
            request,
        )
        _mark_thesis_round_mutated(thesis)
        db.add(thesis)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {
        "cancelled_assignment_id": old_assignment.id,
        "new_assignment_id": new_assignment.id,
        "new_expert_user_id": new_user.id,
        "due_at": _iso(due_at),
    }


# ---------------- 组长结果、下载与反馈 ----------------


def _authorize_leader_thesis(
    db: Session, current_user: CurrentUser, thesis_id: int
) -> Thesis:
    thesis = db.scalar(select(Thesis).where(Thesis.id == thesis_id))
    if thesis is None or thesis.is_deleted:
        raise NotFoundError("论文不存在")
    if thesis.status in LEADER_ALWAYS_BLOCKED_STATUSES:
        raise ForbiddenError("论文尚未进入授权评审阶段")
    if thesis.status in LEADER_VISIBLE_STATUSES:
        return thesis
    own_history = db.scalar(
        select(ReviewAssignment.id)
        .where(
            ReviewAssignment.thesis_id == thesis.id,
            ReviewAssignment.assigned_by == current_user.id,
        )
        .limit(1)
    )
    if own_history is None:
        raise ForbiddenError("论文尚未进入授权评审阶段")
    return thesis


def list_leader_results(
    db: Session,
    *,
    status: str | None = None,
    review_type: str | None = None,
    discipline_category: str | None = None,
    assigned_by: int | None = None,
    title: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    filters: list[Any] = [
        Thesis.is_deleted.is_(False),
        Thesis.status.in_(LEADER_VISIBLE_STATUSES),
    ]
    if status and status.strip():
        filters.append(Thesis.status == status.strip())
    if review_type and review_type.strip():
        filters.append(Thesis.review_type == review_type.strip())
    if discipline_category and discipline_category.strip():
        filters.append(Thesis.discipline_category == discipline_category.strip())
    if assigned_by is not None:
        filters.append(
            select(ReviewAssignment.id)
            .where(
                ReviewAssignment.thesis_id == Thesis.id,
                ReviewAssignment.assigned_by == assigned_by,
            )
            .exists()
        )
    if title and title.strip():
        filters.append(Thesis.title.ilike(f"%{title.strip()}%"))

    base = select(Thesis).where(*filters)
    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    rows = list(
        db.scalars(
            base.order_by(Thesis.updated_at.desc(), Thesis.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    school_names = _school_name_map(db, [item.school_id for item in rows])
    items: list[dict[str, Any]] = []
    for thesis in rows:
        round_no = _current_round_no(db, thesis.id)
        assignments = list(
            db.scalars(
                select(ReviewAssignment).where(
                    ReviewAssignment.thesis_id == thesis.id,
                    ReviewAssignment.round_no == round_no,
                    ReviewAssignment.status != AssignmentStatus.CANCELLED.value,
                )
            )
        )
        due_values = [item.due_at for item in assignments if item.due_at is not None]
        items.append(
            {
                "thesis_id": thesis.id,
                "thesis_code": thesis.thesis_code,
                "title": thesis.title,
                "school_id": thesis.school_id,
                "school_name": school_names.get(thesis.school_id),
                "major": thesis.major,
                "discipline_category": thesis.discipline_category,
                "status": thesis.status,
                "review_type": thesis.review_type,
                "avg_score": float(thesis.avg_score) if thesis.avg_score is not None else None,
                "final_grade": thesis.final_grade,
                "feedback_pushed": bool(thesis.feedback_pushed),
                "feedback_version": int(thesis.feedback_version or 0),
                "round_no": round_no,
                "target_expert_count": int(thesis.current_round_target_experts or 2),
                "active_expert_count": len(assignments),
                "submitted_expert_count": sum(
                    1 for item in assignments if item.status == AssignmentStatus.SUBMITTED.value
                ),
                "due_at": _iso(max(due_values)) if due_values else None,
            }
        )
    return _page(items, total, page, page_size)


def get_leader_result_detail(
    db: Session, current_user: CurrentUser, thesis_id: int
) -> dict[str, Any]:
    thesis = _authorize_leader_thesis(db, current_user, thesis_id)
    school_names = _school_name_map(db, [thesis.school_id])
    round_no = _current_round_no(db, thesis.id)
    assignments = list(
        db.scalars(
            select(ReviewAssignment)
            .where(
                ReviewAssignment.thesis_id == thesis.id,
                ReviewAssignment.round_no == round_no,
                ReviewAssignment.status != AssignmentStatus.CANCELLED.value,
            )
            .order_by(ReviewAssignment.id.asc())
        )
    )
    experts: list[dict[str, Any]] = []
    for assignment in assignments:
        user = _load_user(db, assignment.expert_user_id)
        profile = user.expert_profile
        record = _assignment_record(db, assignment.id)
        item_scores: list[dict[str, Any]] = []
        result: str | None = None
        if record is not None:
            item_scores = [
                {
                    "rubric_item_id": item.rubric_item_id,
                    "score": float(item.score),
                    "max_score_snapshot": float(item.max_score_snapshot),
                    "remark": item.remark,
                }
                for item in sorted(record.item_scores, key=lambda row: row.id)
            ]
            if not record.is_draft and record.grade:
                result = (
                    "PASSED"
                    if record.grade in {
                        ReviewGrade.A.value,
                        ReviewGrade.B.value,
                        ReviewGrade.C.value,
                    }
                    else "FAILED"
                )
        experts.append(
            {
                "assignment_id": assignment.id,
                "expert_user_id": user.id,
                "expert_name": (profile.real_name if profile else user.real_name) or "",
                "organization": (profile.organization if profile else "") or "",
                "username_masked": _mask_username(user.username),
                "assignment_status": assignment.status,
                "due_at": _iso(assignment.due_at),
                "submitted_at": _iso(record.submitted_at) if record and not record.is_draft else None,
                "veto_political": bool(record.veto_political) if record else False,
                "veto_academic": bool(record.veto_academic) if record else False,
                "veto_reason": record.veto_reason if record else None,
                "comment": record.comment if record else "",
                "total_score": (
                    float(record.total_score)
                    if record and not record.is_draft and record.total_score is not None
                    else None
                ),
                "grade": record.grade if record and not record.is_draft else None,
                "result": result,
                "item_scores": item_scores,
            }
        )

    files = [
        {
            "id": item.id,
            "file_role": item.file_role,
            "original_name": item.original_name,
            "mime_type": item.mime_type,
            "file_size": int(item.file_size),
            "version": item.version,
            "is_current": bool(item.is_current),
        }
        for item in db.scalars(
            select(ThesisFile)
            .where(ThesisFile.thesis_id == thesis.id, ThesisFile.is_current.is_(True))
            .order_by(ThesisFile.file_role.asc(), ThesisFile.id.asc())
        )
    ]
    return {
        "thesis_id": thesis.id,
        "thesis_code": thesis.thesis_code,
        "title": thesis.title,
        "school_id": thesis.school_id,
        "school_name": school_names.get(thesis.school_id),
        "college_id": thesis.college_id,
        "major": thesis.major,
        "discipline_category": thesis.discipline_category,
        "review_type": thesis.review_type,
        "status": thesis.status,
        "avg_score": float(thesis.avg_score) if thesis.avg_score is not None else None,
        "final_grade": thesis.final_grade,
        "feedback_pushed": bool(thesis.feedback_pushed),
        "feedback_version": int(thesis.feedback_version or 0),
        "current_round_no": round_no,
        "target_expert_count": int(thesis.current_round_target_experts or 2),
        "experts": experts,
        "files": files,
    }


def download_leader_bundle(
    db: Session, current_user: CurrentUser, thesis_id: int
) -> Response:
    thesis = _authorize_leader_thesis(db, current_user, thesis_id)
    rows = list(
        db.scalars(
            select(ThesisFile)
            .where(ThesisFile.thesis_id == thesis.id, ThesisFile.is_current.is_(True))
            .order_by(ThesisFile.file_role.asc(), ThesisFile.id.asc())
        )
    )
    entries: list[ZipEntrySpec] = []
    for index, item in enumerate(rows, start=1):
        ext = Path(item.original_name).suffix.lower()
        safe_code = re.sub(r"[^A-Za-z0-9_-]", "_", thesis.thesis_code)
        arcname = f"{safe_code}_{item.file_role}_{index}{ext}"
        entries.append(ZipEntrySpec(item.object_key, arcname, item.file_role))
    if not entries:
        raise NotFoundError("无可下载文件")
    return _download_response_from_entries(
        entries, filename=f"{thesis.thesis_code}_review_bundle.zip"
    )


def _mask_identity_text(text: str, terms: Iterable[str]) -> str:
    masked = text or ""
    for term in sorted(terms, key=len, reverse=True):
        if not term:
            continue
        masked = re.sub(re.escape(term), "***", masked, flags=re.IGNORECASE)
    return masked


def _current_round_experts(
    db: Session, thesis_id: int, round_no: int
) -> list[tuple[ReviewAssignment, SysUser]]:
    assignments = list(
        db.scalars(
            select(ReviewAssignment)
            .where(
                ReviewAssignment.thesis_id == thesis_id,
                ReviewAssignment.round_no == round_no,
                ReviewAssignment.status != AssignmentStatus.CANCELLED.value,
            )
            .order_by(ReviewAssignment.id.asc())
        )
    )
    return [(item, _load_user(db, item.expert_user_id)) for item in assignments]


def publish_feedback(
    db: Session,
    current_user: CurrentUser,
    thesis_id: int,
    req: FeedbackRequest,
    request: Any = None,
) -> dict[str, Any]:
    summary = (req.summary_comment or "").strip()
    if not summary:
        raise _invalid("组长总结反馈不能为空", {"field": "summary_comment"})
    try:
        # 固定先锁 theses，再读取最新版本/任务/提交记录，防止跨轮与重复发布。
        thesis = db.scalar(
            select(Thesis)
            .where(Thesis.id == thesis_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if thesis is None or thesis.is_deleted:
            raise NotFoundError("论文不存在")
        if thesis.status != ThesisStatus.REVIEWED_PENDING.value:
            raise ConflictError("仅评审完成待反馈的论文允许发布反馈", code=40901)
        expected_version = int(thesis.feedback_version or 0) + 1
        round_no = _current_round_no(db, thesis.id)
        if (
            bool(thesis.feedback_pushed)
            or req.expected_round_no != expected_version
            or req.expected_round_no != round_no
        ):
            raise ConflictError(
                "反馈轮次已变化或已发布，请刷新后重新提交",
                code=40901,
                data={
                    "expected_round_no": req.expected_round_no,
                    "current_round_no": round_no,
                    "feedback_version": int(thesis.feedback_version or 0),
                    "feedback_pushed": bool(thesis.feedback_pushed),
                },
            )
        if thesis.final_grade not in {
            ReviewGrade.A.value,
            ReviewGrade.B.value,
            ReviewGrade.C.value,
            ReviewGrade.D.value,
        }:
            raise ConflictError("论文尚无有效汇总等级，禁止发布反馈", code=40901)
        already = db.scalar(
            select(SchoolFeedback.id).where(
                SchoolFeedback.thesis_id == thesis.id,
                SchoolFeedback.round_no == round_no,
            )
        )
        if already is not None:
            raise ConflictError("该轮次学校反馈已存在", code=40901)

        current_experts = _current_round_experts(db, thesis.id, round_no)
        users = [item[1] for item in current_experts]
        terms = _identity_terms_for_users(db, users)
        hit = _identity_hit(summary, terms)
        if hit is not None:
            raise _invalid(
                "组长总结包含当轮专家姓名、机构、账号或联系方式，请继续脱敏",
                {"field": "summary_comment"},
            )

        if req.sanitized_expert_opinions is not None:
            snapshot: list[dict[str, Any]] = []
            for index, opinion in enumerate(req.sanitized_expert_opinions):
                for field_name in ("comment", "veto_reason"):
                    text = getattr(opinion, field_name) or ""
                    if _identity_hit(text, terms) is not None:
                        raise _invalid(
                            "脱敏专家评语仍包含当轮专家身份信息，请继续脱敏",
                            {
                                "field": f"sanitized_expert_opinions[{index}].{field_name}"
                            },
                        )
                snapshot.append(
                    {
                        "expert_alias": opinion.expert_alias,
                        "comment": opinion.comment,
                        "veto_reason": opinion.veto_reason,
                    }
                )
        else:
            snapshot = []
            for index, (assignment, _) in enumerate(current_experts, start=1):
                record = db.scalar(
                    select(ReviewRecord).where(
                        ReviewRecord.assignment_id == assignment.id,
                        ReviewRecord.is_draft.is_(False),
                    )
                )
                if record is None:
                    continue
                snapshot.append(
                    {
                        "expert_alias": f"专家{index}",
                        "comment": _mask_identity_text(record.comment, terms),
                        "veto_reason": (
                            _mask_identity_text(record.veto_reason, terms)
                            if record.veto_reason
                            else None
                        ),
                    }
                )
            for index, opinion in enumerate(snapshot):
                for field_name in ("comment", "veto_reason"):
                    if _identity_hit(opinion.get(field_name) or "", terms) is not None:
                        raise _invalid(
                            "自动脱敏后仍检测到专家身份信息，已终止发布",
                            {"field": f"sanitized_expert_opinions[{index}].{field_name}"},
                        )

        is_passed = thesis.final_grade in {
            ReviewGrade.A.value,
            ReviewGrade.B.value,
            ReviewGrade.C.value,
        }
        next_status = ThesisStatus.PASSED if is_passed else ThesisStatus.FAILED
        now = utcnow()
        feedback = SchoolFeedback(
            thesis_id=thesis.id,
            leader_user_id=current_user.id,
            round_no=round_no,
            summary_comment=summary,
            avg_score_snapshot=thesis.avg_score,
            grade_snapshot=thesis.final_grade,
            status_snapshot=next_status.value,
            expert_opinions_snapshot_json=json.dumps(
                snapshot, ensure_ascii=False, separators=(",", ":")
            ),
            pushed_at=now,
        )
        db.add(feedback)
        db.flush()
        transition_thesis_status(
            db,
            thesis,
            next_status,
            actor=current_user,
            reason=f"组长发布第 {round_no} 轮匿名反馈",
            request=request,
        )
        thesis.feedback_version = round_no
        thesis.feedback_pushed = True
        db.add(thesis)
        _audit(
            db,
            current_user,
            "school_feedback_publish",
            "thesis",
            str(thesis.id),
            {
                "feedback_id": feedback.id,
                "round_no": round_no,
                "thesis_status": next_status.value,
                "opinion_count": len(snapshot),
            },
            request,
        )

        recipients = list(
            db.scalars(
                select(SysUser).where(
                    SysUser.status == 1,
                    or_(
                        (SysUser.role == UserRole.ACADEMIC_AFFAIRS.value)
                        & (SysUser.school_id == thesis.school_id),
                        (SysUser.role == UserRole.COLLEGE.value)
                        & (SysUser.college_id == thesis.college_id),
                    ),
                )
            )
        )
        for recipient in recipients:
            notify_user(
                db,
                recipient,
                category="review_feedback_published",
                title="论文评审反馈已发布",
                content=(
                    f"论文《{thesis.title}》（{thesis.thesis_code}）第 {round_no} 轮评审反馈已发布，"
                    f"结论等级 {thesis.final_grade}。"
                ),
                related_thesis_id=thesis.id,
                channels=("in_app", "email", "sms"),
                metadata={
                    "feedback_id": feedback.id,
                    "round_no": round_no,
                    "final_grade": thesis.final_grade,
                    "thesis_status": next_status.value,
                },
                dedupe_key=f"feedback:{thesis.id}:{round_no}:{recipient.id}",
                commit=False,
            )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {
        "feedback_id": feedback.id,
        "round_no": round_no,
        "thesis_status": next_status.value,
        "feedback_pushed": True,
    }
