#!/usr/bin/env python3
"""YYY-22 构建产物部署冒烟：验证 Vite preview、SPA 路由、静态资源与 /api 代理。"""

from __future__ import annotations

import argparse
import json
import re
import sys
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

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


def load_evidence(path: Path) -> dict[str, Any]:
    require(path.is_file(), f"缺少联调证据文件：{path}")
    return json.loads(path.read_text(encoding="utf-8"))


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
) -> None:
    main_tag = str(main_evidence["run_tag"])
    failure_tag = str(rectification_evidence["run_tag"])
    main_ids = main_evidence["identifiers"]
    failure_branches = rectification_evidence["identifiers"]["branches"]
    main_thesis_id = int(main_ids["thesis_id"])
    main_thesis_code = str(main_ids["thesis_code"])
    failure_codes = {str(item["thesis_code"]) for item in failure_branches.values()}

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

        admin_token, _ = login(
            client,
            account="admin",
            password=DEFAULT_DEV_PASSWORD,
            expected_role="institute_admin",
        )
        jwc_main_token, _ = login(
            client,
            account=f"jwc_{main_tag}".replace("-", "_")[:60],
            password=NEW_ACCOUNT_PASSWORD,
            expected_role="academic_affairs",
        )
        college_main_token, _ = login(
            client,
            account=f"col_{main_tag}".replace("-", "_")[:60],
            password=NEW_ACCOUNT_PASSWORD,
            expected_role="college",
        )
        jwc_failure_token, _ = login(
            client,
            account=f"jwc_r_{failure_tag}".replace("-", "_")[:60],
            password=NEW_ACCOUNT_PASSWORD,
            expected_role="academic_affairs",
        )
        college_failure_token, _ = login(
            client,
            account=f"col_r_{failure_tag}".replace("-", "_")[:60],
            password=NEW_ACCOUNT_PASSWORD,
            expected_role="college",
        )
        leader_token, _ = login(
            client,
            account="leader_01",
            password=DEFAULT_DEV_PASSWORD,
            expected_role="expert_leader",
        )
        expert_main_token, _ = login(
            client,
            account=f"exp1_{main_tag}".replace("-", "_")[:60],
            password=NEW_ACCOUNT_PASSWORD,
            expected_role="expert",
        )

        dashboard = api_data(
            client,
            admin_token,
            "/api/v1/institute/dashboard/overview",
            params={"graduation_year": 2026},
        )
        require(dashboard["kpi"]["total_theses"] >= 11, "省端大屏未返回联调论文")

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
        "role_sessions": {
            "institute_admin": {"username": "admin", "role": "institute_admin"},
            "academic_affairs_main": {"username": f"jwc_{main_tag}", "role": "academic_affairs"},
            "college_main": {"username": f"col_{main_tag}", "role": "college"},
            "academic_affairs_failure": {
                "username": f"jwc_r_{failure_tag}",
                "role": "academic_affairs",
            },
            "college_failure": {"username": f"col_r_{failure_tag}", "role": "college"},
            "expert_leader": {"username": "leader_01", "role": "expert_leader"},
            "expert": {"username": f"exp1_{main_tag}", "role": "expert"},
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
        )
        return 0
    except Exception as exc:
        traceback.print_exc()
        print(f"DEPLOYMENT_SMOKE_FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
