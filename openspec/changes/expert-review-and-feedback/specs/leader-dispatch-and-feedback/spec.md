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
系统 SHALL 在首次派发固化 `current_round_target_experts`（默认 2 人）与 `due_at = now + due_days`（默认 14 天）；对任意未提交（`pending`/`draft`）任务支持催办或收回改派，对自动撤单造成缺额支持补派——**改派与补派均继承同轮 `round_no`/`rubric_id`，新截止时间统一为 `max(原/本轮最大 due_at, now + due_days)`（默认 7 天）**，且共用 `theses` 行级 `FOR UPDATE` 锁防并发超员。取得锁后 MUST 在同一事务内重新读取当前有效任务集合与缺额，不得使用加锁前快照计算可补派名额。

#### Scenario: 组长收回未交任务改派新专家并在原时限已过时自动续期
- **GIVEN** 论文处于 `REVIEWING` 状态（目标 2 人），原截止日为 12 月 10 日，12 月 12 日专家 2 仍未提交
- **WHEN** `expert_leader` 执行收回改派给非同校专家 3（默认 `due_days = 7`）
- **THEN** 专家 2 任务置 `cancelled`（再访问返回 `40300`），专家 3 继承同轮 `rubric_id` 且 `due_at = max(12月10日, 12月12日+7天) = 12月19日`（避免收到即逾期）

#### Scenario: 专家高校变更自动撤销造成缺额后并发补派最多成功一次
- **GIVEN** 论文目标评审人数为 2 人，专家 1 已提交，专家 2 因高校变更被自动置 `cancelled`（仅缺 1 人）
- **WHEN** 两个组长窗口同时针对该论文调用缺额补派（或补派与改派并发）分别指派专家 3 和专家 4
- **THEN** 两个请求必须先竞争同一 `theses` 行锁，获锁后分别重新统计当前有效任务；仅首个请求可在缺额范围内新增任务并成功（最终 `active_count == 2`），第二个请求基于加锁后的最新计数返回 HTTP `409`（`code = 40901`），绝不产生第三个有效任务；补派前论文严格保持 `REVIEWING`

### Requirement: 组长结果与下载的阶段授权
系统 SHALL 仅向启用状态 `expert_leader` 开放当前授权评审阶段的论文结果与下载。仅允许 `REVIEWING`、`REVIEWED_PENDING`、`PASSED`、`FAILED` 或存在该组长参与的历史派发记录的论文；对 `SAMPLED`、仅处于校级 `SUBMITTED` 等未进入评审阶段的论文 MUST 返回 `40300`，不得返回汇总、明细或文件内容。

#### Scenario: 组长不得查看或下载尚未抽中论文
- **GIVEN** 论文仍处于 `SUBMITTED` 或 `SAMPLED`，尚未由组长派发进入 `REVIEWING`
- **WHEN** 启用状态 `expert_leader` 直接调用该论文的组长结果详情或 ZIP 下载接口
- **THEN** 两个接口均 MUST 返回 HTTP `403`（`code = 40300`），响应与下载流不得包含论文、专家、查重报告或附件内容

### Requirement: 组长实名明细的最小化与账号脱敏
系统 SHALL 允许 `expert_leader` 协同查看当轮实名明细，但只返回完成评审管理所需的专家姓名、机构、脱敏账号、评分与评语。接口响应 MUST NOT 返回原始登录 `username`、身份证号、银行卡号或联系方式明文。

#### Scenario: 组长结果明细仅返回脱敏账号
- **GIVEN** 论文已完成两位专家评分并处于 `REVIEWED_PENDING`
- **WHEN** 启用状态 `expert_leader` 请求该论文的组长结果详情
- **THEN** 明细可展示两位专家的姓名、机构和 `username_masked`，响应 JSON 中不得存在原始 `username`、身份证号、银行卡号、手机号或邮箱明文；Vue 页面不得展示原始登录账号

### Requirement: 保留原件的脱敏反馈与跨轮锁定
系统 SHALL 允许 `expert_leader` 携带 `expected_round_no` 反馈高校并在行锁下校验其等于 `feedback_version + 1` 且 `feedback_pushed = false`。原始 `review_records` MUST 保持不变；支持传入 `sanitized_expert_opinions` 或自动脱敏生成对外快照，原子写入 `school_feedbacks`（`UK(thesis_id, round_no)`）、更新版本并通知。

#### Scenario: 组长发布反馈支持脱敏副本并拦截旧轮次或含署名总结
- **GIVEN** 论文复审完成后再次进入 `REVIEWED_PENDING`（`feedback_version = 1`，当轮 `round_no = 2`），某专家已提交不可改的原始评语意外含机构简称；旧窗口残留 `expected_round_no = 1`
- **WHEN** 分别提交旧轮次请求、组长总结含专家实名请求，以及组长总结脱敏合格且附带 `sanitized_expert_opinions`（或自动脱敏）并携带 `expected_round_no = 2` 的正式请求
- **THEN** 旧轮次请求返回 `40901`、含实名总结返回 `42200`；合规请求保留 `review_records` 原始评语不变，将脱敏副本写入 `round_no = 2` 的 `school_feedbacks` 统一脱敏快照、置 `feedback_version = 2`、`feedback_pushed = true` 并通知教务处与学院

#### Scenario: 脱敏副本夹带专家实名或机构时整笔反馈被拒绝
- **GIVEN** 论文处于 `REVIEWED_PENDING`，组长总结已通过检查，但提交的 `sanitized_expert_opinions` 中某条 `comment` 或 `veto_reason` 仍包含当轮专家实名、所属高校名称或原始登录账号
- **WHEN** `expert_leader` 携带正确的 `expected_round_no` 调用反馈发布接口
- **THEN** 服务端 MUST 返回 HTTP `422`（`code = 42200`）并指出需继续脱敏的字段；`school_feedbacks` 不得产生或更新、`feedback_version` 与 `feedback_pushed` 保持原值，也不得发送反馈成功通知
