"""导出全部 21 张核心 ORM 模型，确保 Alembic 与应用初始化完整加载元数据。"""

from app.models.governance import (
    AccessLog,
    AuditLog,
    Notification,
    RecheckRequest,
    RectificationRecord,
    SchoolFeedback,
)
from app.models.org_user import College, ExpertProfile, School, SysUser, VerificationCode
from app.models.review import ReviewAssignment, ReviewItemScore, ReviewRecord, ReviewRubric, ReviewRubricItem
from app.models.thesis import SamplingBatch, SamplingBatchItem, SamplingRule, Thesis, ThesisFile

__all__ = [
    "School",
    "College",
    "SysUser",
    "ExpertProfile",
    "VerificationCode",
    "SamplingRule",
    "SamplingBatch",
    "SamplingBatchItem",
    "Thesis",
    "ThesisFile",
    "ReviewRubric",
    "ReviewRubricItem",
    "ReviewAssignment",
    "ReviewRecord",
    "ReviewItemScore",
    "SchoolFeedback",
    "RecheckRequest",
    "RectificationRecord",
    "AuditLog",
    "Notification",
    "AccessLog",
]
