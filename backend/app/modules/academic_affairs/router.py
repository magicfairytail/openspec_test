"""学校教务处端 REST 路由（统一 /api/v1/academic-affairs 前缀）。"""
# ruff: noqa: B008 -- FastAPI dependency declarations use Depends/Query defaults by design.

from __future__ import annotations

from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, require_roles
from app.core.enums import ThesisStatus, UserRole
from app.db.session import get_db
from app.modules.academic_affairs import schemas, service
from app.schemas.common import ok

router = APIRouter(prefix="/academic-affairs", tags=["academic-affairs"])

_profile_user = require_roles(UserRole.ACADEMIC_AFFAIRS, allow_first_login=True)
_business_user = require_roles(UserRole.ACADEMIC_AFFAIRS)


def _dump(model: Any, data: Any) -> dict[str, Any]:
    return model.model_validate(data).model_dump(mode="json")


def _page_dump(model: Any, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "items": [_dump(model, item) for item in data["items"]],
        "total": data["total"],
        "page": data["page"],
        "page_size": data["page_size"],
    }


def _content_disposition(disposition: str, filename: str) -> str:
    return f"{disposition}; filename*=UTF-8''{quote(filename, safe='')}"


# ---------------------------------------------------------------------------
# 学校档案
# ---------------------------------------------------------------------------


@router.get("/school-profile")
def get_school_profile(
    current_user: CurrentUser = Depends(_profile_user), db: Session = Depends(get_db)
) -> dict[str, Any]:
    return ok(
        _dump(schemas.SchoolProfileOut, service.get_school_profile(db, current_user))
    )


