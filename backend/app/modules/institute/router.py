"""评估院端 REST API 路由（/api/v1/institute/*，全部要求 institute_admin 角色）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, require_roles
from app.core.enums import UserRole
from app.db.session import get_db
from app.modules.institute.schemas import (
    AccountCreateRequest,
    AccountUpdateRequest,
    EmptyBody,
    RecheckDecideRequest,
    RubricCreateRequest,
    RubricUpdateRequest,
    SamplingBatchGenerateRequest,
    SamplingBatchVoidRequest,
    SamplingRuleUpdateRequest,
)
from app.modules.institute.service import (
    close_sampling_batch,
    create_account,
    create_rubric,
    decide_recheck,
    force_logout_account,
    generate_sampling_batch,
    get_dashboard_overview,
    get_sampling_rule,
    list_accounts,
    list_batch_items,
    list_rechecks,
    list_rubrics,
    list_sampling_batches,
    reset_account_password,
    update_account,
    update_rubric,
    update_sampling_rule,
    void_sampling_batch,
)
from app.schemas.common import ok

router = APIRouter(prefix="/institute", tags=["institute"])

require_institute_admin = require_roles(UserRole.INSTITUTE_ADMIN)


# ---------------- 账号与权限中心 ----------------


@router.get("/accounts")
def get_accounts(
    role: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
    status: int | None = Query(default=None, ge=0, le=1),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: CurrentUser = Depends(require_institute_admin),
    db: Session = Depends(get_db),
) -> dict:
    return ok(
        list_accounts(
            db,
            role=role,
            keyword=keyword,
            status=status,
            page=page,
            page_size=page_size,
        )
    )


@router.post("/accounts")
def post_account(
    req: AccountCreateRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_institute_admin),
    db: Session = Depends(get_db),
) -> dict:
    return ok(create_account(db, current_user, req, request))


@router.put("/accounts/{user_id}")
def put_account(
    user_id: int,
    req: AccountUpdateRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_institute_admin),
    db: Session = Depends(get_db),
) -> dict:
    return ok(update_account(db, current_user, user_id, req, request))


@router.post("/accounts/{user_id}/reset-password")
def post_reset_account_password(
    user_id: int,
    request: Request,
    payload: EmptyBody | None = None,
    current_user: CurrentUser = Depends(require_institute_admin),
    db: Session = Depends(get_db),
) -> dict:
    _ = payload
    return ok(reset_account_password(db, current_user, user_id, request))


@router.post("/accounts/{user_id}/force-logout")
def post_force_logout_account(
    user_id: int,
    request: Request,
    payload: EmptyBody | None = None,
    current_user: CurrentUser = Depends(require_institute_admin),
    db: Session = Depends(get_db),
) -> dict:
    _ = payload
    return ok(force_logout_account(db, current_user, user_id, request))


# ---------------- 评审指标模板 ----------------


@router.get("/rubrics")
def get_rubrics(
    discipline_category: str | None = Query(default=None),
    status: int | None = Query(default=None, ge=0, le=1),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: CurrentUser = Depends(require_institute_admin),
    db: Session = Depends(get_db),
) -> dict:
    return ok(
        list_rubrics(
            db,
            discipline_category=discipline_category,
            status=status,
            page=page,
            page_size=page_size,
        )
    )


@router.post("/rubrics")
def post_rubric(
    req: RubricCreateRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_institute_admin),
    db: Session = Depends(get_db),
) -> dict:
    return ok(create_rubric(db, current_user, req, request))


@router.put("/rubrics/{rubric_id}")
def put_rubric(
    rubric_id: int,
    req: RubricUpdateRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_institute_admin),
    db: Session = Depends(get_db),
) -> dict:
    return ok(update_rubric(db, current_user, rubric_id, req, request))


# ---------------- 抽检规则与批次 ----------------


@router.get("/sampling-rule")
def get_sampling_rule_endpoint(
    current_user: CurrentUser = Depends(require_institute_admin),
    db: Session = Depends(get_db),
) -> dict:
    return ok(get_sampling_rule(db))


@router.put("/sampling-rule")
def put_sampling_rule(
    req: SamplingRuleUpdateRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_institute_admin),
    db: Session = Depends(get_db),
) -> dict:
    return ok(update_sampling_rule(db, current_user, req, request))


@router.post("/sampling-batches/generate")
def post_generate_sampling_batch(
    req: SamplingBatchGenerateRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_institute_admin),
    db: Session = Depends(get_db),
) -> dict:
    return ok(generate_sampling_batch(db, current_user, req, request))


@router.get("/sampling-batches")
def get_sampling_batches(
    graduation_year: int | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: CurrentUser = Depends(require_institute_admin),
    db: Session = Depends(get_db),
) -> dict:
    return ok(
        list_sampling_batches(
            db,
            graduation_year=graduation_year,
            status=status,
            page=page,
            page_size=page_size,
        )
    )


@router.get("/sampling-batches/{batch_id}/items")
def get_sampling_batch_items(
    batch_id: int,
    outcome: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: CurrentUser = Depends(require_institute_admin),
    db: Session = Depends(get_db),
) -> dict:
    return ok(
        list_batch_items(
            db,
            batch_id,
            outcome=outcome,
            page=page,
            page_size=page_size,
        )
    )


@router.post("/sampling-batches/{batch_id}/void")
def post_void_sampling_batch(
    batch_id: int,
    req: SamplingBatchVoidRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_institute_admin),
    db: Session = Depends(get_db),
) -> dict:
    return ok(void_sampling_batch(db, current_user, batch_id, req.reason, request))


@router.post("/sampling-batches/{batch_id}/close")
def post_close_sampling_batch(
    batch_id: int,
    request: Request,
    payload: EmptyBody | None = None,
    current_user: CurrentUser = Depends(require_institute_admin),
    db: Session = Depends(get_db),
) -> dict:
    _ = payload
    return ok(close_sampling_batch(db, current_user, batch_id, request))


# ---------------- 复审审批 ----------------


@router.get("/rechecks")
def get_rechecks(
    status: str | None = Query(default=None),
    school_id: int | None = Query(default=None),
    keyword: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: CurrentUser = Depends(require_institute_admin),
    db: Session = Depends(get_db),
) -> dict:
    return ok(
        list_rechecks(
            db,
            status=status,
            school_id=school_id,
            keyword=keyword,
            page=page,
            page_size=page_size,
        )
    )


@router.post("/rechecks/{recheck_id}/decide")
def post_decide_recheck(
    recheck_id: int,
    req: RecheckDecideRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_institute_admin),
    db: Session = Depends(get_db),
) -> dict:
    return ok(decide_recheck(db, current_user, recheck_id, req, request))


# ---------------- 系统使用数据大屏 ----------------


@router.get("/dashboard/overview")
def get_dashboard_overview_endpoint(
    graduation_year: int | None = Query(default=None),
    year: int | None = Query(default=None),
    current_user: CurrentUser = Depends(require_institute_admin),
    db: Session = Depends(get_db),
) -> dict:
    return ok(
        get_dashboard_overview(db, graduation_year=graduation_year, year=year)
    )
