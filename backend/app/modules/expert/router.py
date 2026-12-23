# ruff: noqa: B008
"""专家与专家组组长端 REST API。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, require_roles
from app.core.enums import UserRole
from app.db.session import get_db
from app.modules.expert import service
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
from app.schemas.common import ok

router = APIRouter(prefix="/expert", tags=["expert"])

ProfileUser = Annotated[
    CurrentUser,
    Depends(require_roles(UserRole.EXPERT, UserRole.EXPERT_LEADER, allow_first_login=True)),
]
ExpertUser = Annotated[CurrentUser, Depends(require_roles(UserRole.EXPERT))]
LeaderUser = Annotated[CurrentUser, Depends(require_roles(UserRole.EXPERT_LEADER))]


@router.get("/profile")
def get_profile(
    current_user: ProfileUser,
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.get_profile(db, current_user))


@router.post("/onboarding")
def complete_onboarding(
    req: ExpertOnboardingRequest,
    current_user: ProfileUser,
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.complete_onboarding(db, current_user, req))


@router.put("/profile")
def update_profile(
    req: ExpertProfileUpdateRequest,
    current_user: ProfileUser,
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.update_profile(db, current_user, req))


@router.post("/profile/send-bind-code")
def send_bind_code(
    req: SendBindCodeRequest,
    current_user: ProfileUser,
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.send_bind_code(db, current_user, req))


@router.post("/profile/bind-contact")
def bind_contact(
    req: BindContactRequest,
    current_user: ProfileUser,
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.bind_contact(db, current_user, req))


@router.get("/assignments")
def list_my_assignments(
    current_user: ExpertUser,
    db: Session = Depends(get_db),
    title: str | None = Query(default=None),
    major: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    return ok(
        service.list_my_assignments(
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
    current_user: ExpertUser,
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.get_assignment_detail(db, current_user, assignment_id))


@router.get("/assignments/{assignment_id}/preview-pdf")
def preview_assignment_pdf(
    assignment_id: int,
    current_user: ExpertUser,
    db: Session = Depends(get_db),
) -> StreamingResponse:
    stream, filename = service.get_assignment_pdf_stream(db, current_user, assignment_id)
    return StreamingResponse(
        stream,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


@router.get("/assignments/{assignment_id}/download-bundle")
def download_assignment_bundle(
    assignment_id: int,
    current_user: ExpertUser,
    db: Session = Depends(get_db),
) -> StreamingResponse:
    stream, filename = service.get_assignment_bundle_stream(db, current_user, assignment_id)
    return StreamingResponse(
        stream,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/assignments/{assignment_id}/save-draft")
def save_review_draft(
    assignment_id: int,
    req: ReviewDraftRequest,
    current_user: ExpertUser,
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.save_review_draft(db, current_user, assignment_id, req))


@router.post("/assignments/{assignment_id}/submit")
def submit_review(
    assignment_id: int,
    req: ReviewSubmitRequest,
    current_user: ExpertUser,
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.submit_review(db, current_user, assignment_id, req))


@router.get("/leader/dispatch-pool")
def list_dispatch_pool(
    _current_user: LeaderUser,
    db: Session = Depends(get_db),
    title: str | None = Query(default=None),
    major: str | None = Query(default=None),
    discipline_category: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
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
def list_available_experts(
    _current_user: LeaderUser,
    db: Session = Depends(get_db),
    thesis_id: int = Query(gt=0),
    major: str | None = Query(default=None),
    cross_major: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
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
def dispatch_thesis(
    req: DispatchRequest,
    current_user: LeaderUser,
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.dispatch_thesis(db, current_user, req))


@router.post("/leader/theses/{thesis_id}/supplement-dispatch")
def supplement_dispatch(
    thesis_id: int,
    req: SupplementDispatchRequest,
    current_user: LeaderUser,
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.supplement_dispatch(db, current_user, thesis_id, req))


@router.post("/leader/assignments/{assignment_id}/urge")
def urge_assignment(
    assignment_id: int,
    current_user: LeaderUser,
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.urge_assignment(db, current_user, assignment_id))


@router.post("/leader/assignments/{assignment_id}/reassign")
def reassign_assignment(
    assignment_id: int,
    req: ReassignRequest,
    current_user: LeaderUser,
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.reassign_assignment(db, current_user, assignment_id, req))


@router.get("/leader/results")
def list_leader_results(
    _current_user: LeaderUser,
    db: Session = Depends(get_db),
    status: str | None = Query(default=None),
    review_type: str | None = Query(default=None),
    discipline_category: str | None = Query(default=None),
    assigned_by: int | None = Query(default=None, gt=0),
    title: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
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
    _current_user: LeaderUser,
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.get_leader_result_detail(db, thesis_id))


@router.get("/leader/results/{thesis_id}/download-bundle")
def download_leader_bundle(
    thesis_id: int,
    _current_user: LeaderUser,
    db: Session = Depends(get_db),
) -> StreamingResponse:
    stream, filename = service.get_leader_bundle_stream(db, thesis_id)
    return StreamingResponse(
        stream,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/leader/results/{thesis_id}/feedback")
def push_leader_feedback(
    thesis_id: int,
    req: LeaderFeedbackRequest,
    current_user: LeaderUser,
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.push_leader_feedback(db, current_user, thesis_id, req))
