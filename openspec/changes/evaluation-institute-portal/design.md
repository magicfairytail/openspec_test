# Design

## Context

See `proposal.md` - Why. 本变更属于 **Wave 1 Track 1（评估院全栈线）**，完全建立在 Wave 0 冻结的 18 张 MySQL 基线表、`require_roles(UserRole.INSTITUTE_ADMIN)`、`assert_thesis_transition` 与模块隔离目录之上。所有代码严格限定在 `backend/app/modules/institute/`、`frontend/src/views/institute/`、`frontend/src/api/institute.ts`、`frontend/src/router/modules/institute.ts` 内。

## Goals / Non-Goals

**Goals:**
- 提供评估院管理员全套后台 REST API 与 Vue 3 管理页面（账号中心、评审指标管理、抽检规则与名单、复审审批、ECharts 系统使用数据大屏）
- 保证抽检与复审状态流转严格经过 `assert_thesis_transition` 并写入 `audit_logs`
- 保证所有聚合统计在空库与多高校数据下均精确无除零异常

**Non-Goals:**
- 不新增 Alembic 数据库迁移（复用 `sys_users`、`schools`、`expert_profiles`、`review_rubrics`、`review_rubric_items`、`sampling_rules`、`sampling_batches`、`theses`、`recheck_requests`、`audit_logs`）
- 不涉及教务处校审、二级学院上传或专家组长派发具体专家

## Decisions

### 1. REST API 契约（前缀 `/api/v1/institute`，全部要求 `require_roles(UserRole.INSTITUTE_ADMIN)`）

| Method | Path | Request / Query | Response `data` | 关键错误码 |
|---|---|---|---|---|
| `GET` | `/api/v1/institute/accounts` | `role`, `keyword`, `status`, `page`, `page_size` | `PageData[AccountItem]`（手机号脱敏） | `40300` |
| `POST` | `/api/v1/institute/accounts` | `{ username, real_name, role, phone?, email?, initial_password, school_code?, school_name?, major_field? }` | 创建后的 `AccountItem` | `40900`（重复账号/手机/邮箱）、`42200` |
| `PUT` | `/api/v1/institute/accounts/{user_id}` | `{ real_name?, role?, status?, major_field? }` | 更新后的 `AccountItem` | `40400`、`40000`（禁止禁用当前自身账号） |
| `POST` | `/api/v1/institute/accounts/{user_id}/reset-password` | `{ new_initial_password }` | `{ reset: true, is_first_login: true }` | `40400`、`42200` |
| `GET` | `/api/v1/institute/rubrics` | `discipline_category?`, `status?` | `list[RubricDetail]`（含 `items`） | `40300` |
| `POST` | `/api/v1/institute/rubrics` | `{ rubric_name, discipline_category, max_score, special_grade_rule_json, is_default, items: [...] }` | `RubricDetail` | `42200`（子项分值之和 != `max_score`） |
| `PUT` | `/api/v1/institute/rubrics/{rubric_id}` | 同上 + `status` | `RubricDetail` | `40400`、`42200` |
| `GET` | `/api/v1/institute/sampling-rule` | 无 | 当前生效 `SamplingRuleDetail`（若无则自动返回默认 `5%` 占位） | `40300` |
| `PUT` | `/api/v1/institute/sampling-rule` | `{ rule_name?, sample_ratio (1..100 必填), region_filter?, school_filter?, major_filter? }` | 更新后的 `SamplingRuleDetail` | `42200` |
| `POST` | `/api/v1/institute/sampling-batches/generate` | `{ rule_id? }`（默认取当前生效规则） | `{ batch_id, batch_code, total_candidates, sampled_count, thesis_ids }` | `40000`（无候选 `SUBMITTED` 论文） |
| `GET` | `/api/v1/institute/sampling-batches` | `page`, `page_size` | `PageData[SamplingBatchItem]` | `40300` |
| `GET` | `/api/v1/institute/rechecks` | `status?`, `school_id?`, `keyword?`, `page`, `page_size` | `PageData[RecheckItem]` | `40300` |
| `POST` | `/api/v1/institute/rechecks/{recheck_id}/decide` | `{ decision: "approved" \| "rejected", decision_comment }` | `{ recheck_id, status, thesis_status, review_type }` | `40400`、`40901`（非 pending 重复审批） |
| `GET` | `/api/v1/institute/dashboard/overview` | `year?` | `{ kpi, traffic_stats, monthly_trend, school_ranking, plagiarism_distribution, grade_distribution, recent_batches }` | `40300` |

### 2. 抽检与复审状态流转 ASCII 图

```text
[Track 2 教务处审核通过]
         |
         v
   +-----------+   评估院执行抽检 (ceil(N * ratio / 100))   +-----------+
   | SUBMITTED | -----------------------------------------> |  SAMPLED  | ---> [Track 4 组长推送]
   +-----------+   写入 sampling_batches & audit_logs       +-----------+
                                                                  ^
                                                                  | 批准复审:
                                                                  | review_type = recheck
                                                                  | feedback_pushed = False
                                                                  | feedback_version += 1
[Track 2 教务处提交复审]                                          |
   +-----------------+  评估院审批 decide(approved) --------------+
   | RECHECK_APPLIED |
   +-----------------+  评估院审批 decide(rejected) -------------> [FAILED]
```

### 3. MySQL 表使用与 Alembic 策略
- **是否新增 Alembic 迁移**：**否**。全部复用 `0001_initial_schema` 的 18 张表。
- **并发与事务保护**：
  - 生成抽检批次时，在单个数据库事务内查询并锁定符合条件的 `SUBMITTED` 论文（MySQL 使用 `SELECT ... FOR UPDATE` 兼容写法），抽取后批量更新 `status = SAMPLED`、`sampling_batch_id`；
  - 审批复审单时，校验 `recheck.status == "pending"` 并调用 `assert_thesis_transition(ThesisStatus.RECHECK_APPLIED, target, UserRole.INSTITUTE_ADMIN)`，保证幂等与状态一致性。

### 4. 数据大屏统计口径
- `kpi`: `total_theses`、`submitted_count`、`sampled_count`、`reviewed_count`、`passed_count`、`failed_count`、`pass_rate`（`passed / (passed + failed) * 100`，分母为 0 返回 `0.0`）
- `monthly_trend`: 固定返回 1~12 月完整数组（无数据月份补 0），含每月提交量与评审完成量
- `school_ranking`: 按学校分组统计已上报论文数 Top 10
- `plagiarism_distribution`: 查重率分段统计（`<10%`、`10%-20%`、`20%-30%`、`>=30%`、`未填报`）
- `traffic_stats`: 基于 `audit_logs` 统计近 1 小时 / 当日 / 当月 / 当年系统操作量，对齐原原型图数据大屏布局

## Risks / Trade-offs

- **[Risk] 创建教务处账号时忘记同步建 `schools` 记录会导致下游教务处端无法维护学校信息** → **Mitigation**：`POST /api/v1/institute/accounts` 当 `role == academic_affairs` 时强制校验或自动创建关联 `schools` 记录（`profile_completed = False`）并写入 `sys_users.school_id`。
- **[Risk] 抽检规则修改后，历史批次筛选条件丢失难以审计** → **Mitigation**：每次抽检将当次 `sample_ratio` 与筛选条件序列化写入 `sampling_batches.filter_snapshot_json`，历史批次完全不可篡改。
