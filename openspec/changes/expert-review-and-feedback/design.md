# Design

## Context

See `proposal.md` - Why. 本变更属于 **Wave 1 Track 4（专家与专家组组长评审全栈线）**，完全建立在 Wave 0 + Wave 0.5（`foundation-amendment`）冻结的 21 张表、`require_roles`、`security.py`、`verification.py`、`StorageBackend`、`transition_thesis_status()` 与 `notify_user()` 之上。代码严格隔离在 `backend/app/modules/expert/`、`frontend/src/views/expert/`、`frontend/src/api/expert.ts`、`frontend/src/router/modules/expert.ts`。

## Goals / Non-Goals

**Goals:**
- 实现 `expert`（必填银行卡/身份证/确认高校）与 `expert_leader`（免采集银行卡/身份证）差异化首次初始化及加密手机/邮箱换绑
- 实现按论文 `discipline_category` 自动锁定 `rubric_id` 与 `due_at` 的自动/手动推送、同校回避双卡点校验、专家不足降级提示，以及逾期任务**催办与收回改派**
- 实现普通专家左右分栏原生 PDF 预览/流式打包下载、二级要素防漏填校验、`max_score_snapshot` + `thesis_file_id` 快照留痕、服务端权威重算及一票否决汇总强制 `avg_score = 0.00`
- 实现组长保留论文下载权限、填写总结定向反馈高校并触发三通道通知

**Non-Goals:**
- 不新增 Alembic 迁移（完全复用 `0001` + `0002` 的 21 张表）

## Decisions

### 1. REST API 契约（前缀 `/api/v1/expert`）

#### A. 专家与组长个人中心（`EXPERT` & `EXPERT_LEADER` 共用）

| Method | Path | 权限标注 | Request / Query | Response `data` | 关键错误码 |
|---|---|---|---|---|---|
| `GET` | `/api/v1/expert/profile` | `EXPERT/LEADER(allow_first_login=True)` | 无 | 脱敏档案（含 `school_id`, `is_external`, `bank_card_masked`, `id_card_masked`, `phone_masked`, `email_masked`, `profile_completed`） | `40300` |
| `POST` | `/api/v1/expert/onboarding` | `EXPERT/LEADER(allow_first_login=True)` | `{ real_name, organization, title, major_field, bank_card?, bank_name?, id_card? }`（`EXPERT` 必填结算三项；**`EXPERT_LEADER` 严禁传入结算三项**；**`school_id` 与 `is_external` 本人只读不可篡改，传入修改值返回 `42200`**） | `{ completed: true }` | `40900`（身份证重复）、`42200` |
| `PUT` | `/api/v1/expert/profile` | `EXPERT/LEADER` | 同上可编辑项（禁止自行修改 `school_id`/`is_external`，`EXPERT_LEADER` 禁止写入结算三项） | 更新后的脱敏档案 | `42200` |
| `POST` | `/api/v1/expert/profile/send-bind-code` | `EXPERT/LEADER` | `{ channel: "sms" \| "email", target }`（5m TTL / 60s 冷却；**换绑手机号必须发短信，无短信网关返回 `50300`/`40000` 严禁降级**） | `{ sent: true, ttl_seconds: 300 }` | `40000`、`40900`、`50300` |
| `POST` | `/api/v1/expert/profile/bind-contact` | `EXPERT/LEADER` | `{ channel: "sms" \| "email", target, code }` | 更新后的脱敏联系方式 | `40000`、`40900` |

#### B. 普通评审专家工作台（仅限 `EXPERT`）

