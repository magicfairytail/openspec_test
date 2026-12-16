# Design

## Context

See `proposal.md` - Why. 本变更属于 **Wave 1 Track 2（学校教务处全栈线）**，复用 Wave 0 冻结的 18 张表、`require_roles(UserRole.ACADEMIC_AFFAIRS)`、`assert_school_scope`、`assert_thesis_transition` 与 `StorageBackend`。所有代码严格隔离在 `backend/app/modules/academic_affairs/`、`frontend/src/views/academic_affairs/`、`frontend/src/api/academicAffairs.ts`、`frontend/src/router/modules/academicAffairs.ts`。

## Goals / Non-Goals

**Goals:**
- 实现教务处首次登录学校信息强引导闭环（`allow_first_login=True` 白名单端点）
- 实现本校二级学院档案及院级账号管理，严格校验 `school_id` 隔离
- 实现校级论文单篇/批量审核（`PENDING_SCHOOL -> SUBMITTED / RETURNED`）、全校抽检结果查询、单篇 PDF 报告导出、复审申请（`FAILED -> RECHECK_APPLIED`）与整改下发（`FAILED -> RECTIFYING`）

**Non-Goals:**
- 不新增 Alembic 迁移（复用 `schools`、`colleges`、`sys_users`、`theses`、`thesis_files`、`school_feedbacks`、`recheck_requests`、`rectification_records`、`audit_logs`）
- 不修改公共 `pyproject.toml` 或其他轨道目录；PDF 导出模块内聚于 `modules/academic_affairs/pdf_exporter.py`

## Decisions

### 1. REST API 契约（前缀 `/api/v1/academic-affairs`）

| Method | Path | 权限标注 | Request / Query | Response `data` | 关键错误码 |
|---|---|---|---|---|---|
| `GET` | `/api/v1/academic-affairs/school-profile` | `require_roles(ACADEMIC_AFFAIRS, allow_first_login=True)` | 无 | `{ id, school_code, school_name, province, city_address, student_count, profile_completed }` | `40300` |
| `PUT` | `/api/v1/academic-affairs/school-profile` | `require_roles(ACADEMIC_AFFAIRS, allow_first_login=True)` | `{ province, city_address, school_name, student_count (>0) }` | 更新后的学校信息 + `{ is_first_login: false }` | `42200` |
| `GET` | `/api/v1/academic-affairs/colleges` | `require_roles(ACADEMIC_AFFAIRS)` | `keyword?`, `status?`, `page`, `page_size` | `PageData[CollegeItem]`（仅本校） | `40300`、`40301` |
| `POST` | `/api/v1/academic-affairs/colleges` | `require_roles(ACADEMIC_AFFAIRS)` | `{ college_code, college_name, contact_name?, contact_phone? }` | `CollegeItem` | `40900`（本校学院代码重复） |
| `PUT` | `/api/v1/academic-affairs/colleges/{college_id}` | `require_roles(ACADEMIC_AFFAIRS)` | `{ college_name?, contact_name?, contact_phone?, status? }` | `CollegeItem` | `40300`（跨校）、`40400` |
| `GET` | `/api/v1/academic-affairs/college-accounts` | `require_roles(ACADEMIC_AFFAIRS)` | `college_id?`, `keyword?`, `page`, `page_size` | `PageData[CollegeAccountItem]`（手机号脱敏） | `40300` |
| `POST` | `/api/v1/academic-affairs/college-accounts` | `require_roles(ACADEMIC_AFFAIRS)` | `{ college_id, username, real_name, phone?, email?, initial_password }` | `CollegeAccountItem` | `40300`（学院非本校）、`40900` |
| `PUT` | `/api/v1/academic-affairs/college-accounts/{user_id}` | `require_roles(ACADEMIC_AFFAIRS)` | `{ real_name?, status?, reset_password? }` | `CollegeAccountItem` | `40300`、`40400` |
| `GET` | `/api/v1/academic-affairs/theses/audit-queue` | `require_roles(ACADEMIC_AFFAIRS)` | `college_id?`, `major?`, `keyword?`, `page`, `page_size` | `PageData[ThesisAuditItem]`（仅本校 `PENDING_SCHOOL`） | `40300` |
| `POST` | `/api/v1/academic-affairs/theses/batch-approve` | `require_roles(ACADEMIC_AFFAIRS)` | `{ thesis_ids: list[int] }` | `{ approved_count, thesis_ids }` | `40300`（含他校论文）、`40901`（非 `PENDING_SCHOOL`） |
| `POST` | `/api/v1/academic-affairs/theses/{thesis_id}/return` | `require_roles(ACADEMIC_AFFAIRS)` | `{ reason (必填非空) }` | `{ thesis_id, status: "RETURNED" }` | `40300`、`40901`、`42200` |
| `GET` | `/api/v1/academic-affairs/results/summary` | `require_roles(ACADEMIC_AFFAIRS)` | 无 | `{ uploaded_total, submitted_total, sampled_total, reviewed_total, passed_total, failed_total }` | `40300` |
| `GET` | `/api/v1/academic-affairs/results` | `require_roles(ACADEMIC_AFFAIRS)` | `college_id?`, `status?`, `keyword?`, `page`, `page_size` | `PageData[SchoolThesisResultItem]`（仅本校） | `40300` |
| `GET` | `/api/v1/academic-affairs/results/{thesis_id}` | `require_roles(ACADEMIC_AFFAIRS)` | 无 | 论文详情 + 附件列表 + 最新组长总结 + 复审/整改状态 | `40300`、`40400` |
| `GET` | `/api/v1/academic-affairs/results/{thesis_id}/export-pdf` | `require_roles(ACADEMIC_AFFAIRS)` | 无 | `application/pdf` 二进制流下载 | `40300`、`40400` |
| `POST` | `/api/v1/academic-affairs/theses/{thesis_id}/recheck` | `require_roles(ACADEMIC_AFFAIRS)` | `{ reason (必填非空) }` | `{ recheck_id, thesis_status: "RECHECK_APPLIED" }` | `40300`、`40901`（非 `FAILED`） |
| `POST` | `/api/v1/academic-affairs/theses/{thesis_id}/rectify` | `require_roles(ACADEMIC_AFFAIRS)` | `{ issue_note (必填非空) }` | `{ rectification_id, thesis_status: "RECTIFYING" }` | `40300`、`40901`（非 `FAILED`） |

