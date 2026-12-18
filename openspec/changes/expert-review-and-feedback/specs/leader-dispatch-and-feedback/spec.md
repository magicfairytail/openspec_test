# Spec Delta

## Purpose

定义专家组组长按学科锁定评审模板版本与截止期推送论文（含严格同校回避与专家不足降级引导）、对逾期未交任务执行催办或收回改派、查看多专家明细并下载论文以及定向反馈高校并触发通知的规范。

## ADDED Requirements

### Requirement: 多组长共享协同派发（锁模板版本与截止期、同校回避及专家不足降级）
系统 SHALL 允许全部启用状态 `expert_leader` 共享全省待派发 `SAMPLED` 池与在途评审池协同操作（可按学科/派发人筛选，通过行锁与乐观锁防多组长并发冲突）；派发锁定 `rubric_id` 与 `due_at`（默认 +14 天）并强制同校回避；新批次与复审获批通知全体启用组长，在途撤单与全员交卷优先通知当轮派发组长（禁用则兜底全体启用组长）；自动推送人数不足时引导手动跨专业选择。

#### Scenario: 自动推送专家不足时返回明确降级提示并支持手动跨专业派发
- **GIVEN** 某小众专业 `SAMPLED` 论文在排除同校专家后仅剩 1 名同专业普通专家（目标派发 2 人）
- **WHEN** `expert_leader` 先尝试 `auto` 推送，随后切换 `manual` 选择该专家及 1 名相近专业非同校专家提交
- **THEN** `auto` 推送返回 HTTP `400`（`code = 40000`）及可用人数明细提示；`manual` 推送成功创建 2 条锁定 `rubric_id` 与 `due_at` 的任务，论文流转至 `REVIEWING` 并通知专家

#### Scenario: 尝试向同校专家或未绑定高校的校内专家派发被拒绝
- **GIVEN** 目标论文 `school_id = 1`，候选专家 `school_id = 1` 或（`is_external = false` 且 `school_id` 为空）
- **WHEN** `expert_leader` 提交推送请求
- **THEN** 系统 MUST 返回 HTTP `400`（`code = 40000`）拒绝派发

### Requirement: 评审任务催办、收回改派与撤单缺额并发安全补派
系统 SHALL 在首次派发固化 `current_round_target_experts`（默认 2 人）与 `due_at = now + due_days`（默认 14 天）；对任意未提交（`pending`/`draft`）任务支持催办或收回改派，对自动撤单造成缺额支持补派——**改派与补派均继承同轮 `round_no`/`rubric_id`，新截止时间统一为 `max(原/本轮最大 due_at, now + due_days)`（默认 7 天）**，且共用 `theses` 行级 `FOR UPDATE` 锁防并发超员。

#### Scenario: 组长收回未交任务改派新专家并在原时限已过时自动续期
- **GIVEN** 论文处于 `REVIEWING` 状态（目标 2 人），原截止日为 12 月 10 日，12 月 12 日专家 2 仍未提交
- **WHEN** `expert_leader` 执行收回改派给非同校专家 3（默认 `due_days = 7`）
- **THEN** 专家 2 任务置 `cancelled`（再访问返回 `40300`），专家 3 继承同轮 `rubric_id` 且 `due_at = max(12月10日, 12月12日+7天) = 12月19日`（避免收到即逾期）

#### Scenario: 专家高校变更自动撤销造成缺额后并发补派最多成功一次
- **GIVEN** 论文目标评审人数为 2 人，专家 1 已提交，专家 2 因高校变更被自动置 `cancelled`（仅缺 1 人）
- **WHEN** 两个组长窗口同时针对该论文调用缺额补派（或补派与改派并发）分别指派专家 3 和专家 4
- **THEN** 事务行锁保证最多 1 个请求成功（`active_count == 2`），另一并发请求返回 HTTP `409`（`code = 40901`），绝不超员；补派前论文严格保持 `REVIEWING`

### Requirement: 组长实名明细、保留原件脱敏副本发布与跨轮锁定反馈
系统 SHALL 允许任意启用 `expert_leader` 协同查看实名明细、下载论文 ZIP 并携带 `expected_round_no` 反馈高校（行锁校验等于 `feedback_version + 1` 且 `feedback_pushed = false`）；若组长总结含当轮专家实名/机构则拒绝（`42200`）；对已提交不可改的专家评语 MUST 保留原件不变，支持传入脱敏副本 `sanitized_expert_opinions` 或服务端自动脱敏后写入 `school_feedbacks`（`UK(thesis_id, round_no)`）并更新 `feedback_version = expected_round_no`。

#### Scenario: 组长发布反馈支持专家评语脱敏副本防死锁，并拦截旧轮次或含署名总结
- **GIVEN** 论文复审完成后再次进入 `REVIEWED_PENDING`（`feedback_version = 1`，当轮 `round_no = 2`），某专家已提交不可改的原始评语意外含机构简称；旧窗口残留 `expected_round_no = 1`
- **WHEN** 分别提交旧轮次请求、组长总结含专家实名请求，以及组长总结脱敏合格且附带 `sanitized_expert_opinions`（或自动脱敏）并携带 `expected_round_no = 2` 的正式请求
- **THEN** 旧轮次请求返回 `40901`、含实名总结返回 `42200`；合规请求保留 `review_records` 原始评语不变，将脱敏副本写入 `round_no = 2` 的 `school_feedbacks` 统一脱敏快照、置 `feedback_version = 2`、`feedback_pushed = true` 并通知教务处与学院（绝不因专家禁改而阻断发布）
