# Tasks

> **归属轨道**：`Track 4 - Expert`（专家与专家组组长评审全栈线，分支 `feat/expert-review-and-feedback`）  
> **独占目录**：`backend/app/modules/expert/`、`backend/tests/test_expert.py`、`frontend/src/api/expert.ts`、`frontend/src/views/expert/`、`frontend/src/router/modules/expert.ts`  
> **执行拓扑**：`1. 专家与组长后端服务` + `2. 专家端与组长端前端页面`（可并行）→ `3. 联调与契约/越权测试验收`

## 1. 专家与组长后端服务与接口（仅编辑 `backend/app/modules/expert/`）

- [ ] 1.1 `[Backend]` 在 `backend/app/modules/expert/schemas.py` 定义专家首次初始化、个人档案/换绑、组长派发/汇总/反馈以及专家评审草稿/提交全部 Pydantic 模型
- [ ] 1.2 `[Backend]` 在 `backend/app/modules/expert/service.py` 实现专家/组长首次登录强制初始化（加密保存银行卡/身份证 + 校验密码强度并改密使旧 Token 失效 + 置 `is_first_login=false`）、个人档案脱敏维护及短信/邮箱验证码换绑（复用 `security.py` 与 `verification.py`）
- [ ] 1.3 `[Backend]` 在 `backend/app/modules/expert/service.py` 实现专家组组长待派发池查询、可用专家过滤（同校回避）、自动/手动多专家推送（`SAMPLED -> REVIEWING`，同轮防重），以及结果汇总详情（含多专家明细）与定向反馈高校（`REVIEWED_PENDING -> PASSED/FAILED`，`feedback_pushed=true` 幂等锁与复审重激活支持）
- [ ] 1.4 `[Backend]` 在 `backend/app/modules/expert/service.py` 与 `router.py` 实现普通专家本人任务隔离查询、未审批置空详情、基于 `StorageBackend` 的在线 PDF 预览流与 ZIP 打包下载、一票否决 + 一二级指标打分（草稿保存、正式提交、全员提交后自动计算平均分/等级并流转至 `REVIEWED_PENDING`），严格绑定角色与任务归属校验

## 2. 专家端与组长端前端页面（仅编辑 `frontend/src/{api,views,router/modules}/expert*`）

- [ ] 2.1 `[Frontend]` 在 `frontend/src/api/expert.ts` 封装专家个人中心、组长派发/反馈与普通专家评审全部 API（含预览流与 ZIP 下载）
- [ ] 2.2 `[Frontend]` 实现 `frontend/src/views/expert/ProfileView.vue`（兼容首次登录强制填报+改密重登表单含红黄绿密码强度条，以及日常个人中心脱敏展示、手机绑定短信验证码弹窗、邮箱绑定弹窗与修改密码弹窗，对齐原型图 15~18）
- [ ] 2.3 `[Frontend]` 实现 `frontend/src/views/expert/ReviewHomeView.vue`（普通专家评审主页：标题/专业/状态筛选、初审/复审标识、分页、未审批置空详情弹窗）与 `ReviewWorkspaceView.vue`（左右分栏评审页：左栏论文预览与打包下载，右栏一票否决复选 + 一二级指标评分表单 + 保存/立即提交/关闭按钮，对齐原型图 8、9、19）
- [ ] 2.4 `[Frontend]` 实现 `frontend/src/views/expert/LeaderDispatchView.vue`（组长抽取论文页 + 自动/手动推送专家弹窗，对齐原型图 13~14）与 `LeaderResultsView.vue`（组长评审结果页 + 多专家明细详情弹窗 + 展示普通专家意见与填写总结的“反馈高校”弹窗，推送后按钮置灰禁用，对齐原型图 6、10、20、21）
- [ ] 2.5 `[Frontend]` 更新 `frontend/src/router/modules/expert.ts` 挂载上述全部专家与组长页面路由（含 `/expert/reviews/:assignmentId` 工作台隐藏菜单路由）

## 3. 契约测试与 SDD 验收收口（串行）

- [ ] 3.1 `[Contract/Test]` 编写 `backend/tests/test_expert.py`：覆盖首次登录 `expert_new` 低强度密码拒收与完整档案+改密后旧 Token 失效、个人中心银行卡/身份证/手机号脱敏与短信验证码换绑防重放、组长自动/手动推送与同校回避拒绝、普通专家未审批详情置空与越权访问他人任务返回 40300、草稿保存与一票否决提交、双专家全员提交自动汇总流转 `REVIEWED_PENDING`、组长反馈高校后重复反馈返回 40901 及复审重置后再次反馈成功
- [ ] 3.2 `[Contract/Test]` 执行 `cd backend && pytest -v` 全部通过，执行 `cd frontend && npm run build` 零错误通过
- [ ] 3.3 `[Contract/Test]` 执行 `openspec validate "expert-review-and-feedback" --strict` 校验通过，核对 `git status` 确认未越界修改其他轨道文件
