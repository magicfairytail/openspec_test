#!/usr/bin/env python3
"""YYY-22 构建产物部署冒烟：验证 Vite preview、SPA 路由、静态资源与 /api 代理。"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import create_engine, text

from yyy22_business_integration import (
    DEFAULT_DEV_PASSWORD,
    NEW_ACCOUNT_PASSWORD,
    require,
    sanitize_value,
)

SPA_ROUTES = [
    "/login",
    "/institute/dashboard",
    "/institute/accounts",
    "/institute/rechecks",
    "/academic-affairs/review-queue",
    "/academic-affairs/results",
    "/academic-affairs/rectifications",
    "/college/upload",
    "/college/results",
    "/college/rectifications",
    "/expert/reviews",
    "/expert/leader/dispatch",
    "/expert/leader/results",
]
REQUIRED_CHUNK_PREFIXES = [
    "DashboardView-",
    "AccountsView-",
    "RechecksView-",
    "ReviewQueueView-",
    "ResultsView-",
    "RectificationsView-",
    "UploadMaterialView-",
    "ReviewHomeView-",
    "LeaderDispatchView-",
    "LeaderResultsView-",
]
SAMPLED_STATUSES = {
    "SAMPLED",
    "REVIEWING",
    "REVIEWED_PENDING",
    "PASSED",
    "FAILED",
    "RECHECK_APPLIED",
    "RECTIFYING",
    "RECTIFIED",
    "RECTIFIED_CLOSED",
}


def load_evidence(path: Path) -> dict[str, Any]:
    require(path.is_file(), f"缺少联调证据文件：{path}")
    return json.loads(path.read_text(encoding="utf-8"))


def tagged_username(prefix: str, tag: str) -> str:
    """统一生成与联调脚本一致的账号名。"""
    return f"{prefix}_{tag}".replace("-", "_")[:60]


def build_role_session_evidence(
    login_users: dict[str, dict[str, Any]],
) -> dict[str, dict[str, str]]:
    """使用登录响应中的真实 username/role 构造会话证据。"""
    sessions: dict[str, dict[str, str]] = {}
    for key, user in login_users.items():
        username = str(user.get("username") or "").strip()
        role = str(user.get("role") or "").strip()
        require(bool(username), f"角色会话 {key} 登录响应缺少 username")
        require(bool(role), f"角色会话 {key} 登录响应缺少 role")
        sessions[key] = {"username": username, "role": role}
    return sessions


def expected_school_ranking(items: list[dict[str, Any]]) -> dict[str, Any]:
    """按省端大屏口径从学校范围内结果计算排行预期。"""
    non_draft = [item for item in items if item.get("status") != "DRAFT"]
    published = [item for item in non_draft if item.get("latest_feedback")]
    passed = sum(
        1
        for item in published
        if (item.get("latest_feedback") or {}).get("is_passed") is True
    )
    return {
        "count": len(non_draft),
        "total_theses": len(non_draft),
        "sampled_count": sum(
            1 for item in non_draft if item.get("status") in SAMPLED_STATUSES
        ),
        "passed_count": passed,
        "published_count": len(published),
        "pass_rate": round(passed / len(published) * 100, 2) if published else 0.0,
    }


def validate_scope_expectations(
    *,
    evidence_ids: set[int],
    scope_ids: set[int],
    dashboard_total: int,
    database_ids: set[int] | None,
    clean_database: bool,
) -> dict[str, Any]:
    """从本次联调论文集合推导省端预期，并阻止历史累计数硬编码回归。"""
    require(bool(evidence_ids), "本次联调论文集合为空")
    require(
        evidence_ids == scope_ids,
        f"学校范围 API 论文集合与证据不一致：expected={sorted(evidence_ids)} "
        f"actual={sorted(scope_ids)}",
    )
    expected = len(evidence_ids)
    if clean_database:
        require(
            database_ids is not None,
            "清洁库模式必须提供数据库连接以核对省端与实库论文集合",
        )
        require(
            database_ids == evidence_ids,
            f"清洁库实库论文集合与本次证据不一致：expected={sorted(evidence_ids)} "
            f"database={sorted(database_ids)}",
        )
        require(
            dashboard_total == expected,
            f"清洁库省端论文总数应等于本次联调集合 {expected}，实际 {dashboard_total}",
        )
    else:
        require(
            dashboard_total >= expected,
            f"省端大屏未包含本次 {expected} 篇联调论文，实际总数 {dashboard_total}",
        )
        if database_ids is not None:
            require(
                evidence_ids.issubset(database_ids),
                f"本次联调论文未全部存在于数据库：missing={sorted(evidence_ids - database_ids)}",
            )
    return {
        "expected_from_current_run": expected,
        "actual_dashboard_total": dashboard_total,
        "clean_database_verified": clean_database,
        "database_non_draft_thesis_ids": (
            sorted(database_ids) if database_ids is not None else None
        ),
    }


def query_database_snapshot(
    database_url: str,
    usernames: set[str],
) -> tuple[set[int], set[str]]:
    """读取真实 MySQL 中的非草稿 2026 届论文与账号集合。"""
    engine = create_engine(database_url, pool_pre_ping=True, future=True)
    try:
        with engine.connect() as connection:
            thesis_ids = {
                int(row[0])
                for row in connection.execute(
                    text(
                        "SELECT id FROM theses "
                        "WHERE is_deleted = 0 AND status <> 'DRAFT' AND graduation_year = 2026"
                    )
                )
            }
            found_usernames: set[str] = set()
            if usernames:
                params = {
                    f"u{index}": name
                    for index, name in enumerate(sorted(usernames))
                }
                placeholders = ", ".join(f":u{index}" for index in range(len(params)))
                found_usernames = {
                    str(row[0])
                    for row in connection.execute(
                        text(
                            f"SELECT username FROM sys_users WHERE username IN ({placeholders})"
                        ),
                        params,
                    )
                }
            return thesis_ids, found_usernames
    finally:
        engine.dispose()


def login(
    client: httpx.Client,
    *,
    account: str,
    password: str,
    expected_role: str,
) -> tuple[str, dict[str, Any]]:
    response = client.post(
        "/api/v1/auth/login",
        json={"account": account, "password": password, "remember_me": False},
    )
    require(response.status_code == 200, f"经 preview 代理登录失败：{account} -> {response.text}")
    payload = response.json()
    require(payload.get("code") == 0, f"登录业务码异常：{payload}")
    user = payload["data"]["user"]
    require(user["role"] == expected_role, f"{account} 角色不符：{user['role']}")
    require(
        user.get("onboarding_required_type") is None,
        f"{account} 仍需 onboarding：{user.get('onboarding_required_type')}",
    )
    return str(payload["data"]["access_token"]), user


def api_data(
    client: httpx.Client,
    token: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
) -> Any:
    response = client.get(
        path,
        headers={"Authorization": f"Bearer {token}"},
        params=params,
    )
    require(response.status_code == 200, f"HTTP {path} -> {response.status_code} {response.text}")
    payload = response.json()
    require(payload.get("code") == 0, f"业务码异常：{path} -> {payload}")
    return payload.get("data")


def run_smoke(
    preview_url: str,
    frontend_dir: Path,
    *,
    main_evidence: dict[str, Any],
    rectification_evidence: dict[str, Any],
    evidence_path: Path,
    database_url: str | None = None,
    clean_database: bool = False,
) -> None:
    main_tag = str(main_evidence["run_tag"])
    failure_tag = str(rectification_evidence["run_tag"])
    main_ids = main_evidence["identifiers"]
    failure_branches = rectification_evidence["identifiers"]["branches"]
    main_thesis_id = int(main_ids["thesis_id"])
    main_thesis_code = str(main_ids["thesis_code"])
    main_school_id = int(main_ids["school_id"])
    failure_school_id = int(rectification_evidence["identifiers"]["school_id"])
    failure_codes = {str(item["thesis_code"]) for item in failure_branches.values()}
    failure_ids = {int(item["thesis_id"]) for item in failure_branches.values()}
    evidence_expected_ids = {main_thesis_id, *failure_ids}
    evidence_expected_codes = {main_thesis_code, *failure_codes}

    with httpx.Client(base_url=preview_url.rstrip("/"), timeout=30.0) as client:
        health_resp = client.get("/api/v1/health")
        require(health_resp.status_code == 200, f"preview /api 健康检查失败：{health_resp.text}")
        health = health_resp.json()["data"]
        require(health["status"] == "healthy" and health["database"] == "up", "代理健康检查异常")

        route_results: list[dict[str, Any]] = []
        main_asset: str | None = None
        for route in SPA_ROUTES:
            response = client.get(route)
            require(response.status_code == 200, f"SPA 路由 {route} 返回 {response.status_code}")
            require(
                response.headers.get("content-type", "").startswith("text/html"),
                f"SPA 路由 {route} 非 HTML",
            )
            require('<div id="app"></div>' in response.text, f"SPA 路由 {route} 缺少挂载点")
            match = re.search(r'src="(/assets/index-[^"]+\.js)"', response.text)
            require(match is not None, f"SPA 路由 {route} 缺少入口脚本")
            main_asset = main_asset or match.group(1)
            route_results.append({"route": route, "status": 200, "content_type": "text/html"})

        require(main_asset is not None, "未解析到入口脚本")
        asset_resp = client.get(main_asset)
        require(asset_resp.status_code == 200, f"入口脚本 {main_asset} 返回 {asset_resp.status_code}")
        require(len(asset_resp.content) > 100_000, "入口脚本体积异常")
        require(
            "javascript" in asset_resp.headers.get("content-type", ""),
            "入口脚本 Content-Type 非 JavaScript",
        )

        admin_token, admin_user = login(
            client,
            account="admin",
            password=DEFAULT_DEV_PASSWORD,
            expected_role="institute_admin",
        )
        jwc_main_token, jwc_main_user = login(
            client,
            account=tagged_username("jwc", main_tag),
            password=NEW_ACCOUNT_PASSWORD,
            expected_role="academic_affairs",
        )
        college_main_token, college_main_user = login(
            client,
            account=tagged_username("col", main_tag),
            password=NEW_ACCOUNT_PASSWORD,
            expected_role="college",
        )
        jwc_failure_token, jwc_failure_user = login(
            client,
            account=tagged_username("jwc_r", failure_tag),
            password=NEW_ACCOUNT_PASSWORD,
            expected_role="academic_affairs",
        )
        college_failure_token, college_failure_user = login(
            client,
            account=tagged_username("col_r", failure_tag),
            password=NEW_ACCOUNT_PASSWORD,
            expected_role="college",
        )
        leader_token, leader_user = login(
            client,
            account="leader_01",
            password=DEFAULT_DEV_PASSWORD,
            expected_role="expert_leader",
        )
        expert_main_token, expert_main_user = login(
            client,
            account=tagged_username("exp1", main_tag),
            password=NEW_ACCOUNT_PASSWORD,
            expected_role="expert",
        )
        role_sessions = build_role_session_evidence(
            {
                "institute_admin": admin_user,
                "academic_affairs_main": jwc_main_user,
                "college_main": college_main_user,
                "academic_affairs_failure": jwc_failure_user,
                "college_failure": college_failure_user,
                "expert_leader": leader_user,
                "expert": expert_main_user,
            }
        )
        require(
            all("-" not in row["username"] for row in role_sessions.values()),
            f"角色会话证据出现带连字符的非真实账号：{role_sessions}",
        )

        dashboard = api_data(
            client,
            admin_token,
            "/api/v1/institute/dashboard/overview",
            params={"graduation_year": 2026},
        )

        jwc_main = api_data(
            client,
            jwc_main_token,
            "/api/v1/academic-affairs/results",
            params={"graduation_year": 2026, "page": 1, "page_size": 100},
        )
        require(
            any(item.get("thesis_code") == main_thesis_code for item in jwc_main["items"]),
            "主链路教务处在构建产物代理中未查到论文",
        )
        main_scope_items = list(jwc_main["items"])

        college_main = api_data(
            client,
            college_main_token,
            "/api/v1/college/results",
            params={"graduation_year": 2026, "page": 1, "page_size": 100},
        )
        require(
            any(int(item["id"]) == main_thesis_id for item in college_main["items"]),
            "主链路学院在构建产物代理中未查到论文",
        )

        leader_results = api_data(
            client,
            leader_token,
            "/api/v1/expert/leader/results",
            params={"page": 1, "page_size": 100},
        )
        require(
            any(int(item["thesis_id"]) == main_thesis_id for item in leader_results["items"]),
            "组长评审结果页在构建产物代理中未查到论文",
        )

        expert_assignments = api_data(
            client,
            expert_main_token,
            "/api/v1/expert/assignments",
            params={"page": 1, "page_size": 100},
        )
        require(
            expert_assignments["total"] >= 1
            and all(item.get("is_submitted") is True for item in expert_assignments["items"]),
            "专家任务页未返回已提交的联调任务",
        )

        failure_jwc_results = api_data(
            client,
            jwc_failure_token,
            "/api/v1/academic-affairs/results",
            params={"graduation_year": 2026, "page": 1, "page_size": 100},
        )
        actual_failure_codes = {
            item.get("thesis_code") for item in failure_jwc_results["items"]
        }
        require(
            failure_codes.issubset(actual_failure_codes),
            f"不合格论文未全部出现在教务处结果页：{failure_codes - actual_failure_codes}",
        )
        failure_scope_items = list(failure_jwc_results["items"])

        failure_rectifications = api_data(
            client,
            college_failure_token,
            "/api/v1/college/rectifications",
            params={"page": 1, "page_size": 100},
        )
        require(
            failure_rectifications["total"] >= 3
            and all(item.get("status") == "closed" for item in failure_rectifications["items"]),
            "学院整改通知页未返回已关闭的联调整改单",
        )

        scope_items: dict[int, dict[str, Any]] = {}
        for item in [*main_scope_items, *failure_scope_items]:
            if item.get("status") != "DRAFT":
                scope_items[int(item["thesis_id"])] = item
        scope_ids = set(scope_items)
        scope_codes = {str(item["thesis_code"]) for item in scope_items.values()}
        require(
            scope_codes == evidence_expected_codes,
            f"学校范围 API 论文编号与证据不一致：expected={sorted(evidence_expected_codes)} "
            f"actual={sorted(scope_codes)}",
        )

        database_ids: set[int] | None = None
        database_usernames_verified: bool | None = None
        if database_url:
            session_usernames = {
                row["username"] for row in role_sessions.values()
            }
            database_ids, found_usernames = query_database_snapshot(
                database_url, session_usernames
            )
            require(
                found_usernames == session_usernames,
                f"登录响应账号与数据库账号不一致："
                f"missing={sorted(session_usernames - found_usernames)} "
                f"unexpected={sorted(found_usernames - session_usernames)}",
            )
            database_usernames_verified = True
        elif clean_database:
            raise RuntimeError(
                "清洁库模式必须通过 --database-url 或 DATABASE_URL/INTEGRATION_DATABASE_URL 提供数据库连接"
            )

        dashboard_total = int(dashboard["kpi"]["total_theses"])
        scope_expectation = validate_scope_expectations(
            evidence_ids=evidence_expected_ids,
            scope_ids=scope_ids,
            dashboard_total=dashboard_total,
            database_ids=database_ids,
            clean_database=clean_database,
        )
        scope_expectation.update(
            {
                "expected_thesis_ids": sorted(evidence_expected_ids),
                "expected_thesis_codes": sorted(evidence_expected_codes),
                "scope_api_thesis_ids": sorted(scope_ids),
                "scope_api_thesis_codes": sorted(scope_codes),
            }
        )

        ranking_by_school = {
            int(item["school_id"]): item
            for item in dashboard.get("school_ranking") or []
        }
        scope_rankings: dict[str, dict[str, Any]] = {}
        for label, school_id, items in (
            ("main", main_school_id, main_scope_items),
            ("failure", failure_school_id, failure_scope_items),
        ):
            expected_ranking = expected_school_ranking(items)
            actual_ranking = ranking_by_school.get(school_id)
            require(
                actual_ranking is not None,
                f"省端大屏排行缺少 {label} 学校 scope：school_id={school_id}",
            )
            for key, expected_value in expected_ranking.items():
                require(
                    actual_ranking.get(key) == expected_value,
                    f"省端大屏 {label} 学校排行字段 {key} 不一致："
                    f"expected={expected_value} actual={actual_ranking.get(key)}",
                )
            scope_rankings[label] = {
                "school_id": school_id,
                "expected": expected_ranking,
                "actual": actual_ranking,
            }
        expected_school_count = len({main_school_id, failure_school_id})
        require(
            int(dashboard["kpi"]["school_count"]) >= expected_school_count,
            f"省端学校数未包含本次 {expected_school_count} 个学校 scope",
        )
        if clean_database:
            require(
                int(dashboard["kpi"]["school_count"]) == expected_school_count,
                f"清洁库省端学校数应等于 {expected_school_count}，实际 "
                f"{dashboard['kpi']['school_count']}",
            )

    asset_dir = frontend_dir / "dist" / "assets"
    asset_names = [path.name for path in asset_dir.glob("*.js")]
    chunk_checks = {
        prefix: any(name.startswith(prefix) for name in asset_names)
        for prefix in REQUIRED_CHUNK_PREFIXES
    }
    require(all(chunk_checks.values()), f"构建产物缺少关键页面 chunk：{chunk_checks}")

    evidence = {
        "scenario": "production_build_preview_proxy_smoke",
        "status": "passed",
        "executed_at": datetime.now(timezone(timedelta(hours=8))).isoformat(),
        "preview_url": preview_url,
        "backend_health_via_preview_proxy": health,
        "spa_routes": route_results,
        "entry_asset": {
            "path": main_asset,
            "bytes": len(asset_resp.content),
            "content_type": asset_resp.headers.get("content-type"),
        },
        "role_sessions": role_sessions,
        "role_session_usernames_match_login_response": True,
        "database_usernames_verified": database_usernames_verified,
        "scope_expectations": {
            **scope_expectation,
            "clean_database": clean_database,
            "school_rankings": scope_rankings,
        },
        "representative_api_checks": {
            "province_dashboard_total_theses": dashboard["kpi"]["total_theses"],
            "main_thesis_code_via_jwc_proxy": main_thesis_code,
            "main_thesis_id_via_college_proxy": main_thesis_id,
            "leader_result_contains_main_thesis": True,
            "expert_assignment_count": expert_assignments["total"],
            "failure_branch_codes_via_jwc_proxy": sorted(failure_codes),
            "closed_rectifications_via_college_proxy": failure_rectifications["total"],
        },
        "build_chunks": chunk_checks,
        "limitations": [
            "浏览器访问宿主不可用，未执行人工点击式截图复验；本项验证覆盖构建产物静态服务、SPA 路由、/api 代理和七组角色会话。",
            "Vite 构建提示 DashboardView 与入口 bundle 大于 500 kB，为性能提示，不阻断功能。",
        ],
    }
    evidence_path.parent.mkdir(parents=True, exist_ok=True)
    evidence_path.write_text(
        json.dumps(sanitize_value(evidence), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "scenario": evidence["scenario"],
                "status": evidence["status"],
                "routes": len(route_results),
                "roles": len(evidence["role_sessions"]),
                "expected_province_total": scope_expectation[
                    "expected_from_current_run"
                ],
                "actual_province_total": scope_expectation["actual_dashboard_total"],
                "clean_database_verified": scope_expectation[
                    "clean_database_verified"
                ],
                "database_usernames_verified": database_usernames_verified,
                "entry_asset_bytes": len(asset_resp.content),
                "evidence": str(evidence_path),
            },
            ensure_ascii=False,
        )
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="YYY-22 构建产物部署冒烟")
    parser.add_argument("--preview-url", default="http://127.0.0.1:4173")
    parser.add_argument("--frontend-dir", default="frontend")
    parser.add_argument(
        "--main-evidence",
        default="docs/yyy22-integration-evidence/main-flow.json",
    )
    parser.add_argument(
        "--rectification-evidence",
        default="docs/yyy22-integration-evidence/rectification-flows.json",
    )
    parser.add_argument(
        "--evidence",
        default="docs/yyy22-integration-evidence/deployment-smoke.json",
    )
    parser.add_argument(
        "--database-url",
        default=(
            os.environ.get("INTEGRATION_DATABASE_URL")
            or os.environ.get("DATABASE_URL")
            or None
        ),
        help="可选真实 MySQL 连接；清洁库模式必须提供",
    )
    parser.add_argument(
        "--clean-database",
        action="store_true",
        help="断言实库/省端仅包含本次主链路与四分支的论文集合",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        run_smoke(
            args.preview_url,
            Path(args.frontend_dir),
            main_evidence=load_evidence(Path(args.main_evidence)),
            rectification_evidence=load_evidence(Path(args.rectification_evidence)),
            evidence_path=Path(args.evidence),
            database_url=args.database_url,
            clean_database=args.clean_database,
        )
        return 0
    except Exception as exc:
        traceback.print_exc()
        print(f"DEPLOYMENT_SMOKE_FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
