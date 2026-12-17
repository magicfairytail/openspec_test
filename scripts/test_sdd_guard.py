"""OpenSpec SDD 三重隔离守卫脚本单元测试。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sdd_guard as guard  # noqa: E402


def test_valid_atomic_commits() -> None:
    assert guard.validate_commit_atomicity(
        "spec(college): 新增论文上传增量规范",
        ["openspec/changes/college-submission/specs/college-thesis-upload/spec.md"],
        "spec/college-submission",
    ) == []

    assert guard.validate_commit_atomicity(
        "feat(college): 实现二级学院论文提交接口",
        ["backend/app/modules/college/router.py", "frontend/src/views/college/UploadMaterialView.vue"],
        "feat/college-submission",
    ) == []

    assert guard.validate_commit_atomicity(
        "test(college): 补充跨院越权403与状态机测试",
        ["backend/tests/test_college.py"],
        "feat/college-submission",
    ) == []

    assert guard.validate_commit_atomicity(
        "chore(tasks): 勾选论文上传后端任务",
        ["openspec/changes/college-submission/tasks.md"],
        "feat/college-submission",
    ) == []

    assert guard.validate_commit_atomicity(
        "spec(archive): 归档二级学院论文上传变更",
        [
            "openspec/specs/college-thesis-upload/spec.md",
            "openspec/changes/archive/2026-12-20-college-submission/proposal.md",
        ],
        "archive/college-submission",
    ) == []


def test_reject_invalid_prefix_and_mixed_commits() -> None:
    # 无合规前缀
    errs = guard.validate_commit_atomicity("update college code", ["backend/app/modules/college/router.py"], "main")
    assert any("提交前缀不合规" in e for e in errs)

    # spec: 夹带代码文件
    errs = guard.validate_commit_atomicity(
        "spec(college): 修改规范顺手改代码",
        ["openspec/changes/college-submission/design.md", "backend/app/modules/college/router.py"],
        "spec/college-submission",
    )
    assert any("原子提交隔离" in e for e in errs)

    # feat: 偷改 Spec 文件（防 Agent 偷改 Spec 迁就代码）
    errs = guard.validate_commit_atomicity(
        "feat(college): 实现接口并调整spec",
        ["backend/app/modules/college/router.py", "openspec/changes/college-submission/specs/college-thesis-upload/spec.md"],
        "feat/college-submission",
    )
    assert any("防偷改Spec" in e for e in errs)

    # test: 混入非测试业务代码
    errs = guard.validate_commit_atomicity(
        "test(college): 补测试顺手改service",
        ["backend/tests/test_college.py", "backend/app/modules/college/service.py"],
        "feat/college-submission",
    )
    assert any("原子提交隔离" in e for e in errs)


def test_reject_direct_main_spec_edit_and_cross_track_violation() -> None:
    # 非归档分支直接改主规格
    errs = guard.validate_commit_atomicity(
        "spec(college): 直接改主规格",
        ["openspec/specs/platform-contracts/spec.md"],
        "spec/college-submission",
    )
    assert any("主规格保护" in e for e in errs)

    # 二级学院轨道越界修改教务处或公共底座文件
    errs = guard.validate_commit_atomicity(
        "feat(college): 越界修改教务处模块",
        ["backend/app/modules/academic_affairs/router.py"],
        "feat/college-submission",
    )
    assert any("轨道越界" in e for e in errs)
