"""站内消息查询、未读计数与个人隔离核销领域服务。"""

from __future__ import annotations

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser
from app.core.exceptions import ForbiddenError, NotFoundError
from app.db.base import utcnow
from app.models.governance import Notification


def serialize_notification(item: Notification) -> dict:
    return {
        "id": item.id,
        "category": item.category,
        "title": item.title,
        "content": item.content,
        "related_thesis_id": item.related_thesis_id,
        "is_read": bool(item.is_read),
        "read_at": item.read_at.isoformat() if item.read_at else None,
        "created_at": item.created_at.isoformat() if item.created_at else None,
    }


def count_unread_notifications(db: Session, current_user: CurrentUser) -> int:
    count = db.scalar(
        select(func.count(Notification.id)).where(
            Notification.recipient_user_id == current_user.id,
            Notification.is_read.is_(False),
        )
    )
    return int(count or 0)


def list_notifications(
    db: Session,
    current_user: CurrentUser,
    *,
    unread_only: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> dict:
    filters = [Notification.recipient_user_id == current_user.id]
    if unread_only:
        filters.append(Notification.is_read.is_(False))

    total = int(db.scalar(select(func.count(Notification.id)).where(*filters)) or 0)
    items = list(
        db.scalars(
            select(Notification)
            .where(*filters)
            .order_by(Notification.created_at.desc(), Notification.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    return {
        "items": [serialize_notification(item) for item in items],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def mark_notification_read(db: Session, current_user: CurrentUser, notification_id: int) -> dict:
    item = db.scalar(select(Notification).where(Notification.id == notification_id))
    if item is None:
        raise NotFoundError("通知不存在")
    if item.recipient_user_id != current_user.id:
        raise ForbiddenError("无权核销其他用户的站内通知")
    if not item.is_read:
        item.is_read = True
        item.read_at = utcnow()
        db.add(item)
        db.commit()
        db.refresh(item)
    return {"id": item.id, "is_read": True}


def mark_all_notifications_read(db: Session, current_user: CurrentUser) -> dict:
    result = db.execute(
        update(Notification)
        .where(
            Notification.recipient_user_id == current_user.id,
            Notification.is_read.is_(False),
        )
        .values(is_read=True, read_at=utcnow())
    )
    db.commit()
    return {"marked_count": int(result.rowcount or 0)}
