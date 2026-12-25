#!/usr/bin/env python3
"""YYY-22 省/校/院统计口径核对：逐字段比较 API 响应与 MySQL 实库聚合。"""

from __future__ import annotations

import argparse
import json
import re
import sys
import traceback
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from yyy22_business_integration import (
    DEFAULT_ARTIFACT_ROOT,
    DEFAULT_DATABASE_URL,
    DEFAULT_DEV_PASSWORD,
    NEW_ACCOUNT_PASSWORD,
    IntegrationRun,
    require,
    sanitize_value,
)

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
SUBMITTED_INSTITUTE_STATUSES = {"SUBMITTED", *SAMPLED_STATUSES}
REVIEWING_STATUSES = {"REVIEWING", "REVIEWED_PENDING"}
RECHECKING_STATUSES = {"SAMPLED", "REVIEWING", "REVIEWED_PENDING"}
REVIEWED_STATUSES = {
    "REVIEWED_PENDING",
    "PASSED",
    "FAILED",
    "RECHECK_APPLIED",
    "RECTIFYING",
    "RECTIFIED",
    "RECTIFIED_CLOSED",
}


@dataclass
class ScopeActual:
    school_id: int
    college_id: int
    jwc_token: str
    college_token: str
    jwc_username: str
    college_username: str


def load_scope(
    run: IntegrationRun,
    *,
    jwc_username: str,
    college_username: str,
    label: str,
) -> ScopeActual:
    rows = run.query_rows(
        """
        SELECT id, username, role, school_id, college_id
        FROM sys_users WHERE username IN (:jwc_username, :college_username)
        """,
        {"jwc_username": jwc_username, "college_username": college_username},
    )
    by_username = {row["username"]: row for row in rows}
    require(
        jwc_username in by_username and college_username in by_username,
        f"{label} 联调账号不存在：{rows}",
    )
    jwc = by_username[jwc_username]
    college = by_username[college_username]
    jwc_token, _ = run.login(
        jwc_username, NEW_ACCOUNT_PASSWORD, label=f"登录统计核对：{label} 教务处"
    )
    college_token, _ = run.login(
        college_username, NEW_ACCOUNT_PASSWORD, label=f"登录统计核对：{label} 学院"
    )
    return ScopeActual(
        school_id=int(jwc["school_id"]),
        college_id=int(college["college_id"]),
        jwc_token=jwc_token,
        college_token=college_token,
        jwc_username=jwc_username,
        college_username=college_username,
    )


