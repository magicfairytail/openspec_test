"""认证模块 REST API 路由（/api/v1/auth/*）。"""

from dataclasses import asdict

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_current_user
from app.core.security import evaluate_password_strength
from app.db.session import get_db
from app.modules.auth.schemas import (
    ChangePasswordRequest,
    ForgotPasswordResetRequest,
    ForgotPasswordSendCodeRequest,
    LoginRequest,
    PasswordStrengthRequest,
    RefreshTokenRequest,
)
from app.modules.auth.service import (
    authenticate_user,
    change_user_password,
    refresh_access_token,
    reset_forgot_password,
    send_forgot_password_code,
)
from app.schemas.common import ok

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login")
def login(req: LoginRequest, request: Request, db: Session = Depends(get_db)) -> dict:
    client_ip = request.client.host if request.client else None
    return ok(authenticate_user(db, req, ip_address=client_ip))


@router.post("/refresh")
def refresh(req: RefreshTokenRequest, db: Session = Depends(get_db)) -> dict:
    return ok(refresh_access_token(db, req.refresh_token))


@router.post("/logout")
def logout(_current_user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok({"logged_out": True})


@router.get("/me")
def me(current_user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(asdict(current_user))


@router.post("/change-password")
def change_password(
    req: ChangePasswordRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return ok(change_user_password(db, current_user, req))


@router.post("/password/strength")
def check_password_strength(req: PasswordStrengthRequest) -> dict:
    result = evaluate_password_strength(req.password)
    return ok({"level": result.level, "passed": result.passed, "hints": result.hints})


@router.post("/forgot-password/send-code")
def forgot_password_send_code(req: ForgotPasswordSendCodeRequest, db: Session = Depends(get_db)) -> dict:
    return ok(send_forgot_password_code(db, req))


@router.post("/forgot-password/reset")
def forgot_password_reset(req: ForgotPasswordResetRequest, db: Session = Depends(get_db)) -> dict:
    return ok(reset_forgot_password(db, req))
