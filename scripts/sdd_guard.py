#!/usr/bin/env python3
"""OpenSpec 三重隔离（目录隔离 / 双PR评审隔离 / 原子提交隔离）本地 Hook 与 CI 统一守卫脚本。

子命令:
  1. check-pre-commit                 : 检查暂存区是否误改受保护主规格或跨轨道越界
  2. check-commit-msg <msg_file>      : 检查提交前缀与暂存区文件的原子隔离约束
  3. check-pr --base <sha> --head <sha> --branch <name> : CI 校验双 PR 隔离、主规格保护、轨道边界与全量提交原子性
"""

from __future__ import annotations

import argparse
import fnmatch
import re
import subprocess
import sys
from pathlib import Path

COMMIT_RE = re.compile(
    r"^(?P<type>spec|feat|fix|test|refactor|chore|docs|ci|style)"
    r"(?:\((?P<scope>[a-z0-9_-]+)\))?"
    r"(?P<breaking>!)?: "
    r"(?P<subject>.{3,})$"
)

# 四条 Wave 1 并行全栈轨道的代码独占白名单
TRACK_BRANCH_ALLOWLIST: dict[str, tuple[str, ...]] = {
    "feat/evaluation-institute-portal": (
        "backend/app/modules/institute/*",
        "backend/app/modules/institute/**",
        "backend/tests/test_institute.py",
        "frontend/src/api/institute.ts",
        "frontend/src/views/institute/*",
        "frontend/src/views/institute/**",
        "frontend/src/router/modules/institute.ts",
        "openspec/changes/evaluation-institute-portal/tasks.md",
    ),
    "feat/academic-affairs-management": (
        "backend/app/modules/academic_affairs/*",
        "backend/app/modules/academic_affairs/**",
        "backend/tests/test_academic_affairs.py",
        "frontend/src/api/academicAffairs.ts",
        "frontend/src/views/academic_affairs/*",
        "frontend/src/views/academic_affairs/**",
        "frontend/src/router/modules/academicAffairs.ts",
        "openspec/changes/academic-affairs-management/tasks.md",
    ),
    "feat/college-submission": (
        "backend/app/modules/college/*",
        "backend/app/modules/college/**",
        "backend/tests/test_college.py",
        "frontend/src/api/college.ts",
        "frontend/src/views/college/*",
        "frontend/src/views/college/**",
        "frontend/src/router/modules/college.ts",
        "openspec/changes/college-submission/tasks.md",
    ),
    "feat/expert-review-and-feedback": (
        "backend/app/modules/expert/*",
        "backend/app/modules/expert/**",
        "backend/tests/test_expert.py",
        "frontend/src/api/expert.ts",
        "frontend/src/views/expert/*",
        "frontend/src/views/expert/**",
        "frontend/src/router/modules/expert.ts",
        "openspec/changes/expert-review-and-feedback/tasks.md",
    ),
}


def normalize(path: str) -> str:
    return path.replace("\\", "/").lstrip("./")


def is_main_spec(path: str) -> bool:
    p = normalize(path)
    return p.startswith("openspec/specs/") and p != "openspec/specs/.gitkeep"


def is_tasks_file(path: str) -> bool:
    p = normalize(path)
    parts = p.split("/")
    return (
        len(parts) == 4
        and parts[0] == "openspec"
        and parts[1] == "changes"
        and parts[2] != "archive"
        and parts[3] == "tasks.md"
    )


def is_openspec_file(path: str) -> bool:
    return normalize(path).startswith("openspec/")


def is_spec_locked_file(path: str) -> bool:
    """判断是否为受保护的规格定义文件（除活跃变更的 tasks.md 以外的全部 openspec/**）。"""
    p = normalize(path)
    return is_openspec_file(p) and not is_tasks_file(p)


def is_code_file(path: str) -> bool:
    p = normalize(path)
    return p.startswith(("backend/", "frontend/", "deploy/"))


def is_test_file(path: str) -> bool:
    p = normalize(path)
    if p.startswith("backend/tests/"):
        return True
    if p.startswith("scripts/test_") and p.endswith(".py"):
        return True
    if p.startswith("frontend/") and (
        p.endswith(".spec.ts") or p.endswith(".test.ts") or "/__tests__/" in p
    ):
        return True
    return False


def matches_any(path: str, patterns: tuple[str, ...]) -> bool:
    p = normalize(path)
    for pat in patterns:
        if pat.endswith("/**"):
            prefix = pat[:-3]
            if p == prefix or p.startswith(prefix + "/"):
                return True
        elif fnmatch.fnmatch(p, pat):
            return True
    return False


