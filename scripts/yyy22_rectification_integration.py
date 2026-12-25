#!/usr/bin/env python3
"""YYY-22 不合格论文、复审、整改与结批的真实业务联调脚本。

覆盖四条业务分支：
1. 初审不通过 -> 直接整改 -> 验收退回重改 -> 验收关闭；
2. 初审不通过 -> 申请复审 -> 评估院批准 -> 第 2 轮通过 -> PASSED；
3. 初审不通过 -> 申请复审 -> 评估院驳回 -> 整改 -> 验收关闭；
4. 初审不通过 -> 申请复审 -> 评估院批准 -> 第 2 轮仍不通过 -> 整改 ->
   退回重改 -> 验收关闭；
最后确认批次在所有抽中论文达到终态后正常结批。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import traceback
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
    build_rubric_payload,
    make_pdf,
    require,
    sanitize_value,
)


@dataclass
class FlowContext:
    admin_token: str
    leader_token: str
    jwc_token: str
    college_token: str
    school_id: int
    school_code: str
    school_name: str
    college_id: int
    rubric_id: int
    experts: list[dict[str, Any]]


def phone_for(tag: str, index: int) -> str:
    digest = hashlib.sha256(f"{tag}:{index}".encode()).hexdigest()
    value = 10_000_000 + int(digest[:8], 16) % 89_999_999
    return f"139{value:08d}"


def update_password_and_login(
    run: IntegrationRun,
    *,
    username: str,
    initial_password: str,
    label: str,
) -> tuple[str, dict[str, Any]]:
    temp_token, temp_user = run.login(
        username, initial_password, label=f"登录：{label}临时密码"
    )
    require(
        temp_user["onboarding_required_type"] == "change_password",
        f"{label}首次登录未进入改密引导",
    )
    run.change_password(temp_token, username, initial_password, NEW_ACCOUNT_PASSWORD)
    return run.login(username, NEW_ACCOUNT_PASSWORD, label=f"改密后重新登录：{label}")


def setup_context(run: IntegrationRun, tag: str) -> FlowContext:
    digest = hashlib.sha256(tag.encode("utf-8")).hexdigest()
    admin_token, _ = run.login("admin", DEFAULT_DEV_PASSWORD, label="登录：评估院管理员")
    leader_token, _ = run.login("leader_01", DEFAULT_DEV_PASSWORD, label="登录：专家组组长")

    rubric_resp = run.api(
        "POST",
        "/api/v1/institute/rubrics",
        token=admin_token,
        json=build_rubric_payload(f"RF-{tag}"),
        label="评估院建立不合格流程评审模板",
    )
    rubric_id = int(run.data(rubric_resp)["id"])

    jwc_username = f"jwc_r_{tag}".replace("-", "_")[:60]
    school_code = f"SR{tag}".replace("-", "").upper()[:40]
    school_name = f"YYY22不合格联调大学-{tag}"
    jwc_resp = run.api(
        "POST",
        "/api/v1/institute/accounts",
        token=admin_token,
        json={
            "username": jwc_username,
            "real_name": "YYY22整改联调教务处",
            "role": "academic_affairs",
            "phone": phone_for(tag, 1),
            "email": f"{jwc_username}@y22.example.cn",
            "city_code": "510100",
            "school_code": school_code,
            "school_name": school_name,
        },
        label="评估院建立不合格流程新校账号",
    )
    jwc_account = run.data(jwc_resp)
    school_id = int(jwc_account["school_id"])
    jwc_token, jwc_user = update_password_and_login(
        run,
        username=jwc_username,
        initial_password=jwc_account["temp_password"],
        label="不合格流程教务处",
    )
    require(jwc_user["onboarding_required_type"] == "school_profile", "教务处未进入学校建档引导")

    profile_resp = run.api(
        "PUT",
        "/api/v1/academic-affairs/school-profile",
        token=jwc_token,
        json={
            "school_name": school_name,
            "province": "四川省",
            "city_code": "510100",
            "city_address": "成都市整改联调大道22号",
            "student_count": 18000,
        },
        label="教务处完善不合格流程学校档案",
    )
    require(run.data(profile_resp)["profile_completed"] is True, "学校档案未完成")

    college_username = f"col_r_{tag}".replace("-", "_")[:60]
    college_resp = run.api(
        "POST",
        "/api/v1/academic-affairs/colleges",
        token=jwc_token,
        json={
            "college_code": f"CR{tag}".replace("-", "").upper()[:40],
            "college_name": "YYY22整改联调学院",
            "contact_name": "整改联调秘书",
            "contact_phone": "028-88220033",
        },
        label="教务处建立整改联调学院",
    )
    college_id = int(run.data(college_resp)["id"])
    account_resp = run.api(
        "POST",
        "/api/v1/academic-affairs/college-accounts",
        token=jwc_token,
        json={
            "username": college_username,
            "real_name": "YYY22整改联调学院秘书",
            "college_id": college_id,
            "phone": phone_for(tag, 2),
            "email": f"{college_username}@y22.example.cn",
        },
        label="教务处建立整改联调学院账号",
    )
    college_account = run.data(account_resp)
    college_token, _ = update_password_and_login(
        run,
        username=college_username,
        initial_password=college_account["temp_password"],
        label="整改联调学院",
    )

    experts: list[dict[str, Any]] = []
    for index, (suffix, organization) in enumerate(
        [("甲", "YYY22整改联调专家机构甲"), ("乙", "YYY22整改联调专家机构乙")], start=1
    ):
        username = f"exp{index}_r_{tag}".replace("-", "_")[:60]
        real_name = f"YYY22整改联调专家{suffix}"
        expert_phone = phone_for(tag, 20 + index)
        expert_email = f"{username}@y22.example.cn"
        create_resp = run.api(
            "POST",
            "/api/v1/institute/accounts",
            token=admin_token,
            json={
                "username": username,
                "real_name": real_name,
                "role": "expert",
                "phone": expert_phone,
                "email": expert_email,
                "is_external": True,
                "major_field": "计算机科学与技术",
            },
            label=f"评估院建立整改流程专家{suffix}账号",
        )
        account = run.data(create_resp)
        expert_token, expert_user = update_password_and_login(
            run,
            username=username,
            initial_password=account["temp_password"],
            label=f"整改流程专家{suffix}",
        )
        require(
            expert_user["onboarding_required_type"] == "expert_onboarding",
            f"整改流程专家{suffix}未进入建档引导",
        )
        bank_card = "6222" + f"{int(digest[8:18], 16) + index:012d}"[-12:]
        id_card = f"51010119890101{(int(digest[20:24], 16) + 50 + index) % 10000:04d}"
        onboarding_resp = run.api(
            "POST",
            "/api/v1/expert/onboarding",
            token=expert_token,
            json={
                "real_name": real_name,
                "organization": organization,
                "title": "教授",
                "major_field": "计算机科学与技术",
                "bank_card": bank_card,
                "bank_name": "YYY22整改联调测试银行",
                "id_card": id_card,
            },
            label=f"整改流程专家{suffix}完成建档",
        )
        require(
            run.data(onboarding_resp)["profile_completed"] is True,
            f"整改流程专家{suffix}建档未完成",
        )
        experts.append(
            {
                "label": suffix,
                "username": username,
                "real_name": real_name,
                "token": expert_token,
                "user_id": int(expert_user["id"]),
            }
        )

    return FlowContext(
        admin_token=admin_token,
        leader_token=leader_token,
        jwc_token=jwc_token,
        college_token=college_token,
        school_id=school_id,
        school_code=school_code,
        school_name=school_name,
        college_id=college_id,
        rubric_id=rubric_id,
        experts=experts,
    )


def create_submitted_candidate(
    run: IntegrationRun,
    ctx: FlowContext,
    *,
    tag: str,
    index: int,
    branch_name: str,
) -> dict[str, Any]:
    digest = hashlib.sha256(f"{tag}:{branch_name}:{index}".encode()).hexdigest()
    title = f"YYY22不合格论文-{branch_name}"
    student_name = f"联调学生{index}"
    student_no = f"R{int(digest[:10], 16):010d}"[-16:]
    thesis_resp = run.api(
        "POST",
        "/api/v1/college/theses",
        token=ctx.college_token,
        json={
            "graduation_year": 2026,
            "thesis_type": "毕业论文",
            "discipline_category": "工学",
            "department": "整改联调学院",
            "major": "计算机科学与技术",
            "class_name": "计科2202",
            "student_name": student_name,
            "student_no": student_no,
            "supervisor": "联调整改导师",
            "title": title,
            "abstract": "本文用于验证不合格论文告知、复审、整改与结批的完整业务闭环。",
            "plagiarism_rate": 12.5,
            "blind_confirmed": True,
        },
        label=f"学院创建不合格论文草稿：{branch_name}",
    )
    thesis = run.data(thesis_resp)
    thesis_id = int(thesis["id"])
    thesis_code = str(thesis["thesis_code"])

    for role, filename, content in (
        ("plagiarism_report", "查重报告.pdf", make_pdf(f"plagiarism-{branch_name}")),
        (
            "main_thesis",
            "盲审论文.pdf",
            make_pdf(f"main-{branch_name}", author=student_name, title=title),
        ),
    ):
        run.api(
            "POST",
            f"/api/v1/college/theses/{thesis_id}/files",
            token=ctx.college_token,
            data={"file_role": role},
            files={"file": (filename, content, "application/pdf")},
            label=f"学院上传不合格论文材料：{branch_name}/{role}",
        )
    reconfirm = run.api(
        "PUT",
        f"/api/v1/college/theses/{thesis_id}",
        token=ctx.college_token,
        json={"supervisor": "联调整改导师", "blind_confirmed": True},
        label=f"学院重新确认盲审合规：{branch_name}",
    )
    require(run.data(reconfirm)["blind_confirmed"] is True, "盲审确认未生效")
    submit = run.api(
        "POST",
        f"/api/v1/college/theses/{thesis_id}/submit",
        token=ctx.college_token,
        label=f"学院提交不合格论文至校审：{branch_name}",
    )
    require(run.data(submit)["status"] == "PENDING_SCHOOL", "不合格论文未进入校审")

    queue_resp = run.api(
        "GET",
        "/api/v1/academic-affairs/theses/audit-queue",
        token=ctx.jwc_token,
        params={"keyword": title, "page": 1, "page_size": 100},
        label=f"教务处查找待校审不合格论文：{branch_name}",
    )
    queue_items = list(run.data(queue_resp).get("items") or [])
    queue_item = next((item for item in queue_items if int(item["thesis_id"]) == thesis_id), None)
    require(queue_item is not None, f"校审队列缺少 {branch_name}")
    version = int(
        queue_item.get("submission_version") or queue_item.get("expected_submission_version")
    )
    approve = run.api(
        "POST",
        "/api/v1/academic-affairs/theses/batch-approve",
        token=ctx.jwc_token,
        json={
            "items": [
                {
                    "thesis_id": thesis_id,
                    "expected_submission_version": version,
                }
            ],
            "anonymity_verified": True,
        },
        label=f"教务处审批上报不合格论文：{branch_name}",
    )
    require(run.data(approve)["approved_count"] == 1, f"{branch_name}校审通过数量错误")
    return {
        "th_id": thesis_id,
        "thesis_id": thesis_id,
        "thesis_code": thesis_code,
        "title": title,
        "branch": branch_name,
    }


def dispatch_and_review(
    run: IntegrationRun,
    ctx: FlowContext,
    thesis_id: int,
    *,
    round_no: int,
    scores: list[int],
    comment: str,
    expected_thesis_status: str,
    expected_grade: str,
    expected_avg: Decimal,
) -> dict[str, Any]:
    dispatch_resp = run.api(
        "POST",
        "/api/v1/expert/leader/dispatch",
        token=ctx.leader_token,
        json={
            "thesis_id": thesis_id,
            "dispatch_mode": "manual",
            "expert_user_ids": [item["user_id"] for item in ctx.experts],
            "due_days": 14,
        },
        label=f"组长派发第 {round_no} 轮双盲评审",
    )
    dispatch = run.data(dispatch_resp)
    require(dispatch["thesis_status"] == "REVIEWING", "派发后状态不是 REVIEWING")
    require(int(dispatch["round_no"]) == round_no, f"派发轮次不是第 {round_no} 轮")
    require(dispatch["target_expert_count"] == 2, "派发专家数不是 2")

    assignments: list[int] = []
    for expert, total_score in zip(ctx.experts, scores, strict=True):
        list_resp = run.api(
            "GET",
            "/api/v1/expert/assignments",
            token=expert["token"],
            params={"page": 1, "page_size": 100},
            label=f"专家{expert['label']}查看第 {round_no} 轮待评任务",
        )
        items = list(run.data(list_resp).get("items") or [])
        pending = [
            item
            for item in items
            if item.get("status") == "pending" and item.get("is_submitted") is False
        ]
        require(
            len(pending) == 1,
            f"专家{expert['label']}第 {round_no} 轮待评任务应恰好 1 条，实际 {pending}",
        )
        assignment_id = int(pending[0]["assignment_id"])
        assignments.append(assignment_id)
        detail_resp = run.api(
            "GET",
            f"/api/v1/expert/assignments/{assignment_id}",
            token=expert["token"],
            label=f"专家{expert['label']}打开第 {round_no} 轮匿名评分表",
        )
        item_rows = list(run.data(detail_resp)["rubric"]["items"])
        require(len(item_rows) == 3, "评分表要素数量不是 3")
        score_sum = 0
        score_payload: list[dict[str, Any]] = []
        remaining = total_score
        for item in item_rows:
            max_score = int(float(item["max_score"]))
            value = min(max_score, remaining)
            remaining -= value
            score_sum += value
            score_payload.append(
                {
                    "rubric_item_id": int(item["id"]),
                    "score": value,
                    "remark": "",
                }
            )
        require(remaining == 0, "脚本评分分配超过模板满分")
        submit_resp = run.api(
            "POST",
            f"/api/v1/expert/assignments/{assignment_id}/submit",
            token=expert["token"],
            json={
                "veto_political": False,
                "veto_academic": False,
                "veto_reason": None,
                "comment": comment,
                "item_scores": score_payload,
            },
            label=f"专家{expert['label']}提交第 {round_no} 轮评分",
            detail={"total_score": score_sum, "round_no": round_no},
        )
        require(
            float(run.data(submit_resp)["total_score"]) == float(total_score),
            "专家评分权威汇总与提交分值不一致",
        )

    feedback_resp = run.api(
        "POST",
        f"/api/v1/expert/leader/results/{thesis_id}/feedback",
        token=ctx.leader_token,
        json={
            "expected_round_no": round_no,
            "summary_comment": (
                f"第 {round_no} 轮双盲评审已完成，请学校根据匿名专家意见"
                f"{'持续改进' if expected_thesis_status == 'PASSED' else '认真整改'}。"
            ),
        },
        label=f"组长发布第 {round_no} 轮匿名反馈",
    )
    feedback = run.data(feedback_resp)
    require(
        feedback["thesis_status"] == expected_thesis_status,
        f"第 {round_no} 轮反馈后状态应为 {expected_thesis_status}，实际 {feedback}",
    )

    row = run.query_rows(
        """
        SELECT status, avg_score, final_grade, feedback_version, feedback_pushed,
               review_type, recheck_count
        FROM theses WHERE id = :thesis_id
        """,
        {"thesis_id": thesis_id},
    )[0]
    require(row["status"] == expected_thesis_status, f"论文状态错误：{row}")
    require(Decimal(row["avg_score"]) == expected_avg, f"平均分错误：{row}")
    require(row["final_grade"] == expected_grade, f"最终等级错误：{row}")
    require(int(row["feedback_version"]) == round_no, f"反馈版本错误：{row}")
    require(bool(row["feedback_pushed"]) is True, "反馈未标记已推送")
    return {
        "round_no": round_no,
        "assignments": assignments,
        "avg_score": Decimal(row["avg_score"]),
        "final_grade": row["final_grade"],
        "thesis_status": row["status"],
    }


def apply_recheck(
    run: IntegrationRun,
    ctx: FlowContext,
    thesis_id: int,
    *,
    reason: str,
) -> int:
    response = run.api(
        "POST",
        f"/api/v1/academic-affairs/theses/{thesis_id}/recheck",
        token=ctx.jwc_token,
        json={"reason": reason},
        label="教务处提交复审申请",
    )
    payload = run.data(response)
    require(payload["thesis_status"] == "RECHECK_APPLIED", "复审申请后状态错误")
    return int(payload["recheck_id"])


def decide_recheck(
    run: IntegrationRun,
    ctx: FlowContext,
    recheck_id: int,
    *,
    decision: str,
    comment: str,
) -> dict[str, Any]:
    response = run.api(
        "POST",
        f"/api/v1/institute/rechecks/{recheck_id}/decide",
        token=ctx.admin_token,
        json={"decision": decision, "decision_comment": comment},
        label=f"评估院审批复审：{decision}",
    )
    payload = run.data(response)
    if decision == "approved":
        require(payload["status"] == "approved", "复审审批状态错误")
        require(payload["thesis_status"] == "SAMPLED", "复审批准后未回到 SAMPLED")
        require(payload["review_type"] == "recheck", "复审批准后 review_type 未切换")
        require(int(payload["recheck_count"]) == 1, "复审批准后计次不是 1")
    else:
        require(payload["status"] == "rejected", "复审驳回状态错误")
        require(payload["thesis_status"] == "FAILED", "复审驳回后未恢复 FAILED")
        require(int(payload["recheck_count"]) == 1, "复审驳回不应退还次数")
    return payload


def issue_rectification(
    run: IntegrationRun,
    ctx: FlowContext,
    thesis_id: int,
    *,
    issue_note: str,
) -> int:
    response = run.api(
        "POST",
        f"/api/v1/academic-affairs/theses/{thesis_id}/rectify",
        token=ctx.jwc_token,
        json={"issue_note": issue_note},
        label="教务处下发整改",
    )
    payload = run.data(response)
    require(payload["thesis_status"] == "RECTIFYING", "下发整改后状态错误")
    return int(payload["rectification_id"])


def respond_rectification(
    run: IntegrationRun,
    ctx: FlowContext,
    rectification_id: int,
    *,
    version: int,
    branch_name: str,
) -> dict[str, Any]:
    thesis_pdf = make_pdf(
        f"rectification-{branch_name}-v{version}",
        author="联调学生",
        title=f"整改论文v{version}",
    )
    attachment_pdf = make_pdf(f"rectification-attachment-{branch_name}-v{version}")
    response = run.api(
        "POST",
        f"/api/v1/college/rectifications/{rectification_id}/respond",
        token=ctx.college_token,
        data={"response_note": f"已完成第 {version} 版整改并提交新版论文与佐证材料。"},
        files=[
            (
                "rectification_thesis",
                (f"整改论文v{version}.pdf", thesis_pdf, "application/pdf"),
            ),
            (
                "rectification_attachments",
                (f"整改佐证v{version}.pdf", attachment_pdf, "application/pdf"),
            ),
        ],
        label=f"学院提交第 {version} 版整改材料",
    )
    payload = run.data(response)
    require(payload["status"] == "submitted", f"整改提交状态错误：{payload}")
    require(payload["thesis_status"] == "RECTIFIED", f"整改提交后论文状态错误：{payload}")
    require(int(payload["submit_version"]) == version, f"整改版本错误：{payload}")
    return payload


def verify_rectification(
    run: IntegrationRun,
    ctx: FlowContext,
    rectification_id: int,
    *,
    expected_version: int,
    decision: str,
    comment: str,
) -> dict[str, Any]:
    response = run.api(
        "POST",
        f"/api/v1/academic-affairs/rectifications/{rectification_id}/verify",
        token=ctx.jwc_token,
        json={
            "decision": decision,
            "expected_submit_version": expected_version,
            "verify_comment": comment,
        },
        label=f"教务处验收整改：{decision}/v{expected_version}",
    )
    payload = run.data(response)
    if decision == "approved":
        require(payload["status"] == "closed", "验收通过后整改单未关闭")
        require(payload["thesis_status"] == "RECTIFIED_CLOSED", "验收通过后论文未归档")
    else:
        require(payload["status"] == "pending", "验收退回后整改单未恢复 pending")
        require(payload["thesis_status"] == "RECTIFYING", "验收退回后论文未回 RECTIFYING")
    require(int(payload["submit_version"]) == expected_version, "验收返回版本不一致")
    return payload


def clamp_score_distribution(total: int, max_scores: list[int]) -> list[int]:
    values: list[int] = []
    remaining = total
    for max_score in max_scores:
        value = min(max_score, remaining)
        remaining -= value
        values.append(value)
    require(remaining == 0, f"总分 {total} 超过模板满分合计 {sum(max_scores)}")
    return values


def review_candidate_at_level(
    run: IntegrationRun,
    ctx: FlowContext,
    thesis: dict[str, Any],
    *,
    round_no: int,
    total_score: int,
    expected_thesis_status: str,
    expected_grade: str,
    expected_avg: Decimal,
) -> dict[str, Any]:
    dispatch_resp = run.api(
        "POST",
        "/api/v1/expert/leader/dispatch",
        token=ctx.leader_token,
        json={
            "thesis_id": thesis["thesis_id"],
            "dispatch_mode": "manual",
            "expert_user_ids": [item["user_id"] for item in ctx.experts],
            "due_days": 14,
        },
        label=f"组长派发 {thesis['branch']} 第 {round_no} 轮双盲评审",
    )
    dispatch = run.data(dispatch_resp)
    require(dispatch["thesis_status"] == "REVIEWING", "派发后状态不是 REVIEWING")
    require(int(dispatch["round_no"]) == round_no, f"派发轮次不是第 {round_no} 轮")
    require(dispatch["target_expert_count"] == 2, "派发专家数不是 2")

    assignments: list[int] = []
    for expert in ctx.experts:
        list_resp = run.api(
            "GET",
            "/api/v1/expert/assignments",
            token=expert["token"],
            params={"page": 1, "page_size": 100},
            label=f"专家{expert['label']}查看 {thesis['branch']} 第 {round_no} 轮任务",
        )
        pending = [
            item
            for item in run.data(list_resp).get("items") or []
            if item.get("status") == "pending" and item.get("is_submitted") is False
        ]
        require(
            len(pending) == 1,
            f"专家{expert['label']}待评任务应恰好 1 条，实际 {pending}",
        )
        assignment_id = int(pending[0]["assignment_id"])
        assignments.append(assignment_id)
        detail_resp = run.api(
            "GET",
            f"/api/v1/expert/assignments/{assignment_id}",
            token=expert["token"],
            label=f"专家{expert['label']}打开 {thesis['branch']} 评分表",
        )
        rubric_items = list(run.data(detail_resp)["rubric"]["items"])
        scores = clamp_score_distribution(
            total_score, [int(float(item["max_score"])) for item in rubric_items]
        )
        submit_resp = run.api(
            "POST",
            f"/api/v1/expert/assignments/{assignment_id}/submit",
            token=expert["token"],
            json={
                "veto_political": False,
                "veto_academic": False,
                "veto_reason": None,
                "comment": (
                    "论文选题符合本科培养目标，但对研究方法、论证充分性与规范性仍需"
                    "补充和完善，建议依据评审要素进一步修改。"
                ),
                "item_scores": [
                    {
                        "rubric_item_id": int(item["id"]),
                        "score": score,
                        "remark": "",
                    }
                    for item, score in zip(rubric_items, scores, strict=True)
                ],
            },
            label=f"专家{expert['label']}提交 {thesis['branch']} 第 {round_no} 轮评分",
        )
        require(float(run.data(submit_resp)["total_score"]) == float(total_score), "评分总分错误")

    feedback_resp = run.api(
        "POST",
        f"/api/v1/expert/leader/results/{thesis['thesis_id']}/feedback",
        token=ctx.leader_token,
        json={
            "expected_round_no": round_no,
            "summary_comment": (
                f"{thesis['branch']} 第 {round_no} 轮双盲评议已完成，"
                "请学校依据匿名专家意见完成后续处理。"
            ),
        },
        label=f"组长发布 {thesis['branch']} 第 {round_no} 轮反馈",
    )
    published = run.data(feedback_resp)
    require(
        published["thesis_status"] == expected_thesis_status,
        f"反馈后状态应为 {expected_thesis_status}，实际 {published}",
    )
    row = run.query_rows(
        """
        SELECT status, avg_score, final_grade, feedback_version, feedback_pushed,
               review_type, recheck_count, sampling_batch_id
        FROM theses WHERE id = :thesis_id
        """,
        {"thesis_id": thesis["thesis_id"]},
    )[0]
    require(row["status"] == expected_thesis_status, f"论文状态错误：{row}")
    require(Decimal(row["avg_score"]) == expected_avg, f"平均分错误：{row}")
    require(row["final_grade"] == expected_grade, f"等级错误：{row}")
    require(int(row["feedback_version"]) == round_no, f"反馈版本错误：{row}")
    require(bool(row["feedback_pushed"]) is True, "反馈未推送")
    return {
        "round_no": round_no,
        "assignment_ids": assignments,
        "avg_score": Decimal(row["avg_score"]),
        "final_grade": row["final_grade"],
        "thesis_status": row["status"],
    }


def run_rectification_flows(run: IntegrationRun) -> None:
    tag = run.run_tag
    ctx = setup_context(run, tag)

    branches: dict[str, dict[str, Any]] = {}
    for index, branch in enumerate(
        (
            "direct_rectification",
            "recheck_approved_pass",
            "recheck_rejected_then_rectify",
            "recheck_approved_still_failed",
        ),
        start=1,
    ):
        branches[branch] = create_submitted_candidate(
            run, ctx, tag=tag, index=index, branch_name=branch
        )

    rule_resp = run.api(
        "PUT",
        "/api/v1/institute/sampling-rule",
        token=ctx.admin_token,
        json={
            "rule_name": f"YYY22不合格分支100%抽检-{tag}",
            "sample_ratio": 100,
            "region_filter": "510100",
            "school_filter": ctx.school_code,
            "major_filter": None,
        },
        label="评估院配置不合格分支隔离抽检规则",
    )
    require(float(run.data(rule_resp)["sample_ratio"]) == 100.0, "抽检规则未生效")
    batch_resp = run.api(
        "POST",
        "/api/v1/institute/sampling-batches/generate",
        token=ctx.admin_token,
        json={"graduation_year": 2026},
        label="评估院生成不合格分支抽检批次",
    )
    batch = run.data(batch_resp)
    batch_id = int(batch["batch_id"])
    require(int(batch["sampled_count"]) == 4, f"应抽中 4 篇，实际 {batch}")
    items_resp = run.api(
        "GET",
        f"/api/v1/institute/sampling-batches/{batch_id}/items",
        token=ctx.admin_token,
        params={"outcome": "sampled", "page": 1, "page_size": 100},
        label="评估院核对不合格分支抽中名单",
    )
    sampled_items = list(run.data(items_resp).get("items") or [])
    sampled_ids = {int(item["thesis_id"]) for item in sampled_items}
    require(
        sampled_ids == {branch["thesis_id"] for branch in branches.values()},
        f"抽中名单与新建 4 篇不一致：{sampled_ids}",
    )

    early_close = run.api(
        "POST",
        f"/api/v1/institute/sampling-batches/{batch_id}/close",
        token=ctx.admin_token,
        json={},
        expected=(409,),
        label="结批守卫：存在未终结论文时拒绝结批",
    )
    require(run.error_code(early_close) == 40901, "未终结批次结批未返回 40901")

    direct = branches["direct_rectification"]
    review_candidate_at_level(
        run,
        ctx,
        direct,
        round_no=1,
        total_score=50,
        expected_thesis_status="FAILED",
        expected_grade="D",
        expected_avg=Decimal("50.00"),
    )
    direct_rect_id = issue_rectification(
        run,
        ctx,
        direct["thesis_id"],
        issue_note="请补充研究方法说明、统一章节结构并提交新版整改论文。",
    )
    respond_rectification(run, ctx, direct_rect_id, version=1, branch_name=direct["branch"])
    verify_rectification(
        run,
        ctx,
        direct_rect_id,
        expected_version=1,
        decision="returned",
        comment="实证材料仍不完整，请补充后重新提交。",
    )
    respond_rectification(run, ctx, direct_rect_id, version=2, branch_name=direct["branch"])
    verify_rectification(
        run,
        ctx,
        direct_rect_id,
        expected_version=2,
        decision="approved",
        comment="整改材料完整，验收通过。",
    )
    branches["direct_rectification"]["rectification_id"] = direct_rect_id

    recheck_pass = branches["recheck_approved_pass"]
    review_candidate_at_level(
        run,
        ctx,
        recheck_pass,
        round_no=1,
        total_score=50,
        expected_thesis_status="FAILED",
        expected_grade="D",
        expected_avg=Decimal("50.00"),
    )
    recheck_pass_id = apply_recheck(
        run, ctx, recheck_pass["thesis_id"], reason="对初审评分有异议，申请复审。"
    )
    decide_recheck(
        run,
        ctx,
        recheck_pass_id,
        decision="approved",
        comment="同意进入第 2 轮复审。",
    )
    review_candidate_at_level(
        run,
        ctx,
        recheck_pass,
        round_no=2,
        total_score=100,
        expected_thesis_status="PASSED",
        expected_grade="A",
        expected_avg=Decimal("100.00"),
    )
    branches["recheck_approved_pass"]["recheck_id"] = recheck_pass_id

    recheck_reject = branches["recheck_rejected_then_rectify"]
    review_candidate_at_level(
        run,
        ctx,
        recheck_reject,
        round_no=1,
        total_score=50,
        expected_thesis_status="FAILED",
        expected_grade="D",
        expected_avg=Decimal("50.00"),
    )
    recheck_reject_id = apply_recheck(
        run, ctx, recheck_reject["thesis_id"], reason="申请复审，请核查评分依据。"
    )
    decide_recheck(
        run,
        ctx,
        recheck_reject_id,
        decision="rejected",
        comment="证据不足，维持初审结论，转入整改。",
    )
    reject_rect_id = issue_rectification(
        run,
        ctx,
        recheck_reject["thesis_id"],
        issue_note="复审驳回，请针对匿名专家意见开展整改。",
    )
    respond_rectification(
        run, ctx, reject_rect_id, version=1, branch_name=recheck_reject["branch"]
    )
    verify_rectification(
        run,
        ctx,
        reject_rect_id,
        expected_version=1,
        decision="approved",
        comment="复审驳回后的整改验收通过。",
    )
    branches["recheck_rejected_then_rectify"]["recheck_id"] = recheck_reject_id
    branches["recheck_rejected_then_rectify"]["rectification_id"] = reject_rect_id

    recheck_fail = branches["recheck_approved_still_failed"]
    review_candidate_at_level(
        run,
        ctx,
        recheck_fail,
        round_no=1,
        total_score=50,
        expected_thesis_status="FAILED",
        expected_grade="D",
        expected_avg=Decimal("50.00"),
    )
    recheck_fail_id = apply_recheck(
        run, ctx, recheck_fail["thesis_id"], reason="申请复审，请重新组织评议。"
    )
    decide_recheck(
        run,
        ctx,
        recheck_fail_id,
        decision="approved",
        comment="同意复审，按第 2 轮组织评审。",
    )
    review_candidate_at_level(
        run,
        ctx,
        recheck_fail,
        round_no=2,
        total_score=50,
        expected_thesis_status="FAILED",
        expected_grade="D",
        expected_avg=Decimal("50.00"),
    )
    fail_rect_id = issue_rectification(
        run,
        ctx,
        recheck_fail["thesis_id"],
        issue_note="复审仍未通过，请按匿名专家意见整改并提交新版论文。",
    )
    respond_rectification(run, ctx, fail_rect_id, version=1, branch_name=recheck_fail["branch"])
    verify_rectification(
        run,
        ctx,
        fail_rect_id,
        expected_version=1,
        decision="returned",
        comment="论证材料仍需补充，请再次修改。",
    )
    respond_rectification(run, ctx, fail_rect_id, version=2, branch_name=recheck_fail["branch"])
    verify_rectification(
        run,
        ctx,
        fail_rect_id,
        expected_version=2,
        decision="approved",
        comment="复审不通过后的整改验收通过。",
    )
    branches["recheck_approved_still_failed"]["recheck_id"] = recheck_fail_id
    branches["recheck_approved_still_failed"]["rectification_id"] = fail_rect_id

    close_resp = run.api(
        "POST",
        f"/api/v1/institute/sampling-batches/{batch_id}/close",
        token=ctx.admin_token,
        json={},
        label="全部抽中论文达终态后正常结批",
    )
    close_data = run.data(close_resp)
    require(close_data["status"] == "closed", "批次未进入 closed")
    require(close_data.get("closed_at"), "批次缺少 closed_at")

    run.assert_notification_delivery(
        "college", ctx.college_token, "rectification_issued", direct["thesis_id"]
    )
    run.assert_notification_delivery(
        "college", ctx.college_token, "rectification_closed", direct["thesis_id"]
    )
    run.assert_notification_delivery(
        "academic_affairs", ctx.jwc_token, "rectification_submitted", direct["thesis_id"]
    )
    run.assert_notification_delivery(
        "academic_affairs", ctx.jwc_token, "recheck_rejected", recheck_reject["thesis_id"]
    )
    run.assert_notification_delivery(
        "expert_leader", ctx.leader_token, "recheck_approved", recheck_pass["thesis_id"]
    )
    run.assert_notification_delivery(
        "institute_admin", ctx.admin_token, "recheck_applied", recheck_pass["thesis_id"]
    )

    branch_ids = [item["thesis_id"] for item in branches.values()]
    db_theses = run.query_rows(
        """
        SELECT id, thesis_code, status, avg_score, final_grade, feedback_version,
               feedback_pushed, review_type, recheck_count, sampling_batch_id
        FROM theses WHERE id IN :ids ORDER BY id
        """.replace(":ids", "(" + ",".join(str(item) for item in branch_ids) + ")")
    )
    db_by_id = {int(row["id"]): row for row in db_theses}
    expected = {
        "direct_rectification": ("RECTIFIED_CLOSED", "D", Decimal("50.00"), 1, "initial", 0),
        "recheck_approved_pass": ("PASSED", "A", Decimal("100.00"), 2, "recheck", 1),
        "recheck_rejected_then_rectify": ("RECTIFIED_CLOSED", "D", Decimal("50.00"), 1, "initial", 1),
        "recheck_approved_still_failed": ("RECTIFIED_CLOSED", "D", Decimal("50.00"), 2, "recheck", 1),
    }
    for branch, values in expected.items():
        row = db_by_id[branches[branch]["thesis_id"]]
        status, grade, avg, feedback_version, review_type, recheck_count = values
        require(row["status"] == status, f"{branch} 最终状态错误：{row}")
        require(row["final_grade"] == grade, f"{branch} 最终等级错误：{row}")
        require(Decimal(row["avg_score"]) == avg, f"{branch} 平均分错误：{row}")
        require(int(row["feedback_version"]) == feedback_version, f"{branch} 反馈版本错误：{row}")
        require(row["review_type"] == review_type, f"{branch} 评审类型错误：{row}")
        require(int(row["recheck_count"]) == recheck_count, f"{branch} 复审次数错误：{row}")
        require(int(row["sampling_batch_id"]) == batch_id, f"{branch} 抽检批次错误：{row}")
        branches[branch]["final_db"] = sanitize_value(row)

    db_rectifications = run.query_rows(
        """
        SELECT thesis_id, status, submit_version, closed_at, verify_comment
        FROM rectification_records
        WHERE thesis_id IN ("""
        + ",".join(
            str(branches[key]["thesis_id"])
            for key in (
                "direct_rectification",
                "recheck_rejected_then_rectify",
                "recheck_approved_still_failed",
            )
        )
        + ") ORDER BY id"
    )
    rect_by_thesis = {int(row["thesis_id"]): row for row in db_rectifications}
    for branch, expected_version in (
        ("direct_rectification", 2),
        ("recheck_rejected_then_rectify", 1),
        ("recheck_approved_still_failed", 2),
    ):
        row = rect_by_thesis[branches[branch]["thesis_id"]]
        require(row["status"] == "closed", f"{branch} 整改单未关闭")
        require(int(row["submit_version"]) == expected_version, f"{branch} 整改版本错误")
        require(row["closed_at"] is not None, f"{branch} 缺少整改关闭时间")

    db_rechecks = run.query_rows(
        """
        SELECT thesis_id, status, decision_comment
        FROM recheck_requests
        WHERE thesis_id IN ("""
        + ",".join(
            str(branches[key]["thesis_id"])
            for key in (
                "recheck_approved_pass",
                "recheck_rejected_then_rectify",
                "recheck_approved_still_failed",
            )
        )
        + ") ORDER BY id"
    )
    recheck_by_thesis = {int(row["thesis_id"]): row for row in db_rechecks}
    for branch, expected_state in (
        ("recheck_approved_pass", "approved"),
        ("recheck_rejected_then_rectify", "rejected"),
        ("recheck_approved_still_failed", "approved"),
    ):
        row = recheck_by_thesis[branches[branch]["thesis_id"]]
        require(row["status"] == expected_state, f"{branch} 复审单状态错误：{row}")

    db_feedbacks = run.query_rows(
        """
        SELECT thesis_id, round_no, avg_score_snapshot, grade_snapshot, status_snapshot
        FROM school_feedbacks
        WHERE thesis_id IN ("""
        + ",".join(str(item) for item in branch_ids)
        + ") ORDER BY thesis_id, round_no"
    )
    feedback_by_thesis: dict[int, list[dict[str, Any]]] = {}
    for row in db_feedbacks:
        feedback_by_thesis.setdefault(int(row["thesis_id"]), []).append(row)
    expected_feedback = {
        "direct_rectification": [("FAILED", "D")],
        "recheck_approved_pass": [("FAILED", "D"), ("PASSED", "A")],
        "recheck_rejected_then_rectify": [("FAILED", "D")],
        "recheck_approved_still_failed": [("FAILED", "D"), ("FAILED", "D")],
    }
    for branch, expected_rounds in expected_feedback.items():
        rows = feedback_by_thesis[branches[branch]["thesis_id"]]
        require(len(rows) == len(expected_rounds), f"{branch} 反馈轮数错误：{rows}")
        for index, (expected_status, expected_grade) in enumerate(expected_rounds, start=1):
            require(int(rows[index - 1]["round_no"]) == index, f"{branch} 反馈轮次错误")
            require(rows[index - 1]["status_snapshot"] == expected_status, f"{branch} 反馈状态错误")
            require(rows[index - 1]["grade_snapshot"] == expected_grade, f"{branch} 反馈等级错误")

    db_batch = run.query_rows(
        "SELECT id, batch_code, status, closed_at, sampled_count FROM sampling_batches WHERE id = :id",
        {"id": batch_id},
    )[0]
    require(db_batch["status"] == "closed" and db_batch["closed_at"] is not None, "批次结批落库失败")

    assignment_counts = run.query_rows(
        """
        SELECT thesis_id, COUNT(*) AS total,
               SUM(CASE WHEN status = 'submitted' THEN 1 ELSE 0 END) AS submitted
        FROM review_assignments
        WHERE thesis_id IN ("""
        + ",".join(str(item) for item in branch_ids)
        + ") GROUP BY thesis_id ORDER BY thesis_id"
    )
    counts_by_thesis = {int(row["thesis_id"]): row for row in assignment_counts}
    for branch, expected_count in (
        ("direct_rectification", 2),
        ("recheck_approved_pass", 4),
        ("recheck_rejected_then_rectify", 2),
        ("recheck_approved_still_failed", 4),
    ):
        row = counts_by_thesis[branches[branch]["thesis_id"]]
        require(int(row["total"]) == expected_count, f"{branch} 评审任务数错误：{row}")
        require(int(row["submitted"]) == expected_count, f"{branch} 已提交任务数错误：{row}")

    evidence = {
        "scenario": "failed_thesis_rectification_recheck_and_batch_close",
        "status": "passed",
        "executed_at": datetime.now(timezone(timedelta(hours=8))).isoformat(),
        "run_tag": tag,
        "base_url": run.base_url,
        "identifiers": {
            "school_id": ctx.school_id,
            "school_code": ctx.school_code,
            "college_id": ctx.college_id,
            "rubric_id": ctx.rubric_id,
            "batch_id": batch_id,
            "batch_code": batch.get("batch_code"),
            "branches": {
                key: {
                    "thesis_id": value["thesis_id"],
                    "thesis_code": value["thesis_code"],
                    "recheck_id": value.get("recheck_id"),
                    "rectification_id": value.get("rectification_id"),
                }
                for key, value in branches.items()
            },
        },
        "branches": branches,
        "steps": run.steps,
        "notifications_received": run.notifications,
        "database_summary": {
            "theses": db_theses,
            "rectifications": db_rectifications,
            "rechecks": db_rechecks,
            "feedbacks": db_feedbacks,
            "review_assignments": assignment_counts,
            "sampling_batch": db_batch,
        },
        "notes": [
            "四条分支均由真实 FastAPI HTTP API 推进；最终状态、轮次、版本与通知由 MySQL 核对。",
            "未终结批次结批已被真实 API 以 409/40901 拦截，全部终结后成功 closed。",
            "整改材料包含新版 rectification_thesis PDF 与整改佐证附件，原件主稿不被替换。",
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
                    "run_tag": tag,
                    "batch_id": batch_id,
                    "branches": {
                        key: {
                            "thesis_id": value["thesis_id"],
                            "final_status": value["final_db"]["status"],
                            "final_grade": value["final_db"]["final_grade"],
                            "feedback_version": value["final_db"]["feedback_version"],
                        }
                        for key, value in branches.items()
                    },
                    "steps": len(run.steps),
                    "evidence": str(run.evidence_path),
                }
            ),
            ensure_ascii=False,
        )
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="YYY-22 不合格论文与整改闭环联调")
    parser.add_argument(
        "--run-tag",
        default=datetime.now(timezone(timedelta(hours=8))).strftime("y22r-%m%d-%H%M%S"),
    )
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
        default="docs/yyy22-integration-evidence/rectification-flows.json",
    )
    parser.add_argument("--artifact-root", default=DEFAULT_ARTIFACT_ROOT)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    run = IntegrationRun(
        base_url=args.base_url.rstrip("/"),
        database_url=args.database_url,
        run_tag=re.sub(r"[^A-Za-z0-9_-]", "-", args.run_tag),
        artifact_root=Path(args.artifact_root),
        evidence_path=Path(args.evidence),
    )
    try:
        run_rectification_flows(run)
        return 0
    except Exception as exc:
        traceback.print_exc()
        print(f"INTEGRATION_FAILED: {exc}", file=sys.stderr)
        return 1
    finally:
        run.close()


if __name__ == "__main__":
    raise SystemExit(main())
