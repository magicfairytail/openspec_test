# Design

## Context

See `proposal.md` - Why. 本变更属于 **Wave 1 Track 1（评估院全栈线）**，完全建立在 Wave 0 + Wave 0.5（`foundation-amendment`）冻结的 **21 张表**、`require_roles(UserRole.INSTITUTE_ADMIN)`、`transition_thesis_status()`（强制审计）与 `notify_user()` 之上。代码严格限定在 `backend/app/modules/institute/`、`frontend/src/views/institute/`、`frontend/src/api/institute.ts`、`frontend/src/router/modules/institute.ts`。

## Goals / Non-Goals

**Goals:**
- 提供评估院管理员全套后台 REST API 与 Vue 3 页面（账号中心含专家高校绑定与强制下线、指标不可变版本化管理、按标准 21 市州编码抽检与未派发批次作废、复审审批、基于 `access_logs` 的深色科技风系统使用数据大屏）
- 严禁使用 MySQL `ORDER BY RAND()`，采用候选主键集合 + `secrets.SystemRandom().sample()` 结合事务行锁执行抽检，同步生成 `sampling_batch_items`（`sampled` / `not_sampled`）

**Non-Goals:**
- 不新增 Alembic 迁移（完全复用 `0001` + `0002` 的 21 张冻结表）

## Decisions

### 1. REST API 契约（前缀 `/api/v1/institute`，全部要求 `require_roles(UserRole.INSTITUTE_ADMIN)`）

| Method | Path | Request / Query | Response `data` | 关键错误码 |
|---|---|---|---|---|
| `GET` | `/api/v1/institute/accounts` | `role?`, `keyword?`, `status?`, `page`, `page_size` | `PageData[AccountItem]`（手机/邮箱均脱敏） | `40300` |
| `POST` | `/api/v1/institute/accounts` | `{ username, real_name, role, phone?, email?, school_code?, school_name?, city_code?, school_id?, is_external?: bool, major_field? }` | `AccountItem` + 一次性 `{ temp_password, initial_password_expires_at }`（10 位强随机 + 72h TTL） | `40900`、`42200`（校内专家未传 `school_id` 或教务处未传 `city_code`） |
| `PUT` | `/api/v1/institute/accounts/{user_id}` | `{ real_name?, role?, status?, school_id?, is_external?, major_field? }`（专家变更 `school_id` 自动扫描撤回冲突在途任务并通知组长） | `AccountItem` + `{ revoked_conflict_assignments: int }` | `40400`、`40000` |
| `POST` | `/api/v1/institute/accounts/{user_id}/reset-password` | `{}`（生成新 72h 强随机密码 + `token_version += 1` + 清零登录锁，不改 `profile_completed`） | `{ reset: true, temp_password, initial_password_expires_at, must_change_password: true }` | `40400` |
| `POST` | `/api/v1/institute/accounts/{user_id}/force-logout` | `{}`（仅 `token_version += 1`，不改密码/档案；禁止对本人操作） | `{ user_id, token_version }` | `40000`（操作本人）、`40400` |
| `GET` | `/api/v1/institute/rubrics` | `discipline_category?`, `status?`, `page`, `page_size` | `PageData[RubricDetail]`（标准分页，下拉传 `page_size=100`；含 `version`、`pass_score`、`grade_thresholds_json`、`items`） | `40300` |
| `POST` | `/api/v1/institute/rubrics` | `{ rubric_name, discipline_category, max_score, pass_score, grade_thresholds_json (严格满足 max_score >= A > B > C == pass_score > D == 0), is_default, items: [...] }` | `RubricDetail` | `42200`（阈值冲突或权重不等） |
| `PUT` | `/api/v1/institute/rubrics/{rubric_id}` | 同上 + `status`（若已被引用则自动克隆生成 `version + 1` 新记录并停用旧版本） | `RubricDetail`（返回生效的新版本或原地更新记录） | `40400`、`42200` |
| `GET` | `/api/v1/institute/sampling-rule` | 无 | 当前生效 `SamplingRuleDetail` | `40300` |
| `PUT` | `/api/v1/institute/sampling-rule` | `{ rule_name?, sample_ratio (1..100 必填), region_filter? (city_code), school_filter?, major_filter? }` | `SamplingRuleDetail` | `42200` |
| `POST` | `/api/v1/institute/sampling-batches/generate` | `{ graduation_year (必填), rule_id? }`（支持同届逾期补报论文二次补抽） | `{ batch_id, batch_code, graduation_year, total_candidates, sampled_count, not_sampled_count }` | `40000`（无候选 `SUBMITTED` 论文） |
| `GET` | `/api/v1/institute/sampling-batches` | `graduation_year?`, `status?`, `page`, `page_size` | `PageData[SamplingBatchItem]` | `40300` |
| `GET` | `/api/v1/institute/sampling-batches/{batch_id}/items` | `outcome?`, `page`, `page_size` | `PageData[BatchThesisItem]` | `40400` |
| `POST` | `/api/v1/institute/sampling-batches/{batch_id}/void` | `{ reason (必填) }`（校验本批 `outcome=sampled` 论文均无历史 `review_assignments` 记录） | `{ batch_id, status: "voided", reverted_count }` | `40901`（非 `active` 或任一论文曾被派发） |
| `POST` | `/api/v1/institute/sampling-batches/{batch_id}/close` | `{}`（校验本批 `outcome=sampled` 原抽中名单全部处于 `PASSED`/`RECTIFIED_CLOSED`） | `{ batch_id, status: "closed", closed_at }` | `40901`（非 `active` 或尚有未达终态论文） |
| `GET` | `/api/v1/institute/rechecks` | `status?`, `school_id?`, `keyword?`, `page`, `page_size` | `PageData[RecheckItem]` | `40300` |
| `POST` | `/api/v1/institute/rechecks/{recheck_id}/decide` | `{ decision: "approved" \| "rejected", decision_comment }` | `{ recheck_id, status, thesis_status, review_type, recheck_count }` | `40400`、`40901` |
| `GET` | `/api/v1/institute/dashboard/overview` | `graduation_year?`, `year?` | `{ kpi, traffic_stats (来自 access_logs 的 PV/UV), monthly_trend, school_ranking, plagiarism_distribution, grade_distribution, recent_batches }` | `40300` |

