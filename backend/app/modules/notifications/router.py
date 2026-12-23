"""站内消息与访问打点 REST API 路由（/api/v1/notifications/* 与 /api/v1/access/ping）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_current_user
from app.core.notifier import record_access_log
from app.db.session import get_db
from app.modules.notifications.schemas import AccessPingRequest
from app.modules.notifications.service import (
    count_unread_notifications,
    list_notifications,
    mark_all_notifications_read,
    mark_notification_read,
)
from app.schemas.common import ok

router = APIRouter(tags=["notifications"])


@router.get("/notifications/unread-count")
def get_unread_count(
    current_user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return ok({"unread_count": count_unread_notifications(db, current_user)})


@router.get("/notifications")
def get_notifications(
    unread_only: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return ok(
        list_notifications(
            db,
            current_user,
            unread_only=unread_only,
            page=page,
            page_size=page_size,
        )
    )


@router.post("/notifications/read-all")
def post_read_all(
    current_user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return ok(mark_all_notifications_read(db, current_user))


@router.post("/notifications/{notification_id}/read")
def post_mark_read(
    notification_id: int,
    current_user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return ok(mark_notification_read(db, current_user, notification_id))


@router.post("/access/ping")
def post_access_ping(
    req: AccessPingRequest,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    client_ip = request.client.host if request.client else None
    record_access_log(
        db,
        user=current_user,
        event_type=req.event_type,
        path=req.path,
        ip_address=client_ip,
    )
    return ok({"recorded": True})