def run_git(args: list[str]) -> str:
    proc = subprocess.run(
        ["git", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return proc.stdout


def get_current_branch() -> str:
    try:
        return run_git(["rev-parse", "--abbrev-ref", "HEAD"]).strip()
    except subprocess.CalledProcessError:
        return ""


def get_staged_files() -> list[str]:
    out = run_git(["diff", "--cached", "--name-only", "--diff-filter=ACMRD"])
    return [normalize(line) for line in out.splitlines() if line.strip()]


def validate_branch_track_boundary(branch: str, files: list[str]) -> list[str]:
    allowlist = TRACK_BRANCH_ALLOWLIST.get(branch)
    if not allowlist:
        return []
    violations = [f for f in files if not matches_any(f, allowlist)]
    if not violations:
        return []
    return [
        f"[轨道越界] 分支 `{branch}` 严禁修改本轨道独占目录以外的文件：\n"
        + "\n".join(f"  - {f}" for f in violations)
        + "\n  若确需修改公共底座或规格，请单独提交对应的 Spec PR / Foundation PR 经人工评审后合入。"
    ]


def validate_commit_atomicity(subject: str, files: list[str], branch: str) -> list[str]:
    """校验单条提交是否严格满足：约定前缀 + 需求/实现/测试原子隔离 + 主规格保护。"""
    errors: list[str] = []
    first_line = subject.strip().splitlines()[0] if subject.strip() else ""

    if first_line.startswith(("Merge ", "Revert ")):
        return []

    match = COMMIT_RE.match(first_line)
    if not match:
        return [
            f"[提交前缀不合规] `{first_line}`\n"
            "  必须遵循 `<type>(<可选scope>): <说明>`，允许前缀：\n"
            "  spec: | feat: | fix: | test: | refactor: | chore: | docs: | ci: | style:\n"
            "  示例：`spec(college): 新增论文上传增量规范`、`feat(college): 实现论文提交接口`、`test(college): 补充跨院403测试`"
        ]

    ctype = match.group("type")
    scope = match.group("scope") or ""
    norm_files = [normalize(f) for f in files]

    spec_locked = [f for f in norm_files if is_spec_locked_file(f)]
    openspec_any = [f for f in norm_files if is_openspec_file(f)]
    main_specs = [f for f in norm_files if is_main_spec(f)]
    code_files = [f for f in norm_files if is_code_file(f)]
    non_openspec = [f for f in norm_files if not is_openspec_file(f)]
    non_tests = [f for f in norm_files if not is_test_file(f)]
    non_tasks = [f for f in norm_files if not is_tasks_file(f)]

    # 1. 防止在非归档场景直接改主规格 openspec/specs/
    if main_specs:
        allowed_archive_context = (
            branch.startswith(("archive/", "sync/"))
            or (ctype == "spec" and scope in ("archive", "sync"))
        )
        if not allowed_archive_context:
            errors.append(
                "[主规格保护] 禁止直接修改主规格 `openspec/specs/`（避免多人同时改主规格冲突）：\n"
                + "\n".join(f"  - {f}" for f in main_specs)
                + "\n  请使用 OpenSpec Delta 模式在 `openspec/changes/<变更名>/specs/` 编写增量规格，"
                  "验收后在 `archive/<变更名>` 分支通过 `spec(archive):` 提交合并。"
            )

    # 2. 按提交类型强制原子隔离
    if ctype == "spec":
        if non_openspec:
            errors.append(
                "[原子提交隔离] `spec:` 提交仅允许修改 `openspec/` 下的规格文档，禁止混入代码或其他文件：\n"
                + "\n".join(f"  - {f}" for f in non_openspec)
            )
    elif ctype in ("feat", "fix", "refactor", "style"):
        if openspec_any:
            errors.append(
                f"[防偷改Spec / 原子隔离] `{ctype}:` 代码提交严禁修改 `openspec/` 文件：\n"
                + "\n".join(f"  - {f}" for f in openspec_any)
                + "\n  - 如需勾选 tasks.md，请单独提交 `chore(tasks): ...`\n"
                  "  - 如需变更需求/设计规格，请另提 Spec PR（`spec:`）经人工评审批准。"
            )
    elif ctype == "test":
        if non_tests:
            errors.append(
                "[原子提交隔离] `test:` 提交仅允许修改测试文件（`backend/tests/**`、`*.spec.ts`/`*.test.ts`、`scripts/test_*.py`）：\n"
                + "\n".join(f"  - {f}" for f in non_tests)
            )
    elif ctype == "chore":
        if scope == "tasks":
            if non_tasks:
                errors.append(
                    "[原子提交隔离] `chore(tasks):` 仅允许更新活跃变更的 `openspec/changes/<name>/tasks.md`：\n"
                    + "\n".join(f"  - {f}" for f in non_tasks)
                )
        elif spec_locked:
            errors.append(
                "[防偷改Spec] `chore:` 提交禁止修改受保护的规格文件（请改用 `spec:` 并走 Spec PR）：\n"
                + "\n".join(f"  - {f}" for f in spec_locked)
            )
    elif ctype in ("docs", "ci"):
        if spec_locked:
            errors.append(
                f"[原子提交隔离] `{ctype}:` 提交禁止修改受保护的 `openspec/` 规格文件：\n"
                + "\n".join(f"  - {f}" for f in spec_locked)
            )

    # 3. 轨道分支目录边界校验
    errors.extend(validate_branch_track_boundary(branch, norm_files))
    return errors


def validate_pr_isolation(base_sha: str, head_sha: str, branch: str) -> list[str]:
    """CI 级 PR 校验：双 PR 隔离 + 主规格保护 + 轨道边界 + 全量提交原子校验。"""
    errors: list[str] = []

    diff_out = run_git(["diff", "--name-only", f"{base_sha}...{head_sha}"])
    pr_files = [normalize(line) for line in diff_out.splitlines() if line.strip()]

    spec_locked = [f for f in pr_files if is_spec_locked_file(f)]
    code_files = [f for f in pr_files if is_code_file(f)]
    main_specs = [f for f in pr_files if is_main_spec(f)]

    # 1. 双 PR 评审隔离：禁止同一个 PR 既改 Spec 规格又改业务代码
    if spec_locked and code_files:
        errors.append(
            "[双 PR 评审隔离失败] 同一 PR 禁止同时修改 OpenSpec 规格定义与业务代码！\n"
            "  Spec 文件:\n"
            + "\n".join(f"    - {f}" for f in spec_locked)
            + "\n  代码文件:\n"
            + "\n".join(f"    - {f}" for f in code_files[:15])
            + "\n  请拆分为：先提 Spec PR 经人工评审合入，再提 Code PR 实施代码（防止 Agent 偷改 Spec 迁就代码）。"
        )

    # 2. 主规格保护：非 archive/* 分支禁止直接修改 openspec/specs/
    if main_specs and not branch.startswith(("archive/", "sync/")):
        errors.append(
            f"[主规格保护失败] 分支 `{branch}` 禁止直接修改 `openspec/specs/`：\n"
            + "\n".join(f"  - {f}" for f in main_specs)
            + "\n  请使用 `openspec/changes/<name>/` 增量模式，验收后在 `archive/<name>` 分支归档合并。"
        )

    # 3. 四轨道分支目录边界校验
    errors.extend(validate_branch_track_boundary(branch, pr_files))

    # 4. 逐条校验 PR 内的每个非合并提交的原子性
    rev_out = run_git(["rev-list", "--no-merges", f"{base_sha}..{head_sha}"])
    commits = [c.strip() for c in rev_out.splitlines() if c.strip()]
    for sha in commits:
        msg = run_git(["log", "-1", "--pretty=%s", sha]).strip()
        cfiles_out = run_git(["diff-tree", "--no-commit-id", "--name-only", "-r", "--root", sha])
        cfiles = [normalize(line) for line in cfiles_out.splitlines() if line.strip()]
        c_errors = validate_commit_atomicity(msg, cfiles, branch)
        for err in c_errors:
            errors.append(f"Commit {sha[:8]} (`{msg}`):\n{err}")

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OpenSpec SDD 三重隔离守卫")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check-pre-commit", help="pre-commit 暂存区快速防护检查")

    p_msg = sub.add_parser("check-commit-msg", help="commit-msg 原子提交与隔离检查")
    p_msg.add_argument("msg_file", type=Path)

    p_pr = sub.add_parser("check-pr", help="CI Pull Request 全量隔离门禁检查")
    p_pr.add_argument("--base", required=True)
    p_pr.add_argument("--head", required=True)
    p_pr.add_argument("--branch", required=True)

    args = parser.parse_args(argv)

    if args.cmd == "check-pre-commit":
        branch = get_current_branch()
        staged = get_staged_files()
        if not staged:
            return 0
        errors = validate_branch_track_boundary(branch, staged)
        # 检查是否同时暂存了受保护 Spec 文件和业务代码
        spec_locked = [f for f in staged if is_spec_locked_file(f)]
        code_files = [f for f in staged if is_code_file(f)]
        if spec_locked and code_files:
            errors.append(
                "[目录/提交隔离] 暂存区同时包含 OpenSpec 规格文件与业务代码，请分开提交：\n"
                "  - 规格文件请用 `spec:` 独立提交并走 Spec PR\n"
                "  - 代码文件请用 `feat:` / `fix:` / `test:` 独立提交并走 Code PR"
            )
        if errors:
            print("\n".join(errors), file=sys.stderr)
            return 1
        return 0

    if args.cmd == "check-commit-msg":
        branch = get_current_branch()
        staged = get_staged_files()
        raw_msg = args.msg_file.read_text(encoding="utf-8", errors="replace")
        # 过滤 Git 注释行
        clean_lines = [line for line in raw_msg.splitlines() if not line.startswith("#")]
        subject = "\n".join(clean_lines).strip()
        errors = validate_commit_atomicity(subject, staged, branch)
        if errors:
            print("\n".join(errors), file=sys.stderr)
            return 1
        return 0

    if args.cmd == "check-pr":
        errors = validate_pr_isolation(args.base, args.head, args.branch)
        if errors:
            print("\n\n".join(errors), file=sys.stderr)
            return 1
        print(f"SDD 三重隔离检查全部通过 (branch={args.branch})。")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