| Method | Path | 权限标注 | Request / Query | Response `data` | 关键错误码 |
|---|---|---|---|---|---|
| `GET` | `/api/v1/expert/assignments` | `EXPERT` | `title?`, `major?`, `status?`, `page`, `page_size` | `PageData[ExpertAssignmentItem]`（仅本人非 `cancelled` 任务，含 `due_at`；**双盲省略 `school_name`/`college_name`/`student_name`/`student_no`/`supervisor`**） | `40300` |
| `GET` | `/api/v1/expert/assignments/{assignment_id}` | `EXPERT` | 无 | 双盲任务详情 + 锁定的 `rubric_id` 模板（含 `pass_score`/`grade_thresholds_json`）+ 草稿/提交记录（未提交时时间/分数/等级为 `null`，已暂存草稿自动回显分项与评语） | `40300`、`40400` |
| `GET` | `/api/v1/expert/assignments/{assignment_id}/preview-pdf` | `EXPERT` | 无 | 当前版本 `main_thesis` 原生 PDF 预览流（响应头文件名采用论文编号匿名格式） | `40300`、`40400` |
| `GET` | `/api/v1/expert/assignments/{assignment_id}/download-bundle` | `EXPERT` | 无 | 当前版本去元数据主文档+盲审附件流式 ZIP（**`blind_mode=true` 彻底剔除 `plagiarism_report`** 且采用匿名文件名） | `40300`、`40400` |
| `POST` | `/api/v1/expert/assignments/{assignment_id}/save-draft` | `EXPERT` | `{ veto_political, veto_academic, veto_reason?, comment?, item_scores: [{ rubric_item_id, score, remark? }] }`（允许部分暂存并下次恢复） | `{ assignment_status: "draft", saved: true }` | `40300`、`40901` |
| `POST` | `/api/v1/expert/assignments/{assignment_id}/submit` | `EXPERT` | 同上（**必填 `comment` ≥20字且事前拦截含本人实名/机构返回 `42200`**；勾选否决时必填 `veto_reason` 且 `item_scores` 允许空 `[]`；未否决强校验全分项无漏填/负分/重复/跨模板项；二次同校回避 + 写快照 + `evaluate_rubric_grade()`；提交事务 MUST 先锁对应 `theses` 行，再读取最新提交记录并完成达标汇总与通知） | `{ assignment_status: "submitted", total_score, grade, is_passed, thesis_status }` | `40000`、`40300`、`40901`、`42200` |

#### C. 专家组组长推送、催办改派与反馈工作台（仅限 `EXPERT_LEADER`）

| Method | Path | 权限标注 | Request / Query | Response `data` | 关键错误码 |
|---|---|---|---|---|---|
| `GET` | `/api/v1/expert/leader/dispatch-pool` | `EXPERT_LEADER` | `title?`, `major?`, `discipline_category?`, `page`, `page_size` | `PageData[DispatchPoolItem]`（状态 `SAMPLED`） | `40300` |
| `GET` | `/api/v1/expert/leader/available-experts` | `EXPERT_LEADER` | `thesis_id`, `major?`, `cross_major?: bool`, `page`, `page_size` | `PageData[AvailableExpertItem]`（标准分页，下拉支持 `page_size=100`，过滤同校与未绑校校内专家） | `40300` |
| `POST` | `/api/v1/expert/leader/dispatch` | `EXPERT_LEADER` | `{ thesis_id, dispatch_mode: "auto" \| "manual", expert_user_ids?: list[int], auto_count?: int (默认2), due_days?: int (默认14) }`（`round_no = feedback_version + 1`，固化 `current_round_target_experts`） | `{ thesis_id, round_no, rubric_id, due_at, target_expert_count, assigned_expert_ids, thesis_status: "REVIEWING" }` | `40000`、`40901` |
| `POST` | `/api/v1/expert/leader/theses/{thesis_id}/supplement-dispatch` | `EXPERT_LEADER` | `{ expert_user_ids: list[int], due_days?: int (默认7) }`（`FOR UPDATE` 锁行防并发超员；**获锁后必须在同一事务重新读取当前有效任务数量与缺额，禁止使用加锁前快照**；超出剩余名额返回 `40901` 且整笔回滚；`due_at = max(本轮最大 due_at, now + due_days)`） | `{ thesis_id, added_assignment_ids, active_expert_count, target_expert_count, due_at }` | `40000`、`40901` |
| `POST` | `/api/v1/expert/leader/assignments/{assignment_id}/urge` | `EXPERT_LEADER` | `{}` | `{ urged: true }`（下发催办通知，不改 `due_at`） | `40901` |
| `POST` | `/api/v1/expert/leader/assignments/{assignment_id}/reassign` | `EXPERT_LEADER` | `{ new_expert_user_id, reason?, due_days?: int (默认7) }`（`FOR UPDATE` 锁行，支持收回任意未交任务；`due_at = max(原 due_at, now + due_days)`） | `{ cancelled_assignment_id, new_assignment_id, new_expert_user_id, due_at }` | `40000`、`40901` |
| `GET` | `/api/v1/expert/leader/results` | `EXPERT_LEADER` | `status?`, `review_type?`, `discipline_category?`, `assigned_by?`, `title?`, `page`, `page_size` | `PageData[LeaderResultItem]`（多组长共享协同视图） | `40300` |
| `GET` | `/api/v1/expert/leader/results/{thesis_id}` | `EXPERT_LEADER` | 无 | 汇总 + 当轮有效专家实名明细 + 文件列表 + 当前 `round_no`；仅允许 `${thesis.status} ∈ {REVIEWING, REVIEWED_PENDING, PASSED, FAILED}` 或存在历史派发记录，未进入评审阶段返回 `40300`；每名专家账号只返回脱敏字段 `username_masked`，响应 JSON MUST NOT 含原始 `username`、身份证、银行卡或联系方式明文 | `40300`、`40400` |
| `GET` | `/api/v1/expert/leader/results/{thesis_id}/download-bundle` | `EXPERT_LEADER` | 无 | 流式 ZIP 打包下载（保留组长下载论文权限；与详情接口使用相同的评审阶段授权校验，未抽中或未进入评审阶段返回 `40300`） | `40300`、`40400` |
| `POST` | `/api/v1/expert/leader/results/{thesis_id}/feedback` | `EXPERT_LEADER` | `{ expected_round_no (必填防跨轮), summary_comment (必填，含当轮专家实名/机构/原始账号返回 42200), sanitized_expert_opinions?: [{ expert_alias, comment, veto_reason? }] }`（保留 `review_records` 原件不变；**无论传入脱敏副本还是自动脱敏，写入前对每条 `comment`/`veto_reason` 执行与专家提交相同的实名、机构、原始账号检查，任一不合规整笔返回 `42200` 且不产生部分写入或通知**；合规后原子写 `school_feedbacks` [`UK(thesis_id, round_no)`] 并更新 `feedback_version = expected_round_no`） | `{ feedback_id, round_no, thesis_status: "PASSED" \| "FAILED", feedback_pushed: true }` | `40901`、`42200` |

