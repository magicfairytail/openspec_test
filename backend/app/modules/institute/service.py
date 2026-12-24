"""评估院端领域服务：账号中心、指标版本化、抽检规则与批次、复审审批与数据大屏聚合。"""

from __future__ import annotations

import json
import math
import secrets
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import extract, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.core.audit import record_audit_log, transition_thesis_status
from app.core.deps import CurrentUser
from app.core.enums import (
    REVIEW_GRADE_LABELS,
    SICHUAN_CITY_CODES,
    AssignmentStatus,
    BatchStatus,
    ReviewGrade,
    ReviewType,
    SamplingOutcome,
    ThesisStatus,
    UserRole,
    validate_grade_thresholds,
)
from app.core.exceptions import AppError, BadRequestError, ConflictError, NotFoundError
from app.core.notifier import notify_expert_leaders, notify_user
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
from app.db.base import utcnow
from app.models.governance import AccessLog, RecheckRequest, SchoolFeedback
from app.models.org_user import ExpertProfile, School, SysUser
from app.models.review import (
    ReviewAssignment,
    ReviewRecord,
    ReviewRubric,
    ReviewRubricItem,
)
from app.models.thesis import SamplingBatch, SamplingBatchItem, SamplingRule, Thesis
from app.modules.institute.schemas import (
    AccountCreateRequest,
    AccountUpdateRequest,
    RecheckDecideRequest,
    RubricCreateRequest,
    RubricUpdateRequest,
    SamplingBatchGenerateRequest,
    SamplingRuleUpdateRequest,
)

TWO_PLACES = Decimal("0.01")
EXPERT_ROLES = (UserRole.EXPERT.value, UserRole.EXPERT_LEADER.value)
DOWNSTREAM_SAMPLED_STATUSES = frozenset(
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
REVIEWED_STATUSES = frozenset(
    {
        ThesisStatus.REVIEWED_PENDING.value,
        ThesisStatus.PASSED.value,
        ThesisStatus.FAILED.value,
        ThesisStatus.RECHECK_APPLIED.value,
        ThesisStatus.RECTIFYING.value,
        ThesisStatus.RECTIFIED.value,
        ThesisStatus.RECTIFIED_CLOSED.value,
    }
)
TERMINAL_BATCH_STATUSES = frozenset(
    {ThesisStatus.PASSED.value, ThesisStatus.RECTIFIED_CLOSED.value}
)
PLAGIARISM_BUCKETS: tuple[tuple[str, Decimal, Decimal | None], ...] = (
    ("0-10%", Decimal("0"), Decimal("10")),
    ("10-20%", Decimal("10"), Decimal("20")),
    ("20-30%", Decimal("20"), Decimal("30")),
    ("30-40%", Decimal("30"), Decimal("40")),
    ("40%以上", Decimal("40"), None),
)


# ---------------- 通用辅助 ----------------


def _validation_error(message: str) -> AppError:
    return AppError(message, http_status=422, code=42200)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _dec(value: Any, field: str = "value") -> Decimal:
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise _validation_error(f"字段 {field} 必须为合法数值") from exc


def _q2(value: Any, field: str = "value") -> Decimal:
    return _dec(value, field).quantize(TWO_PLACES)


def _float_or_zero(value: Any) -> float:
    return round(float(value), 2) if value is not None else 0.0


def _json_obj(raw: Any) -> Any:
    if raw is None:
        return None
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return raw
    return raw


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
    operator: CurrentUser,
    action: str,
    resource_type: str,
    resource_id: str = "",
    detail: dict[str, Any] | None = None,
    request: Any = None,
) -> None:
    path, ip = _request_meta(request)
    record_audit_log(
        db,
        actor_user_id=operator.id,
        actor_role=operator.role.value if isinstance(operator.role, UserRole) else str(operator.role),
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        detail=detail or {},
        ip_address=ip,
        request_path=path,
    )


def _page(items: list[dict[str, Any]], total: int, page: int, page_size: int) -> dict[str, Any]:
    return {"items": items, "total": total, "page": page, "page_size": page_size}


# ---------------- 账号与权限中心 ----------------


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
        raise NotFoundError("目标账号不存在")
    return user


def serialize_account(user: SysUser) -> dict[str, Any]:
    profile = user.expert_profile
    school = user.school
    phone_masked = mask_phone(decrypt_sensitive(user.phone_enc))
    email_masked = mask_email(decrypt_sensitive(user.email_enc))
    return {
        "id": user.id,
        "username": user.username,
        "real_name": user.real_name,
        "role": user.role,
        "role_label": {
            UserRole.INSTITUTE_ADMIN.value: "四川省评估院管理员",
            UserRole.ACADEMIC_AFFAIRS.value: "学校教务处",
            UserRole.COLLEGE.value: "学校二级学院",
            UserRole.EXPERT_LEADER.value: "专家组组长",
            UserRole.EXPERT.value: "普通评审专家",
        }.get(user.role, user.role),
        "phone_masked": phone_masked,
        "email_masked": email_masked,
        "school_id": profile.school_id if profile is not None else user.school_id,
        "school_code": school.school_code if school is not None else None,
        "school_name": school.school_name if school is not None else None,
        "city_code": school.city_code if school is not None else None,
        "college_id": user.college_id,
        "is_external": bool(profile.is_external) if profile is not None else False,
        "major_field": profile.major_field if profile is not None else None,
        "status": int(user.status),
        "must_change_password": bool(user.must_change_password),
        "is_first_login": bool(user.is_first_login),
        "initial_password_expires_at": _iso(user.initial_password_expires_at),
        "token_version": int(user.token_version or 0),
        "locked_until": _iso(user.locked_until),
        "last_login_at": _iso(user.last_login_at),
        "created_at": _iso(user.created_at),
        "updated_at": _iso(user.updated_at),
    }


