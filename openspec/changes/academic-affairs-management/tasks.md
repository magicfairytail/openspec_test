# Tasks

> **归属轨道**：`Track 2 - AcademicAffairs`（学校教务处全栈线，分支 `feat/academic-affairs-management`）  
> **前置依赖**：Wave 0 + Wave 0.5（`foundation-amendment`）已合入 `main`  
> **独占目录**：`backend/app/modules/academic_affairs/`、`backend/tests/test_academic_affairs.py`、`frontend/src/api/academicAffairs.ts`、`frontend/src/views/academic_affairs/`、`frontend/src/router/modules/academicAffairs.ts`

## 1. 教务处后端服务与接口

- [ ] 1.1 `[Backend]` 在 `backend/app/modules/academic_affairs/schemas.py` 定义含 `city_code` 的学校档案、二级学院与院级账号、校审队列、全校结果、限次复审及整改下发/验收全部 Pydantic 契约
- [ ] 1.2 `[Backend]` 在 `backend/app/modules/academic_affairs/service.py` 实现学校信息补全（置 `schools.profile_completed=true`）与日常修改，以及本校二级学院 CRUD 与院级 `college` 账号管理（自动生成 10 位强随机 72h 临时密码、支持过期补发、手机/邮箱加密脱敏）
- [ ] 1.3 `[Backend]` 在 `backend/app/modules/academic_affairs/service.py` 实现校审待审列表、盲审主文档/必交查重报告/整改论文当前版本 PDF 在线预览与流式 ZIP 打包下载、事务化批量审核通过（`transition_thesis_status` 写审计）及退回通知（`notify_user`）
- [ ] 1.4 `[Backend]` 在 `backend/app/modules/academic_affairs/service.py` 与 `router.py` 实现与院级统一口径的全校统计卡片（`draft_total` + `submitted_to_school_total`）、仅读取最新已发布 `school_feedbacks` 快照的结果详情与含组长总结+匿名专家明细的中文 PDF 导出、提交即计次限 1 次复审申请（`COUNT(recheck_requests) < 1`）、整改下发及整改验收关闭/退回重改（`RECTIFIED -> RECTIFIED_CLOSED / RECTIFYING`）

## 2. 教务处前端管理页面（统一复用 `tokens.css` / `common.css` / `<PageHeader>` / `<StatusTag>`）

- [ ] 2.1 `[Frontend]` 在 `frontend/src/api/academicAffairs.ts` 封装全部教务处端 API（含 PDF 预览/导出与 ZIP 下载）
- [ ] 2.2 `[Frontend]` 实现 `SchoolInfoView.vue`（含四川省 21 市州下拉选择器，首次补全后刷新 `/auth/me` 解锁工作台）与 `CollegesView.vue`（二级学院与院级账号管理）
- [ ] 2.3 `[Frontend]` 实现 `ReviewQueueView.vue`（含论文 PDF / 查重报告在线预览抽屉、勾选批量通过、退回原因弹窗）
- [ ] 2.4 `[Frontend]` 实现 `ResultsView.vue`（统一口径统计条、多维筛选、组长总结与匿名专家评语明细展示、中文 PDF 报告导出、限 1 次复审申请按钮控制、下发整改弹窗）与 `RectificationsView.vue`（整改验收管理页：预览必交新版整改论文 `rectification_thesis` PDF、验收通过归档或退回重改）并更新 `router/modules/academicAffairs.ts`

## 3. 契约测试与 SDD 验收收口

- [ ] 3.1 `[Contract/Test]` 编写 `backend/tests/test_academic_affairs.py`：覆盖市州学校档案补全解锁 `40301`、院级账号 72h 随机临时密码补发与本校强制下线、未勾选 `anonymity_verified` 校审通过被拒（42200）、盲审主文档/查重报告/整改论文 PDF 预览与跨校 403、批量审核与退回写 `audit_logs`+`notifications`、复审获批后 `reviewed_total` 不倒退且未发布前读写隔离、详情与共享中文 `%PDF-` 导出含组长总结及匿名专家明细、复审被驳回后二次申请返回 `40901`、整改验收通过进入 `RECTIFIED_CLOSED` 及退回重改流转
- [ ] 3.2 `[Contract/Test]` 执行 `cd backend && pytest -v` 与 `cd frontend && npm run build` 零错误通过
- [ ] 3.3 `[Contract/Test]` 执行 `openspec validate "academic-affairs-management" --strict` 通过且无跨轨道文件越界改动