@router.put("/school-profile")
def put_school_profile(
    payload: schemas.SchoolProfileUpdate,
    request: Request,
    current_user: CurrentUser = Depends(_profile_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return ok(
        _dump(
            schemas.SchoolProfileOut,
            service.update_school_profile(db, current_user, payload, request),
        )
    )


# ---------------------------------------------------------------------------
# 学院与学院账号
# ---------------------------------------------------------------------------


@router.get("/colleges")
def get_colleges(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    keyword: str | None = Query(None),
    status: int | None = Query(None, ge=0, le=1),
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    data = service.list_colleges(db, current_user, page, page_size, keyword, status)
    return ok(_page_dump(schemas.CollegeItem, data))


@router.post("/colleges")
def post_college(
    payload: schemas.CollegeCreate,
    request: Request,
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return ok(
        _dump(
            schemas.CollegeItem,
            service.create_college(db, current_user, payload, request),
        )
    )


@router.put("/colleges/{college_id}")
def put_college(
    college_id: int,
    payload: schemas.CollegeUpdate,
    request: Request,
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return ok(
        _dump(
            schemas.CollegeItem,
            service.update_college(db, current_user, college_id, payload, request),
        )
    )


@router.get("/college-accounts")
def get_college_accounts(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    college_id: int | None = Query(None, gt=0),
    status: int | None = Query(None, ge=0, le=1),
    keyword: str | None = Query(None),
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    data = service.list_college_accounts(
        db, current_user, page, page_size, college_id, status, keyword
    )
    return ok(_page_dump(schemas.CollegeAccountItem, data))


@router.post("/college-accounts")
def post_college_account(
    payload: schemas.CollegeAccountCreate,
    request: Request,
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return ok(
        _dump(
            schemas.CollegeAccountCreated,
            service.create_college_account(db, current_user, payload, request),
        )
    )


@router.put("/college-accounts/{user_id}")
def put_college_account(
    user_id: int,
    payload: schemas.CollegeAccountUpdate,
    request: Request,
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return ok(
        _dump(
            schemas.CollegeAccountItem,
            service.update_college_account(db, current_user, user_id, payload, request),
        )
    )


@router.post("/college-accounts/{user_id}/reset-password")
def post_reset_college_password(
    user_id: int,
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return ok(service.reset_college_account_password(db, current_user, user_id))


@router.post("/college-accounts/{user_id}/force-logout")
def post_force_logout_college_account(
    user_id: int,
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return ok(service.force_logout_college_account(db, current_user, user_id))


# ---------------------------------------------------------------------------
# 校审队列、文件与审核流转
# ---------------------------------------------------------------------------


@router.get("/theses/audit-queue")
def get_audit_queue(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    graduation_year: int | None = Query(None),
    college_id: int | None = Query(None, gt=0),
    discipline_category: str | None = Query(None),
    keyword: str | None = Query(None),
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    data = service.list_audit_queue(
        db,
        current_user,
        page,
        page_size,
        graduation_year,
        college_id,
        discipline_category,
        keyword,
    )
    return ok(_page_dump(schemas.ThesisAuditItem, data))


@router.post("/theses/batch-approve")
def post_batch_approve(
    payload: schemas.BatchApproveRequest,
    request: Request,
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return ok(
        _dump(
            schemas.BatchApproveResponse,
            service.batch_approve(db, current_user, payload, request),
        )
    )


@router.get("/theses/{thesis_id}/preview-pdf")
def get_preview_pdf(
    thesis_id: int,
    file_role: str = Query("main_thesis"),
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    stream, filename = service.preview_pdf(db, current_user, thesis_id, file_role)
    return StreamingResponse(
        stream,
        media_type="application/pdf",
        headers={"Content-Disposition": _content_disposition("inline", filename)},
    )


@router.get("/theses/{thesis_id}/download-bundle")
def get_download_bundle(
    thesis_id: int,
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    stream, filename = service.download_bundle(db, current_user, thesis_id)
    return StreamingResponse(
        stream,
        media_type="application/zip",
        headers={"Content-Disposition": _content_disposition("attachment", filename)},
    )


@router.post("/theses/{thesis_id}/return")
def post_return_thesis(
    thesis_id: int,
    payload: schemas.ReasonRequest,
    request: Request,
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return ok(
        _dump(
            schemas.ThesisStatusResponse,
            service.return_thesis(db, current_user, thesis_id, payload, request),
        )
    )


# ---------------------------------------------------------------------------
# 结果、导出、复审与整改
# ---------------------------------------------------------------------------


@router.get("/results/summary")
def get_results_summary(
    graduation_year: int | None = Query(None),
    college_id: int | None = Query(None, gt=0),
    discipline_category: str | None = Query(None),
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    data = service.results_summary(
        db, current_user, graduation_year, college_id, discipline_category
    )
    return ok(_dump(schemas.ResultSummary, data))


@router.get("/results")
def get_results(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    graduation_year: int | None = Query(None),
    college_id: int | None = Query(None, gt=0),
    discipline_category: str | None = Query(None),
    status: ThesisStatus | None = Query(None),
    keyword: str | None = Query(None),
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    data = service.list_results(
        db,
        current_user,
        page,
        page_size,
        graduation_year,
        college_id,
        discipline_category,
        status,
        keyword,
    )
    return ok(_page_dump(schemas.SchoolThesisResultItem, data))


@router.get("/results/{thesis_id}/export-pdf")
def get_export_result_pdf(
    thesis_id: int,
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    content, filename = service.export_result_pdf(db, current_user, thesis_id)
    return StreamingResponse(
        iter([content]),
        media_type="application/pdf",
        headers={"Content-Disposition": _content_disposition("attachment", filename)},
    )


@router.get("/results/{thesis_id}")
def get_result_detail(
    thesis_id: int,
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return ok(
        _dump(
            schemas.SchoolThesisResultDetail,
            service.get_result_detail(db, current_user, thesis_id),
        )
    )


@router.post("/theses/{thesis_id}/recheck")
def post_recheck(
    thesis_id: int,
    payload: schemas.ReasonRequest,
    request: Request,
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return ok(
        _dump(
            schemas.RecheckCreateResponse,
            service.apply_recheck(db, current_user, thesis_id, payload, request),
        )
    )


@router.post("/theses/{thesis_id}/rectify")
def post_rectify(
    thesis_id: int,
    payload: schemas.RectifyRequest,
    request: Request,
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return ok(
        _dump(
            schemas.RectificationCreateResponse,
            service.issue_rectification(db, current_user, thesis_id, payload, request),
        )
    )


@router.get("/rectifications")
def get_rectifications(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: Literal["pending", "submitted", "closed"] | None = Query(None),
    college_id: int | None = Query(None, gt=0),
    graduation_year: int | None = Query(None),
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    data = service.list_rectifications(
        db, current_user, page, page_size, status, college_id, graduation_year
    )
    return ok(_page_dump(schemas.RectificationItem, data))


@router.post("/rectifications/{rectification_id}/verify")
def post_verify_rectification(
    rectification_id: int,
    payload: schemas.VerifyRequest,
    request: Request,
    current_user: CurrentUser = Depends(_business_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return ok(
        _dump(
            schemas.VerifyResponse,
            service.verify_rectification(
                db, current_user, rectification_id, payload, request
            ),
        )
    )