### 2. 教务处审核与治理 ASCII 状态流

```text
[Track 3 学院提交]
         |
         v
 +----------------+  教务处退回 (写退回原因)   +----------+
 | PENDING_SCHOOL | ------------------------> | RETURNED | ---> [Track 3 学院修改重报]
 +-------+--------+                           +----------+
         | 教务处单篇/批量审核通过 (写 submitted_at)
         v
 +----------------+
 |   SUBMITTED    | ---> [Track 1 评估院抽检]
 +----------------+

[Track 4 组长反馈回流]
   +--------+  教务处发起复审 (recheck_requests)      +-----------------+
   | FAILED | --------------------------------------> | RECHECK_APPLIED | ---> [Track 1 审批]
   +---+----+                                         +-----------------+
       |       教务处下发整改 (rectification_records) +------------+
       +--------------------------------------------> | RECTIFYING | ---> [Track 3 提交整改]
                                                      +------------+
```

### 3. MySQL 表使用与 Alembic 策略
- **是否新增 Alembic 迁移**：**否**。复用 `0001_initial_schema` 的 `schools`、`colleges`、`sys_users`、`theses`、`thesis_files`、`school_feedbacks`、`recheck_requests`、`rectification_records`、`audit_logs`。
- **批量审批原子性**：`batch-approve` 在单一事务内先校验全部 `thesis_ids` 均属于本校且处于 `PENDING_SCHOOL`，任一篇越权或状态非法均整批回滚拒绝（防止部分提交造成数据割裂）。

### 4. 单篇 PDF 评议报告导出策略
- 在 `backend/app/modules/academic_affairs/pdf_exporter.py` 中生成标准 PDF 1.4 文档字节流（支持标题、论文编号、高校/学院/学生信息、评分/等级、组长总结与导出时间），响应头设置 `Content-Type: application/pdf` 与 RFC 5987 UTF-8 `Content-Disposition: attachment; filename*=UTF-8''...`。

## Risks / Trade-offs

- **[Risk] 教务处修改学校信息后前端 Pinia `authStore.user.is_first_login` 未刷新导致仍停留在引导页** → **Mitigation**：前端在 `PUT /school-profile` 成功后立即调用 `authStore.restoreSession()` 或重新拉取 `/api/v1/auth/me` 更新用户上下文，随后跳转至 `/academic-affairs/review-queue`。
- **[Risk] 对同一篇 `FAILED` 论文并发提交复审和整改导致状态竞争** → **Mitigation**：写操作均在数据库事务内调用 `assert_thesis_transition`，首条成功推进状态后，第二条因当前状态已非 `FAILED` 自动返回 `40901`。
