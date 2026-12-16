"""认证模块请求/响应契约 Schema。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.core.enums import UserRole


class LoginRequest(BaseModel):
    account: str = Field(..., min_length=1, max_length=128, description="手机号/邮箱/昵称")
    password: str = Field(..., min_length=1, max_length=128)
    remember_me: bool = False


class RefreshTokenRequest(BaseModel):
    refresh_token: str = Field(..., min_length=1)


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=1, max_length=128)
    confirm_password: str = Field(..., min_length=1, max_length=128)


class PasswordStrengthRequest(BaseModel):
    password: str = Field(..., max_length=128)


class ForgotPasswordSendCodeRequest(BaseModel):
    channel: Literal["sms", "email"]
    target: str = Field(..., min_length=3, max_length=128)


class ForgotPasswordResetRequest(BaseModel):
    channel: Literal["sms", "email"]
    target: str = Field(..., min_length=3, max_length=128)
    code: str = Field(..., min_length=4, max_length=16)
    new_password: str = Field(..., min_length=1, max_length=128)
    confirm_password: str = Field(..., min_length=1, max_length=128)


class UserContextResponse(BaseModel):
    id: int
    username: str
    real_name: str
    role: UserRole
    school_id: int | None
    school_name: str | None
    college_id: int | None
    college_name: str | None
    phone_masked: str | None
    email: str | None
    is_first_login: bool
    onboarding_required_type: Literal["school_profile", "expert_profile_and_password"] | None
