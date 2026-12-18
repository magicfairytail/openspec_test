# Proposal

## Why

根据两轮全链路评审闭环结论（v2.1 + v2.2），专家与组长评审端需完成六项关键加固：① 普通专家与专家组组长按角色最小必要采集（**严禁对组长采集银行卡、开户行与身份证号**，仅普通专家采集结算信息）并确认所属高校；② **普通专家实施真双盲评审**（列表、详情、工作台与下载文件名全面隐藏高校、学院、学生姓名、学号与指导教师）；③ 组长派发按论文 `discipline_category` 自动锁定评审模板版本 `rubric_id` 与截止时间 `due_at`，支持专家不足降级引导及逾期催办/收回改派；④ 专家评审明确草稿暂存与恢复、正式提交**必填评语（≥20字）**、服务端按模板 `pass_score` 与 `grade_thresholds_json` 动态判定等级（兼容临床医学/护理学 `9/8/7/5`、`pass_score=7`）、拦截二级要素漏填并保存 `max_score_snapshot` 与 `thesis_file_id`；⑤ 全员提交后汇总（任一否决强制 `avg_score = 0.00, final_grade = "D"`）并通知组长，但**在组长正式发布前不改写高校可见的已发布快照**；⑥ 组长明细明确展示专家姓名/机构/脱敏账号/评分/等级/结果/评语并保留下载权限，点击反馈高校时原子冻结 `school_feedbacks.expert_opinions_snapshot_json`（匿名专家评语）并通知教务处与学院。

- **归属开发轨道**：`Track 4 - Expert`（专家与专家组组长评审全栈并行线）
- **涉及角色页面**：
  - 普通评审专家（`expert`）：`评审主页`、`论文评审工作台（左右分栏双盲）`、`专家信息`
  - 专家组组长（`expert_leader`）：`评审结果`、`抽取论文推送`（含催办与逾期收回改派）、`专家信息`
- **前置依赖 Change**：`core-project-foundation`（已归档）、`auth-rbac-and-account-center`（已归档）、`foundation-amendment`（Wave 0.5）

## What Changes

- **In Scope**：
  - **差异化首次初始化与加密脱敏个人中心**：普通专家（`expert`）首次初始化必填姓名、组织、所属高校确认（或校外标识）、职称、学科/专业领域、**银行卡号、开户行、身份证号**；专家组组长（`expert_leader`）**禁止采集与持久化银行卡号、开户行与身份证号**（界面隐藏、接口拒绝写入结算敏感项）；手机与邮箱均加密落库并采用统一 5 分钟有效/60 秒冷却/防重放验证码换绑
  - **多组长共享协同派发（锁定模板版本 + 截止期 + 专家不足降级 + 催办/改派/补派）**：所有启用状态 `expert_leader` 共享全省待派发池与在途评审池（支持按学科/派发人筛选，通过行锁与乐观锁防多组长并发冲突，单人离岗不卡流程）；新批次与复审获批通知全体启用组长，在途撤单与全员交卷优先通知当轮派发组长（禁用则兜底全体启用组长）；派发锁定 `rubric_id` 与 `due_at`，改派与缺额补派统一按 `max(原/本轮最大 due_at, now + due_days)` 计算截止期
  - **普通专家双盲左右分栏评审、事前匿名校验、草稿暂存与动态模板重算**：仅可见本人有效（非 `cancelled`）任务且全面双盲隐藏高校、学院、学生姓名、学号与导师信息（严禁获得 `plagiarism_report`）；支持草稿暂存与恢复；正式提交前执行事前匿名校验（拦截 `comment`/`veto_reason` 含本人实名或机构名返回 `42200`）、校验必填评语（≥20字）与否决/分项互斥规则，按模板 `pass_score` 与 `grade_thresholds_json` 服务端先 `ROUND_HALF_UP` 舍入再重算；达标全员提交自动汇总推进至 `REVIEWED_PENDING` 并通知当轮派发组长
  - **专家组组长结果汇总与带脱敏副本的跨轮锁定反馈**：保留组长流式 ZIP 打包下载论文权限与实名专家明细；点击反馈须带 `expected_round_no` 防跨轮旧页；若组长总结含当轮专家实名/机构则拒发提示修改（`42200`），而对已提交不可改的专家原始评语保留原件不变、支持组长传入脱敏副本 `sanitized_expert_opinions`（或服务端自动脱敏掩码）生成对外 `expert_opinions_snapshot_json`，彻底杜绝反馈死锁
- **Out of Scope**：
  - 评估院抽检、指标编辑与复审审批（归属 Track 1）
  - 教务处校审与整改验收（归属 Track 2）
  - 二级学院上传与整改回复（归属 Track 3）
  - 新增数据库表或 Alembic 迁移（完全复用 Wave 0.5 冻结的 21 张表）

## Capabilities

### New Capabilities
- `expert-profile-and-security`: 普通专家与组长按角色差异化首次档案初始化（组长免采集银行卡/身份证、确认所属高校）、加密脱敏个人中心维护及统一策略手机/邮箱验证码换绑能力
- `leader-dispatch-and-feedback`: 专家组组长按学科锁定模板版本与截止期的自动/手动推送（含同校回避与专家不足降级提示）、逾期任务催办与收回改派、多专家结果聚合下载及带通知的反馈高校能力
- `expert-thesis-review`: 普通专家有效任务隔离、未审批置空详情、左右分栏原生 PDF 预览/流式打包下载、双卡点同校回避、一票否决与服务端重算分项评分（含满分快照与文件版本绑定）能力

### Modified Capabilities
<!-- 仅引入专家与组长端新能力域，不修改已归档主规范 -->

## Impact

- **允许修改的代码目录边界**（严禁越界修改其他轨道目录）：
  - 后端：`backend/app/modules/expert/*`、`backend/tests/test_expert.py`
  - 前端：`frontend/src/api/expert.ts`、`frontend/src/views/expert/*`、`frontend/src/router/modules/expert.ts`
- **跨轨道协作契约**：直接复用 Wave 0.5 的 21 张表、`transition_thesis_status()`、`notify_user()`、`StorageBackend` 与统一等级映射函数。
