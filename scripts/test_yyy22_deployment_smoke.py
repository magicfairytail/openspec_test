"""YYY-22 部署冒烟纯函数回归测试。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from yyy22_business_integration import IntegrationFailure
from yyy22_deployment_smoke import (
    build_role_session_evidence,
    expected_school_ranking,
    tagged_username,
    validate_scope_expectations,
)


def test_role_session_evidence_uses_actual_login_usernames() -> None:
    login_users = {
        "institute_admin": {"username": "admin", "role": "institute_admin"},
        "academic_affairs_main": {
            "username": "jwc_clean_main_1225",
            "role": "academic_affairs",
        },
        "college_main": {"username": "col_clean_main_1225", "role": "college"},
        "academic_affairs_failure": {
            "username": "jwc_r_clean_fail_1225",
            "role": "academic_affairs",
        },
        "college_failure": {"username": "col_r_clean_fail_1225", "role": "college"},
        "expert_leader": {"username": "leader_01", "role": "expert_leader"},
        "expert": {"username": "exp1_clean_main_1225", "role": "expert"},
    }
    sessions = build_role_session_evidence(login_users)

    assert sessions["academic_affairs_main"]["username"] == tagged_username(
        "jwc", "clean-main-1225"
    )
    assert sessions["academic_affairs_failure"]["username"] == tagged_username(
        "jwc_r", "clean-fail-1225"
    )
    assert all("-" not in row["username"] for row in sessions.values())
    assert all(row == login_users[key] for key, row in sessions.items())


def test_clean_database_scope_total_is_derived_from_current_run() -> None:
    expected_ids = {1, 2, 3, 4, 5}
    result = validate_scope_expectations(
        evidence_ids=expected_ids,
        scope_ids=expected_ids,
        dashboard_total=5,
        database_ids=expected_ids,
        clean_database=True,
    )

    assert result["expected_from_current_run"] == 5
    assert result["actual_dashboard_total"] == 5
    assert result["database_non_draft_thesis_ids"] == [1, 2, 3, 4, 5]
    assert result["clean_database_verified"] is True


@pytest.mark.parametrize(
    ("dashboard_total", "database_ids"),
    [
        (11, {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11}),
        (11, {1, 2, 3, 4, 5}),
        (4, {1, 2, 3, 4}),
        (5, {1, 2, 3, 4, 5, 6}),
    ],
)
def test_clean_database_rejects_history_or_missing_scope(
    dashboard_total: int,
    database_ids: set[int],
) -> None:
    scope_ids = {1, 2, 3, 4, 5}
    with pytest.raises(IntegrationFailure):
        validate_scope_expectations(
            evidence_ids=scope_ids,
            scope_ids=scope_ids,
            dashboard_total=dashboard_total,
            database_ids=database_ids,
            clean_database=True,
        )


def test_non_clean_database_accepts_history_without_hardcoded_eleven() -> None:
    expected_ids = {1, 2, 3, 4, 5}
    historical_ids = expected_ids | {6, 7, 8, 9, 10, 11}
    result = validate_scope_expectations(
        evidence_ids=expected_ids,
        scope_ids=expected_ids,
        dashboard_total=len(historical_ids),
        database_ids=historical_ids,
        clean_database=False,
    )

    assert result["expected_from_current_run"] == 5
    assert result["actual_dashboard_total"] == 11
    assert result["clean_database_verified"] is False


def test_expected_school_ranking_uses_scope_latest_feedback() -> None:
    items = [
        {
            "thesis_id": 1,
            "status": "PASSED",
            "latest_feedback": {"is_passed": True},
        },
        {
            "thesis_id": 2,
            "status": "RECTIFIED_CLOSED",
            "latest_feedback": {"is_passed": False},
        },
        {
            "thesis_id": 3,
            "status": "RECTIFIED_CLOSED",
            "latest_feedback": {"is_passed": False},
        },
        {
            "thesis_id": 4,
            "status": "RECTIFIED_CLOSED",
            "latest_feedback": {"is_passed": False},
        },
    ]

    assert expected_school_ranking(items) == {
        "count": 4,
        "total_theses": 4,
        "sampled_count": 4,
        "passed_count": 1,
        "published_count": 4,
        "pass_rate": 25.0,
    }
