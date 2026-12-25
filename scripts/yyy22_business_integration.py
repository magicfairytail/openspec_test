#!/usr/bin/env python3
"""YYY-22 业务联调脚本：在真实 FastAPI + MySQL 8 上走通合格论文主链路。

用法：
    backend/.venv/Scripts/python.exe scripts/yyy22_business_integration.py \
        --run-tag yyy22-main-01 \
        --evidence docs/yyy22-integration-evidence/main-flow.json

脚本只通过公开 HTTP API 推进业务，并以只读 SQL 核对 MySQL 最终状态。所有写入的
测试数据均带独立 run-tag，不触碰仓库主业务库，也不会输出临时密码或令牌。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import io
import json
import re
import sys
import threading
import traceback
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from pypdf import PdfReader, PdfWriter
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

DEFAULT_DEV_PASSWORD = "ScThesis@2026"
NEW_ACCOUNT_PASSWORD = "Yyy22Demo@2026!"
DEFAULT_DATABASE_URL = (
    "mysql+pymysql://thesis_app:thesis_dev_123456@127.0.0.1:3307/"
    "thesis_spotcheck_integration?charset=utf8mb4"
)
DEFAULT_EVIDENCE = "docs/yyy22-integration-evidence/main-flow.json"
DEFAULT_ARTIFACT_ROOT = "data/uploads/_yyy22/artifacts"


class IntegrationFailure(RuntimeError):
    """业务联调断言失败。"""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise IntegrationFailure(message)


def sha256_hex(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def make_pdf(marker: str, *, author: str | None = None, title: str | None = None) -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    metadata = {"/Subject": marker}
    if author:
        metadata["/Author"] = author
    if title:
        metadata["/Title"] = title
    writer.add_metadata(metadata)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def pdf_summary(payload: bytes) -> dict[str, Any]:
    require(payload.startswith(b"%PDF"), "导出文件不是 PDF（缺少 %PDF 头）")
    reader = PdfReader(io.BytesIO(payload))
    metadata = {str(key): str(value) for key, value in (reader.metadata or {}).items()}
    return {
        "sha256": sha256_hex(payload),
        "bytes": len(payload),
        "pages": len(reader.pages),
        "metadata_keys": sorted(metadata),
    }


def sanitize_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): sanitize_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize_value(item) for item in value]
    return value


@dataclass
class IntegrationRun:
    base_url: str
    database_url: str
    run_tag: str
    artifact_root: Path
    evidence_path: Path
    steps: list[dict[str, Any]] = field(default_factory=list)
    permission_checks: list[dict[str, Any]] = field(default_factory=list)
    notifications: dict[str, list[str]] = field(default_factory=dict)
    artifacts: dict[str, dict[str, Any]] = field(default_factory=dict)
    http: httpx.Client = field(init=False)
    engine: Any = field(init=False)

    def __post_init__(self) -> None:
        self.http = httpx.Client(base_url=self.base_url, timeout=45.0)
        self.engine = create_engine(self.database_url, pool_pre_ping=True, future=True)
        self.artifact_root.mkdir(parents=True, exist_ok=True)
        self.evidence_path.parent.mkdir(parents=True, exist_ok=True)

    def close(self) -> None:
        self.http.close()
        self.engine.dispose()

    def api(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        expected: tuple[int, ...] = (200,),
        label: str | None = None,
        detail: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> httpx.Response:
        headers = dict(kwargs.pop("headers", {}))
        if token:
            headers["Authorization"] = f"Bearer {token}"
        response = self.http.request(method, path, headers=headers, **kwargs)
        if response.status_code not in expected:
            raise IntegrationFailure(
                f"{label or method + ' ' + path} 返回 {response.status_code}，"
                f"期望 {expected}：{response.text[:1200]}"
            )
        if label:
            record: dict[str, Any] = {
                "step": label,
                "method": method,
                "path": path,
                "status": response.status_code,
            }
            content_type = response.headers.get("content-type", "")
            if "application/json" in content_type:
                body = response.json()
                record["code"] = body.get("code")
            if detail:
                record["detail"] = sanitize_value(detail)
            self.steps.append(record)
        return response

    @staticmethod
    def data(response: httpx.Response) -> Any:
        body = response.json()
        require(body.get("code") == 0, f"业务响应 code != 0：{body}")
        return body.get("data")

    @staticmethod
    def error_code(response: httpx.Response) -> int | None:
        try:
            return int(response.json().get("code"))
        except (TypeError, ValueError):
            return None

    def login(self, account: str, password: str, *, label: str) -> tuple[str, dict[str, Any]]:
        response = self.api(
            "POST",
            "/api/v1/auth/login",
            json={"account": account, "password": password, "remember_me": False},
            label=label,
        )
        payload = self.data(response)
        return str(payload["access_token"]), dict(payload["user"])

    def change_password(
        self,
        token: str,
        account: str,
        old_password: str,
        new_password: str,
    ) -> None:
        response = self.api(
            "POST",
            "/api/v1/auth/change-password",
            token=token,
            json={
                "old_password": old_password,
                "new_password": new_password,
                "confirm_password": new_password,
            },
            label=f"首次改密：{account}",
        )
        require(
            self.data(response) == {"relogin_required": True},
            f"{account} 改密响应不符合 relogin_required 契约",
        )

    def assert_denied(
        self,
        method: str,
        path: str,
        *,
        token: str,
        actor: str,
        reason: str,
    ) -> None:
        response = self.api(method, path, token=token, expected=(403,), label=f"越权拒绝：{reason}")
        require(
            self.error_code(response) == 40300,
            f"{actor} 越权访问 {path} 未返回 40300：{response.text}",
        )
        self.permission_checks.append(
            {"actor": actor, "method": method, "path": path, "reason": reason, "status": 403}
        )

    def query_rows(self, sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            return [
                dict(row)
                for row in connection.execute(text(sql), params or {}).mappings().all()
            ]

    def query_scalar(self, sql: str, params: dict[str, Any] | None = None) -> Any:
        rows = self.query_rows(sql, params)
        if not rows:
            return None
        return next(iter(rows[0].values()))

    def notifications_for(self, token: str) -> list[dict[str, Any]]:
        response = self.api(
            "GET",
            "/api/v1/notifications",
            token=token,
            params={"page": 1, "page_size": 100},
        )
        payload = self.data(response)
        return list(payload.get("items") or [])

    def assert_notification_delivery(
        self,
        actor: str,
        token: str,
        category: str,
        thesis_id: int | None,
        *,
        content_contains: str | None = None,
    ) -> None:
        items = self.notifications_for(token)
        matched = [
            item
            for item in items
            if item.get("category") == category
            and (
                thesis_id is None
                or int(item.get("related_thesis_id") or 0) == thesis_id
            )
            and (
                content_contains is None
                or content_contains in str(item.get("content") or "")
            )
        ]
        require(
            matched,
            f"{actor} 未收到 category={category}, thesis_id={thesis_id}, "
            f"content_contains={content_contains} 的站内消息",
        )
        self.notifications[actor] = sorted({str(item["category"]) for item in items})
        self.steps.append(
            {
                "step": f"站内消息送达：{actor}/{category}",
                "method": "GET",
                "path": "/api/v1/notifications",
                "status": 200,
                "code": 0,
                "detail": {
                    "matched": len(matched),
                    "thesis_id": thesis_id,
                    "content_contains": content_contains,
                },
            }
        )


def build_rubric_payload(run_tag: str) -> dict[str, Any]:
    return {
        "rubric_name": f"YYY22联调评审指标-{run_tag}",
        "discipline_category": "工学",
        "max_score": 100,
        "pass_score": 60,
        "grade_thresholds_json": {"A": 90, "B": 75, "C": 60, "D": 0},
        "is_default": True,
        "items": [
            {
                "level1_name": "论文选题与结构",
                "level1_weight": 60,
                "level2_name": "选题价值",
                "level2_description": "选题符合本科培养目标且具有实践价值",
                "max_score": 30,
                "sort_order": 0,
            },
            {
                "level1_name": "论文选题与结构",
                "level1_weight": 60,
                "level2_name": "结构规范",
                "level2_description": "章节完整、逻辑清晰、格式规范",
                "max_score": 30,
                "sort_order": 1,
            },
            {
                "level1_name": "研究方法与论证",
                "level1_weight": 40,
                "level2_name": "方法与论证",
                "level2_description": "研究方法科学、论证充分、结论可靠",
                "max_score": 40,
                "sort_order": 2,
            },
        ],
    }


def run_main_flow(run: IntegrationRun) -> None:
    tag = run.run_tag
    digest = hashlib.sha256(tag.encode("utf-8")).hexdigest()
    phone_seed = int(digest[:8], 16)

    def phone(index: int) -> str:
        return f"139{(10000000 + (phone_seed + index * 7919) % 89999999):08d}"

    health = run.api("GET", "/api/v1/health", label="服务与 MySQL 健康检查")
    health_data = run.data(health)
    require(
        health_data.get("status") == "healthy" and health_data.get("database") == "up",
        f"健康检查异常：{health_data}",
    )

    admin_token, admin_user = run.login("admin", DEFAULT_DEV_PASSWORD, label="登录：评估院管理员")

    rubric_payload = build_rubric_payload(tag)
    rubric_resp = run.api(
        "POST",
        "/api/v1/institute/rubrics",
        token=admin_token,
        json=rubric_payload,
        label="评估院建立评审模板",
        detail={"discipline_category": "工学", "is_default": True},
    )
    rubric = run.data(rubric_resp)
    rubric_id = int(rubric["id"])
    require(len(rubric.get("items") or []) == 3, "评审模板未落库 3 个评分要素")

    jwc_username = f"jwc_{tag}".replace("-", "_")[:60]
    school_code = f"SC{tag}".replace("-", "").upper()[:40]
    school_name = f"YYY22联调大学-{tag}"
    jwc_create = run.api(
        "POST",
        "/api/v1/institute/accounts",
        token=admin_token,
        json={
            "username": jwc_username,
            "real_name": "YYY22联调教务处",
            "role": "academic_affairs",
            "phone": phone(1),
            "email": f"{jwc_username}@y22.example.cn",
            "city_code": "510100",
            "school_code": school_code,
            "school_name": school_name,
        },
        label="评估院建立新校教务处账号与空壳学校",
        detail={"username": jwc_username, "role": "academic_affairs"},
    )
    jwc_account = run.data(jwc_create)
    school_id = int(jwc_account["school_id"])
    require(len(str(jwc_account["temp_password"])) == 10, "新账号未返回 10 位临时密码")
    require(jwc_account["must_change_password"] is True, "新账号未强制首次改密")

    jwc_temp_token, jwc_temp_user = run.login(
        jwc_username, jwc_account["temp_password"], label="登录：新校教务处临时密码"
    )
    require(jwc_temp_user["onboarding_required_type"] == "change_password", "教务处首次登录未要求改密")
    run.change_password(
        jwc_temp_token, jwc_username, jwc_account["temp_password"], NEW_ACCOUNT_PASSWORD
    )
    jwc_token, jwc_user = run.login(
        jwc_username, NEW_ACCOUNT_PASSWORD, label="改密后重新登录：新校教务处"
    )
    require(jwc_user["onboarding_required_type"] == "school_profile", "教务处未进入学校建档引导")

    pre_profile = run.api(
        "GET",
        "/api/v1/academic-affairs/colleges",
        token=jwc_token,
        expected=(403,),
        label="权限守卫：学校档案未完善禁止院系管理",
    )
    require(
        run.error_code(pre_profile) == 40301,
        f"学校建档前守卫业务码应为 40301，实际：{pre_profile.text}",
    )
    require(
        (pre_profile.json().get("data") or {}).get("onboarding_required_type") == "school_profile",
        "学校建档前守卫未返回 school_profile 引导类型",
    )
    run.permission_checks.append(
        {
            "actor": "academic_affairs",
            "method": "GET",
            "path": "/api/v1/academic-affairs/colleges",
            "reason": "school_profile_onboarding_required",
            "status": 403,
        }
    )

    profile_resp = run.api(
        "PUT",
        "/api/v1/academic-affairs/school-profile",
        token=jwc_token,
        json={
            "school_name": school_name,
            "province": "四川省",
            "city_code": "510100",
            "city_address": "成都市联调路22号",
            "student_count": 22000,
        },
        label="教务处完善学校档案",
    )
    profile = run.data(profile_resp)
    require(profile["profile_completed"] is True, "学校档案未标记完成")
    require(profile["student_count"] == 22000, "学校档案学生数未更新")

    college_username = f"col_{tag}".replace("-", "_")[:60]
    college_resp = run.api(
        "POST",
        "/api/v1/academic-affairs/colleges",
        token=jwc_token,
        json={
            "college_code": f"C{tag}".replace("-", "").upper()[:40],
            "college_name": "YYY22联调计算机学院",
            "contact_name": "联调教学秘书",
            "contact_phone": "028-88220022",
        },
        label="教务处建立二级学院",
    )
    college = run.data(college_resp)
    college_id = int(college["id"])

    college_account_resp = run.api(
        "POST",
        "/api/v1/academic-affairs/college-accounts",
        token=jwc_token,
        json={
            "username": college_username,
            "real_name": "YYY22联调学院秘书",
            "college_id": college_id,
            "phone": phone(2),
            "email": f"{college_username}@y22.example.cn",
        },
        label="教务处建立二级学院账号",
        detail={"username": college_username, "college_id": college_id},
    )
    college_account = run.data(college_account_resp)
    college_temp_token, _ = run.login(
        college_username, college_account["temp_password"], label="登录：学院账号临时密码"
    )
    run.change_password(
        college_temp_token, college_username, college_account["temp_password"], NEW_ACCOUNT_PASSWORD
    )
    college_token, _ = run.login(
        college_username, NEW_ACCOUNT_PASSWORD, label="改密后重新登录：学院账号"
    )

    expert_accounts: list[dict[str, Any]] = []
    for index, (label, organization) in enumerate(
        [("甲", "YYY22第一联合评审机构"), ("乙", "YYY22第二联合评审机构")], start=1
    ):
        username = f"exp{index}_{tag}".replace("-", "_")[:60]
        real_name = f"YYY22联调专家{label}"
        create_resp = run.api(
            "POST",
            "/api/v1/institute/accounts",
            token=admin_token,
            json={
                "username": username,
                "real_name": real_name,
                "role": "expert",
                "phone": phone(10 + index),
                "email": f"{username}@y22.example.cn",
                "is_external": True,
                "major_field": "计算机科学与技术",
            },
            label=f"评估院建立校外专家账号：{label}",
            detail={"username": username, "role": "expert", "is_external": True},
        )
        account = run.data(create_resp)
        temp_token, temp_user = run.login(
            username, account["temp_password"], label=f"登录：专家{label}临时密码"
        )
        require(
            temp_user["onboarding_required_type"] == "change_password",
            f"专家{label}首次登录未要求改密",
        )
        run.change_password(
            temp_token, username, account["temp_password"], NEW_ACCOUNT_PASSWORD
        )
        token, user = run.login(
            username, NEW_ACCOUNT_PASSWORD, label=f"改密后重新登录：专家{label}"
        )
        require(
            user["onboarding_required_type"] == "expert_onboarding",
            f"专家{label}未进入专家建档引导",
        )
        expert_phone = phone(10 + index)
        expert_email = f"{username}@y22.example.cn"
        bank_card = f"6222{int(digest[8:20], 16) + index:012d}"[-16:]
        id_card = f"51010119900101{int(digest[20:24], 16) + index:04d}"[-18:]
        onboarding = run.api(
            "POST",
            "/api/v1/expert/onboarding",
            token=token,
            json={
                "real_name": real_name,
                "organization": organization,
                "title": "教授",
                "major_field": "计算机科学与技术",
                "bank_card": bank_card,
                "bank_name": "YYY22联调测试银行",
                "id_card": id_card,
            },
            label=f"专家{label}完成最小必要建档",
            detail={"profile_completed": True, "major_field": "计算机科学与技术"},
        )
        profile_data = run.data(onboarding)
        require(profile_data["profile_completed"] is True, f"专家{label}建档未完成")
        require(bank_card not in json.dumps(profile_data), f"专家{label}建档响应泄露银行卡")
        require(id_card not in json.dumps(profile_data), f"专家{label}建档响应泄露身份证")
        expert_accounts.append(
            {
                "label": label,
                "username": username,
                "real_name": real_name,
                "organization": organization,
                "phone": expert_phone,
                "email": expert_email,
                "bank_card": bank_card,
                "id_card": id_card,
                "token": token,
                "user_id": int(user["id"]),
            }
        )

    title = "YYY22真实联合联调合格论文"
    student_name = "联调学生甲"
    student_no = f"S{int(digest[:8], 16):08d}"
    thesis_resp = run.api(
        "POST",
        "/api/v1/college/theses",
        token=college_token,
        json={
            "graduation_year": 2026,
            "thesis_type": "毕业论文",
            "discipline_category": "工学",
            "department": "计算机学院",
            "major": "计算机科学与技术",
            "class_name": "计科2201",
            "student_name": student_name,
            "student_no": student_no,
            "supervisor": "联调导师乙",
            "title": title,
            "abstract": "本文围绕本科毕业论文质量保障机制开展真实业务联调。",
            "plagiarism_rate": 6.25,
            "blind_confirmed": True,
        },
        label="学院创建论文草稿",
        detail={"graduation_year": 2026, "discipline_category": "工学"},
    )
    thesis = run.data(thesis_resp)
    thesis_id = int(thesis["id"])
    thesis_code = thesis["thesis_code"]

    report_pdf = make_pdf("plagiarism-report")
    main_pdf = make_pdf("main-thesis", author=student_name, title=title)
    attachment_pdf = make_pdf("attachment", author=student_name, title="实名附件标题")
    uploads: dict[str, bytes] = {}
    for role, filename, content in (
        ("plagiarism_report", "查重报告.pdf", report_pdf),
        ("main_thesis", "盲审论文.pdf", main_pdf),
        ("attachment", "补充材料.pdf", attachment_pdf),
    ):
        upload_resp = run.api(
            "POST",
            f"/api/v1/college/theses/{thesis_id}/files",
            token=college_token,
            data={"file_role": role},
            files={"file": (filename, content, "application/pdf")},
            label=f"学院上传 {role}",
            detail={"file_role": role, "bytes": len(content), "sha256": sha256_hex(content)},
        )
        upload = run.data(upload_resp)
        require(upload["file_role"] == role, f"{role} 上传角色不一致")
        require(upload["version"] == 1, f"{role} 上传版本异常")
        uploads[role] = content

    reconfirm_resp = run.api(
        "PUT",
        f"/api/v1/college/theses/{thesis_id}",
        token=college_token,
        json={"supervisor": "联调导师乙", "blind_confirmed": True},
        label="学院上传主稿后重新确认盲审匿名合规",
    )
    require(run.data(reconfirm_resp)["blind_confirmed"] is True, "盲审匿名确认未生效")

    submit_resp = run.api(
        "POST",
        f"/api/v1/college/theses/{thesis_id}/submit",
        token=college_token,
        label="学院正式提交至学校审核",
    )
    submit_data = run.data(submit_resp)
    require(submit_data["status"] == "PENDING_SCHOOL", "学院提交后状态不是 PENDING_SCHOOL")
    require(submit_data["submission_version"] == 1, "学院首次提交版本不是 1")

    queue_resp = run.api(
        "GET",
        "/api/v1/academic-affairs/theses/audit-queue",
        token=jwc_token,
        params={"page": 1, "page_size": 100, "graduation_year": 2026},
        label="教务处查看校审队列",
    )
    queue_items = list(run.data(queue_resp).get("items") or [])
    queue_item = next((item for item in queue_items if int(item["thesis_id"]) == thesis_id), None)
    require(queue_item is not None, "教务处校审队列缺少刚提交论文")
    submission_version = int(
        queue_item.get("submission_version") or queue_item.get("expected_submission_version")
    )
    approve_resp = run.api(
        "POST",
        "/api/v1/academic-affairs/theses/batch-approve",
        token=jwc_token,
        json={
            "items": [
                {
                    "thesis_id": thesis_id,
                    "expected_submission_version": submission_version,
                }
            ],
            "anonymity_verified": True,
        },
        label="教务处校审通过并上报",
    )
    approve_data = run.data(approve_resp)
    require(approve_data["approved_count"] == 1, "校审批次通过数量不为 1")

    rule_resp = run.api(
        "PUT",
        "/api/v1/institute/sampling-rule",
        token=admin_token,
        json={
            "rule_name": f"YYY22联调100%抽检-{tag}",
            "sample_ratio": 100,
            "region_filter": "510100",
            "school_filter": school_code,
            "major_filter": None,
        },
        label="评估院配置联调抽检规则",
    )
    require(float(run.data(rule_resp)["sample_ratio"]) == 100.0, "抽检规则比例未生效")
    batch_resp = run.api(
        "POST",
        "/api/v1/institute/sampling-batches/generate",
        token=admin_token,
        json={"graduation_year": 2026},
        label="评估院生成抽检批次",
        detail={"graduation_year": 2026},
    )
    batch = run.data(batch_resp)
    batch_id = int(batch["batch_id"])
    require(int(batch["sampled_count"]) >= 1, "抽检批次未抽中论文")
    batch_items_resp = run.api(
        "GET",
        f"/api/v1/institute/sampling-batches/{batch_id}/items",
        token=admin_token,
        params={"outcome": "sampled", "page": 1, "page_size": 100},
        label="评估院核对抽中论文明细",
    )
    batch_items = list(run.data(batch_items_resp).get("items") or [])
    require(
        any(int(item["thesis_id"]) == thesis_id for item in batch_items),
        "联调论文未出现在抽中明细",
    )

    leader_token, _ = run.login("leader_01", DEFAULT_DEV_PASSWORD, label="登录：专家组组长")
    pool_resp = run.api(
        "GET",
        "/api/v1/expert/leader/dispatch-pool",
        token=leader_token,
        params={"page": 1, "page_size": 100},
        label="组长查看待派发池",
    )
    pool_items = list(run.data(pool_resp).get("items") or [])
    require(
        any(int(item["thesis_id"]) == thesis_id for item in pool_items),
        "组长待派发池缺少联调论文",
    )
    available_resp = run.api(
        "GET",
        "/api/v1/expert/leader/available-experts",
        token=leader_token,
        params={
            "thesis_id": thesis_id,
            "cross_major": False,
            "page": 1,
            "page_size": 100,
        },
        label="组长查询可用专家（含同校回避过滤）",
    )
    available_ids = {int(item["user_id"]) for item in run.data(available_resp).get("items") or []}
    expert_ids = [item["user_id"] for item in expert_accounts]
    require(
        set(expert_ids).issubset(available_ids),
        f"可用专家列表未包含两名联调专家：{expert_ids} / {sorted(available_ids)}",
    )

    dispatch_resp = run.api(
        "POST",
        "/api/v1/expert/leader/dispatch",
        token=leader_token,
        json={
            "thesis_id": thesis_id,
            "dispatch_mode": "manual",
            "expert_user_ids": expert_ids,
            "due_days": 14,
        },
        label="组长手动派发两位专家",
        detail={"target_expert_count": 2, "dispatch_mode": "manual"},
    )
    dispatch = run.data(dispatch_resp)
    require(dispatch["thesis_status"] == "REVIEWING", "派发后论文状态不是 REVIEWING")
    require(dispatch["target_expert_count"] == 2, "派发目标专家数不是 2")
    require(int(dispatch["rubric_id"]) == rubric_id, "派发未使用联调建立的评审模板")
    require(
        set(int(item) for item in dispatch["assigned_expert_ids"]) == set(expert_ids),
        "派发返回的专家与请求不一致",
    )

    assignments: dict[str, int] = {}
    details: dict[str, dict[str, Any]] = {}
    for account in expert_accounts:
        label = account["label"]
        list_resp = run.api(
            "GET",
            "/api/v1/expert/assignments",
            token=account["token"],
            params={"page": 1, "page_size": 100},
            label=f"专家{label}查看匿名任务列表",
        )
        items = list(run.data(list_resp).get("items") or [])
        require(len(items) == 1, f"专家{label}应仅看到 1 条本人有效任务，实际 {len(items)}")
        assignment_id = int(items[0]["assignment_id"])
        assignments[label] = assignment_id

        detail_resp = run.api(
            "GET",
            f"/api/v1/expert/assignments/{assignment_id}",
            token=account["token"],
            label=f"专家{label}查看双盲任务详情",
        )
        detail = run.data(detail_resp)
        details[label] = detail
        require(detail["rubric"] and len(detail["rubric"].get("items") or []) == 3, "专家双盲详情缺少 3 项评分要素")
        detail_json = json.dumps(detail, ensure_ascii=False)
        for forbidden in (student_name, student_no, "联调导师乙", school_name, "YYY22联调计算机学院", "plagiarism_report"):
            require(forbidden not in detail_json, f"专家详情泄露身份/查重信息：{forbidden}")

        preview_resp = run.api(
            "GET",
            f"/api/v1/expert/assignments/{assignment_id}/preview-pdf",
            token=account["token"],
            label=f"专家{label}原生 PDF 预览",
        )
        require(
            preview_resp.headers.get("content-type", "").startswith("application/pdf"),
            "专家 PDF 预览 Content-Type 错误",
        )
        preview_summary = pdf_summary(preview_resp.content)
        require(not preview_summary["metadata_keys"], f"专家预览 PDF 残留元数据：{preview_summary}")

        bundle_resp = run.api(
            "GET",
            f"/api/v1/expert/assignments/{assignment_id}/download-bundle",
            token=account["token"],
            label=f"专家{label}下载匿名材料包",
        )
        with zipfile.ZipFile(io.BytesIO(bundle_resp.content)) as archive:
            names = archive.namelist()
        require(len(names) == 2, f"专家{label}匿名材料包应含主稿+附件 2 份，实际 {names}")
        require(any("_main" in name for name in names), "专家材料包缺少匿名主稿")
        require(any("_attachment_" in name for name in names), "专家材料包缺少匿名附件")
        require(all("plagiarism" not in name and "查重" not in name for name in names), "专家材料包泄露查重报告")

    first_label = expert_accounts[0]["label"]
    second_label = expert_accounts[1]["label"]
    run.assert_denied(
        "GET",
        f"/api/v1/expert/assignments/{assignments[second_label]}",
        token=expert_accounts[0]["token"],
        actor="expert",
        reason="专家不可查看他人任务",
    )
    run.assert_denied(
        "GET",
        "/api/v1/institute/dashboard/overview",
        token=college_token,
        actor="college",
        reason="学院不可访问评估院大屏",
    )
    run.assert_denied(
        "GET",
        "/api/v1/expert/leader/results",
        token=jwc_token,
        actor="academic_affairs",
        reason="教务处不可访问组长结果池",
    )

    first_items = details[first_label]["rubric"]["items"]
    draft_resp = run.api(
        "POST",
        f"/api/v1/expert/assignments/{assignments[first_label]}/save-draft",
        token=expert_accounts[0]["token"],
        json={
            "veto_political": False,
            "veto_academic": False,
            "veto_reason": None,
            "comment": "已完成阅读，草稿评语稍后提交。",
            "item_scores": [
                {
                    "rubric_item_id": int(first_items[0]["id"]),
                    "score": 24,
                    "remark": "选题具有实践价值",
                }
            ],
        },
        label="专家甲保存并恢复评分草稿",
    )
    require(run.data(draft_resp)["assignment_status"] == "draft", "评分草稿状态错误")
    restored_resp = run.api(
        "GET",
        f"/api/v1/expert/assignments/{assignments[first_label]}",
        token=expert_accounts[0]["token"],
        label="专家甲重新打开草稿",
    )
    restored = run.data(restored_resp)
    require(
        restored["draft"]["comment"] == "已完成阅读，草稿评语稍后提交。",
        "评分草稿未正确恢复",
    )

    def make_review_payload(item_rows: list[dict[str, Any]], scores: list[int], comment: str) -> dict[str, Any]:
        return {
            "veto_political": False,
            "veto_academic": False,
            "veto_reason": None,
            "comment": comment,
            "item_scores": [
                {"rubric_item_id": int(item["id"]), "score": score, "remark": ""}
                for item, score in zip(item_rows, scores, strict=True)
            ],
        }

    second_items = details[second_label]["rubric"]["items"]
    review_requests = [
        (
            first_label,
            expert_accounts[0]["token"],
            assignments[first_label],
            make_review_payload(
                first_items,
                [24, 24, 30],
                "论文选题具有实践价值，结构完整，论证较为充分，研究方法总体规范，符合本科毕业论文质量要求。",
            ),
        ),
        (
            second_label,
            expert_accounts[1]["token"],
            assignments[second_label],
            make_review_payload(
                second_items,
                [26, 27, 35],
                "论文研究目标明确，资料比较充分，分析过程规范，建议进一步完善实验数据表达与章节衔接。",
            ),
        ),
    ]
    barrier = threading.Barrier(2)

    def submit_concurrently(
        account_label: str,
        token: str,
        assignment_id: int,
        payload: dict[str, Any],
    ) -> tuple[str, int, dict[str, Any]]:
        barrier.wait(timeout=15)
        with httpx.Client(base_url=run.base_url, timeout=45.0) as client:
            response = client.post(
                f"/api/v1/expert/assignments/{assignment_id}/submit",
                headers={"Authorization": f"Bearer {token}"},
                json=payload,
            )
        return account_label, response.status_code, response.json()

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        concurrent_results = list(pool.map(lambda args: submit_concurrently(*args), review_requests))
    for account_label, status_code, body in concurrent_results:
        require(
            status_code == 200 and body.get("code") == 0,
            f"专家{account_label}并发提交失败：HTTP {status_code} {body}",
        )
    run.steps.append(
        {
            "step": "两位专家真实并发提交评分",
            "method": "POST",
            "path": "/api/v1/expert/assignments/{assignment_id}/submit",
            "status": 200,
            "code": 0,
            "detail": {
                "concurrency": 2,
                "submitted_scores": sorted(
                    float(body["data"]["total_score"]) for _, _, body in concurrent_results
                ),
            },
        }
    )

    thesis_row = run.query_rows(
        """
        SELECT id, thesis_code, school_id, college_id, status, submission_version,
               current_round_target_experts, avg_score, final_grade,
               feedback_version, feedback_pushed
        FROM theses WHERE id = :thesis_id
        """,
        {"thesis_id": thesis_id},
    )[0]
    require(thesis_row["status"] == "REVIEWED_PENDING", f"并发结算后状态错误：{thesis_row}")
    require(Decimal(thesis_row["avg_score"]) == Decimal("83.00"), f"平均分错误：{thesis_row}")
    require(thesis_row["final_grade"] == "B", f"最终等级错误：{thesis_row}")
    require(int(thesis_row["current_round_target_experts"]) == 2, "目标专家数落库错误")
    require(int(thesis_row["feedback_version"]) == 0, "反馈发布前版本号应为 0")
    require(bool(thesis_row["feedback_pushed"]) is False, "反馈发布前已错误标记推送")

    assignment_rows = run.query_rows(
        "SELECT id, status, round_no FROM review_assignments WHERE thesis_id = :thesis_id ORDER BY id",
        {"thesis_id": thesis_id},
    )
    require(len(assignment_rows) == 2, f"应存在两条评审任务，实际 {assignment_rows}")
    require(all(row["status"] == "submitted" for row in assignment_rows), f"评审任务状态错误：{assignment_rows}")
    record_count = int(
        run.query_scalar(
            """
            SELECT COUNT(*)
            FROM review_records rr
            JOIN review_assignments ra ON ra.id = rr.assignment_id
            WHERE ra.thesis_id = :thesis_id AND rr.is_draft = 0
            """,
            {"thesis_id": thesis_id},
        )
        or 0
    )
    require(record_count == 2, f"权威评分记录应恰好 2 条，实际 {record_count}")

    leader_list = run.api(
        "GET",
        "/api/v1/expert/leader/results",
        token=leader_token,
        params={"page": 1, "page_size": 100},
        label="组长查看评审结果池",
    )
    leader_items = list(run.data(leader_list).get("items") or [])
    require(
        any(int(item["thesis_id"]) == thesis_id for item in leader_items),
        "组长结果池缺少联调论文",
    )
    leader_detail_resp = run.api(
        "GET",
        f"/api/v1/expert/leader/results/{thesis_id}",
        token=leader_token,
        label="组长查看实名评审明细",
    )
    leader_detail = run.data(leader_detail_resp)
    require(len(leader_detail.get("experts") or []) == 2, "组长结果明细专家数不是 2")
    require(
        all("username" not in row and row.get("username_masked") for row in leader_detail["experts"]),
        "组长结果明细账号未脱敏或泄露 username",
    )
    leader_detail_json = json.dumps(leader_detail, ensure_ascii=False)
    for account in expert_accounts:
        for secret in (
            account["username"],
            account["phone"],
            account["email"],
            account["bank_card"],
            account["id_card"],
        ):
            require(secret not in leader_detail_json, f"组长结果明细泄露敏感信息：{secret}")
    leader_bundle_resp = run.api(
        "GET",
        f"/api/v1/expert/leader/results/{thesis_id}/download-bundle",
        token=leader_token,
        label="组长下载论文材料包",
    )
    with zipfile.ZipFile(io.BytesIO(leader_bundle_resp.content)) as archive:
        leader_bundle_names = archive.namelist()
    require(any("plagiarism" in name for name in leader_bundle_names), "组长材料包缺少查重报告")
    require(any("main" in name for name in leader_bundle_names), "组长材料包缺少主稿")

    feedback_resp = run.api(
        "POST",
        f"/api/v1/expert/leader/results/{thesis_id}/feedback",
        token=leader_token,
        json={
            "expected_round_no": 1,
            "summary_comment": "本轮双盲评审已完成，论文达到本科毕业论文质量要求，请学校依据匿名专家意见做好后续持续改进。",
        },
        label="组长发布自动脱敏匿名反馈",
    )
    feedback = run.data(feedback_resp)
    require(feedback["thesis_status"] == "PASSED", f"组长反馈后状态不是 PASSED：{feedback}")
    require(feedback["feedback_pushed"] is True, "组长反馈未推送")

    jwc_results_resp = run.api(
        "GET",
        "/api/v1/academic-affairs/results",
        token=jwc_token,
        params={"graduation_year": 2026, "page": 1, "page_size": 100},
        label="教务处查看结果列表",
    )
    jwc_results = list(run.data(jwc_results_resp).get("items") or [])
    require(
        any(int(item.get("thesis_id") or item.get("id") or 0) == thesis_id for item in jwc_results),
        "教务处结果列表缺少联调论文",
    )
    jwc_detail_resp = run.api(
        "GET",
        f"/api/v1/academic-affairs/results/{thesis_id}",
        token=jwc_token,
        label="教务处查看结果详情",
    )
    jwc_detail = run.data(jwc_detail_resp)
    jwc_feedback = jwc_detail.get("latest_feedback") or {}
    require(jwc_feedback.get("round_no") == 1, "教务处详情反馈轮次错误")
    require(float(jwc_feedback.get("avg_score")) == 83.0, "教务处详情平均分错误")
    require(jwc_feedback.get("grade") == "B", "教务处详情等级错误")
    jwc_detail_json = json.dumps(jwc_detail, ensure_ascii=False)
    for account in expert_accounts:
        require(account["username"] not in jwc_detail_json, "教务处结果泄露专家原始账号")

    college_results_resp = run.api(
        "GET",
        "/api/v1/college/results",
        token=college_token,
        params={"graduation_year": 2026, "page": 1, "page_size": 100},
        label="学院查看本人结果列表",
    )
    college_results = list(run.data(college_results_resp).get("items") or [])
    require(any(int(item["id"]) == thesis_id for item in college_results), "学院结果列表缺少联调论文")
    college_detail_resp = run.api(
        "GET",
        f"/api/v1/college/results/{thesis_id}",
        token=college_token,
        label="学院查看结果详情",
    )
    college_detail = run.data(college_detail_resp)
    college_feedback = college_detail.get("latest_feedback") or {}
    require(college_feedback.get("round_no") == 1, "学院详情反馈轮次错误")
    require(float(college_feedback.get("avg_score")) == 83.0, "学院详情平均分错误")
    require(college_feedback.get("grade") == "B", "学院详情等级错误")

    jwc_pdf_resp = run.api(
        "GET",
        f"/api/v1/academic-affairs/results/{thesis_id}/export-pdf",
        token=jwc_token,
        label="教务处导出结果 PDF",
    )
    college_pdf_resp = run.api(
        "GET",
        f"/api/v1/college/results/{thesis_id}/export-pdf",
        token=college_token,
        label="学院导出结果 PDF",
    )
    jwc_pdf_summary = pdf_summary(jwc_pdf_resp.content)
    college_pdf_summary = pdf_summary(college_pdf_resp.content)
    academic_artifact = run.artifact_root / f"{tag}-academic-result.pdf"
    college_artifact = run.artifact_root / f"{tag}-college-result.pdf"
    academic_artifact.write_bytes(jwc_pdf_resp.content)
    college_artifact.write_bytes(college_pdf_resp.content)
    run.artifacts["academic_result_pdf"] = {
        **jwc_pdf_summary,
        "path": str(academic_artifact),
        "content_type": jwc_pdf_resp.headers.get("content-type"),
    }
    run.artifacts["college_result_pdf"] = {
        **college_pdf_summary,
        "path": str(college_artifact),
        "content_type": college_pdf_resp.headers.get("content-type"),
    }

    run.assert_notification_delivery("academic_affairs", jwc_token, "college_submission", thesis_id)
    run.assert_notification_delivery("academic_affairs", jwc_token, "review_feedback_published", thesis_id)
    run.assert_notification_delivery("college", college_token, "review_feedback_published", thesis_id)
    run.assert_notification_delivery(
        "expert_leader",
        leader_token,
        "new_batch",
        None,
        content_contains=str(batch["batch_code"]),
    )
    run.assert_notification_delivery("expert_leader", leader_token, "review_completed", thesis_id)
    for account in expert_accounts:
        run.assert_notification_delivery(
            f"expert_{account['label']}", account["token"], "expert_dispatch", thesis_id
        )

    summary_endpoints = {
        "academic_affairs": run.data(
            run.api(
                "GET",
                "/api/v1/academic-affairs/results/summary",
                token=jwc_token,
                label="教务处结果统计摘要",
            )
        ),
        "college": run.data(
            run.api(
                "GET",
                "/api/v1/college/results/summary",
                token=college_token,
                label="学院结果统计摘要",
            )
        ),
        "institute_dashboard": run.data(
            run.api(
                "GET",
                "/api/v1/institute/dashboard/overview",
                token=admin_token,
                label="评估院数据大屏摘要",
            )
        ),
    }

    db_summary = {
        "thesis": run.query_rows(
            """
            SELECT id, thesis_code, status, submission_version, avg_score, final_grade,
                   feedback_version, feedback_pushed, sampling_batch_id
            FROM theses WHERE id = :thesis_id
            """,
            {"thesis_id": thesis_id},
        )[0],
        "review_assignments": assignment_rows,
        "review_records_submitted": record_count,
        "school_feedbacks": run.query_rows(
            """
            SELECT id, round_no, avg_score_snapshot, grade_snapshot, status_snapshot,
                   expert_opinions_snapshot_json
            FROM school_feedbacks WHERE thesis_id = :thesis_id
            """,
            {"thesis_id": thesis_id},
        ),
        "notification_counts": run.query_rows(
            """
            SELECT category, COUNT(*) AS total
            FROM notifications
            WHERE related_thesis_id = :thesis_id
            GROUP BY category ORDER BY category
            """,
            {"thesis_id": thesis_id},
        ),
        "audit_count": int(
            run.query_scalar(
                "SELECT COUNT(*) FROM audit_logs WHERE resource_type = 'thesis' AND resource_id = :resource_id",
                {"resource_id": str(thesis_id)},
            )
            or 0
        ),
    }
    feedback_rows = db_summary["school_feedbacks"]
    require(len(feedback_rows) == 1, f"学校反馈应恰好 1 条，实际 {feedback_rows}")
    snapshot = json.loads(feedback_rows[0]["expert_opinions_snapshot_json"] or "[]")
    require(len(snapshot) == 2, "自动脱敏反馈应包含两位专家匿名意见")
    require(
        all(set(row) == {"expert_alias", "comment", "veto_reason"} for row in snapshot),
        "反馈快照包含未授权字段",
    )
    require(
        all("YYY22联调专家" not in row["comment"] for row in snapshot),
        "反馈快照泄露专家姓名",
    )

    evidence = {
        "scenario": "qualified_thesis_main_flow",
        "status": "passed",
        "executed_at": datetime.now(timezone(timedelta(hours=8))).isoformat(),
        "run_tag": tag,
        "base_url": run.base_url,
        "database": {
            "host": make_url(run.database_url).host,
            "port": make_url(run.database_url).port,
            "name": make_url(run.database_url).database,
        },
        "identifiers": {
            "school_id": school_id,
            "college_id": college_id,
            "thesis_id": thesis_id,
            "thesis_code": thesis_code,
            "rubric_id": rubric_id,
            "batch_id": batch_id,
            "batch_code": batch.get("batch_code"),
            "assignment_ids": assignments,
            "expert_user_ids": expert_ids,
        },
        "payload_hashes": {role: sha256_hex(content) for role, content in uploads.items()},
        "steps": run.steps,
        "permission_checks": run.permission_checks,
        "notifications_received": run.notifications,
        "statistics_snapshot": summary_endpoints,
        "database_summary": db_summary,
        "artifacts": run.artifacts,
        "notes": [
            "两位专家通过两个独立 HTTP 客户端在屏障后并发提交评分。",
            "所有业务推进均通过真实 FastAPI HTTP API，最终状态通过 MySQL 只读 SQL 核对。",
            "临时密码、访问令牌、银行卡、身份证和专家联系方式未写入证据文件。",
        ],
    }
    run.evidence_path.write_text(
        json.dumps(sanitize_value(evidence), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            sanitize_value({
                "scenario": evidence["scenario"],
                "status": evidence["status"],
                "thesis_id": thesis_id,
                "thesis_code": thesis_code,
                "avg_score": db_summary["thesis"]["avg_score"],
                "final_grade": db_summary["thesis"]["final_grade"],
                "evidence": str(run.evidence_path),
                "steps": len(run.steps),
                "permission_checks": len(run.permission_checks),
            }),
            ensure_ascii=False,
        )
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="YYY-22 业务联调执行器")
    parser.add_argument(
        "--run-tag",
        default=datetime.now(timezone(timedelta(hours=8))).strftime("y22-%m%d-%H%M%S"),
        help="本次联调唯一标识，用于生成学校/账号/论文数据",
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
        default=DEFAULT_EVIDENCE,
        help="脱敏联调证据 JSON 输出路径",
    )
    parser.add_argument(
        "--artifact-root",
        default=DEFAULT_ARTIFACT_ROOT,
        help="导出 PDF 等运行期产物目录",
    )
    parser.add_argument(
        "--scenario",
        choices=("main",),
        default="main",
        help="要执行的业务场景",
    )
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
        if args.scenario == "main":
            run_main_flow(run)
        return 0
    except Exception as exc:
        traceback.print_exc()
        print(f"INTEGRATION_FAILED: {exc}", file=sys.stderr)
        return 1
    finally:
        run.close()


if __name__ == "__main__":
    raise SystemExit(main())
