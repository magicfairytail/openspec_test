"""评审派发事务守卫：取消唯一约束后以「锁 + 查非 cancelled 同轮记录」防止重复 active 派发。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.enums import AssignmentStatus, DispatchMode, ReviewType
from app.core.exceptions import ConflictError, NotFoundError
from app.models.review import ReviewAssignment
from app.models.thesis import Thesis

DUPLICATE_ACTIVE_DISPATCH_MESSAGE = "该专家在本轮次已存在有效派发任务，禁止重复派发"


def find_active_round_assignment(
    db: Session,
    *,
    thesis_id: int,
    expert_user_id: int,
    round_no: int,
) -> ReviewAssignment | None:
    """查询同一论文/专家/轮次下的非 cancelled 派发记录（锁定读取最新已提交数据）。"""
    return db.scalar(
        select(ReviewAssignment)
        .where(
            ReviewAssignment.thesis_id == thesis_id,
            ReviewAssignment.expert_user_id == expert_user_id,
            ReviewAssignment.round_no == round_no,
            ReviewAssignment.status != AssignmentStatus.CANCELLED.value,
        )
        .with_for_update()
        .limit(1)
    )


def create_review_assignment(
    db: Session,
    *,
    thesis_id: int,
    expert_user_id: int,
    assigned_by: int,
    round_no: int = 1,
    dispatch_mode: str = DispatchMode.MANUAL.value,
    review_type: str = ReviewType.INITIAL.value,
    rubric_id: int | None = None,
    due_at: datetime | None = None,
    status: str = AssignmentStatus.PENDING.value,
    commit: bool = False,
) -> ReviewAssignment:
    """事务内安全创建派发记录。

    1. 对 theses 行加 SELECT ... FOR UPDATE 锁（MySQL InnoDB 行锁），串行化同一论文的并发派发；
    2. 锁定读取同一 (thesis_id, expert_user_id, round_no) 下的非 cancelled 记录；
       若存在则抛 40901，避免取消唯一约束后出现重复 active 派发；
    3. 历史 cancelled 记录不阻塞重新派发。
    """
    locked_thesis_id = db.scalar(
        select(Thesis.id).where(Thesis.id == thesis_id).with_for_update()
    )
    if locked_thesis_id is None:
        raise NotFoundError("论文不存在")

    existing = find_active_round_assignment(
        db,
        thesis_id=thesis_id,
        expert_user_id=expert_user_id,
        round_no=round_no,
    )
    if existing is not None:
        raise ConflictError(code=40901, message=DUPLICATE_ACTIVE_DISPATCH_MESSAGE)

    assignment = ReviewAssignment(
        thesis_id=thesis_id,
        expert_user_id=expert_user_id,
        assigned_by=assigned_by,
        round_no=round_no,
        dispatch_mode=dispatch_mode,
        review_type=review_type,
        rubric_id=rubric_id,
        due_at=due_at,
        status=status,
    )
    db.add(assignment)
    db.flush()
    if commit:
        db.commit()
        db.refresh(assignment)
    return assignment
