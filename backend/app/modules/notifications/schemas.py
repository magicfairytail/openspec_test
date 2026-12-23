"""站内消息与访问打点请求/响应契约 Schema。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class NotificationItem(BaseModel):
    id: int
    category: str
    title: str
    content: str
    related_thesis_id: int | None = None
    is_read: bool
    read_at: datetime | None = None
    created_at: datetime


class AccessPingRequest(BaseModel):
    event_type: Literal["workspace_open", "dashboard_open"]
    path: str = Field(default="", max_length=255)
