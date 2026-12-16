# Tasks

> **归属轨道**：`Track 3 - College`（学校二级学院全栈线，分支 `feat/college-submission`）  
> **独占目录**：`backend/app/modules/college/`、`backend/tests/test_college.py`、`frontend/src/api/college.ts`、`frontend/src/views/college/`、`frontend/src/router/modules/college.ts`  
> **执行拓扑**：`1. 学院端后端接口与 PDF 导出` + `2. 学院端前端三页面`（可并行）→ `3. 联调与契约/越权测试验收`

## 1. 二级学院后端服务与接口（仅编辑 `backend/app/modules/college/`）

- [ ] 1.1 `[Backend]` 在 `backend/app/modules/college/schemas.py` 定义论文创建/编辑、文件上传响应、CSV 导入结果、结果列表/详情及整改回复 Pydantic 模型
- [ ] 1.2 `[Backend]` 在 `backend/app/modules/college/service.py` 实现单篇论文草稿创建（自动绑定 `school_id`/`college_id` 与生成唯一 `thesis_code`）、主文档/附件经 `StorageBackend` 上传落库 `thesis_files`、校验主文档后提交校审（`DRAFT/RETURNED -> PENDING_SCHOOL`）及不可编辑态拦截（`40901`）
- [ ] 1.3 `[Backend]` 在 `backend/app/modules/college/service.py` 实现 UTF-8 CSV 论文清单批量导入草稿与行级错误收集
- [ ] 1.4 `[Backend]` 在 `backend/app/modules/college/pdf_exporter.py`、`service.py` 与 `router.py` 实现本院结果统计卡片、多条件筛选（兼容精确状态与原型快捷分组）、详情查询、单篇 PDF 导出以及整改通知查询与响应提交（`RECTIFYING -> RECTIFIED`），所有接口强制调用 `require_roles(UserRole.COLLEGE)` 与 `assert_college_scope`

## 2. 二级学院前端页面（仅编辑 `frontend/src/{api,views,router/modules}/college*`）

- [ ] 2.1 `[Frontend]` 在 `frontend/src/api/college.ts` 封装全部二级学院端 API（含 `multipart/form-data` 文件上传与 PDF 二进制导出）
- [ ] 2.2 `[Frontend]` 实现 `frontend/src/views/college/UploadMaterialView.vue`（对齐原原型图“上传材料”双列蓝白表单：题目/院系/专业/简介/班级/姓名/学号/查重率 + 上传文档 + 保存草稿/确认提交 + CSV 批量导入抽屉）
- [ ] 2.3 `[Frontend]` 实现 `frontend/src/views/college/ResultsView.vue`（对齐原原型图“查询结果”：已上传总数/已评审总数统计条、题目搜索与状态下拉筛选、表格展示、查看详情与底部“导出 PDF”按钮、退回论文“修改重报”编辑弹窗）
- [ ] 2.4 `[Frontend]` 实现 `frontend/src/views/college/RectificationsView.vue`（教务处整改通知列表、查看整改要求、提交整改说明与上传整改报告弹窗）
- [ ] 2.5 `[Frontend]` 更新 `frontend/src/router/modules/college.ts` 将 3 条路由挂载至真实页面组件

## 3. 契约测试与 SDD 验收收口（串行）

- [ ] 3.1 `[Contract/Test]` 编写 `backend/tests/test_college.py`：覆盖上传主文档并提交校审、无主文档提交返回 400、非法扩展名返回 40002、退回论文修改重报成功、已上报/评审中论文拒绝修改（40901）、CSV 批量导入草稿、同校跨学院访问列表/详情/PDF/整改返回 40300、本院单篇 `%PDF-` 导出及整改提交流转 `RECTIFIED`
- [ ] 3.2 `[Contract/Test]` 执行 `cd backend && pytest -v` 全部通过，执行 `cd frontend && npm run build` 零错误通过
- [ ] 3.3 `[Contract/Test]` 执行 `openspec validate "college-submission" --strict` 校验通过，核对 `git status` 确认未越界修改其他轨道文件
