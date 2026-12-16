# Tasks

> **归属轨道**：`Track 2 - AcademicAffairs`（学校教务处全栈线，分支 `feat/academic-affairs-management`）  
> **独占目录**：`backend/app/modules/academic_affairs/`、`backend/tests/test_academic_affairs.py`、`frontend/src/api/academicAffairs.ts`、`frontend/src/views/academic_affairs/`、`frontend/src/router/modules/academicAffairs.ts`  
> **执行拓扑**：`1. 教务处后端接口与 PDF 导出` + `2. 教务处前端四页面`（可并行）→ `3. 联调与契约/越权测试验收`

## 1. 教务处后端服务与接口（仅编辑 `backend/app/modules/academic_affairs/`）

- [ ] 1.1 `[Backend]` 在 `backend/app/modules/academic_affairs/schemas.py` 定义学校信息、二级学院、院级账号、校审队列、全校结果、复审申请与整改下发全部 Pydantic 契约
- [ ] 1.2 `[Backend]` 在 `backend/app/modules/academic_affairs/service.py` 实现首次登录学校信息完善（更新 `schools` + 置 `is_first_login=false`）及日常修改，严格限定本校 `school_id`
- [ ] 1.3 `[Backend]` 在 `backend/app/modules/academic_affairs/service.py` 实现本校二级学院 CRUD 与院级 `college` 账号管理（强制校验目标学院归属本校，手机号加密脱敏）
- [ ] 1.4 `[Backend]` 在 `backend/app/modules/academic_affairs/service.py` 实现校级论文待审队列、事务化批量审核通过（`PENDING_SCHOOL -> SUBMITTED`）与退回修改（`PENDING_SCHOOL -> RETURNED`，强制非空原因）
- [ ] 1.5 `[Backend]` 在 `backend/app/modules/academic_affairs/pdf_exporter.py` 与 `service.py`、`router.py` 实现全校抽检统计卡片、多条件筛选、详情查询、单篇 PDF 报告导出，以及 `FAILED` 论文复审申请与下发学院整改端点

## 2. 教务处前端管理页面（仅编辑 `frontend/src/{api,views,router/modules}/academic*`）

- [ ] 2.1 `[Frontend]` 在 `frontend/src/api/academicAffairs.ts` 封装全部教务处端 API 与二进制 PDF 下载方法
- [ ] 2.2 `[Frontend]` 实现 `frontend/src/views/academic_affairs/SchoolInfoView.vue`（对齐原原型图，首次登录以强制引导态提示完善省份/市区地址/学校名称/学生人数，保存后刷新 `/auth/me` 自动解锁工作台；日常支持修改保存）
- [ ] 2.3 `[Frontend]` 实现 `frontend/src/views/academic_affairs/CollegesView.vue`（本校二级学院列表/增改启停 + 院级账号创建/启停/重置密码管理）
- [ ] 2.4 `[Frontend]` 实现 `frontend/src/views/academic_affairs/ReviewQueueView.vue`（校级待审论文筛选表格、勾选批量通过上报、单篇退回原因弹窗）与 `ResultsView.vue`（全校已上传/已上报/已评审统计卡片、多维筛选、评议详情抽屉与 PDF 导出、未通过论文发起复审/下发整改弹窗）
- [ ] 2.5 `[Frontend]` 更新 `frontend/src/router/modules/academicAffairs.ts` 将 4 条路由挂载至真实页面组件

## 3. 契约测试与 SDD 验收收口（串行）

- [ ] 3.1 `[Contract/Test]` 编写 `backend/tests/test_academic_affairs.py`：覆盖首次登录 `jwc_new` 完善学校信息解除 `40301` 拦截、本校二级学院与院级账号管理、批量审核通过与退回原因校验、全校结果统计与 `%PDF-` 报告导出、复审申请与下发整改状态流转、非法状态 `40901` 及跨校越权 `40300` 测试
- [ ] 3.2 `[Contract/Test]` 执行 `cd backend && pytest -v` 全部通过，执行 `cd frontend && npm run build` 零错误通过
- [ ] 3.3 `[Contract/Test]` 执行 `openspec validate "academic-affairs-management" --strict` 校验通过，核对 `git status` 确认未越界修改其他轨道文件
