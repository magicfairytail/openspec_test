"""四川省评估院本科论文抽检系统 FastAPI 应用入口。"""

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.enums import get_frozen_enums_payload
from app.core.exceptions import ServiceUnavailableError, register_exception_handlers
from app.db.session import check_database_health, get_db
from app.modules.academic_affairs import router as academic_affairs_router
from app.modules.auth import router as auth_router
from app.modules.college import router as college_router
from app.modules.expert import router as expert_router
from app.modules.institute import router as institute_router
from app.modules.notifications import router as notifications_router
from app.schemas.common import ok

API_V1_PREFIX = "/api/v1"


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        docs_url="/api/docs" if settings.app_env != "production" else None,
        redoc_url="/api/redoc" if settings.app_env != "production" else None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_exception_handlers(app)

    @app.get(f"{API_V1_PREFIX}/health", tags=["platform"])
    def health_check(db: Session = Depends(get_db)) -> dict:
        if not check_database_health(db):
            raise ServiceUnavailableError(
                message="数据库连接不可用",
                code=50300,
                data={"status": "degraded", "database": "down", "version": settings.app_version},
            )
        return ok(
            {
                "status": "healthy",
                "database": "up",
                "version": settings.app_version,
            }
        )

    @app.get(f"{API_V1_PREFIX}/meta/enums", tags=["platform"])
    def get_meta_enums() -> dict:
        return ok(get_frozen_enums_payload())

    # 挂载 5 个隔离业务模块路由（Wave 1 四条轨道各自维护内部路由文件）
    app.include_router(auth_router, prefix=API_V1_PREFIX)
    app.include_router(notifications_router, prefix=API_V1_PREFIX)
    app.include_router(institute_router, prefix=API_V1_PREFIX)
    app.include_router(academic_affairs_router, prefix=API_V1_PREFIX)
    app.include_router(college_router, prefix=API_V1_PREFIX)
    app.include_router(expert_router, prefix=API_V1_PREFIX)

    return app


app = create_app()