def list_accounts(
    db: Session,
    *,
    role: str | None = None,
    keyword: str | None = None,
    status: int | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    filters: list[Any] = []
    if role:
        if role not in {item.value for item in UserRole}:
            raise _validation_error("不支持的角色筛选值")
        filters.append(SysUser.role == role)
    if status is not None:
        filters.append(SysUser.status == status)
    keyword_clean = (keyword or "").strip()
    if keyword_clean:
        pattern = f"%{keyword_clean}%"
        filters.append(
            or_(
                SysUser.username.ilike(pattern),
                SysUser.real_name.ilike(pattern),
                School.school_name.ilike(pattern),
                SysUser.phone_hash == hmac_index(keyword_clean),
                SysUser.email_hash == hmac_index(keyword_clean.lower()),
            )
        )

    base = select(SysUser).outerjoin(School, SysUser.school_id == School.id).where(*filters)
    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    rows = list(
        db.scalars(
            base.options(
                joinedload(SysUser.school),
                joinedload(SysUser.college),
                joinedload(SysUser.expert_profile),
            )
            .order_by(SysUser.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).unique()
    )
    return _page([serialize_account(item) for item in rows], total, page, page_size)


def _generate_school_code(db: Session, city_code: str) -> str:
    for _ in range(20):
        code = f"SC{city_code}{secrets.token_hex(2).upper()}"
        if db.scalar(select(School.id).where(School.school_code == code)) is None:
            return code
    return f"SC{city_code}{secrets.token_hex(6).upper()}"


def create_account(
    db: Session,
    operator: CurrentUser,
    req: AccountCreateRequest,
    request: Any = None,
) -> dict[str, Any]:
    username = req.username.strip()
    real_name = req.real_name.strip()
    if not username:
        raise _validation_error("登录账号不能为空")
    if not real_name:
        raise _validation_error("真实姓名不能为空")
    role = req.role.value if isinstance(req.role, UserRole) else str(req.role)
    if role == UserRole.COLLEGE.value:
        raise _validation_error("评估院端不直接创建二级学院账号，请由所属高校教务处维护")
    if role not in {item.value for item in UserRole}:
        raise _validation_error("不支持的角色")

    phone = (req.phone or "").strip() or None
    email = (req.email or "").strip() or None
    if db.scalar(select(SysUser.id).where(SysUser.username == username)) is not None:
        raise ConflictError("登录账号已存在", code=40900)
    if phone and db.scalar(select(SysUser.id).where(SysUser.phone_hash == hmac_index(phone))) is not None:
        raise ConflictError("手机号已被其他账号绑定", code=40900)
    if email and db.scalar(select(SysUser.id).where(SysUser.email_hash == hmac_index(email.lower()))) is not None:
        raise ConflictError("邮箱已被其他账号绑定", code=40900)

    school: School | None = None
    school_id: int | None = None
    is_external = bool(req.is_external)

    if role == UserRole.ACADEMIC_AFFAIRS.value:
        city_code = (req.city_code or "").strip()
        if not city_code:
            raise _validation_error("教务处账号必须指定所属市州编码 city_code")
        if city_code not in SICHUAN_CITY_CODES:
            raise _validation_error("市州编码必须为四川省 21 市州标准编码")
        school_code = (req.school_code or "").strip()
        school_name = (req.school_name or "").strip()
        if school_code:
            school = db.scalar(select(School).where(School.school_code == school_code))
        if school is None:
            school = School(
                school_code=school_code or _generate_school_code(db, city_code),
                school_name=school_name or f"{real_name}所属高校",
                province="四川省",
                city_address="",
                city_code=city_code,
                student_count=0,
                profile_completed=False,
                status=1,
            )
            db.add(school)
            db.flush()
        elif school_name and not school.school_name:
            school.school_name = school_name
        school_id = school.id
    elif role in EXPERT_ROLES:
        if req.school_id is not None:
            school = db.get(School, req.school_id)
            if school is None:
                raise NotFoundError("所属高校不存在")
            school_id = school.id
        if not is_external and school_id is None:
            raise _validation_error("校内专家必须指定所属高校以保障同校回避")
    else:
        school_id = None
        is_external = False

    temp = generate_temp_password(ttl_hours=72)
    phone_enc = encrypt_sensitive(phone) if phone else None
    phone_hash = hmac_index(phone) if phone else None
    email_enc: str | None = None
    email_hash: str | None = None
    if email:
        email_enc, email_hash = encrypt_email(email)

    user = SysUser(
        username=username,
        phone_enc=phone_enc,
        phone_hash=phone_hash,
        email_enc=email_enc,
        email_hash=email_hash,
        password_hash=hash_password(temp.password),
        role=role,
        school_id=school_id,
        college_id=None,
        real_name=real_name,
        is_first_login=True,
        must_change_password=True,
        initial_password_expires_at=temp.expires_at,
        token_version=0,
        status=1,
    )
    if school is not None:
        user.school = school
    db.add(user)
    db.flush()

    profile: ExpertProfile | None = None
    if role in EXPERT_ROLES:
        profile = ExpertProfile(
            user_id=user.id,
            real_name=real_name,
            organization=school.school_name if school is not None else "校外专家",
            school_id=school_id,
            is_external=is_external,
            major_field=(req.major_field or "").strip(),
            profile_completed=False,
        )
        db.add(profile)
        db.flush()
        user.expert_profile = profile

    _audit(
        db,
        operator,
        "account_create",
        "sys_user",
        str(user.id),
        {
            "username": username,
            "role": role,
            "school_id": school_id,
            "is_external": is_external,
            "city_code": school.city_code if school is not None else None,
        },
        request,
    )
    db.commit()
    payload = serialize_account(user)
    payload["temp_password"] = temp.password
    payload["initial_password_expires_at"] = _iso(temp.expires_at)
    return payload


def _revoke_conflicting_assignments(
    db: Session,
    operator: CurrentUser,
    expert_user: SysUser,
    new_school_id: int,
    request: Any = None,
) -> int:
    rows = list(
        db.execute(
            select(ReviewAssignment, Thesis)
            .join(Thesis, ReviewAssignment.thesis_id == Thesis.id)
            .where(
                ReviewAssignment.expert_user_id == expert_user.id,
                ReviewAssignment.status.in_(
                    (AssignmentStatus.PENDING.value, AssignmentStatus.DRAFT.value)
                ),
                Thesis.school_id == new_school_id,
                Thesis.is_deleted.is_(False),
            )
            .order_by(ReviewAssignment.id.asc())
        ).all()
    )
    if not rows:
        return 0

    notified: set[tuple[int, int]] = set()
    reason = "专家所属高校变更触发同校回避"
    for assignment, thesis in rows:
        notify_key = (thesis.id, assignment.round_no)
        if notify_key not in notified:
            notified.add(notify_key)
            notify_expert_leaders(
                db,
                "in_transit_cancel",
                category="in_transit_cancel",
                title="专家所属高校变更触发在途任务撤回，请及时补派",
                content=(
                    f"论文《{thesis.title}》（{thesis.thesis_code}）第 {assignment.round_no} 轮评审任务"
                    "因专家所属高校变更触发同校回避被自动撤回，论文当轮目标评审人数保持不变，请尽快补派专家。"
                ),
                thesis_id=thesis.id,
                round_no=assignment.round_no,
                channels=("in_app", "email", "sms"),
                priority="high",
                metadata={
                    "expert_user_id": expert_user.id,
                    "assignment_id": assignment.id,
                    "new_school_id": new_school_id,
                    "round_no": assignment.round_no,
                },
                dedupe_key=f"expert_school_change:{thesis.id}:{assignment.round_no}:{expert_user.id}:{new_school_id}",
                commit=False,
            )
            notify_user(
                db,
                expert_user,
                category="in_transit_cancel",
                title="评审任务因所属高校变更被撤回",
                content=(
                    f"您所属高校已变更，论文《{thesis.title}》（{thesis.thesis_code}）的第 "
                    f"{assignment.round_no} 轮在途评审任务因同校回避已自动撤回。"
                ),
                related_thesis_id=thesis.id,
                channels=("in_app", "email", "sms"),
                priority="high",
                metadata={"assignment_id": assignment.id, "round_no": assignment.round_no},
                dedupe_key=f"expert_school_change_expert:{thesis.id}:{assignment.round_no}:{expert_user.id}",
                commit=False,
            )
        assignment.status = AssignmentStatus.CANCELLED.value
        assignment.revoked_at = utcnow()
        assignment.revoked_reason = reason
        db.add(assignment)
        _audit(
            db,
            operator,
            "revoke_conflict_assignment",
            "review_assignment",
            str(assignment.id),
            {
                "thesis_id": thesis.id,
                "expert_user_id": expert_user.id,
                "round_no": assignment.round_no,
                "new_school_id": new_school_id,
                "reason": reason,
            },
            request,
        )
    db.flush()
    return len(rows)


def update_account(
    db: Session,
    operator: CurrentUser,
    user_id: int,
    req: AccountUpdateRequest,
    request: Any = None,
) -> dict[str, Any]:
    target = _load_user(db, user_id)
    fields = req.model_fields_set
    if operator.id == target.id:
        if "status" in fields and req.status == 0:
            raise BadRequestError("禁止禁用本人账号", code=40000)
        if "role" in fields and req.role is not None and req.role.value != target.role:
            raise BadRequestError("禁止变更本人账号角色", code=40000)

    current_role = target.role
    new_role = (
        req.role.value
        if ("role" in fields and req.role is not None)
        else current_role
    )
    if new_role == UserRole.COLLEGE.value:
        raise _validation_error("评估院端不直接管理二级学院账号")
    if new_role not in {item.value for item in UserRole}:
        raise _validation_error("不支持的角色")
    is_expert_role = new_role in EXPERT_ROLES
    was_expert_role = current_role in EXPERT_ROLES

    profile = target.expert_profile
    old_school_id = profile.school_id if profile is not None else target.school_id
    school_id = old_school_id
    if is_expert_role and "school_id" in fields:
        school_id = req.school_id
    is_external = bool(profile.is_external) if profile is not None else False
    if "is_external" in fields and req.is_external is not None:
        is_external = bool(req.is_external)

    school: School | None = None
    if is_expert_role:
        if school_id is not None:
            school = db.get(School, school_id)
            if school is None:
                raise NotFoundError("所属高校不存在")
        if not is_external and school_id is None:
            raise _validation_error("校内专家必须指定所属高校以保障同校回避")

    revoked = 0
    if is_expert_role:
        school_changed = (not was_expert_role) or (school_id != old_school_id)
        if school_changed and school_id is not None:
            revoked = _revoke_conflicting_assignments(
                db, operator, target, school_id, request
            )

    if "real_name" in fields and req.real_name is not None:
        real_name = req.real_name.strip()
        if not real_name:
            raise _validation_error("真实姓名不能为空")
        target.real_name = real_name
    if new_role != current_role:
        target.role = new_role
    if "status" in fields and req.status is not None:
        target.status = req.status

    if is_expert_role:
        if profile is None:
            profile = ExpertProfile(
                user_id=target.id,
                real_name=target.real_name,
                organization=school.school_name if school is not None else "校外专家",
                school_id=school_id,
                is_external=is_external,
                major_field=(req.major_field or "").strip() if "major_field" in fields else "",
                profile_completed=False,
            )
            db.add(profile)
            target.expert_profile = profile
        else:
            profile.real_name = target.real_name
            profile.school_id = school_id
            profile.is_external = is_external
            if "major_field" in fields:
                profile.major_field = (req.major_field or "").strip()
            if school_id != old_school_id:
                profile.organization = school.school_name if school is not None else "校外专家"
        target.school_id = school_id
        target.school = school

    db.add(target)
    _audit(
        db,
        operator,
        "account_update",
        "sys_user",
        str(target.id),
        {
            "role": target.role,
            "status": int(target.status),
            "school_id": school_id if is_expert_role else target.school_id,
            "is_external": is_external if is_expert_role else None,
            "revoked_conflict_assignments": revoked,
        },
        request,
    )
    db.commit()
    payload = serialize_account(target)
    payload["revoked_conflict_assignments"] = revoked
    return payload


def reset_account_password(
    db: Session,
    operator: CurrentUser,
    user_id: int,
    request: Any = None,
) -> dict[str, Any]:
    target = _load_user(db, user_id)
    if operator.id == target.id:
        raise BadRequestError("禁止对自己执行重置临时密码操作", code=40000)
    temp = generate_temp_password(ttl_hours=72)
    target.password_hash = hash_password(temp.password)
    target.must_change_password = True
    target.initial_password_expires_at = temp.expires_at
    target.token_version = int(target.token_version or 0) + 1
    target.failed_login_count = 0
    target.locked_until = None
    db.add(target)
    _audit(
        db,
        operator,
        "reset_temp_password",
        "sys_user",
        str(target.id),
        {
            "token_version": int(target.token_version),
            "expires_at": temp.expires_at.isoformat(),
        },
        request,
    )
    db.commit()
    return {
        "reset": True,
        "temp_password": temp.password,
        "initial_password_expires_at": _iso(temp.expires_at),
        "must_change_password": True,
    }


def force_logout_account(
    db: Session,
    operator: CurrentUser,
    user_id: int,
    request: Any = None,
) -> dict[str, Any]:
    target = _load_user(db, user_id)
    if operator.id == target.id:
        raise BadRequestError("禁止对自己执行强制下线操作", code=40000)
    target.token_version = int(target.token_version or 0) + 1
    db.add(target)
    _audit(
        db,
        operator,
        "force_logout",
        "sys_user",
        str(target.id),
        {"token_version": int(target.token_version)},
        request,
    )
    db.commit()
    return {"user_id": target.id, "token_version": int(target.token_version)}


# ---------------- 评审指标模板 ----------------


def _serialize_rubric(db: Session, rubric: ReviewRubric) -> dict[str, Any]:
    items = list(
        db.scalars(
            select(ReviewRubricItem)
            .where(ReviewRubricItem.rubric_id == rubric.id)
            .order_by(ReviewRubricItem.sort_order.asc(), ReviewRubricItem.id.asc())
        )
    )
    return {
        "id": rubric.id,
        "rubric_name": rubric.rubric_name,
        "discipline_category": rubric.discipline_category,
        "max_score": _float_or_zero(rubric.max_score),
        "pass_score": _float_or_zero(rubric.pass_score),
        "grade_thresholds_json": _json_obj(rubric.grade_thresholds_json),
        "version": int(rubric.version or 1),
        "parent_rubric_id": rubric.parent_rubric_id,
        "is_default": bool(rubric.is_default),
        "status": int(rubric.status),
        "created_by": rubric.created_by,
        "created_at": _iso(rubric.created_at),
        "updated_at": _iso(rubric.updated_at),
        "items": [
            {
                "id": item.id,
                "rubric_id": item.rubric_id,
                "level1_name": item.level1_name,
                "level1_weight": _float_or_zero(item.level1_weight),
                "level2_name": item.level2_name,
                "level2_description": item.level2_description,
                "max_score": _float_or_zero(item.max_score),
                "sort_order": int(item.sort_order or 0),
            }
            for item in items
        ],
    }


def _validate_rubric_payload(
    req: RubricCreateRequest,
) -> tuple[Decimal, Decimal, dict[str, Decimal]]:
    max_score = _dec(req.max_score, "max_score")
    pass_score = _dec(req.pass_score, "pass_score")
    if max_score <= 0:
        raise _validation_error("模板总分 max_score 必须大于 0")
    thresholds = validate_grade_thresholds(max_score, pass_score, req.grade_thresholds_json)

    level1_weights: dict[str, Decimal] = {}
    level1_totals: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    for index, item in enumerate(req.items):
        name1 = (item.level1_name or "").strip()
        name2 = (item.level2_name or "").strip()
        if not name1:
            raise _validation_error(f"第 {index + 1} 条指标的一级指标名称不能为空")
        if not name2:
            raise _validation_error(f"第 {index + 1} 条指标的二级指标名称不能为空")
        weight = _q2(item.level1_weight, f"items[{index}].level1_weight")
        item_max = _q2(item.max_score, f"items[{index}].max_score")
        if weight <= 0:
            raise _validation_error(f"一级指标「{name1}」权重必须大于 0")
        if item_max <= 0:
            raise _validation_error(f"二级指标「{name2}」满分必须大于 0")
        previous_weight = level1_weights.get(name1)
        if previous_weight is not None and previous_weight != weight:
            raise _validation_error(f"一级指标「{name1}」下各二级要素的一级权重必须一致")
        level1_weights[name1] = weight
        level1_totals[name1] += item_max

    total_weight = Decimal("0.00")
    for name, weight in level1_weights.items():
        group_total = level1_totals[name].quantize(TWO_PLACES)
        if group_total != weight:
            raise _validation_error(
                f"一级指标「{name}」权重 {weight} 与下属二级指标满分之和 {group_total} 不一致"
            )
        total_weight += weight
    if total_weight.quantize(TWO_PLACES) != max_score.quantize(TWO_PLACES):
        raise _validation_error(
            f"一级指标权重之和 {total_weight.quantize(TWO_PLACES)} 必须等于模板总分 {max_score.quantize(TWO_PLACES)}"
        )
    return max_score, pass_score, thresholds


def _thresholds_to_json(thresholds: dict[str, Decimal]) -> str:
    normalized: dict[str, int | float] = {}
    for key in ("A", "B", "C", "D"):
        value = thresholds[key].quantize(TWO_PLACES)
        normalized[key] = (
            int(value) if value == value.to_integral_value() else float(value)
        )
    return json.dumps(normalized, ensure_ascii=False, separators=(",", ":"))


def _add_rubric_items(
    db: Session,
    rubric: ReviewRubric,
    req: RubricCreateRequest,
) -> None:
    for index, item in enumerate(req.items):
        db.add(
            ReviewRubricItem(
                rubric_id=rubric.id,
                level1_name=item.level1_name.strip(),
                level1_weight=_q2(item.level1_weight, "level1_weight"),
                level2_name=item.level2_name.strip(),
                level2_description=(item.level2_description or "").strip(),
                max_score=_q2(item.max_score, "max_score"),
                sort_order=item.sort_order if item.sort_order is not None else index,
            )
        )
    db.flush()


def _clear_other_defaults(
    db: Session,
    discipline_category: str,
    exclude_id: int | None = None,
) -> None:
    rows = list(
        db.scalars(
            select(ReviewRubric).where(
                ReviewRubric.discipline_category == discipline_category,
                ReviewRubric.is_default.is_(True),
            )
        )
    )
    for row in rows:
        if exclude_id is not None and row.id == exclude_id:
            continue
        row.is_default = False
        db.add(row)


def list_rubrics(
    db: Session,
    *,
    discipline_category: str | None = None,
    status: int | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    filters: list[Any] = []
    if discipline_category:
        filters.append(ReviewRubric.discipline_category == discipline_category)
    if status is not None:
        filters.append(ReviewRubric.status == status)
    total = int(db.scalar(select(func.count(ReviewRubric.id)).where(*filters)) or 0)
    rows = list(
        db.scalars(
            select(ReviewRubric)
            .where(*filters)
            .order_by(
                ReviewRubric.discipline_category.asc(),
                ReviewRubric.version.desc(),
                ReviewRubric.id.desc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    return _page(
        [_serialize_rubric(db, item) for item in rows],
        total,
        page,
        page_size,
    )


def create_rubric(
    db: Session,
    operator: CurrentUser,
    req: RubricCreateRequest,
    request: Any = None,
) -> dict[str, Any]:
    rubric_name = req.rubric_name.strip()
    discipline_category = req.discipline_category.strip()
    if not rubric_name:
        raise _validation_error("模板名称不能为空")
    if not discipline_category:
        raise _validation_error("适用学科门类不能为空")
    max_score, pass_score, thresholds = _validate_rubric_payload(req)

    if req.is_default:
        _clear_other_defaults(db, discipline_category)

    rubric = ReviewRubric(
        rubric_name=rubric_name,
        discipline_category=discipline_category,
        max_score=max_score,
        special_grade_rule_json="{}",
        pass_score=pass_score,
        grade_thresholds_json=_thresholds_to_json(thresholds),
        version=1,
        parent_rubric_id=None,
        is_default=bool(req.is_default),
        status=1,
        created_by=operator.id,
    )
    db.add(rubric)
    db.flush()
    _add_rubric_items(db, rubric, req)
    _audit(
        db,
        operator,
        "rubric_create",
        "review_rubric",
        str(rubric.id),
        {
            "rubric_name": rubric.rubric_name,
            "discipline_category": discipline_category,
            "pass_score": float(pass_score),
            "version": rubric.version,
        },
        request,
    )
    db.commit()
    return _serialize_rubric(db, rubric)


def _rubric_is_referenced(db: Session, rubric_id: int) -> bool:
    assignment_id = db.scalar(
        select(ReviewAssignment.id).where(ReviewAssignment.rubric_id == rubric_id).limit(1)
    )
    if assignment_id is not None:
        return True
    record_id = db.scalar(
        select(ReviewRecord.id).where(ReviewRecord.rubric_id == rubric_id).limit(1)
    )
    return record_id is not None


def _next_rubric_version(db: Session, rubric: ReviewRubric) -> int:
    lineage_ids: set[int] = {rubric.id}
    cursor: ReviewRubric | None = rubric
    while cursor is not None and cursor.parent_rubric_id is not None:
        if cursor.parent_rubric_id in lineage_ids:
            break
        lineage_ids.add(cursor.parent_rubric_id)
        cursor = db.get(ReviewRubric, cursor.parent_rubric_id)
    changed = True
    while changed:
        changed = False
        children = list(
            db.scalars(
                select(ReviewRubric.id).where(ReviewRubric.parent_rubric_id.in_(lineage_ids))
            )
        )
        for child_id in children:
            if child_id not in lineage_ids:
                lineage_ids.add(child_id)
                changed = True
    max_version = int(
        db.scalar(
            select(func.max(ReviewRubric.version)).where(ReviewRubric.id.in_(lineage_ids))
        )
        or 1
    )
    return max_version + 1


def update_rubric(
    db: Session,
    operator: CurrentUser,
    rubric_id: int,
    req: RubricUpdateRequest,
    request: Any = None,
) -> dict[str, Any]:
    rubric = db.get(ReviewRubric, rubric_id)
    if rubric is None:
        raise NotFoundError("评审指标模板不存在")
    rubric_name = req.rubric_name.strip()
    discipline_category = req.discipline_category.strip()
    if not rubric_name:
        raise _validation_error("模板名称不能为空")
    if not discipline_category:
        raise _validation_error("适用学科门类不能为空")
    max_score, pass_score, thresholds = _validate_rubric_payload(req)
    thresholds_json = _thresholds_to_json(thresholds)
    # 未显式提交 is_default 时继承旧版默认标记，避免编辑模板时无意丢失默认模板
    is_default_explicit = "is_default" in req.model_fields_set
    effective_is_default = (
        bool(req.is_default) if is_default_explicit else bool(rubric.is_default)
    )

    if _rubric_is_referenced(db, rubric.id):
        new_version = _next_rubric_version(db, rubric)
        old_id = rubric.id
        old_version = int(rubric.version or 1)
        rubric.status = 0
        rubric.is_default = False
        db.add(rubric)
        # 克隆出的新版本一律默认生效（status=1），不继承旧版停用状态或表单残留的 status=0
        new_rubric = ReviewRubric(
            rubric_name=rubric_name,
            discipline_category=discipline_category,
            max_score=max_score,
            special_grade_rule_json="{}",
            pass_score=pass_score,
            grade_thresholds_json=thresholds_json,
            version=new_version,
            parent_rubric_id=old_id,
            is_default=effective_is_default,
            status=1,
            created_by=operator.id,
        )
        db.add(new_rubric)
        db.flush()
        _add_rubric_items(db, new_rubric, req)
        if new_rubric.is_default:
            _clear_other_defaults(db, discipline_category, exclude_id=new_rubric.id)
        _audit(
            db,
            operator,
            "rubric_version_clone",
            "review_rubric",
            str(new_rubric.id),
            {
                "old_rubric_id": old_id,
                "old_version": old_version,
                "new_version": new_version,
                "pass_score": float(pass_score),
            },
            request,
        )
        db.commit()
        return _serialize_rubric(db, new_rubric)

    if effective_is_default:
        _clear_other_defaults(db, discipline_category, exclude_id=rubric.id)
    rubric.rubric_name = rubric_name
    rubric.discipline_category = discipline_category
    rubric.max_score = max_score
    rubric.pass_score = pass_score
    rubric.grade_thresholds_json = thresholds_json
    rubric.is_default = effective_is_default
    if req.status is not None:
        rubric.status = req.status
    db.add(rubric)
    existing_items = list(
        db.scalars(select(ReviewRubricItem).where(ReviewRubricItem.rubric_id == rubric.id))
    )
    for item in existing_items:
        db.delete(item)
    db.flush()
    _add_rubric_items(db, rubric, req)
    _audit(
        db,
        operator,
        "rubric_update",
        "review_rubric",
        str(rubric.id),
        {
            "rubric_name": rubric.rubric_name,
            "discipline_category": discipline_category,
            "pass_score": float(pass_score),
            "version": int(rubric.version or 1),
        },
        request,
    )
    db.commit()
    return _serialize_rubric(db, rubric)


# ---------------- 抽检规则与批次 ----------------


def _serialize_rule(rule: SamplingRule) -> dict[str, Any]:
    return {
        "id": rule.id,
        "rule_name": rule.rule_name,
        "sample_ratio": _float_or_zero(rule.sample_ratio),
        "region_filter": rule.region_filter,
        "school_filter": rule.school_filter,
        "major_filter": rule.major_filter,
        "is_active": bool(rule.is_active),
        "updated_by": rule.updated_by,
        "created_at": _iso(rule.created_at),
        "updated_at": _iso(rule.updated_at),
    }


def _active_rule(db: Session) -> SamplingRule | None:
    return db.scalar(
        select(SamplingRule)
        .where(SamplingRule.is_active.is_(True))
        .order_by(SamplingRule.id.desc())
        .limit(1)
    )


def get_sampling_rule(db: Session) -> dict[str, Any]:
    rule = _active_rule(db)
    if rule is None:
        return {
            "id": 0,
            "rule_name": "默认抽检规则",
            "sample_ratio": 10.0,
            "region_filter": None,
            "school_filter": None,
            "major_filter": None,
            "is_active": True,
            "updated_by": None,
            "created_at": None,
            "updated_at": None,
        }
    return _serialize_rule(rule)


def update_sampling_rule(
    db: Session,
    operator: CurrentUser,
    req: SamplingRuleUpdateRequest,
    request: Any = None,
) -> dict[str, Any]:
    ratio = _q2(req.sample_ratio, "sample_ratio")
    if ratio < Decimal("1") or ratio > Decimal("100"):
        raise _validation_error("抽取比例 sample_ratio 必须在 1~100 之间")
    region_filter = (req.region_filter or "").strip() or None
    if region_filter is not None and region_filter not in SICHUAN_CITY_CODES:
        raise _validation_error("地区筛选 region_filter 必须为四川省 21 市州标准编码")
    school_filter = (req.school_filter or "").strip() or None
    major_filter = (req.major_filter or "").strip() or None
    rule_name = (req.rule_name or "").strip() or None

    active_rules = list(
        db.scalars(
            select(SamplingRule)
            .where(SamplingRule.is_active.is_(True))
            .order_by(SamplingRule.id.desc())
        )
    )
    rule = active_rules[0] if active_rules else None
    for extra in active_rules[1:]:
        extra.is_active = False
        db.add(extra)
    if rule is None:
        rule = SamplingRule(
            rule_name=rule_name or "默认抽检规则",
            sample_ratio=ratio,
            region_filter=region_filter,
            school_filter=school_filter,
            major_filter=major_filter,
            is_active=True,
            updated_by=operator.id,
        )
        db.add(rule)
    else:
        rule.rule_name = rule_name or rule.rule_name
        rule.sample_ratio = ratio
        rule.region_filter = region_filter
        rule.school_filter = school_filter
        rule.major_filter = major_filter
        rule.is_active = True
        rule.updated_by = operator.id
        db.add(rule)
    db.flush()
    _audit(
        db,
        operator,
        "sampling_rule_update",
        "sampling_rule",
        str(rule.id),
        {
            "sample_ratio": float(ratio),
            "region_filter": region_filter,
            "school_filter": school_filter,
            "major_filter": major_filter,
        },
        request,
    )
    db.commit()
    return _serialize_rule(rule)


def _serialize_batch(batch: SamplingBatch, rule_name: str | None = None) -> dict[str, Any]:
    return {
        "id": batch.id,
        "batch_code": batch.batch_code,
        "rule_id": batch.rule_id,
        "rule_name": rule_name,
        "sample_ratio": _float_or_zero(batch.sample_ratio),
        "filter_snapshot_json": _json_obj(batch.filter_snapshot_json) or {},
        "graduation_year": int(batch.graduation_year),
        "total_candidates": int(batch.total_candidates or 0),
        "sampled_count": int(batch.sampled_count or 0),
        "not_sampled_count": int(batch.total_candidates or 0) - int(batch.sampled_count or 0),
        "status": batch.status,
        "voided_by": batch.voided_by,
        "voided_at": _iso(batch.voided_at),
        "void_reason": batch.void_reason,
        "closed_by": batch.closed_by,
        "closed_at": _iso(batch.closed_at),
        "created_by": batch.created_by,
        "created_at": _iso(batch.created_at),
    }


def generate_sampling_batch(
    db: Session,
    operator: CurrentUser,
    req: SamplingBatchGenerateRequest,
    request: Any = None,
) -> dict[str, Any]:
    rule: SamplingRule | None = None
    if req.rule_id is None or req.rule_id <= 0:
        rule = _active_rule(db)
        if rule is None:
            raise BadRequestError("请先保存抽检规则")
    else:
        rule = db.get(SamplingRule, req.rule_id)
        if rule is None:
            raise NotFoundError("抽检规则不存在")
    ratio = _dec(rule.sample_ratio, "sample_ratio")

    filters: list[Any] = [
        Thesis.status == ThesisStatus.SUBMITTED.value,
        Thesis.is_deleted.is_(False),
        Thesis.graduation_year == req.graduation_year,
    ]
    if rule.region_filter:
        filters.append(
            Thesis.school_id.in_(
                select(School.id).where(School.city_code == rule.region_filter)
            )
        )
    if rule.school_filter:
        school_filter = rule.school_filter.strip()
        school_conds = [School.school_code == school_filter]
        if school_filter.isdigit():
            school_conds.append(School.id == int(school_filter))
        filters.append(
            Thesis.school_id.in_(select(School.id).where(or_(*school_conds)))
        )
    if rule.major_filter:
        major_filter = rule.major_filter.strip()
        filters.append(
            or_(
                Thesis.major.ilike(f"%{major_filter}%"),
                Thesis.discipline_category == major_filter,
            )
        )

    candidate_ids = list(
        db.scalars(
            select(Thesis.id)
            .where(*filters)
            .order_by(Thesis.id.asc())
            .with_for_update()
        )
    )
    if not candidate_ids:
        raise BadRequestError("当前筛选条件下无待抽检的已上报论文")

    total_candidates = len(candidate_ids)
    raw_k = Decimal(total_candidates) * ratio / Decimal("100")
    sampled_count = min(total_candidates, max(1, math.ceil(raw_k)))
    sampled_ids = set(secrets.SystemRandom().sample(list(candidate_ids), sampled_count))

    now = utcnow()
    batch_code = f"SB{req.graduation_year}{now.strftime('%Y%m%d%H%M%S')}{secrets.token_hex(2).upper()}"
    filter_snapshot = {
        "region_filter": rule.region_filter,
        "school_filter": rule.school_filter,
        "major_filter": rule.major_filter,
        "rule_name": rule.rule_name,
    }
    batch = SamplingBatch(
        batch_code=batch_code,
        rule_id=rule.id,
        sample_ratio=ratio,
        filter_snapshot_json=json.dumps(filter_snapshot, ensure_ascii=False, separators=(",", ":")),
        total_candidates=total_candidates,
        sampled_count=sampled_count,
        graduation_year=req.graduation_year,
        status=BatchStatus.ACTIVE.value,
        created_by=operator.id,
    )
    db.add(batch)
    db.flush()

    theses = {
        thesis.id: thesis
        for thesis in db.scalars(select(Thesis).where(Thesis.id.in_(candidate_ids)))
    }
    for thesis_id in candidate_ids:
        thesis = theses[thesis_id]
        hit = thesis_id in sampled_ids
        outcome = SamplingOutcome.SAMPLED.value if hit else SamplingOutcome.NOT_SAMPLED.value
        db.add(SamplingBatchItem(batch_id=batch.id, thesis_id=thesis.id, outcome=outcome))
        thesis.sampling_batch_id = batch.id
        db.add(thesis)
        transition_thesis_status(
            db,
            thesis,
            ThesisStatus.SAMPLED if hit else ThesisStatus.NOT_SAMPLED,
            operator,
            reason=f"抽检批次 {batch.batch_code} {'抽中' if hit else '未抽中'}",
            request=request,
        )

    notify_expert_leaders(
        db,
        "new_batch",
        category="new_batch",
        title="新抽检批次已生成",
        content=(
            f"{req.graduation_year} 届抽检批次 {batch.batch_code} 已生成，共抽中 "
            f"{sampled_count} 篇论文待派发，请及时处理。"
        ),
        channels=("in_app", "email"),
        metadata={
            "batch_id": batch.id,
            "batch_code": batch.batch_code,
            "graduation_year": req.graduation_year,
            "sampled_count": sampled_count,
        },
        dedupe_key=f"new_batch:{batch.id}",
        commit=False,
    )
    _audit(
        db,
        operator,
        "sampling_batch_generate",
        "sampling_batch",
        str(batch.id),
        {
            "batch_code": batch.batch_code,
            "graduation_year": req.graduation_year,
            "rule_id": rule.id,
            "total_candidates": total_candidates,
            "sampled_count": sampled_count,
        },
        request,
    )
    db.commit()
    return {
        "batch_id": batch.id,
        "batch_code": batch.batch_code,
        "graduation_year": int(batch.graduation_year),
        "total_candidates": total_candidates,
        "sampled_count": sampled_count,
        "not_sampled_count": total_candidates - sampled_count,
    }


def list_sampling_batches(
    db: Session,
    *,
    graduation_year: int | None = None,
    status: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    status_clean = (status or "").strip() or None
    if status_clean is not None and status_clean not in {
        item.value for item in BatchStatus
    }:
        raise _validation_error("批次状态筛选值不合法")
    filters: list[Any] = []
    if graduation_year is not None:
        filters.append(SamplingBatch.graduation_year == graduation_year)
    if status_clean is not None:
        filters.append(SamplingBatch.status == status_clean)
    total = int(
        db.scalar(select(func.count(SamplingBatch.id)).where(*filters)) or 0
    )
    rows = list(
        db.scalars(
            select(SamplingBatch)
            .where(*filters)
            .order_by(SamplingBatch.created_at.desc(), SamplingBatch.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    rule_ids = {row.rule_id for row in rows}
    rule_names: dict[int, str] = {}
    if rule_ids:
        for rule in db.scalars(select(SamplingRule).where(SamplingRule.id.in_(rule_ids))):
            rule_names[rule.id] = rule.rule_name
    return _page(
        [_serialize_batch(row, rule_names.get(row.rule_id)) for row in rows],
        total,
        page,
        page_size,
    )


def list_batch_items(
    db: Session,
    batch_id: int,
    *,
    outcome: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    batch = db.get(SamplingBatch, batch_id)
    if batch is None:
        raise NotFoundError("抽检批次不存在")
    outcome_clean = (outcome or "").strip() or None
    if outcome_clean is not None and outcome_clean not in {
        item.value for item in SamplingOutcome
    }:
        raise _validation_error("抽检结果 outcome 筛选值不合法")
    filters: list[Any] = [SamplingBatchItem.batch_id == batch_id]
    if outcome_clean is not None:
        filters.append(SamplingBatchItem.outcome == outcome_clean)
    total = int(
        db.scalar(select(func.count(SamplingBatchItem.id)).where(*filters)) or 0
    )
    rows = list(
        db.scalars(
            select(SamplingBatchItem)
            .where(*filters)
            .order_by(SamplingBatchItem.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    thesis_ids = [row.thesis_id for row in rows]
    theses: dict[int, Thesis] = {}
    schools: dict[int, School] = {}
    if thesis_ids:
        theses = {
            item.id: item
            for item in db.scalars(select(Thesis).where(Thesis.id.in_(thesis_ids)))
        }
        school_ids = {t.school_id for t in theses.values()}
        if school_ids:
            schools = {
                item.id: item
                for item in db.scalars(select(School).where(School.id.in_(school_ids)))
            }
    items_payload: list[dict[str, Any]] = []
    for row in rows:
        thesis = theses.get(row.thesis_id)
        school = schools.get(thesis.school_id) if thesis is not None else None
        items_payload.append(
            {
                "id": row.id,
                "batch_id": row.batch_id,
                "thesis_id": row.thesis_id,
                "thesis_code": thesis.thesis_code if thesis is not None else None,
                "title": thesis.title if thesis is not None else None,
                "thesis_title": thesis.title if thesis is not None else None,
                "student_name": thesis.student_name if thesis is not None else None,
                "school_id": thesis.school_id if thesis is not None else None,
                "school_name": school.school_name if school is not None else None,
                "major": thesis.major if thesis is not None else None,
                "discipline_category": (
                    thesis.discipline_category if thesis is not None else None
                ),
                "graduation_year": (
                    int(thesis.graduation_year) if thesis is not None else None
                ),
                "outcome": row.outcome,
                "thesis_status": thesis.status if thesis is not None else None,
                "status": thesis.status if thesis is not None else None,
                "review_type": thesis.review_type if thesis is not None else None,
                "avg_score": (
                    _float_or_zero(thesis.avg_score) if thesis is not None and thesis.avg_score is not None else None
                ),
                "final_grade": thesis.final_grade if thesis is not None else None,
                "plagiarism_rate": (
                    _float_or_zero(thesis.plagiarism_rate)
                    if thesis is not None and thesis.plagiarism_rate is not None
                    else None
                ),
                "feedback_version": (
                    int(thesis.feedback_version or 0) if thesis is not None else None
                ),
                "recheck_count": (
                    int(thesis.recheck_count or 0) if thesis is not None else None
                ),
                "created_at": _iso(row.created_at),
            }
        )
    return _page(items_payload, total, page, page_size)


def void_sampling_batch(
    db: Session,
    operator: CurrentUser,
    batch_id: int,
    reason: str,
    request: Any = None,
) -> dict[str, Any]:
    batch = db.scalar(
        select(SamplingBatch).where(SamplingBatch.id == batch_id).with_for_update()
    )
    if batch is None:
        raise NotFoundError("抽检批次不存在")
    if batch.status != BatchStatus.ACTIVE.value:
        raise ConflictError("仅生效中的批次允许作废", code=40901)
    reason_clean = (reason or "").strip()
    if not reason_clean:
        raise _validation_error("作废原因不能为空")

    items = list(
        db.scalars(
            select(SamplingBatchItem)
            .where(SamplingBatchItem.batch_id == batch_id)
            .order_by(SamplingBatchItem.id.asc())
        )
    )
    if not items:
        raise ConflictError("批次内无明细记录，无法作废", code=40901)

    thesis_ids = [item.thesis_id for item in items]
    theses = {
        thesis.id: thesis
        for thesis in db.scalars(
            select(Thesis).where(Thesis.id.in_(thesis_ids)).with_for_update()
        )
    }
    sampled_items = [item for item in items if item.outcome == SamplingOutcome.SAMPLED.value]
    if not sampled_items:
        raise ConflictError("批次内无抽中论文，无法作废", code=40901)
    assignment_exists = db.scalar(
        select(ReviewAssignment.id)
        .where(ReviewAssignment.thesis_id.in_(thesis_ids))
        .limit(1)
    )
    if assignment_exists is not None:
        raise ConflictError("批次内存在历史派发记录，禁止作废", code=40901)
    # 先完整校验再变更，避免半途失败留下部分回退
    for item in items:
        thesis = theses.get(item.thesis_id)
        if thesis is None:
            raise ConflictError("批次关联论文不存在，无法作废", code=40901)
        expected_status = (
            ThesisStatus.SAMPLED.value
            if item.outcome == SamplingOutcome.SAMPLED.value
            else ThesisStatus.NOT_SAMPLED.value
        )
        if thesis.status != expected_status:
            if item.outcome == SamplingOutcome.SAMPLED.value:
                raise ConflictError("仅当抽中论文均处于已抽中待派发状态时允许作废", code=40901)
            raise ConflictError("批次关联论文状态已变化，禁止作废", code=40901)

    for item in items:
        thesis = theses[item.thesis_id]
        thesis.sampling_batch_id = None
        db.add(thesis)
        transition_thesis_status(
            db,
            thesis,
            ThesisStatus.SUBMITTED,
            operator,
            reason=f"抽检批次 {batch.batch_code} 作废：{reason_clean}",
            request=request,
        )

    batch.status = BatchStatus.VOIDED.value
    batch.voided_by = operator.id
    batch.voided_at = utcnow()
    batch.void_reason = reason_clean
    db.add(batch)
    _audit(
        db,
        operator,
        "sampling_batch_void",
        "sampling_batch",
        str(batch.id),
        {
            "batch_code": batch.batch_code,
            "reason": reason_clean,
            "reverted_count": len(items),
            "sampled_count": len(sampled_items),
        },
        request,
    )
    db.commit()
    return {"batch_id": batch.id, "status": BatchStatus.VOIDED.value, "reverted_count": len(items)}


def close_sampling_batch(
    db: Session,
    operator: CurrentUser,
    batch_id: int,
    request: Any = None,
) -> dict[str, Any]:
    batch = db.scalar(
        select(SamplingBatch).where(SamplingBatch.id == batch_id).with_for_update()
    )
    if batch is None:
        raise NotFoundError("抽检批次不存在")
    if batch.status != BatchStatus.ACTIVE.value:
        raise ConflictError("仅生效中的批次允许结批", code=40901)
    sampled_items = list(
        db.scalars(
            select(SamplingBatchItem).where(
                SamplingBatchItem.batch_id == batch_id,
                SamplingBatchItem.outcome == SamplingOutcome.SAMPLED.value,
            )
        )
    )
    if not sampled_items:
        raise ConflictError("批次内无抽中论文，暂不可结批", code=40901)
    thesis_ids = [item.thesis_id for item in sampled_items]
    theses = {
        thesis.id: thesis
        for thesis in db.scalars(
            select(Thesis).where(Thesis.id.in_(thesis_ids)).with_for_update()
        )
    }
    if any(
        thesis_id not in theses
        or theses[thesis_id].status not in TERMINAL_BATCH_STATUSES
        for thesis_id in thesis_ids
    ):
        raise ConflictError("批次内尚有未达终态的抽中论文，暂不可结批", code=40901)

    closed_at = utcnow()
    batch.status = BatchStatus.CLOSED.value
    batch.closed_by = operator.id
    batch.closed_at = closed_at
    db.add(batch)
    _audit(
        db,
        operator,
        "sampling_batch_close",
        "sampling_batch",
        str(batch.id),
        {"batch_code": batch.batch_code, "sampled_count": len(sampled_items)},
        request,
    )
    db.commit()
    return {
        "batch_id": batch.id,
        "status": BatchStatus.CLOSED.value,
        "closed_at": _iso(closed_at),
    }


# ---------------- 复审审批 ----------------


def _serialize_recheck(
    recheck: RecheckRequest,
    thesis: Thesis | None,
    school: School | None,
    applicant: SysUser | None,
) -> dict[str, Any]:
    return {
        "id": recheck.id,
        "thesis_id": recheck.thesis_id,
        "thesis_code": thesis.thesis_code if thesis is not None else None,
        "thesis_title": thesis.title if thesis is not None else None,
        "title": thesis.title if thesis is not None else None,
        "student_name": thesis.student_name if thesis is not None else None,
        "major": thesis.major if thesis is not None else None,
        "school_id": recheck.school_id,
        "school_name": school.school_name if school is not None else None,
        "applicant_user_id": recheck.applicant_user_id,
        "applicant_name": (
            (applicant.real_name or applicant.username) if applicant is not None else None
        ),
        "reason": recheck.reason,
        "status": recheck.status,
        "reviewer_user_id": recheck.reviewer_user_id,
        "decision_comment": recheck.decision_comment,
        "decided_at": _iso(recheck.decided_at),
        "created_at": _iso(recheck.created_at),
        "thesis_status": thesis.status if thesis is not None else None,
        "recheck_count": int(thesis.recheck_count or 0) if thesis is not None else 0,
        "review_type": thesis.review_type if thesis is not None else None,
        "feedback_version": int(thesis.feedback_version or 0) if thesis is not None else 0,
        "avg_score": (
            _float_or_zero(thesis.avg_score)
            if thesis is not None and thesis.avg_score is not None
            else None
        ),
        "final_grade": thesis.final_grade if thesis is not None else None,
    }


def list_rechecks(
    db: Session,
    *,
    status: str | None = None,
    school_id: int | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    status_clean = (status or "").strip() or None
    if status_clean is not None and status_clean not in {
        "pending",
        "approved",
        "rejected",
    }:
        raise _validation_error("复审状态筛选值不合法")
    filters: list[Any] = []
    if status_clean is not None:
        filters.append(RecheckRequest.status == status_clean)
    if school_id is not None:
        filters.append(RecheckRequest.school_id == school_id)
    keyword_clean = (keyword or "").strip()
    if keyword_clean:
        pattern = f"%{keyword_clean}%"
        filters.append(
            or_(
                Thesis.thesis_code.ilike(pattern),
                Thesis.title.ilike(pattern),
                School.school_name.ilike(pattern),
                SysUser.real_name.ilike(pattern),
                SysUser.username.ilike(pattern),
                RecheckRequest.reason.ilike(pattern),
            )
        )
    base = (
        select(RecheckRequest, Thesis, School, SysUser)
        .join(Thesis, RecheckRequest.thesis_id == Thesis.id)
        .join(School, RecheckRequest.school_id == School.id)
        .outerjoin(SysUser, RecheckRequest.applicant_user_id == SysUser.id)
        .where(*filters)
    )
    total = int(
        db.scalar(select(func.count()).select_from(base.subquery())) or 0
    )
    rows = list(
        db.execute(
            base.order_by(RecheckRequest.created_at.desc(), RecheckRequest.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    return _page(
        [
            _serialize_recheck(recheck, thesis, school, applicant)
            for recheck, thesis, school, applicant in rows
        ],
        total,
        page,
        page_size,
    )


def _notify_school_academic_affairs(
    db: Session,
    thesis: Thesis,
    recheck: RecheckRequest,
    *,
    category: str,
    title: str,
    content: str,
    metadata: dict[str, Any] | None = None,
) -> None:
    recipients = list(
        db.scalars(
            select(SysUser)
            .where(
                SysUser.role == UserRole.ACADEMIC_AFFAIRS.value,
                SysUser.school_id == thesis.school_id,
                SysUser.status == 1,
            )
            .order_by(SysUser.id.asc())
        )
    )
    if not recipients:
        applicant = db.get(SysUser, recheck.applicant_user_id)
        if applicant is not None:
            recipients = [applicant]
    for recipient in recipients:
        notify_user(
            db,
            recipient,
            category=category,
            title=title,
            content=content,
            related_thesis_id=thesis.id,
            channels=("in_app", "email"),
            metadata=metadata,
            dedupe_key=f"{category}:{recheck.id}:{recipient.id}",
            commit=False,
        )


def decide_recheck(
    db: Session,
    operator: CurrentUser,
    recheck_id: int,
    req: RecheckDecideRequest,
    request: Any = None,
) -> dict[str, Any]:
    # 固定锁顺序：先锁 recheck_requests 行再校验 pending 状态，最后锁 theses 行，
    # 避免并发双审批与论文锁交叉死锁
    recheck = db.scalar(
        select(RecheckRequest)
        .where(RecheckRequest.id == recheck_id)
        .with_for_update()
    )
    if recheck is None:
        raise NotFoundError("复审申请不存在")
    if recheck.status != "pending":
        raise ConflictError("该复审申请已审批，禁止重复审批", code=40901)
    thesis = db.scalar(
        select(Thesis).where(Thesis.id == recheck.thesis_id).with_for_update()
    )
    if thesis is None:
        raise NotFoundError("关联论文不存在")
    comment = (req.decision_comment or "").strip()
    now = utcnow()

    if req.decision == "approved":
        transition_thesis_status(
            db,
            thesis,
            ThesisStatus.SAMPLED,
            operator,
            reason=f"复审申请 {recheck.id} 获批",
            request=request,
        )
        # 关键：保持 feedback_version 不变，供复审统一使用 round_no = feedback_version + 1
        thesis.review_type = ReviewType.RECHECK.value
        thesis.feedback_pushed = False
        db.add(thesis)
        recheck.status = "approved"
        recheck.reviewer_user_id = operator.id
        recheck.decision_comment = comment or None
        recheck.decided_at = now
        db.add(recheck)

        _notify_school_academic_affairs(
            db,
            thesis,
            recheck,
            category="recheck_approved",
            title="复审申请已批准",
            content=(
                f"论文《{thesis.title}》（{thesis.thesis_code}）复审申请已批准，"
                f"将按复审轮次 {int(thesis.feedback_version or 0) + 1} 进入复审。"
            ),
            metadata={"recheck_id": recheck.id, "round_no": int(thesis.feedback_version or 0) + 1},
        )
        notify_expert_leaders(
            db,
            "recheck_approved",
            category="recheck_approved",
            title="复审申请获批，请及时派发复审",
            content=(
                f"论文《{thesis.title}》（{thesis.thesis_code}）复审申请已获批，"
                f"请按第 {int(thesis.feedback_version or 0) + 1} 轮及时完成复审派发。"
            ),
            thesis_id=thesis.id,
            channels=("in_app", "email"),
            metadata={"recheck_id": recheck.id, "round_no": int(thesis.feedback_version or 0) + 1},
            dedupe_key=f"recheck_approved:{recheck.id}",
            commit=False,
        )
    else:
        transition_thesis_status(
            db,
            thesis,
            ThesisStatus.FAILED,
            operator,
            reason=f"复审申请 {recheck.id} 被驳回",
            request=request,
        )
        db.add(thesis)
        recheck.status = "rejected"
        recheck.reviewer_user_id = operator.id
        recheck.decision_comment = comment or None
        recheck.decided_at = now
        db.add(recheck)

        _notify_school_academic_affairs(
            db,
            thesis,
            recheck,
            category="recheck_rejected",
            title="复审申请被驳回，请转入整改",
            content=(
                f"论文《{thesis.title}》（{thesis.thesis_code}）复审申请已被驳回，"
                "申请次数不予退还，请及时下发整改。"
            ),
            metadata={"recheck_id": recheck.id},
        )

    _audit(
        db,
        operator,
        "recheck_decide",
        "recheck_request",
        str(recheck.id),
        {
            "decision": req.decision,
            "thesis_id": thesis.id,
            "thesis_status": thesis.status,
            "review_type": thesis.review_type,
            "feedback_version": int(thesis.feedback_version or 0),
            "recheck_count": int(thesis.recheck_count or 0),
        },
        request,
    )
    db.commit()
    return {
        "recheck_id": recheck.id,
        "status": recheck.status,
        "thesis_status": thesis.status,
        "review_type": thesis.review_type,
        "recheck_count": int(thesis.recheck_count or 0),
    }


# ---------------- 系统使用数据大屏 ----------------


def _latest_feedbacks(db: Session, thesis_ids: list[int]) -> dict[int, SchoolFeedback]:
    if not thesis_ids:
        return {}
    rows = list(
        db.scalars(
            select(SchoolFeedback)
            .where(SchoolFeedback.thesis_id.in_(thesis_ids))
            .order_by(SchoolFeedback.thesis_id.asc(), SchoolFeedback.round_no.asc())
        )
    )
    latest: dict[int, SchoolFeedback] = {}
    for row in rows:
        latest[row.thesis_id] = row
    return latest


def _feedback_is_passed(feedback: SchoolFeedback) -> bool:
    grade = (feedback.grade_snapshot or "").strip().upper()
    if grade in {ReviewGrade.A.value, ReviewGrade.B.value, ReviewGrade.C.value}:
        return True
    if grade == ReviewGrade.D.value:
        return False
    return feedback.status_snapshot == ThesisStatus.PASSED.value


def _uv_count(logs: list[AccessLog]) -> int:
    keys: set[tuple[str, Any]] = set()
    for log in logs:
        if log.user_id is not None:
            keys.add(("user", log.user_id))
        elif log.ip_hash:
            keys.add(("ip", log.ip_hash))
        else:
            keys.add(("anon", log.id))
    return len(keys)


def _group_logs(logs: list[AccessLog], key_func: Any) -> list[dict[str, Any]]:
    groups: dict[Any, list[AccessLog]] = defaultdict(list)
    for log in logs:
        groups[key_func(log)].append(log)
    return [
        {"key": key, "pv": len(group), "uv": _uv_count(group)}
        for key, group in sorted(groups.items(), key=lambda item: str(item[0]))
    ]


def _build_traffic_stats(db: Session, logs: list[AccessLog]) -> dict[str, Any]:
    today = utcnow().date()
    today_logs = [log for log in logs if log.created_at is not None and log.created_at.date() == today]
    by_event = _group_logs(logs, lambda log: log.event_type)
    by_role = _group_logs(logs, lambda log: log.role)
    by_month = _group_logs(
        logs, lambda log: log.created_at.strftime("%Y-%m") if log.created_at else ""
    )
    by_day_groups = _group_logs(
        logs, lambda log: log.created_at.date().isoformat() if log.created_at else ""
    )
    by_hour_groups: dict[int, list[AccessLog]] = defaultdict(list)
    for log in today_logs:
        if log.created_at is not None:
            by_hour_groups[log.created_at.hour].append(log)
    by_hour = [
        {
            "hour": f"{hour:02d}",
            "pv": len(by_hour_groups.get(hour, [])),
            "uv": _uv_count(by_hour_groups.get(hour, [])),
        }
        for hour in range(24)
    ]
    return {
        "pv": len(logs),
        "uv": _uv_count(logs),
        "today_pv": len(today_logs),
        "today_uv": _uv_count(today_logs),
        "login_count": sum(1 for log in logs if log.event_type == "login"),
        "workspace_open_count": sum(
            1 for log in logs if log.event_type == "workspace_open"
        ),
        "dashboard_open_count": sum(
            1 for log in logs if log.event_type == "dashboard_open"
        ),
        "by_event": [
            {"event_type": item["key"], "pv": item["pv"], "uv": item["uv"]}
            for item in by_event
        ],
        "by_role": [
            {"role": item["key"], "pv": item["pv"], "uv": item["uv"]}
            for item in by_role
        ],
        "by_month": [
            {"month": item["key"], "pv": item["pv"], "uv": item["uv"]}
            for item in by_month
        ],
        "by_day": [
            {"date": item["key"], "pv": item["pv"], "uv": item["uv"]}
            for item in by_day_groups[-30:]
        ],
        "by_hour": by_hour,
    }


def get_dashboard_overview(
    db: Session,
    *,
    graduation_year: int | None = None,
    year: int | None = None,
) -> dict[str, Any]:
    filters: list[Any] = [
        Thesis.is_deleted.is_(False),
        Thesis.status != ThesisStatus.DRAFT.value,
    ]
    if graduation_year is not None:
        filters.append(Thesis.graduation_year == graduation_year)
    if year is not None:
        filters.append(
            extract("year", func.coalesce(Thesis.submitted_at, Thesis.created_at)) == year
        )
    theses = list(db.scalars(select(Thesis).where(*filters).order_by(Thesis.id.asc())))
    thesis_ids = [item.id for item in theses]
    feedbacks = _latest_feedbacks(db, thesis_ids)

    published = [item for item in theses if item.id in feedbacks]
    passed_count = sum(
        1 for item in published if _feedback_is_passed(feedbacks[item.id])
    )
    published_count = len(published)
    failed_count = published_count - passed_count
    pass_rate = (
        round(passed_count / published_count * 100, 2) if published_count else 0.0
    )

    sampled_count = sum(
        1 for item in theses if item.status in DOWNSTREAM_SAMPLED_STATUSES
    )
    reviewing_count = sum(
        1
        for item in theses
        if item.status in (ThesisStatus.REVIEWING.value, ThesisStatus.REVIEWED_PENDING.value)
    )
    rectified_closed_count = sum(
        1 for item in theses if item.status == ThesisStatus.RECTIFIED_CLOSED.value
    )
    rechecking_total = sum(
        1
        for item in theses
        if item.review_type == ReviewType.RECHECK.value
        and item.status
        in (
            ThesisStatus.SAMPLED.value,
            ThesisStatus.REVIEWING.value,
            ThesisStatus.REVIEWED_PENDING.value,
        )
    )
    school_ids = {item.school_id for item in theses}
    schools = {
        school.id: school
        for school in db.scalars(select(School).where(School.id.in_(school_ids)))
    } if school_ids else {}

    score_values = [item.avg_score for item in theses if item.avg_score is not None]
    plagiarism_values = [
        item.plagiarism_rate for item in theses if item.plagiarism_rate is not None
    ]
    expert_count = int(
        db.scalar(
            select(func.count(SysUser.id)).where(
                SysUser.role.in_(EXPERT_ROLES), SysUser.status == 1
            )
        )
        or 0
    )
    recheck_count = 0
    if thesis_ids:
        recheck_count = int(
            db.scalar(
                select(func.count(RecheckRequest.id)).where(
                    RecheckRequest.thesis_id.in_(thesis_ids)
                )
            )
            or 0
        )

    log_filters: list[Any] = []
    if year is not None:
        log_filters.append(extract("year", AccessLog.created_at) == year)
    logs = list(
        db.scalars(select(AccessLog).where(*log_filters).order_by(AccessLog.id.asc()))
    )
    traffic_stats = _build_traffic_stats(db, logs)

    kpi = {
        "total_theses": len(theses),
        "sampled_count": sampled_count,
        "published_count": published_count,
        "passed_count": passed_count,
        "failed_count": failed_count,
        "pass_rate": pass_rate,
        "reviewing_count": reviewing_count,
        "rectified_closed_count": rectified_closed_count,
        "rechecking_total": rechecking_total,
        "school_count": len(school_ids),
        "expert_count": expert_count,
        "recheck_count": recheck_count,
        "avg_score": (
            round(sum(float(v) for v in score_values) / len(score_values), 2)
            if score_values
            else 0.0
        ),
        "avg_plagiarism_rate": (
            round(sum(float(v) for v in plagiarism_values) / len(plagiarism_values), 2)
            if plagiarism_values
            else 0.0
        ),
    }

    # 月度趋势：业务论文按提交/创建月份 + access_logs 按访问月份
    month_business: dict[str, dict[str, int]] = defaultdict(
        lambda: {"theses": 0, "sampled_count": 0, "reviewed_count": 0}
    )
    for thesis in theses:
        anchor = thesis.submitted_at or thesis.created_at
        if anchor is None:
            continue
        month_key = anchor.strftime("%Y-%m")
        bucket = month_business[month_key]
        bucket["theses"] += 1
        if thesis.status in DOWNSTREAM_SAMPLED_STATUSES:
            bucket["sampled_count"] += 1
        if thesis.status in REVIEWED_STATUSES or thesis.id in feedbacks:
            bucket["reviewed_count"] += 1
    month_logs: dict[str, list[AccessLog]] = defaultdict(list)
    for log in logs:
        if log.created_at is not None:
            month_logs[log.created_at.strftime("%Y-%m")].append(log)

    if year is not None:
        month_keys = [f"{year}-{month:02d}" for month in range(1, 13)] if (theses or logs) else []
    else:
        month_keys = sorted(set(month_business) | set(month_logs))
    monthly_trend: list[dict[str, Any]] = []
    for month_key in month_keys:
        business = month_business.get(month_key, {"theses": 0, "sampled_count": 0, "reviewed_count": 0})
        month_access = month_logs.get(month_key, [])
        monthly_trend.append(
            {
                "month": month_key,
                "pv": len(month_access),
                "uv": _uv_count(month_access),
                "theses": business["theses"],
                "submitted_count": business["theses"],
                "sampled_count": business["sampled_count"],
                "reviewed_count": business["reviewed_count"],
            }
        )

    # 高校排行 Top 10
    school_groups: dict[int, list[Thesis]] = defaultdict(list)
    for thesis in theses:
        school_groups[thesis.school_id].append(thesis)
    school_ranking: list[dict[str, Any]] = []
    for school_id, group in school_groups.items():
        group_published = [item for item in group if item.id in feedbacks]
        group_passed = sum(
            1 for item in group_published if _feedback_is_passed(feedbacks[item.id])
        )
        school = schools.get(school_id)
        school_ranking.append(
            {
                "school_id": school_id,
                "school_code": school.school_code if school is not None else None,
                "school_name": school.school_name if school is not None else f"高校 #{school_id}",
                "count": len(group),
                "total_theses": len(group),
                "sampled_count": sum(
                    1 for item in group if item.status in DOWNSTREAM_SAMPLED_STATUSES
                ),
                "passed_count": group_passed,
                "published_count": len(group_published),
                "pass_rate": (
                    round(group_passed / len(group_published) * 100, 2)
                    if group_published
                    else 0.0
                ),
            }
        )
    school_ranking.sort(
        key=lambda item: (-item["count"], -item["sampled_count"], item["school_id"])
    )
    school_ranking = school_ranking[:10]

    # 查重率分布
    plagiarism_distribution: list[dict[str, Any]] = []
    if plagiarism_values:
        bucket_counts = {label: 0 for label, _, _ in PLAGIARISM_BUCKETS}
        for value in plagiarism_values:
            numeric = _dec(value)
            for label, lower, upper in PLAGIARISM_BUCKETS:
                if numeric >= lower and (upper is None or numeric < upper):
                    bucket_counts[label] += 1
                    break
        plagiarism_distribution = [
            {"range": label, "label": label, "count": bucket_counts[label]}
            for label, _, _ in PLAGIARISM_BUCKETS
        ]

    # 等级分布（最新已发布结论）
    grade_counts: dict[str, int] = {grade.value: 0 for grade in ReviewGrade}
    has_grade = False
    for thesis in theses:
        grade_value: str | None = None
        feedback = feedbacks.get(thesis.id)
        if feedback is not None and feedback.grade_snapshot:
            grade_value = feedback.grade_snapshot.strip().upper()
        elif thesis.final_grade:
            grade_value = thesis.final_grade.strip().upper()
        if grade_value in grade_counts:
            grade_counts[grade_value] += 1
            has_grade = True
    grade_distribution: list[dict[str, Any]] = []
    if has_grade:
        grade_distribution = [
            {
                "grade": grade.value,
                "grade_label": REVIEW_GRADE_LABELS.get(grade.value, grade.value),
                "count": grade_counts[grade.value],
            }
            for grade in ReviewGrade
        ]

    # 最近抽检批次
    batch_filters: list[Any] = []
    if graduation_year is not None:
        batch_filters.append(SamplingBatch.graduation_year == graduation_year)
    if year is not None:
        batch_filters.append(extract("year", SamplingBatch.created_at) == year)
    recent_batches = list(
        db.scalars(
            select(SamplingBatch)
            .where(*batch_filters)
            .order_by(SamplingBatch.created_at.desc(), SamplingBatch.id.desc())
            .limit(5)
        )
    )
    recent_rule_ids = {batch.rule_id for batch in recent_batches}
    recent_rule_names: dict[int, str] = {}
    if recent_rule_ids:
        for rule in db.scalars(select(SamplingRule).where(SamplingRule.id.in_(recent_rule_ids))):
            recent_rule_names[rule.id] = rule.rule_name

    return {
        "kpi": kpi,
        "traffic_stats": traffic_stats,
        "monthly_trend": monthly_trend,
        "school_ranking": school_ranking,
        "plagiarism_distribution": plagiarism_distribution,
        "grade_distribution": grade_distribution,
        "recent_batches": [
            _serialize_batch(batch, recent_rule_names.get(batch.rule_id))
            for batch in recent_batches
        ],
    }
