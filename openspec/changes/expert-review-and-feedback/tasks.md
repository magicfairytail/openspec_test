# Tasks

> **归属轨道**：`Track 4 - Expert`（专家与专家组组长评审全栈线，分支 `feat/expert-review-and-feedback`）  
> **前置依赖**：Wave 0 + Wave 0.5（`foundation-amendment`）已合入 `main`  
> **独占目录**：`backend/app/modules/expert/`、`backend/tests/test_expert.py`、`frontend/src/api/expert.ts`、`frontend/src/views/expert/`、`frontend/src/router/modules/expert.ts`

## 1. 专家与组长后端服务与接口

- [x] 1.1 `[Backend]` 在 `backend/app/modules/expert/schemas.py` 定义按角色差异化的首次档案初始化、换绑验证码、带 `rubric_id`/`due_at` 的派发、催办/收回改派、服务端重算评议提交及组长反馈 Pydantic 模型
- [x] 1.2 `[Backend]` 在 `backend/app/modules/expert/service.py` 实现差异化档案初始化（普通专家必填银行卡/身份证/确认高校；**专家组组长严禁采集银行卡/开户行/身份证，传入即拒 42200**）、全字段脱敏查询与统一策略手机/加密邮箱换绑
- [x] 1.3 `[Backend]` 在 `backend/app/modules/expert/service.py` 实现组长派发（按论文 `discipline_category` 锁定启用版本 `rubric_id`、设 `due_at`、严格同校回避、自动推送人数不足明确降级报错、`notify_user` 通知）、逾期催办、收回改派（旧任务 `cancelled` 立即收回权限），以及组长明细展示（姓名/机构/脱敏账号/评分/等级/结果/评语）、流式 ZIP 下载与按模板 `pass_score` 发布反馈高校（原子冻结匿名 `expert_opinions_snapshot_json` 并通知教务处与学院）
- [x] 1.4 `[Backend]` 在 `backend/app/modules/expert/service.py` 与 `router.py` 实现普通专家有效任务隔离、**真双盲响应与匿名文件名流式 ZIP 下载**、草稿暂存与恢复（`save-draft`）、正式提交必填评语（≥20字）与二级要素防漏填校验、`max_score_snapshot` + `thesis_file_id` 证据落库、调用 `evaluate_rubric_grade()` 动态重算（兼容临床医学 `9/8/7/5`），以及全员提交自动汇总（一票否决强制 `avg_score = 0.00, final_grade = "D"`，推进至 `REVIEWED_PENDING` 并通知组长）

## 2. 专家端与组长端前端页面（统一复用 `tokens.css` / `common.css` / `<PageHeader>` / `<StatusTag>`）

- [x] 2.1 `[Frontend]` 在 `frontend/src/api/expert.ts` 封装个人档案、派发、催办/改派、评审与反馈全部 API
- [x] 2.2 `[Frontend]` 实现 `ProfileView.vue`（普通专家必填结算信息；**组长界面完全隐藏银行卡/开户行/身份证字段**；支持所属高校/校外专家确认与手机/邮箱换绑弹窗）
- [x] 2.3 `[Frontend]` 实现 `ReviewHomeView.vue`（双盲列表无高校/学院/作者/导师列、展示截止时间 `due_at` 与未审批置空详情）与 `ReviewWorkspaceView.vue`（`.sc-split-workspace` 双盲左右分栏：左栏原生 PDF 预览与匿名打包下载，右栏一票否决 + 二级要素完整性校验 + ≥20字评语校验 + 草稿保存恢复与正式提交）
- [x] 2.4 `[Frontend]` 实现 `LeaderDispatchView.vue`（含截止天数设置、自动推送专家不足时一键切换手动跨专业选择）与 `LeaderResultsView.vue`（展示专家姓名/机构/账号/评分/等级/评语明细、未交专家一键催办/收回改派按钮、论文打包下载与反馈高校禁用控制）并更新 `router/modules/expert.ts`

## 3. 契约测试与 SDD 验收收口

- [x] 3.1 `[Contract/Test]` 编写 `backend/tests/test_expert.py`：覆盖校外组长初始化成功、组长传结算项或专家自改 `school_id`/`is_external` 被拒（42200）、重复身份证（40900）、无短信网关换绑新手机号拒绑保原号、普通专家真双盲且剔除 `plagiarism_report`、草稿暂存恢复、专家提交事前拦截含本人实名/机构评语（42200）、一票否决 `item_scores=[]` 提交成功、未否决负分/重复项/跨模板项/漏填返 42200、`(59.99+60.00)/2 = 59.995 -> 60.00 -> C/PASSED` 先舍入再判定、多组长共享协同操作与撤单缺额并发补派最多成功 1 次且 `due_at = max(原/本轮最大, now+due_days)`、组长反馈 `expected_round_no` 跨轮拦截（40901）、总结含专家实名拦截（42200）及保留原件以脱敏副本 `sanitized_expert_opinions` 顺利发布不死锁
- [x] 3.2 `[Contract/Test]` 执行 `cd backend && pytest -v` 与 `cd frontend && npm run build` 零错误通过
- [x] 3.3 `[Contract/Test]` 执行 `openspec validate "expert-review-and-feedback" --strict` 通过且无跨轨道文件越界改动