### 2. 抽检、未抽中封口、批次作废与复审流转 ASCII 图

```text
[Track 2 教务处审核通过]
         |
         v
   +-----------+   主键列表 + SystemRandom 抽样 (写 sampling_batch_items)
   | SUBMITTED | ------------------------------------+----------------------+
   +-----------+                                     | 命中                 | 未命中
         ^                                           v                      v
         | 批次未派发专家前作废 (void)          +-----------+        +-------------+
         +--------------------------------------|  SAMPLED  |        | NOT_SAMPLED |
         |                                      +-----------+        +-------------+
         +------------------------------------------------------------------+

[Track 2 教务处提交复审 (提交即占 1 次额度: COUNT(recheck_requests) < 1)]
   +-----------------+  评估院批准: feedback_version 保持不变(供 round_no = feedback_version+1),
   | RECHECK_APPLIED |  review_type='recheck', feedback_pushed=False --------> [SAMPLED]
   +-----------------+  评估院驳回(不退还额度) --------------------------------> [FAILED]
```

### 3. MySQL 表使用与性能/一致性保障
- **是否新增 Alembic 迁移**：**否**。全部复用 `0001` + `0002` 的 21 张冻结表。
- **并发安全高效随机抽检**：事务内按 `id ASC` 对符合 `graduation_year`/`city_code`/`school_id`/`major` 的 `status == 'SUBMITTED'` 候选行直接执行 `SELECT id FROM theses ... FOR UPDATE` 悲观加锁（防并发批次抽重同一论文），锁后按 **`k = min(len(ids), max(1, math.ceil(len(ids) * sample_ratio / 100)))`** 使用 `secrets.SystemRandom().sample(ids, k)` 抽样并写入 `sampling_batch_items`、通知组长。

## Risks / Trade-offs

- **[Risk] 编辑被引用评审模板克隆新版本后，原默认标记归属不明确** → **Mitigation**：克隆生成 `version + 1` 时自动继承原模板的 `discipline_category` 与 `is_default` 属性，同时将原旧版本 `status` 置为 `0`（历史只读）、`is_default` 置为 `False`，仅允许旧关联记录只读反查。
