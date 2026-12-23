# Tasks

> **归属轨道**：`Track 1 - Institute`（评估院全栈线，分支 `feat/evaluation-institute-portal`）  
> **前置依赖**：Wave 0 + Wave 0.5（`foundation-amendment`）已合入 `main`  
> **独占目录**：`backend/app/modules/institute/`、`backend/tests/test_institute.py`、`frontend/src/api/institute.ts`、`frontend/src/views/institute/`、`frontend/src/router/modules/institute.ts`

## 1. 评估院后端接口与领域服务

- [ ] 1.1 `[Backend]` 在 `backend/app/modules/institute/schemas.py` 定义账号中心（含 `city_code`、专家 `school_id`/`is_external`、72h 随机临时密码、冲突任务撤回计数、强制下线）、含 `pass_score` 与 `grade_thresholds_json` 的版本化评审模板、绑定届别抽检/结批/作废、复审审批与大屏全部 Pydantic 模型
- [ ] 1.2 `[Backend]` 在 `backend/app/modules/institute/service.py` 实现账号 CRUD（教务处建空壳校、校内专家必填所属高校、10 位强随机临时密码与 72h 补发、变更专家 `school_id` 自动撤回在途冲突任务并通知组长、一键强制下线自增 `token_version`）
- [ ] 1.3 `[Backend]` 在 `backend/app/modules/institute/service.py` 实现评审指标模板管理（`pass_score`/`grade_thresholds_json` 与一二级权重校验，兼容临床医学/护理学 `9/8/7/5`；已被引用模板修改自动克隆 `version + 1` 保留历史只读）
- [ ] 1.4 `[Backend]` 在 `backend/app/modules/institute/service.py` 实现市州编码抽检规则、绑定 `graduation_year` 的抽查/补抽批次生成（落盘 `SAMPLED`/`NOT_SAMPLED` 至 `sampling_batch_items`）、正常结批（`/close`，校验全部抽中论文达终态）、未派发批次作废（`/void`）以及复审审批（驳回不退还额度）
- [ ] 1.5 `[Backend]` 在 `backend/app/modules/institute/service.py` 与 `router.py` 实现基于 `access_logs` 的大屏 PV/UV 与业务统计聚合，并挂载全部 `/api/v1/institute/*` 路由

## 2. 评估院前端管理页与深色数据大屏（统一复用 `tokens.css` / `<PageHeader>` / `<StatusTag>` / `echarts-theme.ts`）

- [x] 2.1 `[Frontend]` 在 `frontend/src/api/institute.ts` 封装全部评估院端 REST API 客户端方法
- [x] 2.2 `[Frontend]` 实现 `AccountsView.vue`（含市州选择、专家所属高校/校外标记、一次性临时密码展示弹窗、补发临时密码与一键强制下线）与 `RubricsView.vue`（展示版本号、`pass_score` 与 `grade_thresholds_json` 配置及临床医学 `9/8/7/5` 预设）
- [x] 2.3 `[Frontend]` 实现 `SamplingRulesView.vue`（21 市州下拉、必填届别生成/补抽名单、批次明细抽屉、正常结批按钮与未派发批次作废）与 `RechecksView.vue`
- [x] 2.4 `[Frontend]` 实现 `DashboardView.vue`（打开自动上报 `dashboard_open` 访问打点，使用 `--sc-screen-*` 与 `SC_SCREEN_BASE_OPTION` 渲染真实 PV/UV、月度趋势、高校排名、查重率与等级分布）并更新 `router/modules/institute.ts`

## 3. 契约测试与 SDD 验收收口

- [ ] 3.1 `[Contract/Test]` 编写 `backend/tests/test_institute.py`：覆盖校内专家缺 `school_id` 拒绝、72h 临时密码生成与补发、变更专家 `school_id` 自动撤回在途冲突任务并保留目标人数待补派、强制下线秒级吊销且禁对自己操作（40000）、标准 JSON 对象 `grade_thresholds_json` 与 `pass_score=7` 特殊模板配置、7 篇抽 20% 按 `ceil` 精准抽 2 篇、正常结批与未达终态拒结批（40901）、未派发批次作废、复审驳回不退还额度、大屏 `access_logs` PV/UV 与越权 403 测试
- [ ] 3.2 `[Contract/Test]` 执行 `cd backend && pytest -v` 与 `cd frontend && npm run build` 全部零错误通过
- [ ] 3.3 `[Contract/Test]` 执行 `openspec validate "evaluation-institute-portal" --strict` 通过且无跨轨道文件越界改动
