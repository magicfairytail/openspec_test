"""专家与专家组组长端 REST API（/api/v1/expert/*）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, require_roles
from app.core.enums import UserRole
from app.db.session import get_db
from app.modules.expert import service
from app.modules.expert.schemas import (
    BindContactRequest,
    DispatchRequest,
    ExpertProfileRequest,
    FeedbackRequest,
    ReassignRequest,
    ReviewDraftRequest,
    SendBindCodeRequest,
    SupplementDispatchRequest,
    UrgeRequest,
)
from app.schemas.common import ok

router = APIRouter(prefix="/expert", tags=["expert"])

require_profile_any = require_roles(
    UserRole.EXPERT, UserRole.EXPERT_LEADER, allow_first_login=True
)
require_profile_initialized = require_roles(UserRole.EXPERT, UserRole.EXPERT_LEADER)
require_expert = require_roles(UserRole.EXPERT)
require_leader = require_roles(UserRole.EXPERT_LEADER)


# ---------------- 档案与联系方式 ----------------


@router.get("/profile")
def get_profile_endpoint(
    current_user: CurrentUser = Depends(require_profile_any),
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.get_profile(db, current_user))


@router.post("/onboarding")
def post_onboarding(
    req: ExpertProfileRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_profile_any),
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.complete_onboarding(db, current_user, req, request))


@router.put("/profile")
def put_profile(
    req: ExpertProfileRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_profile_initialized),
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.update_profile(db, current_user, req, request))


@router.post("/profile/send-bind-code")
def post_send_bind_code(
    req: SendBindCodeRequest,
    current_user: CurrentUser = Depends(require_profile_initialized),
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.send_bind_code(db, current_user, req))


@router.post("/profile/bind-contact")
def post_bind_contact(
    req: BindContactRequest,
    current_user: CurrentUser = Depends(require_profile_initialized),
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.bind_contact(db, current_user, req))


# ---------------- 普通专家双盲评审工作台 ----------------


@router.get("/assignments")
def get_assignments(
    title: str | None = Query(default=None),
    major: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: CurrentUser = Depends(require_expert),
    db: Session = Depends(get_db),
) -> dict:
    return ok(
        service.list_assignments(
            db,
            current_user,
            title=title,
            major=major,
            status=status,
            page=page,
            page_size=page_size,
        )
    )


@router.get("/assignments/{assignment_id}")
def get_assignment_detail(
    assignment_id: int,
    current_user: CurrentUser = Depends(require_expert),
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.get_assignment_detail(db, current_user, assignment_id))


@router.get("/assignments/{assignment_id}/preview-pdf")
def get_assignment_preview_pdf(
    assignment_id: int,
    current_user: CurrentUser = Depends(require_expert),
    db: Session = Depends(get_db),
) -> Response:
    return service.preview_assignment_pdf(db, current_user, assignment_id)


@router.get("/assignments/{assignment_id}/download-bundle")
def get_assignment_bundle(
    assignment_id: int,
    current_user: CurrentUser = Depends(require_expert),
    db: Session = Depends(get_db),
) -> Response:
    return service.download_assignment_bundle(db, current_user, assignment_id)


@router.post("/assignments/{assignment_id}/save-draft")
def post_save_draft(
    assignment_id: int,
    req: ReviewDraftRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_expert),
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.save_draft(db, current_user, assignment_id, req, request))


@router.post("/assignments/{assignment_id}/submit")
def post_submit_review(
    assignment_id: int,
    req: ReviewDraftRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_expert),
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.submit_review(db, current_user, assignment_id, req, request))


# ---------------- 专家组组长协同派发 ----------------


@router.get("/leader/dispatch-pool")
def get_dispatch_pool(
    title: str | None = Query(default=None),
    major: str | None = Query(default=None),
    discipline_category: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _current_user: CurrentUser = Depends(require_leader),
    db: Session = Depends(get_db),
) -> dict:
    return ok(
        service.list_dispatch_pool(
            db,
            title=title,
            major=major,
            discipline_category=discipline_category,
            page=page,
            page_size=page_size,
        )
    )


@router.get("/leader/available-experts")
def get_available_experts(
    thesis_id: int = Query(..., ge=1),
    major: str | None = Query(default=None),
    cross_major: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _current_user: CurrentUser = Depends(require_leader),
    db: Session = Depends(get_db),
) -> dict:
    return ok(
        service.list_available_experts(
            db,
            thesis_id=thesis_id,
            major=major,
            cross_major=cross_major,
            page=page,
            page_size=page_size,
        )
    )


@router.post("/leader/dispatch")
def post_dispatch(
    req: DispatchRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_leader),
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.dispatch_thesis(db, current_user, req, request))


@router.post("/leader/theses/{thesis_id}/supplement-dispatch")
def post_supplement_dispatch(
    thesis_id: int,
    req: SupplementDispatchRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_leader),
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.supplement_dispatch(db, current_user, thesis_id, req, request))


@router.post("/leader/assignments/{assignment_id}/urge")
def post_urge_assignment(
    assignment_id: int,
    request: Request,
    payload: UrgeRequest | None = None,
    current_user: CurrentUser = Depends(require_leader),
    db: Session = Depends(get_db),
) -> dict:
    _ = payload
    return ok(service.urge_assignment(db, current_user, assignment_id, request))


@router.post("/leader/assignments/{assignment_id}/reassign")
def post_reassign_assignment(
    assignment_id: int,
    req: ReassignRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_leader),
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.reassign_assignment(db, current_user, assignment_id, req, request))


# ---------------- 组长结果、下载与反馈 ----------------


@router.get("/leader/results")
def get_leader_results(
    status: str | None = Query(default=None),
    review_type: str | None = Query(default=None),
    discipline_category: str | None = Query(default=None),
    assigned_by: int | None = Query(default=None, ge=1),
    title: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _current_user: CurrentUser = Depends(require_leader),
    db: Session = Depends(get_db),
) -> dict:
    return ok(
        service.list_leader_results(
            db,
            status=status,
            review_type=review_type,
            discipline_category=discipline_category,
            assigned_by=assigned_by,
            title=title,
            page=page,
            page_size=page_size,
        )
    )


@router.get("/leader/results/{thesis_id}")
def get_leader_result_detail(
    thesis_id: int,
    current_user: CurrentUser = Depends(require_leader),
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.get_leader_result_detail(db, current_user, thesis_id))


@router.get("/leader/results/{thesis_id}/download-bundle")
def get_leader_result_bundle(
    thesis_id: int,
    current_user: CurrentUser = Depends(require_leader),
    db: Session = Depends(get_db),
) -> Response:
    return service.download_leader_bundle(db, current_user, thesis_id)


@router.post("/leader/results/{thesis_id}/feedback")
def post_leader_feedback(
    thesis_id: int,
    req: FeedbackRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_leader),
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.publish_feedback(db, current_user, thesis_id, req, request))
