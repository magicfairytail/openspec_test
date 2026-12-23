"""专家与专家组组长端核心服务。"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, BinaryIO

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.audit import record_audit_log, transition_thesis_status
from app.core.deps import CurrentUser
from app.core.enums import (
    AssignmentStatus,
    DispatchMode,
    ReviewGrade,
    ReviewType,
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
from app.core.review_dispatch import create_review_assignment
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
    normalize_email,
)
from app.core.storage import ZipEntrySpec, get_storage
from app.core.verification import issue_verification_code, verify_and_consume_code
from app.db.base import utcnow
from app.models.governance import SchoolFeedback
from app.models.org_user import College, ExpertProfile, School, SysUser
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
    ExpertOnboardingRequest,
    ExpertProfileUpdateRequest,
    LeaderFeedbackRequest,
    ReassignRequest,
    ReviewDraftRequest,
    ReviewSubmitRequest,
    SendBindCodeRequest,
    SupplementDispatchRequest,
)

TWO_PLACES = Decimal("0.01")
TERMINAL_REVIEW_STATUSES = {
    ThesisStatus.REVIEWED_PENDING.value,
    ThesisStatus.PASSED.value,
    ThesisStatus.FAILED.value,
}


def _validation_error(message: str) -> AppError:
    return AppError(message, http_status=422, code=42200)


def _bad_request(message: str, data: Any = None) -> BadRequestError:
    return BadRequestError(message, code=40000, data=data)


def _load_user(db: Session, user_id: int) -> SysUser:
    user = db.scalar(
        select(SysUser)
        .options(joinedload(SysUser.expert_profile))
        .where(SysUser.id == user_id)
    )
    if user is None:
        raise NotFoundError("用户不存在")
    return user


def _load_profile(db: Session, user_id: int) -> ExpertProfile | None:
    return db.scalar(select(ExpertProfile).where(ExpertProfile.user_id == user_id))


def _profile_payload(db: Session, user: SysUser, profile: ExpertProfile | None) -> dict[str, Any]:
    school = db.get(School, profile.school_id) if profile and profile.school_id else None
    phone_plain = decrypt_sensitive(user.phone_enc)
    email_plain = decrypt_sensitive(user.email_enc)
    is_leader = user.role == UserRole.EXPERT_LEADER.value
    bank_plain = None if is_leader or profile is None else decrypt_sensitive(profile.bank_card_enc)
    id_plain = None if is_leader or profile is None else decrypt_sensitive(profile.id_card_enc)
    return {
        "user_id": user.id,
        "username": user.username,
        "role": user.role,
        "real_name": (profile.real_name if profile else "") or user.real_name,
        "organization": profile.organization if profile else "",
        "school_id": profile.school_id if profile else None,
        "school_name": school.school_name if school else None,
        "is_external": bool(profile.is_external) if profile else False,
        "title": profile.title if profile else "",
        "major_field": profile.major_field if profile else "",
        "bank_card_masked": None if is_leader else mask_bank_card(bank_plain),
        "bank_name": None if is_leader else (profile.bank_name if profile else ""),
        "id_card_masked": None if is_leader else mask_id_card(id_plain),
        "phone_masked": mask_phone(phone_plain),
        "email_masked": mask_email(email_plain),
        "profile_completed": bool(profile.profile_completed) if profile else False,
    }


def get_profile(db: Session, current_user: CurrentUser) -> dict[str, Any]:
    user = _load_user(db, current_user.id)
    profile = _load_profile(db, current_user.id)
    return _profile_payload(db, user, profile)


def _reject_leader_settlement_fields(req: ExpertOnboardingRequest | ExpertProfileUpdateRequest) -> None:
    for field in ("bank_card", "bank_name", "id_card"):
        if field in req.model_fields_set:
            raise _validation_error("专家组组长档案严禁采集银行卡、开户行或身份证信息")


def _ensure_id_card_unique(db: Session, user_id: int, id_card_hash: str) -> None:
    duplicate = db.scalar(
        select(ExpertProfile.id).where(
            ExpertProfile.id_card_hash == id_card_hash,
            ExpertProfile.user_id != user_id,
        )
    )
    if duplicate is not None:
        raise ConflictError("身份证号已被其他专家档案使用", code=40900)


def complete_onboarding(
    db: Session,
    current_user: CurrentUser,
    req: ExpertOnboardingRequest,
) -> dict[str, Any]:
    user = _load_user(db, current_user.id)
    is_leader = user.role == UserRole.EXPERT_LEADER.value
    if is_leader:
        _reject_leader_settlement_fields(req)
    else:
        if not all((req.bank_card, req.bank_name, req.id_card)):
            raise _validation_error("普通评审专家必须填写银行卡、开户行和身份证号")

    profile = _load_profile(db, user.id)
    if profile is None:
        profile = ExpertProfile(user_id=user.id)
        db.add(profile)

    if not is_leader:
        normalized_id = req.id_card.strip().upper()
        id_hash = hmac_index(normalized_id)
        _ensure_id_card_unique(db, user.id, id_hash)
        profile.bank_card_enc = encrypt_sensitive(req.bank_card.strip())
        profile.bank_name = req.bank_name.strip()
        profile.id_card_enc = encrypt_sensitive(normalized_id)
        profile.id_card_hash = id_hash
    else:
        profile.bank_card_enc = None
        profile.bank_name = ""
        profile.id_card_enc = None
        profile.id_card_hash = None

    profile.real_name = req.real_name.strip()
    profile.organization = req.organization.strip()
    profile.title = req.title.strip()
    profile.major_field = req.major_field.strip()
    profile.profile_completed = True
    user.real_name = profile.real_name
    user.is_first_login = False
    db.add(user)
    db.add(profile)
    db.commit()
    return {"completed": True, "profile": _profile_payload(db, user, profile)}


def update_profile(
    db: Session,
    current_user: CurrentUser,
    req: ExpertProfileUpdateRequest,
) -> dict[str, Any]:
    user = _load_user(db, current_user.id)
    profile = _load_profile(db, user.id)
    if profile is None:
        raise NotFoundError("专家档案不存在，请先完成首次初始化")
    is_leader = user.role == UserRole.EXPERT_LEADER.value
    if is_leader:
        _reject_leader_settlement_fields(req)

    values = req.model_dump(exclude_unset=True)
    for field in ("real_name", "organization", "title", "major_field"):
        value = values.get(field)
        if value is not None:
            setattr(profile, field, value.strip())
    if profile.real_name:
        user.real_name = profile.real_name

    if not is_leader:
        if values.get("bank_card") is not None:
            profile.bank_card_enc = encrypt_sensitive(values["bank_card"].strip())
        if values.get("bank_name") is not None:
            profile.bank_name = values["bank_name"].strip()
        if values.get("id_card") is not None:
            normalized_id = values["id_card"].strip().upper()
            id_hash = hmac_index(normalized_id)
            _ensure_id_card_unique(db, user.id, id_hash)
            profile.id_card_enc = encrypt_sensitive(normalized_id)
            profile.id_card_hash = id_hash

    db.add(user)
    db.add(profile)
    db.commit()
    return _profile_payload(db, user, profile)


def send_bind_code(
    db: Session,
    current_user: CurrentUser,
    req: SendBindCodeRequest,
) -> dict[str, Any]:
    target = req.target.strip()
    if req.channel == "email":
        normalized = normalize_email(target)
        digest = email_hash_for(normalized)
        duplicate = db.scalar(
            select(SysUser.id).where(SysUser.email_hash == digest, SysUser.id != current_user.id)
        )
        if duplicate is not None:
            raise ConflictError("该邮箱已被其他账号绑定", code=40900)
        target = normalized
        purpose = "bind_email"
    else:
        digest = hmac_index(target)
        duplicate = db.scalar(
            select(SysUser.id).where(SysUser.phone_hash == digest, SysUser.id != current_user.id)
        )
        if duplicate is not None:
            raise ConflictError("该手机号已被其他账号绑定", code=40900)
        purpose = "bind_phone"

    _code, ttl = issue_verification_code(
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
    if req.channel == "email":
        target = normalize_email(target)
        purpose = "bind_email"
    else:
        purpose = "bind_phone"

    verify_and_consume_code(
        db,
        channel=req.channel,
        target=target,
        purpose=purpose,
        code=req.code,
    )

    if req.channel == "email":
        digest = email_hash_for(target)
        duplicate = db.scalar(
            select(SysUser.id).where(SysUser.email_hash == digest, SysUser.id != user.id)
        )
        if duplicate is not None:
            raise ConflictError("该邮箱已被其他账号绑定", code=40900)
        email_enc, email_hash = encrypt_email(target)
        user.email_enc = email_enc
        user.email_hash = email_hash
        masked = mask_email(target)
    else:
        digest = hmac_index(target)
        duplicate = db.scalar(
            select(SysUser.id).where(SysUser.phone_hash == digest, SysUser.id != user.id)
        )
        if duplicate is not None:
            raise ConflictError("该手机号已被其他账号绑定", code=40900)
        user.phone_enc = encrypt_sensitive(target)
        user.phone_hash = digest
        masked = mask_phone(target)

    db.add(user)
    db.commit()
    return {"channel": req.channel, "masked": masked}


def _same_school_violation(profile: ExpertProfile | None, thesis: Thesis) -> bool:
    if profile is None:
        return True
    if profile.school_id is not None and profile.school_id == thesis.school_id:
        return True
    return bool(not profile.is_external and profile.school_id is None)


def _eligible_experts_query(thesis: Thesis, major: str | None, cross_major: bool):
    eligibility = or_(
        ExpertProfile.is_external.is_(True),
        and_(
            ExpertProfile.school_id.is_not(None),
            ExpertProfile.school_id != thesis.school_id,
        ),
    )
    stmt = (
        select(SysUser)
        .join(ExpertProfile, ExpertProfile.user_id == SysUser.id)
        .where(
            SysUser.role == UserRole.EXPERT.value,
            SysUser.status == 1,
            ExpertProfile.profile_completed.is_(True),
            eligibility,
        )
    )
    if major and not cross_major:
        stmt = stmt.where(func.lower(ExpertProfile.major_field).contains(major.strip().lower()))
    return stmt


def list_dispatch_pool(
    db: Session,
    *,
    title: str | None,
    major: str | None,
    discipline_category: str | None,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    stmt = select(Thesis).where(Thesis.status == ThesisStatus.SAMPLED.value, Thesis.is_deleted.is_(False))
    if title:
        stmt = stmt.where(Thesis.title.contains(title.strip()))
    if major:
        stmt = stmt.where(Thesis.major.contains(major.strip()))
    if discipline_category:
        stmt = stmt.where(Thesis.discipline_category == discipline_category.strip())
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        db.scalars(stmt.order_by(Thesis.id.desc()).offset((page - 1) * page_size).limit(page_size))
    )
    school_ids = {row.school_id for row in rows}
    college_ids = {row.college_id for row in rows}
    schools = {
        item.id: item.school_name
        for item in db.scalars(select(School).where(School.id.in_(school_ids)))
    } if school_ids else {}
    colleges = {
        item.id: item.college_name
        for item in db.scalars(select(College).where(College.id.in_(college_ids)))
    } if college_ids else {}
    items = [
        {
            "thesis_id": row.id,
            "thesis_code": row.thesis_code,
            "title": row.title,
            "major": row.major,
            "discipline_category": row.discipline_category,
            "school_id": row.school_id,
            "school_name": schools.get(row.school_id, ""),
            "college_id": row.college_id,
            "college_name": colleges.get(row.college_id, ""),
            "status": row.status,
            "review_type": row.review_type,
            "round_no": max(1, row.feedback_version + 1),
        }
        for row in rows
    ]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def list_available_experts(
    db: Session,
    *,
    thesis_id: int,
    major: str | None,
    cross_major: bool,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    thesis = db.get(Thesis, thesis_id)
    if thesis is None:
        raise NotFoundError("论文不存在")
    stmt = _eligible_experts_query(thesis, major, cross_major)
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    users = list(
        db.scalars(
            stmt.order_by(SysUser.id).offset((page - 1) * page_size).limit(page_size)
        )
    )
    profiles = {
        item.user_id: item
        for item in db.scalars(
            select(ExpertProfile).where(ExpertProfile.user_id.in_([u.id for u in users]))
        )
    } if users else {}
    items = [
        {
            "user_id": user.id,
            "username": user.username,
            "real_name": profiles[user.id].real_name or user.real_name,
            "organization": profiles[user.id].organization,
            "major_field": profiles[user.id].major_field,
            "school_id": profiles[user.id].school_id,
            "is_external": bool(profiles[user.id].is_external),
        }
        for user in users
        if user.id in profiles
    ]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def _find_rubric(db: Session, thesis: Thesis) -> ReviewRubric:
    exact = db.scalar(
        select(ReviewRubric)
        .options(selectinload(ReviewRubric.items))
        .where(
            ReviewRubric.status == 1,
            ReviewRubric.discipline_category == thesis.discipline_category,
        )
        .order_by(ReviewRubric.version.desc(), ReviewRubric.id.desc())
        .limit(1)
    )
    if exact is not None:
        return exact
    fallback = db.scalar(
        select(ReviewRubric)
        .options(selectinload(ReviewRubric.items))
        .where(ReviewRubric.status == 1, ReviewRubric.is_default.is_(True))
        .order_by(ReviewRubric.version.desc(), ReviewRubric.id.desc())
        .limit(1)
    )
    if fallback is None:
        raise _bad_request("当前论文没有可用的启用评审模板")
    return fallback


def _validate_dispatch_experts(db: Session, thesis: Thesis, expert_ids: list[int]) -> list[SysUser]:
    users = list(
        db.scalars(
            select(SysUser)
            .options(joinedload(SysUser.expert_profile))
            .where(SysUser.id.in_(expert_ids))
        )
    )
    by_id = {user.id: user for user in users}
    for expert_id in expert_ids:
        user = by_id.get(expert_id)
        if user is None or user.role != UserRole.EXPERT.value or user.status != 1:
            raise _bad_request("仅可派发给启用状态的普通评审专家")
        profile = user.expert_profile
        if profile is None or not profile.profile_completed:
            raise _bad_request("所选专家尚未完成档案初始化")
        if _same_school_violation(profile, thesis):
            raise _bad_request("存在同校专家或未绑定高校的校内专家，禁止派发")
        active = db.scalar(
            select(ReviewAssignment.id).where(
                ReviewAssignment.thesis_id == thesis.id,
                ReviewAssignment.expert_user_id == expert_id,
                ReviewAssignment.round_no == max(1, thesis.feedback_version + 1),
                ReviewAssignment.status != "cancelled",
            )
        )
        if active is not None:
            raise ConflictError("该专家本轮已存在有效任务", code=40901)
    return [by_id[item] for item in expert_ids]


def dispatch_thesis(
    db: Session,
    current_user: CurrentUser,
    req: DispatchRequest,
) -> dict[str, Any]:
    thesis = db.scalar(select(Thesis).where(Thesis.id == req.thesis_id).with_for_update())
    if thesis is None:
        raise NotFoundError("论文不存在")
    if thesis.status != ThesisStatus.SAMPLED.value:
        raise ConflictError("仅已抽中待派发的论文可以派发", code=40901)

    rubric = _find_rubric(db, thesis)
    round_no = max(1, thesis.feedback_version + 1)
    now = utcnow()
    due_at = now + timedelta(days=req.due_days)

    if req.dispatch_mode == DispatchMode.AUTO.value:
        candidates = list(
            db.scalars(
                _eligible_experts_query(thesis, thesis.major, False)
                .order_by(SysUser.id)
                .limit(req.auto_count)
            )
        )
        if len(candidates) < req.auto_count:
            raise _bad_request(
                "匹配专业的可用专家人数不足，请切换手动跨专业派发",
                data={
                    "available_count": len(candidates),
                    "required_count": req.auto_count,
                    "available_expert_ids": [user.id for user in candidates],
                },
            )
        expert_ids = [user.id for user in candidates]
    else:
        if not req.expert_user_ids:
            raise _bad_request("手动派发必须选择专家")
        expert_ids = list(dict.fromkeys(req.expert_user_ids))
        _validate_dispatch_experts(db, thesis, expert_ids)

    assignments: list[ReviewAssignment] = []
    for expert_id in expert_ids:
        assignment = create_review_assignment(
            db,
            thesis_id=thesis.id,
            expert_user_id=expert_id,
            assigned_by=current_user.id,
            round_no=round_no,
            dispatch_mode=req.dispatch_mode,
            review_type=thesis.review_type or ReviewType.INITIAL.value,
            rubric_id=rubric.id,
            due_at=due_at,
        )
        assignment.assigned_at = now
        db.add(assignment)
        assignments.append(assignment)

    thesis.current_round_target_experts = len(expert_ids)
    transition_thesis_status(
        db,
        thesis,
        ThesisStatus.REVIEWING,
        current_user,
        reason="专家组组长派发评审任务",
    )
    for expert_id in expert_ids:
        notify_user(
            db,
            recipient_user_id=expert_id,
            category="review_assigned",
            title="您有新的论文评审任务",
            content=f"论文 {thesis.thesis_code} 已派发，请在截止时间前完成双盲评审。",
            related_thesis_id=thesis.id,
            metadata={"round_no": round_no, "due_at": due_at.isoformat()},
            commit=False,
        )
    record_audit_log(
        db,
        actor_user_id=current_user.id,
        actor_role=current_user.role,
        action="review_dispatch",
        resource_type="thesis",
        resource_id=str(thesis.id),
        detail={
            "round_no": round_no,
            "mode": req.dispatch_mode,
            "rubric_id": rubric.id,
            "expert_user_ids": expert_ids,
            "due_at": due_at.isoformat(),
        },
    )
    db.commit()
    return {
        "thesis_id": thesis.id,
        "round_no": round_no,
        "rubric_id": rubric.id,
        "due_at": due_at,
        "target_expert_count": len(expert_ids),
        "assigned_expert_ids": expert_ids,
        "thesis_status": thesis.status,
    }


def _active_round_assignments(db: Session, thesis_id: int, round_no: int) -> list[ReviewAssignment]:
    return list(
        db.scalars(
            select(ReviewAssignment)
            .where(
                ReviewAssignment.thesis_id == thesis_id,
                ReviewAssignment.round_no == round_no,
                ReviewAssignment.status != "cancelled",
            )
            .order_by(ReviewAssignment.id)
        )
    )


def supplement_dispatch(
    db: Session,
    current_user: CurrentUser,
    thesis_id: int,
    req: SupplementDispatchRequest,
) -> dict[str, Any]:
    thesis = db.scalar(select(Thesis).where(Thesis.id == thesis_id).with_for_update())
    if thesis is None:
        raise NotFoundError("论文不存在")
    if thesis.status != ThesisStatus.REVIEWING.value:
        raise ConflictError("仅评审中的论文可以补派", code=40901)

    round_no = max(1, thesis.feedback_version + 1)
    active = _active_round_assignments(db, thesis.id, round_no)
    target = int(thesis.current_round_target_experts or 0)
    if target <= 0:
        target = len(active)
    if len(active) >= target:
        raise ConflictError("当前轮次已满额，禁止超额补派", code=40901)

    expert_ids = list(dict.fromkeys(req.expert_user_ids))
    if len(active) + len(expert_ids) > target:
        raise ConflictError("补派人数超过本轮缺额", code=40901)
    _validate_dispatch_experts(db, thesis, expert_ids)

    now = utcnow()
    existing_due = [item.due_at for item in active if item.due_at is not None]
    due_at = max([now + timedelta(days=req.due_days), *existing_due])
    rubric_id = active[0].rubric_id if active else _find_rubric(db, thesis).id
    review_type = active[0].review_type if active else (thesis.review_type or ReviewType.INITIAL.value)
    added_ids: list[int] = []
    for expert_id in expert_ids:
        assignment = create_review_assignment(
            db,
            thesis_id=thesis.id,
            expert_user_id=expert_id,
            assigned_by=current_user.id,
            round_no=round_no,
            dispatch_mode=DispatchMode.MANUAL.value,
            review_type=review_type,
            rubric_id=rubric_id,
            due_at=due_at,
        )
        assignment.assigned_at = now
        db.add(assignment)
        added_ids.append(assignment.id)
        notify_user(
            db,
            recipient_user_id=expert_id,
            category="review_assigned",
            title="您有新的论文补派评审任务",
            content=f"论文 {thesis.thesis_code} 已补派，请在截止时间前完成双盲评审。",
            related_thesis_id=thesis.id,
            metadata={"round_no": round_no, "due_at": due_at.isoformat()},
            commit=False,
        )
    for item in active:
        if item.status in (AssignmentStatus.PENDING.value, AssignmentStatus.DRAFT.value):
            item.due_at = due_at
            db.add(item)

    active_count = len(active) + len(added_ids)
    record_audit_log(
        db,
        actor_user_id=current_user.id,
        actor_role=current_user.role,
        action="review_supplement_dispatch",
        resource_type="thesis",
        resource_id=str(thesis.id),
        detail={"round_no": round_no, "expert_user_ids": expert_ids, "due_at": due_at.isoformat()},
    )
    db.commit()
    return {
        "thesis_id": thesis.id,
        "added_assignment_ids": added_ids,
        "active_expert_count": active_count,
        "target_expert_count": target,
        "due_at": due_at,
    }


def urge_assignment(db: Session, current_user: CurrentUser, assignment_id: int) -> dict[str, Any]:
    assignment = db.get(ReviewAssignment, assignment_id)
    if assignment is None:
        raise NotFoundError("评审任务不存在")
    if assignment.status not in (AssignmentStatus.PENDING.value, AssignmentStatus.DRAFT.value):
        raise ConflictError("仅未提交任务可以催办", code=40901)
    thesis = db.get(Thesis, assignment.thesis_id)
    if thesis is None:
        raise NotFoundError("论文不存在")
    notify_user(
        db,
        recipient_user_id=assignment.expert_user_id,
        category="review_urge",
        title="评审任务催办提醒",
        content=f"论文 {thesis.thesis_code} 的评审任务尚未提交，请尽快完成。",
        related_thesis_id=thesis.id,
        metadata={"assignment_id": assignment.id, "round_no": assignment.round_no},
        commit=False,
    )
    record_audit_log(
        db,
        actor_user_id=current_user.id,
        actor_role=current_user.role,
        action="review_urge",
        resource_type="review_assignment",
        resource_id=str(assignment.id),
        detail={"thesis_id": thesis.id},
    )
    db.commit()
    return {"urged": True}


def reassign_assignment(
    db: Session,
    current_user: CurrentUser,
    assignment_id: int,
    req: ReassignRequest,
) -> dict[str, Any]:
    assignment = db.scalar(select(ReviewAssignment).where(ReviewAssignment.id == assignment_id).with_for_update())
    if assignment is None:
        raise NotFoundError("评审任务不存在")
    if assignment.status not in (AssignmentStatus.PENDING.value, AssignmentStatus.DRAFT.value):
        raise ConflictError("仅未提交任务可以收回改派", code=40901)
    thesis = db.scalar(select(Thesis).where(Thesis.id == assignment.thesis_id).with_for_update())
    if thesis is None:
        raise NotFoundError("论文不存在")
    if thesis.status != ThesisStatus.REVIEWING.value:
        raise ConflictError("论文不在评审中，禁止改派", code=40901)
    if req.new_expert_user_id == assignment.expert_user_id:
        raise _bad_request("改派专家不能与原专家相同")
    _validate_dispatch_experts(db, thesis, [req.new_expert_user_id])

    now = utcnow()
    original_due = assignment.due_at or now
    due_at = max(original_due, now + timedelta(days=req.due_days))
    old_expert_id = assignment.expert_user_id
    assignment.status = "cancelled"
    assignment.revoked_at = now
    assignment.revoked_reason = (req.reason or "组长收回改派")[:255]
    db.add(assignment)
    db.flush()

    new_assignment = create_review_assignment(
        db,
        thesis_id=thesis.id,
        expert_user_id=req.new_expert_user_id,
        assigned_by=current_user.id,
        round_no=assignment.round_no,
        dispatch_mode=DispatchMode.MANUAL.value,
        review_type=assignment.review_type,
        rubric_id=assignment.rubric_id,
        due_at=due_at,
    )
    new_assignment.assigned_at = now
    db.add(new_assignment)
    notify_user(
        db,
        recipient_user_id=req.new_expert_user_id,
        category="review_assigned",
        title="您有改派后的论文评审任务",
        content=f"论文 {thesis.thesis_code} 已改派给您，请按时完成双盲评审。",
        related_thesis_id=thesis.id,
        metadata={"assignment_id": new_assignment.id, "round_no": new_assignment.round_no},
        commit=False,
    )
    notify_user(
        db,
        recipient_user_id=old_expert_id,
        category="review_reassigned",
        title="评审任务已收回",
        content=f"论文 {thesis.thesis_code} 的评审任务已由组长收回。",
        related_thesis_id=thesis.id,
        metadata={"assignment_id": assignment.id},
        commit=False,
    )
    notify_expert_leaders(
        db,
        "in_transit_cancel",
        category="review_reassigned",
        title="评审任务发生收回改派",
        content=f"论文 {thesis.thesis_code} 的第 {assignment.round_no} 轮任务已收回并改派。",
        thesis_id=thesis.id,
        round_no=assignment.round_no,
        commit=False,
    )
    record_audit_log(
        db,
        actor_user_id=current_user.id,
        actor_role=current_user.role,
        action="review_reassign",
        resource_type="review_assignment",
        resource_id=str(assignment.id),
        detail={
            "thesis_id": thesis.id,
            "old_expert_user_id": old_expert_id,
            "new_expert_user_id": req.new_expert_user_id,
            "new_assignment_id": new_assignment.id,
            "due_at": due_at.isoformat(),
        },
    )
    db.commit()
    return {
        "cancelled_assignment_id": assignment.id,
        "new_assignment_id": new_assignment.id,
        "new_expert_user_id": req.new_expert_user_id,
        "due_at": due_at,
    }


def _get_own_assignment(db: Session, assignment_id: int, current_user: CurrentUser) -> ReviewAssignment:
    assignment = db.get(ReviewAssignment, assignment_id)
    if assignment is None:
        raise NotFoundError("评审任务不存在")
    if assignment.expert_user_id != current_user.id or assignment.status == "cancelled":
        raise ForbiddenError("无权访问该评审任务")
    return assignment


def _current_main_file(db: Session, thesis_id: int) -> ThesisFile | None:
    return db.scalar(
        select(ThesisFile)
        .where(
            ThesisFile.thesis_id == thesis_id,
            ThesisFile.file_role == "main_thesis",
            ThesisFile.is_current.is_(True),
        )
        .order_by(ThesisFile.id.desc())
        .limit(1)
    )


def _current_files(db: Session, thesis_id: int) -> list[ThesisFile]:
    return list(
        db.scalars(
            select(ThesisFile)
            .where(ThesisFile.thesis_id == thesis_id, ThesisFile.is_current.is_(True))
            .order_by(ThesisFile.id)
        )
    )


def list_my_assignments(
    db: Session,
    current_user: CurrentUser,
    *,
    title: str | None,
    major: str | None,
    status: str | None,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    stmt = (
        select(ReviewAssignment)
        .join(Thesis, Thesis.id == ReviewAssignment.thesis_id)
        .where(
            ReviewAssignment.expert_user_id == current_user.id,
            ReviewAssignment.status != "cancelled",
        )
    )
    if title:
        stmt = stmt.where(Thesis.title.contains(title.strip()))
    if major:
        stmt = stmt.where(Thesis.major.contains(major.strip()))
    if status:
        stmt = stmt.where(ReviewAssignment.status == status)
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        db.scalars(
            stmt.order_by(ReviewAssignment.due_at.asc(), ReviewAssignment.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    theses = {
        item.id: item for item in db.scalars(select(Thesis).where(Thesis.id.in_([row.thesis_id for row in rows])))
    } if rows else {}
    items = []
    for row in rows:
        thesis = theses[row.thesis_id]
        items.append(
            {
                "assignment_id": row.id,
                "thesis_id": thesis.id,
                "thesis_code": thesis.thesis_code,
                "title": thesis.title,
                "major": thesis.major,
                "discipline_category": thesis.discipline_category,
                "status": row.status,
                "review_type": row.review_type,
                "round_no": row.round_no,
                "assigned_at": row.assigned_at,
                "due_at": row.due_at,
            }
        )
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def _rubric_payload(rubric: ReviewRubric) -> dict[str, Any]:
    try:
        thresholds = parse_grade_thresholds(rubric.grade_thresholds_json)
    except AppError:
        thresholds = {"A": Decimal(90), "B": Decimal(75), "C": rubric.pass_score, "D": Decimal(0)}
    items = sorted(rubric.items, key=lambda item: (item.sort_order, item.id))
    return {
        "rubric_id": rubric.id,
        "rubric_name": rubric.rubric_name,
        "discipline_category": rubric.discipline_category,
        "version": rubric.version,
        "max_score": rubric.max_score,
        "pass_score": rubric.pass_score,
        "grade_thresholds": thresholds,
        "items": [
            {
                "rubric_item_id": item.id,
                "level1_name": item.level1_name,
                "level1_weight": item.level1_weight,
                "level2_name": item.level2_name,
                "level2_description": item.level2_description,
                "max_score": item.max_score,
                "sort_order": item.sort_order,
            }
            for item in items
        ],
    }


def _record_payload(record: ReviewRecord | None) -> dict[str, Any]:
    if record is None:
        return {
            "veto_political": False,
            "veto_academic": False,
            "veto_reason": None,
            "comment": "",
            "item_scores": [],
            "submitted_at": None,
            "total_score": None,
            "grade": None,
            "is_draft": True,
        }
    is_submitted = not record.is_draft
    return {
        "veto_political": bool(record.veto_political),
        "veto_academic": bool(record.veto_academic),
        "veto_reason": record.veto_reason,
        "comment": record.comment,
        "item_scores": [
            {
                "rubric_item_id": score.rubric_item_id,
                "score": score.score,
                "remark": score.remark,
                "max_score_snapshot": score.max_score_snapshot,
                "weight_snapshot": score.weight_snapshot,
            }
            for score in record.item_scores
        ],
        "submitted_at": record.submitted_at if is_submitted else None,
        "total_score": record.total_score if is_submitted else None,
        "grade": record.grade if is_submitted else None,
        "is_draft": bool(record.is_draft),
    }


def get_assignment_detail(
    db: Session,
    current_user: CurrentUser,
    assignment_id: int,
) -> dict[str, Any]:
    assignment = _get_own_assignment(db, assignment_id, current_user)
    thesis = db.get(Thesis, assignment.thesis_id)
    if thesis is None:
        raise NotFoundError("论文不存在")
    rubric_id = assignment.rubric_id
    if rubric_id is None:
        rubric = _find_rubric(db, thesis)
        rubric_id = rubric.id
    else:
        rubric = db.scalar(
            select(ReviewRubric)
            .options(selectinload(ReviewRubric.items))
            .where(ReviewRubric.id == rubric_id)
        )
        if rubric is None:
            raise NotFoundError("评审模板不存在")
    record = db.scalar(
        select(ReviewRecord)
        .options(selectinload(ReviewRecord.item_scores))
        .where(ReviewRecord.assignment_id == assignment.id)
    )
    return {
        "assignment": {
            "assignment_id": assignment.id,
            "thesis_id": thesis.id,
            "thesis_code": thesis.thesis_code,
            "title": thesis.title,
            "major": thesis.major,
            "discipline_category": thesis.discipline_category,
            "status": assignment.status,
            "review_type": assignment.review_type,
            "round_no": assignment.round_no,
            "assigned_at": assignment.assigned_at,
            "due_at": assignment.due_at,
        },
        "rubric": _rubric_payload(rubric),
        "record": _record_payload(record),
    }


def get_assignment_pdf_stream(
    db: Session,
    current_user: CurrentUser,
    assignment_id: int,
) -> tuple[BinaryIO, str]:
    assignment = _get_own_assignment(db, assignment_id, current_user)
    thesis = db.get(Thesis, assignment.thesis_id)
    if thesis is None:
        raise NotFoundError("论文不存在")
    main_file = _current_main_file(db, thesis.id)
    if main_file is None:
        raise NotFoundError("当前论文主文档不存在")
    stream = get_storage().open_stream(main_file.object_key)
    return stream, f"thesis-{thesis.thesis_code}.pdf"


def get_assignment_bundle_stream(
    db: Session,
    current_user: CurrentUser,
    assignment_id: int,
) -> tuple[BinaryIO, str]:
    assignment = _get_own_assignment(db, assignment_id, current_user)
    thesis = db.get(Thesis, assignment.thesis_id)
    if thesis is None:
        raise NotFoundError("论文不存在")
    files = [item for item in _current_files(db, thesis.id) if item.file_role in {"main_thesis", "attachment"}]
    if not files:
        raise NotFoundError("当前论文没有可下载的双盲文件")
    entries = [ZipEntrySpec(object_key=item.object_key, arcname=item.original_name) for item in files]
    storage = get_storage()
    stream = storage.build_thesis_zip_stream(
        entries,
        blind_mode=True,
        thesis_code=thesis.thesis_code,
    )
    return stream, f"{thesis.thesis_code}-blind.zip"


def _validated_item_rows(
    rubric: ReviewRubric,
    inputs: list[Any],
    *,
    require_complete: bool,
) -> list[tuple[Any, Decimal, str]]:
    item_by_id = {item.id: item for item in rubric.items}
    seen: set[int] = set()
    rows: list[tuple[Any, Decimal, str]] = []
    for entry in inputs:
        if entry.rubric_item_id in seen:
            raise _validation_error("评分项存在重复")
        seen.add(entry.rubric_item_id)
        rubric_item = item_by_id.get(entry.rubric_item_id)
        if rubric_item is None:
            raise _validation_error("评分项不属于当前锁定模板")
        score = Decimal(entry.score)
        if not score.is_finite() or score < 0 or score > Decimal(rubric_item.max_score):
            raise _validation_error(f"评分项分值超出范围: {rubric_item.level2_name}")
        score = score.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        rows.append((rubric_item, score, entry.remark.strip()))
    if require_complete and seen != set(item_by_id):
        raise _validation_error("未勾选一票否决时必须完整填写全部二级评分项")
    return rows


def _replace_scores(
    db: Session,
    record: ReviewRecord,
    rows: list[tuple[Any, Decimal, str]],
) -> None:
    existing = list(
        db.scalars(select(ReviewItemScore).where(ReviewItemScore.record_id == record.id))
    )
    for score in existing:
        db.delete(score)
    db.flush()
    for rubric_item, score, remark in rows:
        db.add(
            ReviewItemScore(
                record_id=record.id,
                rubric_item_id=rubric_item.id,
                score=score,
                remark=remark,
                max_score_snapshot=rubric_item.max_score,
                weight_snapshot=rubric_item.level1_weight,
            )
        )
    db.flush()


def save_review_draft(
    db: Session,
    current_user: CurrentUser,
    assignment_id: int,
    req: ReviewDraftRequest,
) -> dict[str, Any]:
    assignment = _get_own_assignment(db, assignment_id, current_user)
    if assignment.status == AssignmentStatus.SUBMITTED.value:
        raise ConflictError("评审任务已提交，不能覆盖为草稿", code=40901)
    thesis = db.get(Thesis, assignment.thesis_id)
    if thesis is None:
        raise NotFoundError("论文不存在")
    rubric = db.get(ReviewRubric, assignment.rubric_id) if assignment.rubric_id else _find_rubric(db, thesis)
    if rubric is None:
        raise NotFoundError("评审模板不存在")
    rubric.items = _rubric_items(db, rubric.id)
    rows = _validated_item_rows(rubric, req.item_scores, require_complete=False)
    record = db.scalar(select(ReviewRecord).where(ReviewRecord.assignment_id == assignment.id))
    main_file = _current_main_file(db, thesis.id)
    if record is None:
        record = ReviewRecord(
            assignment_id=assignment.id,
            rubric_id=rubric.id,
            thesis_file_id=main_file.id if main_file else None,
        )
        db.add(record)
        db.flush()
    record.rubric_id = rubric.id
    record.thesis_file_id = main_file.id if main_file else record.thesis_file_id
    record.veto_political = bool(req.veto_political)
    record.veto_academic = bool(req.veto_academic)
    record.veto_reason = (req.veto_reason or "").strip() or None
    record.comment = req.comment.strip()
    record.total_score = None
    record.grade = None
    record.is_draft = True
    record.submitted_at = None
    assignment.status = AssignmentStatus.DRAFT.value
    db.add(record)
    db.add(assignment)
    _replace_scores(db, record, rows)
    db.commit()
    return {"assignment_status": AssignmentStatus.DRAFT.value, "saved": True}


def _rubric_items(db: Session, rubric_id: int) -> list[Any]:
    return list(
        db.scalars(
            select(ReviewRubricItem)
            .where(ReviewRubricItem.rubric_id == rubric_id)
            .order_by(ReviewRubricItem.sort_order, ReviewRubricItem.id)
        )
    )


def _finalize_round_if_ready(
    db: Session,
    thesis: Thesis,
    current_user: CurrentUser,
    round_no: int,
) -> None:
    if thesis.status != ThesisStatus.REVIEWING.value:
        return
    active = _active_round_assignments(db, thesis.id, round_no)
    target = int(thesis.current_round_target_experts or 0)
    if target <= 0 or not active:
        return
    submitted = [item for item in active if item.status == AssignmentStatus.SUBMITTED.value]
    not_submitted = [item for item in active if item.status != AssignmentStatus.SUBMITTED.value]
    if len(submitted) < target or not_submitted:
        return
    assignment_ids = [item.id for item in submitted]
    records = list(
        db.scalars(
            select(ReviewRecord).where(
                ReviewRecord.assignment_id.in_(assignment_ids),
                ReviewRecord.is_draft.is_(False),
            )
        )
    )
    if len(records) != len(submitted):
        return
    rubric_id = submitted[0].rubric_id
    rubric = db.get(ReviewRubric, rubric_id) if rubric_id else None
    if rubric is None:
        raise ConflictError("评审模板缺失，无法汇总", code=40901)
    veto_triggered = any(item.veto_political or item.veto_academic for item in records)
    if veto_triggered:
        raw_average = Decimal("0.00")
    else:
        raw_average = sum((Decimal(item.total_score or 0) for item in records), Decimal(0)) / Decimal(len(records))
    _passed, grade_code, _grade_label, rounded_average = evaluate_rubric_grade(
        raw_average,
        rubric,
        veto_triggered=veto_triggered,
    )
    thesis.avg_score = rounded_average
    thesis.final_grade = grade_code
    db.add(thesis)
    transition_thesis_status(
        db,
        thesis,
        ThesisStatus.REVIEWED_PENDING,
        current_user,
        reason="本轮专家评审全部提交，自动汇总",
    )
    notify_expert_leaders(
        db,
        "all_submitted",
        category="review_ready_for_feedback",
        title="本轮评审已全部提交",
        content=f"论文 {thesis.thesis_code} 第 {round_no} 轮评审已汇总，等待组长发布反馈。",
        thesis_id=thesis.id,
        round_no=round_no,
        commit=False,
    )


def submit_review(
    db: Session,
    current_user: CurrentUser,
    assignment_id: int,
    req: ReviewSubmitRequest,
) -> dict[str, Any]:
    assignment = _get_own_assignment(db, assignment_id, current_user)
    if assignment.status == AssignmentStatus.SUBMITTED.value:
        raise ConflictError("评审任务已提交，禁止重复提交", code=40901)
    thesis = db.get(Thesis, assignment.thesis_id)
    if thesis is None:
        raise NotFoundError("论文不存在")
    profile = _load_profile(db, current_user.id)
    if _same_school_violation(profile, thesis):
        raise _validation_error("提交前二次同校回避校验未通过")

    comment = req.comment.strip()
    if len(comment) < 20:
        raise _validation_error("评议意见不少于 20 个字")
    veto = bool(req.veto_political or req.veto_academic)
    veto_reason = (req.veto_reason or "").strip()
    if veto and not veto_reason:
        raise _validation_error("勾选一票否决时必须填写否决原因")
    forbidden_terms = [
        item.strip().lower()
        for item in ((profile.real_name if profile else ""), (profile.organization if profile else ""))
        if item and len(item.strip()) >= 2
    ]
    searchable = f"{comment}\n{veto_reason}".lower()
    if any(term in searchable for term in forbidden_terms):
        raise _validation_error("评议意见或否决原因不得包含专家本人实名或所属机构")

    rubric = db.get(ReviewRubric, assignment.rubric_id) if assignment.rubric_id else _find_rubric(db, thesis)
    if rubric is None:
        raise NotFoundError("评审模板不存在")
    items = _rubric_items(db, rubric.id)
    rubric.items = items
    rows = _validated_item_rows(rubric, req.item_scores, require_complete=not veto)
    main_file = _current_main_file(db, thesis.id)
    if main_file is None:
        raise _bad_request("当前论文缺少主文档，无法提交评审")

    record = db.scalar(select(ReviewRecord).where(ReviewRecord.assignment_id == assignment.id))
    if record is None:
        record = ReviewRecord(
            assignment_id=assignment.id,
            rubric_id=rubric.id,
            thesis_file_id=main_file.id,
        )
        db.add(record)
        db.flush()
    record.rubric_id = rubric.id
    record.thesis_file_id = main_file.id
    record.veto_political = bool(req.veto_political)
    record.veto_academic = bool(req.veto_academic)
    record.veto_reason = veto_reason or None
    record.comment = comment
    raw_total = sum((score for _item, score, _remark in rows), Decimal(0))
    is_passed, grade_code, grade_label, rounded_total = evaluate_rubric_grade(
        raw_total,
        rubric,
        veto_triggered=veto,
    )
    record.total_score = rounded_total
    record.grade = grade_code
    record.is_draft = False
    record.submitted_at = utcnow()
    assignment.status = AssignmentStatus.SUBMITTED.value
    db.add(record)
    db.add(assignment)
    _replace_scores(db, record, rows)
    db.flush()
    _finalize_round_if_ready(db, thesis, current_user, assignment.round_no)
    db.commit()
    return {
        "assignment_status": AssignmentStatus.SUBMITTED.value,
        "total_score": rounded_total,
        "grade": grade_code,
        "grade_label": grade_label,
        "is_passed": is_passed,
        "thesis_status": thesis.status,
    }


def _result_round_no(thesis: Thesis) -> int:
    if thesis.feedback_pushed:
        return max(1, thesis.feedback_version)
    return max(1, thesis.feedback_version + 1)


def list_leader_results(
    db: Session,
    *,
    status: str | None,
    review_type: str | None,
    discipline_category: str | None,
    assigned_by: int | None,
    title: str | None,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    stmt = select(Thesis).where(
        Thesis.is_deleted.is_(False),
        Thesis.status.in_([ThesisStatus.REVIEWING.value, *TERMINAL_REVIEW_STATUSES]),
    )
    if status:
        stmt = stmt.where(Thesis.status == status)
    if review_type:
        stmt = stmt.where(Thesis.review_type == review_type)
    if discipline_category:
        stmt = stmt.where(Thesis.discipline_category == discipline_category)
    if title:
        stmt = stmt.where(Thesis.title.contains(title.strip()))
    if assigned_by is not None:
        stmt = stmt.where(
            select(ReviewAssignment.id)
            .where(
                ReviewAssignment.thesis_id == Thesis.id,
                ReviewAssignment.assigned_by == assigned_by,
                ReviewAssignment.status != "cancelled",
            )
            .exists()
        )
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        db.scalars(stmt.order_by(Thesis.id.desc()).offset((page - 1) * page_size).limit(page_size))
    )
    items = [
        {
            "thesis_id": row.id,
            "thesis_code": row.thesis_code,
            "title": row.title,
            "major": row.major,
            "discipline_category": row.discipline_category,
            "status": row.status,
            "review_type": row.review_type,
            "round_no": _result_round_no(row),
            "avg_score": row.avg_score,
            "final_grade": row.final_grade,
            "feedback_pushed": bool(row.feedback_pushed),
        }
        for row in rows
    ]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def get_leader_result_detail(
    db: Session,
    thesis_id: int,
) -> dict[str, Any]:
    thesis = db.scalar(
        select(Thesis)
        .options(joinedload(Thesis.files))
        .where(Thesis.id == thesis_id, Thesis.is_deleted.is_(False))
    )
    if thesis is None:
        raise NotFoundError("论文不存在")
    round_no = _result_round_no(thesis)
    assignments = list(
        db.scalars(
            select(ReviewAssignment)
            .where(
                ReviewAssignment.thesis_id == thesis.id,
                ReviewAssignment.round_no == round_no,
                ReviewAssignment.status != "cancelled",
            )
            .order_by(ReviewAssignment.id)
        )
    )
    expert_ids = [item.expert_user_id for item in assignments]
    users = {
        item.id: item
        for item in db.scalars(
            select(SysUser)
            .options(joinedload(SysUser.expert_profile))
            .where(SysUser.id.in_(expert_ids))
        )
    } if expert_ids else {}
    records = {
        item.assignment_id: item
        for item in db.scalars(
            select(ReviewRecord)
            .options(selectinload(ReviewRecord.item_scores))
            .where(ReviewRecord.assignment_id.in_([a.id for a in assignments]))
        )
    } if assignments else {}
    expert_items = []
    for assignment in assignments:
        user = users.get(assignment.expert_user_id)
        profile = user.expert_profile if user else None
        record = records.get(assignment.id)
        expert_items.append(
            {
                "assignment_id": assignment.id,
                "expert_user_id": assignment.expert_user_id,
                "username": user.username if user else "",
                "real_name": (profile.real_name if profile else "") or (user.real_name if user else ""),
                "organization": profile.organization if profile else "",
                "phone_masked": mask_phone(decrypt_sensitive(user.phone_enc)) if user else None,
                "status": assignment.status,
                "due_at": assignment.due_at,
                "record": _record_payload(record),
            }
        )
    files = [
        {
            "file_id": item.id,
            "file_role": item.file_role,
            "original_name": item.original_name,
            "mime_type": item.mime_type,
            "file_size": item.file_size,
        }
        for item in sorted(thesis.files, key=lambda f: f.id)
        if item.is_current
    ]
    school = db.get(School, thesis.school_id)
    return {
        "thesis": {
            "thesis_id": thesis.id,
            "thesis_code": thesis.thesis_code,
            "title": thesis.title,
            "major": thesis.major,
            "discipline_category": thesis.discipline_category,
            "school_id": thesis.school_id,
            "school_name": school.school_name if school else "",
            "college_id": thesis.college_id,
            "status": thesis.status,
            "review_type": thesis.review_type,
            "round_no": round_no,
            "avg_score": thesis.avg_score,
            "final_grade": thesis.final_grade,
            "feedback_pushed": bool(thesis.feedback_pushed),
            "feedback_version": thesis.feedback_version,
            "current_round_target_experts": thesis.current_round_target_experts,
        },
        "experts": expert_items,
        "files": files,
    }


def get_leader_bundle_stream(db: Session, thesis_id: int) -> tuple[BinaryIO, str]:
    thesis = db.get(Thesis, thesis_id)
    if thesis is None:
        raise NotFoundError("论文不存在")
    files = _current_files(db, thesis.id)
    if not files:
        raise NotFoundError("当前论文没有可下载文件")
    entries = [ZipEntrySpec(object_key=item.object_key, arcname=item.original_name) for item in files]
    stream = get_storage().build_thesis_zip_stream(
        entries,
        blind_mode=False,
        thesis_code=thesis.thesis_code,
    )
    return stream, f"{thesis.thesis_code}-review.zip"


def _sanitize_text(text: str, terms: list[str]) -> str:
    result = text
    for term in sorted(terms, key=len, reverse=True):
        if term:
            result = re.sub(re.escape(term), "[已脱敏]", result, flags=re.IGNORECASE)
    return result


def push_leader_feedback(
    db: Session,
    current_user: CurrentUser,
    thesis_id: int,
    req: LeaderFeedbackRequest,
) -> dict[str, Any]:
    thesis = db.scalar(select(Thesis).where(Thesis.id == thesis_id).with_for_update())
    if thesis is None:
        raise NotFoundError("论文不存在")
    current_round = max(1, thesis.feedback_version + 1)
    if thesis.status != ThesisStatus.REVIEWED_PENDING.value or thesis.feedback_pushed:
        raise ConflictError("当前论文不在待反馈状态或已发布反馈", code=40901)
    if req.expected_round_no != current_round:
        raise ConflictError("反馈轮次已变化，请刷新后重试", code=40901)

    active = _active_round_assignments(db, thesis.id, current_round)
    expert_ids = [item.expert_user_id for item in active if item.status == AssignmentStatus.SUBMITTED.value]
    users = {
        item.id: item
        for item in db.scalars(
            select(SysUser)
            .options(joinedload(SysUser.expert_profile))
            .where(SysUser.id.in_(expert_ids))
        )
    } if expert_ids else {}
    records = {
        item.assignment_id: item
        for item in db.scalars(
            select(ReviewRecord).where(
                ReviewRecord.assignment_id.in_([item.id for item in active]),
                ReviewRecord.is_draft.is_(False),
            )
        )
    } if active else {}

    terms: list[str] = []
    for assignment in active:
        user = users.get(assignment.expert_user_id)
        profile = user.expert_profile if user else None
        for value in (
            profile.real_name if profile else "",
            profile.organization if profile else "",
            user.real_name if user else "",
        ):
            cleaned = value.strip()
            if len(cleaned) >= 2 and cleaned.lower() not in {term.lower() for term in terms}:
                terms.append(cleaned)
    lowered_summary = req.summary_comment.lower()
    if any(term.lower() in lowered_summary for term in terms):
        raise _validation_error("总结反馈不得包含当轮专家实名或所属机构")

    if req.sanitized_expert_opinions is not None:
        opinions = [item.model_dump() for item in req.sanitized_expert_opinions]
    else:
        opinions = []
        for index, assignment in enumerate(active, start=1):
            record = records.get(assignment.id)
            if record is None:
                continue
            opinions.append(
                {
                    "expert_alias": f"专家{index}",
                    "comment": _sanitize_text(record.comment, terms),
                    "veto_reason": _sanitize_text(record.veto_reason, terms) if record.veto_reason else None,
                }
            )

    target_status = (
        ThesisStatus.PASSED
        if thesis.final_grade in {ReviewGrade.A.value, ReviewGrade.B.value, ReviewGrade.C.value}
        else ThesisStatus.FAILED
    )
    now = utcnow()
    feedback = SchoolFeedback(
        thesis_id=thesis.id,
        leader_user_id=current_user.id,
        round_no=current_round,
        summary_comment=req.summary_comment.strip(),
        avg_score_snapshot=thesis.avg_score,
        grade_snapshot=thesis.final_grade,
        status_snapshot=target_status.value,
        expert_opinions_snapshot_json=json.dumps(opinions, ensure_ascii=False),
        pushed_at=now,
    )
    db.add(feedback)
    db.flush()
    transition_thesis_status(
        db,
        thesis,
        target_status,
        current_user,
        reason="专家组组长发布反馈",
    )
    thesis.feedback_version = current_round
    thesis.feedback_pushed = True
    db.add(thesis)

    recipients = list(
        db.scalars(
            select(SysUser).where(
                SysUser.status == 1,
                or_(
                    and_(
                        SysUser.role == UserRole.ACADEMIC_AFFAIRS.value,
                        SysUser.school_id == thesis.school_id,
                    ),
                    and_(
                        SysUser.role == UserRole.COLLEGE.value,
                        SysUser.school_id == thesis.school_id,
                        SysUser.college_id == thesis.college_id,
                    ),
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
            content=f"论文 {thesis.thesis_code} 的评审反馈已发布，请登录查看并按要求办理。",
            related_thesis_id=thesis.id,
            metadata={
                "round_no": current_round,
                "thesis_status": target_status.value,
                "feedback_pushed": True,
            },
            commit=False,
        )
    db.commit()
    return {
        "feedback_id": feedback.id,
        "round_no": current_round,
        "thesis_status": target_status.value,
        "feedback_pushed": True,
    }