### 2. 派发、催办改派、权威重算与反馈 ASCII 状态流

```text
[SAMPLED] --(组长派发: 按学科锁 rubric_id, 设 due_at, 同校回避, notify_user)--> [REVIEWING]
                                                                                   |
   +--- 逾期未提交: 组长可「催办(urge)」或「收回改派(reassign -> 旧任务 cancelled, 建新任务)」
   |
   v
专家评审(真双盲: 隐藏校/院/学生/导师; 支持 save-draft 暂存恢复):
  1) 二次同校回避校验 + 绑定当前 main_thesis 的 thesis_file_id + 必填评语(>=20字)
  2) 否决 -> 必填 veto_reason + comment(>=20字), 允许 item_scores=[], 强制 total_score=0, grade=D；
     未否决 -> 强制全部二级要素无漏填 -> 写 max_score_snapshot -> evaluate_rubric_grade() 动态重算
  3) 仅当 submitted有效任务数 >= current_round_target_experts 且当轮已无 pending/draft 任务时:
     - 任一专家否决 -> avg_score = 0.00, final_grade = D
     - 均未否决     -> 先 Decimal ROUND_HALF_UP 舍入至 2 位小数 (如 59.995 -> 60.00), 再按模板 pass_score 与 grade_thresholds_json 唯一判定等级与合格结论
     - 调用 transition_thesis_status() 推进至 [REVIEWED_PENDING] 并 notify_user() 通知组长(不改写高校已发布快照)
                                                         |
                                                         v
                        组长核对实名专家明细 -> 写总结「反馈高校」
                        (原子写 school_feedbacks + 匿名 expert_opinions_snapshot_json + notify_user 通知教务处与学院)
                        +-------------------------------+-------------------------------+
                        v                                                               v
                    [PASSED] (feedback_pushed=True)                                 [FAILED] (feedback_pushed=True)
```

## Risks / Trade-offs

- **[Risk] 收回改派时若尝试改派回同轮已被取消过的同一位专家，撞 `(thesis_id, expert_user_id, round_no)` 唯一约束** → **Mitigation**：若同轮已存在该专家的 `cancelled` 记录且组长确需重新指派回该专家，服务层直接将该 `cancelled` 记录重新激活为 `pending` 并更新 `due_at`，否则新建记录，既不破坏唯一约束又保持历史可审计。
