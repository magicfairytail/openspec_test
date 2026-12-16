"""全局业务错误码与 FastAPI 统一异常处理器。"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

logger = logging.getLogger(__name__)


class AppError(Exception):
    """系统受控业务异常基类。"""

    def __init__(
        self,
        message: str,
        *,
        http_status: int = 400,
        code: int = 40000,
        data: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.http_status = http_status
        self.code = code
        self.data = data


class BadRequestError(AppError):
    def __init__(self, message: str = "请求参数不合法", code: int = 40000, data: Any = None) -> None:
        super().__init__(message, http_status=400, code=code, data=data)


class UnauthorizedError(AppError):
    def __init__(self, message: str = "未认证或登录凭证已失效", code: int = 40100, data: Any = None) -> None:
        super().__init__(message, http_status=401, code=code, data=data)


class ForbiddenError(AppError):
    def __init__(self, message: str = "无权访问该资源", code: int = 40300, data: Any = None) -> None:
        super().__init__(message, http_status=403, code=code, data=data)


class OnboardingRequiredError(AppError):
    def __init__(self, message: str = "请先完成首次登录信息初始化", data: Any = None) -> None:
        super().__init__(message, http_status=403, code=40301, data=data)


class NotFoundError(AppError):
    def __init__(self, message: str = "目标资源不存在", code: int = 40400, data: Any = None) -> None:
        super().__init__(message, http_status=404, code=code, data=data)


class ConflictError(AppError):
    def __init__(self, message: str = "业务状态冲突", code: int = 40900, data: Any = None) -> None:
        super().__init__(message, http_status=409, code=code, data=data)


class ServiceUnavailableError(AppError):
    def __init__(self, message: str = "依赖服务暂不可用", code: int = 50300, data: Any = None) -> None:
        super().__init__(message, http_status=503, code=code, data=data)


def _envelope(code: int, message: str, data: Any = None) -> dict[str, Any]:
    return {"code": code, "message": message, "data": data}


def register_exception_handlers(app: FastAPI) -> None:
    """向 FastAPI 实例注册全局统一信封异常处理器，确保不暴露原始堆栈。"""

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.http_status,
            content=_envelope(exc.code, exc.message, exc.data),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {
                "loc": [str(part) for part in err.get("loc", [])],
                "msg": err.get("msg", "参数校验失败"),
                "type": err.get("type", "validation_error"),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=_envelope(42200, "请求参数校验失败", details),
        )

    @app.exception_handler(HTTPException)
    async def handle_http_exception(_request: Request, exc: HTTPException) -> JSONResponse:
        code_map = {
            400: 40000,
            401: 40100,
            403: 40300,
            404: 40400,
            409: 40900,
            422: 42200,
            503: 50300,
        }
        code = code_map.get(exc.status_code, exc.status_code * 100)
        message = exc.detail if isinstance(exc.detail, str) else "请求处理失败"
        return JSONResponse(
            status_code=exc.status_code,
            content=_envelope(code, message, None),
        )

    @app.exception_handler(IntegrityError)
    async def handle_integrity_error(_request: Request, exc: IntegrityError) -> JSONResponse:
        logger.warning("Database integrity error: %s", exc.__class__.__name__)
        return JSONResponse(
            status_code=409,
            content=_envelope(40900, "数据唯一性或关联约束冲突", None),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        trace_id = uuid.uuid4().hex[:12]
        logger.exception("Unhandled error trace_id=%s path=%s: %s", trace_id, request.url.path, exc)
        return JSONResponse(
            status_code=500,
            content=_envelope(50000, "服务器内部错误，请稍后重试", {"trace_id": trace_id}),
        )