def latest_feedbacks(rows: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    latest: dict[int, dict[str, Any]] = {}
    for row in rows:
        thesis_id = int(row["thesis_id"])
        current = latest.get(thesis_id)
        if current is None or int(row["round_no"]) > int(current["round_no"]):
            latest[thesis_id] = row
    return latest


def feedback_passed(feedback: dict[str, Any]) -> bool:
    grade = str(feedback.get("grade_snapshot") or "").strip().upper()
    if grade in {"A", "B", "C"}:
        return True
    if grade == "D":
        return False
    return feedback.get("status_snapshot") == "PASSED"


def build_expected(
    theses: list[dict[str, Any]],
    feedbacks: dict[int, dict[str, Any]],
) -> dict[str, int]:
    published = [item for item in theses if int(item["id"]) in feedbacks]
    passed = sum(1 for item in published if feedback_passed(feedbacks[int(item["id"])]))
    published_count = len(published)
    scores = [Decimal(item["avg_score"]) for item in theses if item["avg_score"] is not None]
    plagiarism = [
        Decimal(item["plagiarism_rate"])
        for item in theses
        if item["plagiarism_rate"] is not None
    ]
    return {
        "total_theses": len(theses),
        "sampled_count": sum(1 for item in theses if item["status"] in SAMPLED_STATUSES),
        "published_count": published_count,
        "passed_count": passed,
        "failed_count": published_count - passed,
        "pass_rate": round(passed / published_count * 100, 2) if published_count else 0.0,
        "reviewing_count": sum(1 for item in theses if item["status"] in REVIEWING_STATUSES),
        "rectified_closed_count": sum(
            1 for item in theses if item["status"] == "RECTIFIED_CLOSED"
        ),
        "rechecking_total": sum(
            1
            for item in theses
            if item["review_type"] == "recheck" and item["status"] in RECHECKING_STATUSES
        ),
        "school_count": len({int(item["school_id"]) for item in theses}),
        "avg_score": round(sum(scores) / len(scores), 2) if scores else 0.0,
        "avg_plagiarism_rate": round(sum(plagiarism) / len(plagiarism), 2) if plagiarism else 0.0,
    }


def build_school_summary(
    theses: list[dict[str, Any]],
    feedbacks: dict[int, dict[str, Any]],
) -> dict[str, int]:
    return {
        "draft_total": sum(1 for item in theses if item["status"] == "DRAFT"),
        "submitted_to_school_total": sum(1 for item in theses if item["status"] != "DRAFT"),
        "submitted_to_institute_total": sum(
            1 for item in theses if item["status"] in SUBMITTED_INSTITUTE_STATUSES
        ),
        "sampled_total": sum(1 for item in theses if item["status"] in SAMPLED_STATUSES),
        "not_sampled_total": sum(1 for item in theses if item["status"] == "NOT_SAMPLED"),
        "reviewed_total": sum(1 for item in theses if int(item["id"]) in feedbacks),
        "rechecking_total": sum(
            1
            for item in theses
            if item["review_type"] == "recheck" and item["status"] in RECHECKING_STATUSES
        ),
    }


def build_college_summary(
    theses: list[dict[str, Any]],
    feedbacks: dict[int, dict[str, Any]],
) -> dict[str, int]:
    school = build_school_summary(theses, feedbacks)
    return {
        "draft_total": school["draft_total"],
        "submitted_to_school_total": school["submitted_to_school_total"],
        "sampled_total": school["sampled_total"],
        "not_sampled_total": school["not_sampled_total"],
        "reviewed_total": school["reviewed_total"],
        "rechecking_total": school["rechecking_total"],
        "returned_total": sum(1 for item in theses if item["status"] == "RETURNED"),
        "rectifying_total": sum(1 for item in theses if item["status"] == "RECTIFYING"),
    }


def compare_dict(label: str, expected: dict[str, Any], actual: dict[str, Any]) -> None:
    def values_equal(left: Any, right: Any) -> bool:
        if (
            not isinstance(left, bool)
            and not isinstance(right, bool)
            and isinstance(left, (int, float, Decimal))
            and isinstance(right, (int, float, Decimal))
        ):
            return Decimal(str(left)) == Decimal(str(right))
        return left == right

    mismatches = {
        key: {"expected": expected.get(key), "actual": actual.get(key)}
        for key in expected
        if not values_equal(expected.get(key), actual.get(key))
    }
    require(not mismatches, f"{label} 统计不一致：{mismatches}")


def run_stats_check(
    run: IntegrationRun,
    *,
    main_tag: str,
    failure_tag: str,
) -> None:
    admin_token, _ = run.login("admin", DEFAULT_DEV_PASSWORD, label="登录统计核对：评估院管理员")
    main_jwc = f"jwc_{main_tag}".replace("-", "_")[:60]
    main_college = f"col_{main_tag}".replace("-", "_")[:60]
    failure_jwc = f"jwc_r_{failure_tag}".replace("-", "_")[:60]
    failure_college = f"col_r_{failure_tag}".replace("-", "_")[:60]
    main_scope = load_scope(
        run,
        jwc_username=main_jwc,
        college_username=main_college,
        label="合格论文主链路",
    )
    failure_scope = load_scope(
        run,
        jwc_username=failure_jwc,
        college_username=failure_college,
        label="不合格论文分支",
    )

    all_scope_theses = run.query_rows(
        """
        SELECT id, school_id, college_id, status, review_type, avg_score,
               plagiarism_rate, submitted_at, created_at
        FROM theses
        WHERE is_deleted = 0 AND graduation_year = 2026
        ORDER BY id
        """
    )
    dashboard_theses = [
        item for item in all_scope_theses if item["status"] != "DRAFT"
    ]
    all_feedback_rows = run.query_rows(
        """
        SELECT sf.thesis_id, sf.round_no, sf.grade_snapshot, sf.status_snapshot,
               sf.avg_score_snapshot
        FROM school_feedbacks sf
        JOIN theses t ON t.id = sf.thesis_id
        WHERE t.is_deleted = 0 AND t.graduation_year = 2026
        ORDER BY sf.thesis_id, sf.round_no
        """
    )
    all_feedbacks = latest_feedbacks(all_feedback_rows)
    dashboard_thesis_ids = {int(item["id"]) for item in dashboard_theses}
    dashboard_feedbacks = {
        thesis_id: feedback
        for thesis_id, feedback in all_feedbacks.items()
        if thesis_id in dashboard_thesis_ids
    }
    expected_kpi = build_expected(dashboard_theses, dashboard_feedbacks)
    expected_kpi["expert_count"] = int(
        run.query_scalar(
            """
            SELECT COUNT(*) FROM sys_users
            WHERE status = 1 AND role IN ('expert', 'expert_leader')
            """
        )
        or 0
    )
    expected_kpi["recheck_count"] = int(
        run.query_scalar(
            """
            SELECT COUNT(*) FROM recheck_requests rr
            JOIN theses t ON t.id = rr.thesis_id
            WHERE t.is_deleted = 0 AND t.graduation_year = 2026
            """
        )
        or 0
    )

    dashboard_resp = run.api(
        "GET",
        "/api/v1/institute/dashboard/overview",
        token=admin_token,
        params={"graduation_year": 2026},
        label="省端评估院大屏统计",
    )
    dashboard = run.data(dashboard_resp)
    actual_kpi = dashboard["kpi"]
    compare_dict("省端大屏 KPI", expected_kpi, actual_kpi)

    expected_grade_counts = Counter(
        str(feedback.get("grade_snapshot") or "").upper()
        for feedback in dashboard_feedbacks.values()
    )
    actual_grade_counts = {
        item["grade"]: int(item["count"])
        for item in dashboard.get("grade_distribution") or []
    }
    for grade in ("A", "B", "C", "D"):
        require(
            actual_grade_counts.get(grade, 0) == expected_grade_counts.get(grade, 0),
            f"等级分布不一致：{grade} expected={expected_grade_counts.get(grade, 0)} "
            f"actual={actual_grade_counts.get(grade, 0)}",
        )

    ranking_by_school = {
        int(item["school_id"]): item for item in dashboard.get("school_ranking") or []
    }
    scopes: dict[str, tuple[ScopeActual, dict[str, Any]]] = {}
    for label, scope in (("main", main_scope), ("failure", failure_scope)):
        scope_theses = [
            item
            for item in all_scope_theses
            if int(item["school_id"]) == scope.school_id
        ]
        scope_dashboard_theses = [
            item for item in scope_theses if item["status"] != "DRAFT"
        ]
        scope_feedbacks = {
            thesis_id: feedback
            for thesis_id, feedback in all_feedbacks.items()
            if any(int(item["id"]) == thesis_id for item in scope_theses)
        }
        published = [
            item
            for item in scope_dashboard_theses
            if int(item["id"]) in scope_feedbacks
        ]
        passed = sum(
            1 for item in published if feedback_passed(scope_feedbacks[int(item["id"])])
        )
        expected_ranking = {
            "count": len(scope_dashboard_theses),
            "total_theses": len(scope_dashboard_theses),
            "sampled_count": sum(
                1
                for item in scope_dashboard_theses
                if item["status"] in SAMPLED_STATUSES
            ),
            "passed_count": passed,
            "published_count": len(published),
            "pass_rate": round(passed / len(published) * 100, 2) if published else 0.0,
        }
        actual_ranking = ranking_by_school.get(scope.school_id)
        require(actual_ranking is not None, f"{label} 学校未出现在省端排行：{scope.school_id}")
        for key, value in expected_ranking.items():
            require(
                actual_ranking.get(key) == value,
                f"{label} 学校排行字段 {key} 不一致："
                f"expected={value} actual={actual_ranking.get(key)}",
            )
        scopes[label] = (
            scope,
            {
                "theses": scope_theses,
                "feedbacks": scope_feedbacks,
                "expected_ranking": expected_ranking,
                "actual_ranking": actual_ranking,
            },
        )

    scope_results: dict[str, dict[str, Any]] = {}
    for label, (scope, scope_data) in scopes.items():
        expected_school = build_school_summary(
            scope_data["theses"], scope_data["feedbacks"]
        )
        actual_school = run.data(
            run.api(
                "GET",
                "/api/v1/academic-affairs/results/summary",
                token=scope.jwc_token,
                params={"graduation_year": 2026},
                label=f"{label} 学校结果统计摘要",
            )
        )
        compare_dict(f"{label} 校级摘要", expected_school, actual_school)

        expected_college = build_college_summary(
            scope_data["theses"], scope_data["feedbacks"]
        )
        actual_college = run.data(
            run.api(
                "GET",
                "/api/v1/college/results/summary",
                token=scope.college_token,
                params={"graduation_year": 2026},
                label=f"{label} 学院结果统计摘要",
            )
        )
        compare_dict(f"{label} 院级摘要", expected_college, actual_college)
        require(
            expected_school["draft_total"] + expected_school["submitted_to_school_total"]
            == expected_college["draft_total"] + expected_college["submitted_to_school_total"],
            f"{label} 校院论文总数口径不一致",
        )

        batch_ids = run.query_rows(
            """
            SELECT DISTINCT sampling_batch_id
            FROM theses
            WHERE school_id = :school_id AND sampling_batch_id IS NOT NULL
            ORDER BY sampling_batch_id
            """,
            {"school_id": scope.school_id},
        )
        scope_results[label] = {
            "school_id": scope.school_id,
            "college_id": scope.college_id,
            "sampling_batch_ids": [int(row["sampling_batch_id"]) for row in batch_ids],
            "school_summary": actual_school,
            "college_summary": actual_college,
            "expected_school_summary": expected_school,
            "expected_college_summary": expected_college,
            "dashboard_ranking": scope_data["actual_ranking"],
        }

    recent_batch_ids = {int(item["id"]) for item in dashboard.get("recent_batches") or []}
    for label in ("main", "failure"):
        for batch_id in scope_results[label]["sampling_batch_ids"]:
            require(
                batch_id in recent_batch_ids,
                f"{label} 批次 {batch_id} 未出现在省端最近批次：{recent_batch_ids}",
            )

    month_key = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m")
    expected_month = {
        "theses": len(dashboard_theses),
        "submitted_count": len(dashboard_theses),
        "sampled_count": sum(
            1 for item in dashboard_theses if item["status"] in SAMPLED_STATUSES
        ),
        "reviewed_count": sum(
            1
            for item in dashboard_theses
            if item["status"] in REVIEWED_STATUSES
            or int(item["id"]) in dashboard_feedbacks
        ),
    }
    month_row = next(
        (
            item
            for item in dashboard.get("monthly_trend") or []
            if item.get("month") == month_key
        ),
        None,
    )
    require(month_row is not None, f"省端月度趋势缺少 {month_key}")
    for key, value in expected_month.items():
        require(month_row.get(key) == value, f"月度趋势 {key} 不一致：{month_row}")

    evidence = {
        "scenario": "province_school_college_statistics_reconciliation",
        "status": "passed",
        "executed_at": datetime.now(timezone(timedelta(hours=8))).isoformat(),
        "main_tag": main_tag,
        "failure_tag": failure_tag,
        "base_url": run.base_url,
        "province": {
            "expected_kpi": expected_kpi,
            "actual_kpi": actual_kpi,
            "grade_distribution": actual_grade_counts,
            "month": month_key,
            "monthly_trend_row": month_row,
            "recent_batch_ids": sorted(recent_batch_ids),
        },
        "scopes": scope_results,
        "steps": run.steps,
        "database_snapshot": {
            "non_draft_theses": len(dashboard_theses),
            "latest_feedback_theses": len(all_feedbacks),
            "feedback_rows": len(all_feedback_rows),
        },
        "notes": [
            "API 返回值逐字段与按冻结口径独立计算的 MySQL 聚合结果比较。",
            "校级摘要的 submitted_to_school_total 与院级总数一致。",
            "省端 KPI、等级分布、高校排行、最近批次与月度趋势均与实库数据一致。",
        ],
    }
    run.evidence_path.write_text(
        json.dumps(sanitize_value(evidence), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            sanitize_value(
                {
                    "scenario": evidence["scenario"],
                    "status": evidence["status"],
                    "province_kpi": actual_kpi,
                    "main_scope": scope_results["main"],
                    "failure_scope": scope_results["failure"],
                    "evidence": str(run.evidence_path),
                }
            ),
            ensure_ascii=False,
        )
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="YYY-22 省/校/院统计核对")
    parser.add_argument("--main-tag", required=True)
    parser.add_argument("--failure-tag", required=True)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--database-url",
        default=(
            __import__("os").environ.get("INTEGRATION_DATABASE_URL")
            or DEFAULT_DATABASE_URL
        ),
    )
    parser.add_argument(
        "--evidence",
        default="docs/yyy22-integration-evidence/statistics-reconciliation.json",
    )
    parser.add_argument("--artifact-root", default=DEFAULT_ARTIFACT_ROOT)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    run = IntegrationRun(
        base_url=args.base_url.rstrip("/"),
        database_url=args.database_url,
        run_tag="stats",
        artifact_root=Path(args.artifact_root),
        evidence_path=Path(args.evidence),
    )
    try:
        run_stats_check(
            run,
            main_tag=re.sub(r"[^A-Za-z0-9_-]", "-", args.main_tag),
            failure_tag=re.sub(r"[^A-Za-z0-9_-]", "-", args.failure_tag),
        )
        return 0
    except Exception as exc:
        traceback.print_exc()
        print(f"INTEGRATION_FAILED: {exc}", file=sys.stderr)
        return 1
    finally:
        run.close()


if __name__ == "__main__":
    raise SystemExit(main())
