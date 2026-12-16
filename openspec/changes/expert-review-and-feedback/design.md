# Design

## Context

See `proposal.md` - Why. 本变更属于 **Wave 1 Track 4（专家与专家组组长评审全栈线）**，复用 Wave 0 冻结的 18 张表、`require_roles`、`security.py`（bcrypt/Fernet/HMAC/脱敏/密码强度）、`verification.py`（短信/邮箱验证码）、`StorageBackend`（预览流与 ZIP 打包下载）与 `assert_thesis_transition`。所有代码严格隔离在 `backend/app/modules/expert/`、`frontend/src/views/expert/`、`frontend/src/api/expert.ts`、`frontend/src/router/modules/expert.ts`。

## Goals / Non-Goals

**Goals:**
- 实现专家/组长首次登录强制完善个人结算档案 + 高强度改密重登闭环
- 实现个人中心脱敏查看/修改、短信验证码换绑手机、邮箱验证码换绑邮箱
- 实现专家组组长自动/手动派发（含同校回避与同轮防重）、多专家评议汇总查看、组长总结反馈高校及幂等禁用/复审重激活
- 实现普通专家左右分栏在线预览/ZIP 打包下载、一票否决 + 一二级指标打分（草稿保存与正式提交）及全员提交后自动聚合推进

**Non-Goals:**
- 不新增 Alembic 迁移（复用 `sys_users`、`expert_profiles`、`verification_codes`、`theses`、`thesis_files`、`review_rubrics`、`review_rubric_items`、`review_assignments`、`review_records`、`review_item_scores`、`school_feedbacks`、`audit_logs`）
- 不涉及评估院抽检规则、复审审批或高校端审核上传逻辑

## Decisions

### 1. REST API 契约（前缀 `/api/v1/expert`）

#### A. 专家与组长个人中心（`EXPERT` & `EXPERT_LEADER` 共用）

| Method | Path | 权限标注 | Request / Query | Response `data` | 关键错误码 |
|---|---|---|---|---|---|
| `GET` | `/api/v1/expert/profile` | `require_roles(EXPERT, EXPERT_LEADER, allow_first_login=True)` | 无 | 脱敏档案（姓名、组织、职称、专业领域、`bank_card_masked`、开户行、`id_card_masked`、`phone_masked`、`email`、`profile_completed`） | `40300` |
| `POST` | `/api/v1/expert/onboarding` | `require_roles(EXPERT, EXPERT_LEADER, allow_first_login=True)` | `{ real_name, organization, title, major_field?, bank_card, bank_name, id_card, old_password, new_password, confirm_password }` | `{ completed: true, relogin_required: true }` | `40000`（原密码错）、`42200`（弱密码或必填缺失） |
| `PUT` | `/api/v1/expert/profile` | `require_roles(EXPERT, EXPERT_LEADER)` | `{ real_name?, organization?, title?, major_field?, bank_card?, bank_name?, id_card? }` | 更新后的脱敏档案 | `40301`、`42200` |
| `POST` | `/api/v1/expert/profile/send-bind-code` | `require_roles(EXPERT, EXPERT_LEADER)` | `{ channel: "sms" \| "email", target }` | `{ sent: true, ttl_seconds: 300 }` | `40000`（60s 冷却）、`40900`（已被他人绑定） |
| `POST` | `/api/v1/expert/profile/bind-contact` | `require_roles(EXPERT, EXPERT_LEADER)` | `{ channel: "sms" \| "email", target, code }` | 更新后的脱敏联系方式 | `40000`（验证码无效/过期）、`40900` |

#### B. 普通评审专家工作台（仅限 `EXPERT`）

| Method | Path | 权限标注 | Request / Query | Response `data` | 关键错误码 |
|---|---|---|---|---|---|
| `GET` | `/api/v1/expert/assignments` | `require_roles(EXPERT)` | `title?`, `major?`, `status?`, `page`, `page_size` | `PageData[ExpertAssignmentItem]`（仅本人任务） | `40300`、`40301` |
| `GET` | `/api/v1/expert/assignments/{assignment_id}` | `require_roles(EXPERT)` | 无 | 任务详情 + 适用指标模板 + 已保存草稿/提交记录（未提交时 `reviewed_at/score/grade` 为 `null`） | `40300`（非本人任务）、`40400` |
| `GET` | `/api/v1/expert/assignments/{assignment_id}/preview-pdf` | `require_roles(EXPERT)` | 无 | 主文档在线预览流（`inline`） | `40300`、`40400` |
| `GET` | `/api/v1/expert/assignments/{assignment_id}/download-bundle` | `require_roles(EXPERT)` | 无 | 主文档 + 附件 ZIP 打包下载流 | `40300`、`40400` |
| `POST` | `/api/v1/expert/assignments/{assignment_id}/save-draft` | `require_roles(EXPERT)` | `{ rubric_id, veto_political, veto_academic, veto_reason?, comment, item_scores: [{ rubric_item_id, score, remark? }] }` | `{ assignment_status: "draft", saved: true }` | `40300`、`40901`（已正式提交） |
| `POST` | `/api/v1/expert/assignments/{assignment_id}/submit` | `require_roles(EXPERT)` | 同上 | `{ assignment_status: "submitted", total_score, grade, thesis_status }` | `40300`、`40901`、`42200`（分项超满分或未全填） |

#### C. 专家组组长推送与反馈工作台（仅限 `EXPERT_LEADER`）

