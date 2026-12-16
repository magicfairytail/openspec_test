# Tasks

> **归属轨道**：`Track 1 - Institute`（评估院全栈线，分支 `feat/evaluation-institute-portal`）  
> **独占目录**：`backend/app/modules/institute/`、`backend/tests/test_institute.py`、`frontend/src/api/institute.ts`、`frontend/src/views/institute/`、`frontend/src/router/modules/institute.ts`  
> **执行拓扑**：`1. 后端契约与核心服务` + `2. 前端 API 与页面骨架`（可并行）→ `3. 业务页面与 ECharts 大屏联调` → `4. 契约测试与 SDD 验收`

## 1. 评估院后端接口与领域服务（仅编辑 `backend/app/modules/institute/`）

- [ ] 1.1 `[Backend]` 在 `backend/app/modules/institute/schemas.py` 定义账号中心、评审指标模板、抽检规则/批次、复审审批及数据大屏全部请求/响应 Pydantic 模型
- [ ] 1.2 `[Backend]` 在 `backend/app/modules/institute/service.py` 实现账号创建/编辑/启停/重置密码服务（自动联动初始化 `schools` 或 `expert_profiles`，手机号加密脱敏，写入 `audit_logs`）
- [ ] 1.3 `[Backend]` 在 `backend/app/modules/institute/service.py` 实现评审指标模板 CRUD（校验二级指标满分合计等于 `max_score`、默认模板互斥切换及学科特殊规则保存）
- [ ] 1.4 `[Backend]` 在 `backend/app/modules/institute/service.py` 实现抽检规则查看/修改、事务化抽查名单生成引擎（`SUBMITTED -> SAMPLED`）以及复审审批状态流转（批准重设 `recheck` 与 `feedback_pushed=false`，驳回恢复 `FAILED`，重复审批返回 `40901`）
- [ ] 1.5 `[Backend]` 在 `backend/app/modules/institute/service.py` 与 `router.py` 实现数据大屏聚合统计（空库安全零值）并暴露全部 `/api/v1/institute/*` 路由，所有端点强制绑定 `require_roles(UserRole.INSTITUTE_ADMIN)`

## 2. 评估院前端管理页与系统使用数据大屏（仅编辑 `frontend/src/{api,views,router/modules}/institute*`）

- [ ] 2.1 `[Frontend]` 在 `frontend/src/api/institute.ts` 封装全部评估院端 REST API 客户端方法与 TypeScript 类型
- [ ] 2.2 `[Frontend]` 实现 `frontend/src/views/institute/AccountsView.vue`（账号筛选分页列表、新建教务处/专家/组长/管理员弹窗、启停切换、重置初始密码）与 `RubricsView.vue`（一级/二级指标动态表单、特殊学科等级规则配置）
- [ ] 2.3 `[Frontend]` 实现 `frontend/src/views/institute/SamplingRulesView.vue`（当前规则卡片、更改规则弹窗[比例必填/地区院校专业可选]、一键生成抽查名单与历史批次表）与 `RechecksView.vue`（复审申请列表与批准/驳回审批弹窗）
- [ ] 2.4 `[Frontend]` 实现 `frontend/src/views/institute/DashboardView.vue`（深色科技政务风系统使用数据大屏，集成 ECharts 5 渲染月度提交趋势、高校排名柱状图、查重分析率与通过率环形图、访问量 KPI 与运行明细表）
- [ ] 2.5 `[Frontend]` 更新 `frontend/src/router/modules/institute.ts` 将 5 条占位路由指向上述真实页面组件

## 3. 契约测试与 SDD 验收收口（串行）

- [ ] 3.1 `[Contract/Test]` 编写 `backend/tests/test_institute.py`：覆盖账号创建/脱敏/重置改密失效、指标总分校验、抽检比例校验/按规则抽中 `SUBMITTED` 且不抽中 `DRAFT`、无候选论文返回 400、复审批准重激活与重复审批 40901、数据大屏正常与空库统计、以及非评估院角色越权 403 测试
- [ ] 3.2 `[Contract/Test]` 执行 `cd backend && pytest -v` 全部通过，执行 `cd frontend && npm run build`（`vue-tsc --noEmit && vite build`）零错误通过
- [ ] 3.3 `[Contract/Test]` 执行 `openspec validate "evaluation-institute-portal" --strict` 校验通过，核对 `git status` 确认未越界修改其他轨道文件
