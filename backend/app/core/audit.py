"""统一状态流转强制审计服务（同一数据库事务内更新状态并写入 audit_logs）。"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.enums import ThesisStatus, UserRole
from app.core.exceptions import ConflictError
from app.core.state_machine import SYSTEM_ACTOR_ROLE, assert_thesis_transition
from app.models.governance import AuditLog
from app.models.review import ReviewAssignment
from app.models.thesis import Thesis


def _extract_actor(actor: Any) -> tuple[int | None, str]:
    """支持 CurrentUser、dict、角色字符串或带 id/role 的任意对象；None 视为系统行动者。"""
    if actor is None:
        return None, SYSTEM_ACTOR_ROLE
    if isinstance(actor, str):
        return None, actor
    if isinstance(actor, dict):
        actor_id = actor.get("id", actor.get("user_id"))
        role = actor.get("role") or SYSTEM_ACTOR_ROLE
    else:
        actor_id = getattr(actor, "id", None)
        role = getattr(actor, "role", None) or getattr(actor, "actor_role", None) or SYSTEM_ACTOR_ROLE
    if isinstance(role, UserRole):
        role = role.value
    return (int(actor_id) if actor_id is not None else None), str(role)


def _extract_request(request: Any) -> tuple[str, str]:
    if request is None:
        return "", ""
    path = ""
    ip = ""
    url = getattr(request, "url", None)
    if url is not None and hasattr(url, "path"):
        path = str(url.path)
    elif hasattr(request, "path"):
        path = str(request.path)
    client = getattr(request, "client", None)
    if client is not None and getattr(client, "host", None):
        ip = str(client.host)
    if not ip and isinstance(request, dict):
        path = str(request.get("path", request.get("request_path", "")))
        ip = str(request.get("ip", request.get("ip_address", "")))
    return path[:255], ip[:64]


def record_audit_log(
    db: Session,
    *,
    actor_user_id: int | None = None,
    actor_role: str = "anonymous",
    action: str,
    resource_type: str,
    resource_id: str = "",
    detail: dict[str, Any] | None = None,
    ip_address: str = "",
    request_path: str = "",
) -> AuditLog:
    """写入一条脱敏审计日志（不提交事务，交由调用方统一提交）。"""
    role_value = actor_role.value if isinstance(actor_role, UserRole) else str(actor_role)
    log = AuditLog(
        actor_user_id=actor_user_id,
        actor_role=role_value,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id)[:64],
        ip_address=(ip_address or "")[:64],
        request_path=(request_path or "")[:255],
        detail_json=json.dumps(detail or {}, ensure_ascii=False, default=str),
    )
    db.add(log)
    return log


def transition_thesis_status(
    db: Session,
    thesis: Thesis,
    target_status: ThesisStatus | str,
    actor: Any,
    reason: str = "",
    request: Any = None,
) -> Thesis:
    """校验状态机 + 更新 theses.status + 同事务写入 audit_logs。

    - 非法规/越权流转分别抛出 40901 / 40300；
    - 作废未派发批次回退 SUBMITTED 时，若存在任何历史派发记录（含已取消）则拒绝并返回 40901；
    - 仅 flush 不 commit，确保与业务写入共享同一事务边界。
    """
    current_status = ThesisStatus(thesis.status)
    target = ThesisStatus(target_status) if isinstance(target_status, str) else target_status
    actor_user_id, actor_role_str = _extract_actor(actor)
    # 不强制转换为 UserRole，支持 "system" 系统自动行动者与未知角色（由状态机统一返回 40300）
    actor_role = actor_role_str

    assert_thesis_transition(current_status, target, actor_role)

    # 未派发批次作废回退：任一历史派发记录（任意状态）即禁止回退
    if target == ThesisStatus.SUBMITTED and current_status in {
        ThesisStatus.SAMPLED,
        ThesisStatus.NOT_SAMPLED,
    }:
        existing_assignment_id = db.scalar(
            select(ReviewAssignment.id).where(ReviewAssignment.thesis_id == thesis.id).limit(1)
        )
        if existing_assignment_id is not None:
            raise ConflictError(
                code=40901,
                message="该论文存在历史派发记录，禁止作废批次回退至已上报状态",
            )

    path, ip = _extract_request(request)
    thesis.status = target.value
    db.add(thesis)
    record_audit_log(
        db,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        action="thesis_status_transition",
        resource_type="thesis",
        resource_id=str(thesis.id),
        detail={
            "from_status": current_status.value,
            "to_status": target.value,
            "reason": reason,
        },
        ip_address=ip,
        request_path=path,
    )
    db.flush()
    return thesis