| Method | Path | 权限标注 | Request / Query | Response `data` | 关键错误码 |
|---|---|---|---|---|---|
| `GET` | `/api/v1/expert/leader/dispatch-pool` | `require_roles(EXPERT_LEADER)` | `title?`, `major?`, `page`, `page_size` | `PageData[DispatchPoolItem]`（状态为 `SAMPLED`） | `40300` |
| `GET` | `/api/v1/expert/leader/available-experts` | `require_roles(EXPERT_LEADER)` | `thesis_id`, `major?` | 自动过滤掉同校专家的可用普通专家列表 | `40300` |
| `POST` | `/api/v1/expert/leader/dispatch` | `require_roles(EXPERT_LEADER)` | `{ thesis_id, dispatch_mode: "auto" \| "manual", expert_user_ids?: list[int], auto_count?: int (默认2) }` | `{ thesis_id, round_no, assigned_expert_ids, thesis_status: "REVIEWING" }` | `40000`（同校回避冲突/可用专家不足）、`40901`（非 `SAMPLED`） |
| `GET` | `/api/v1/expert/leader/results` | `require_roles(EXPERT_LEADER)` | `status?`, `review_type?`, `title?`, `page`, `page_size` | `PageData[LeaderResultItem]`（含 `feedback_pushed` 标志） | `40300` |
| `GET` | `/api/v1/expert/leader/results/{thesis_id}` | `require_roles(EXPERT_LEADER)` | 无 | 论文汇总（平均分/等级/状态）+ 当前轮次所有普通专家明细（姓名、机构、脱敏账号、分数、等级、意见）+ 附件列表 | `40300`、`40400` |
| `GET` | `/api/v1/expert/leader/results/{thesis_id}/download-bundle` | `require_roles(EXPERT_LEADER)` | 无 | 论文与附件 ZIP 打包下载流 | `40300`、`40400` |
| `POST` | `/api/v1/expert/leader/results/{thesis_id}/feedback` | `require_roles(EXPERT_LEADER)` | `{ summary_comment (必填非空) }` | `{ feedback_id, thesis_status: "PASSED" \| "FAILED", feedback_pushed: true }` | `40901`（非 `REVIEWED_PENDING` 或已推送 `feedback_pushed=true`）、`42200` |

### 2. 派发、评议与反馈高校 ASCII 状态流

```text
[Track 1 评估院抽中/复审批准]
            |
            v
      +-----------+  组长 auto/manual 推送 (round_no = feedback_version + 1)
      |  SAMPLED  | ----------------------------------------------------------+
      +-----------+  (强制校验 expert.school_id != thesis.school_id)           |
                                                                              v
                                                                       +-----------+
                                                                       | REVIEWING |
                                                                       +-----+-----+
                                                                             |
                            专家1..N 左右分栏评审:                            |
                            - 保存草稿: assignment=draft (论文保持 REVIEWING) |
                            - 正式提交: assignment=submitted                  |
                            - 当轮全员 submitted -> 自动算 avg_score/grade    |
                                                                              v
                                                                    +------------------+
                                                                    | REVIEWED_PENDING |
                                                                    +--------+---------+
                                                                             |
                               组长写总结并点击「反馈高校」:                   |
                               写入 school_feedbacks, feedback_pushed = True  |
                                        +------------------------------------+--------------------+
                                        | 无一票否决 且 avg_score >= 60                           | 任一专家一票否决 或 avg_score < 60
                                        v                                                         v
                                   +--------+                                                +--------+
                                   | PASSED | (按钮禁用)                                      | FAILED | (按钮禁用，待复审后重激活)
                                   +--------+                                                +--------+
```

### 3. 评分与等级自动汇总规则
- **单专家评分判定**：
  - 若 `veto_political == True` 或 `veto_academic == True`：不要求分项打分，直接记 `total_score = 0.00`、`grade = "D"`；
  - 否则校验每个二级指标 `0 <= score <= item.max_score`，累加为 `total_score`，按通用阈值映射等级（`>=90 -> A`，`>=75 -> B`，`>=60 -> C`，`<60 -> D`）；若模板 `special_grade_rule_json` 声明特殊学科分值映射（如临床医学/护理学类），优先按模板规则映射。
- **多专家汇总判定（当前 `round_no` 全部 `review_assignments` 均为 `submitted` 时自动触发）**：
  - 若任意一位专家触发一票否决：`theses.final_grade = "D"`、`theses.avg_score = round(sum(scores)/N, 2)`，组长反馈后目标状态为 `FAILED`；
  - 否则：`theses.avg_score = round(sum(scores)/N, 2)`，按上述阈值映射 `final_grade`，`<60` 反馈目标为 `FAILED`，`>=60` 反馈目标为 `PASSED`。

### 4. MySQL 表使用与 Alembic 策略
- **是否新增 Alembic 迁移**：**否**。复用 `0001_initial_schema` 的全部评审与档案相关表。
- **并发防重**：派发依托唯一约束 `uq_review_assign_thesis_expert_round(thesis_id, expert_user_id, round_no)`；反馈高校在事务内校验 `thesis.status == REVIEWED_PENDING` 且 `thesis.feedback_pushed == False`。

## Risks / Trade-offs

- **[Risk] 系统中尚未配置任何 `review_rubrics` 时，普通专家打开评审工作台无法渲染右侧评分规则** → **Mitigation**：`GET /assignments/{id}` 查询启用的默认模板；若数据库暂未配置，则内置返回 1 套标准 100 分兜底评议要素结构并自动初始化（含原型图示例的“选题意义(10分)”等一级/二级指标），保障 Track 4 独立开发与验收不受 Track 1 进度阻塞。
- **[Risk] 多位专家几乎同时点击“立即提交”导致汇总重复计算或状态机冲突** → **Mitigation**：提交操作在同一数据库事务内加行锁重新检查当轮未提交任务数，仅当计数归零且论文仍处于 `REVIEWING` 时推进至 `REVIEWED_PENDING`。
