# Tasks

> **归属轨道**：`Track 3 - College`（学校二级学院全栈线，分支 `feat/college-submission`）  
> **前置依赖**：Wave 0 + Wave 0.5（`foundation-amendment`）已合入 `main`  
> **独占目录**：`backend/app/modules/college/`、`backend/tests/test_college.py`、`frontend/src/api/college.ts`、`frontend/src/views/college/`、`frontend/src/router/modules/college.ts`
>
> **勾选口径**：任务仅在独立验收与正式门禁通过后勾选；本次 Spec 修订只对齐契约与任务描述，不勾选任何任务。

## 1. 二级学院后端服务与接口

- [ ] 1.1 `[Backend]` 在 `backend/app/modules/college/schemas.py` 定义含 `graduation_year`/`discipline_category`/`supervisor`/`thesis_type` 的论文创建编辑、版本化文件上传、幂等 CSV 导入、四段统计与整改响应 Pydantic 模型
- [ ] 1.2 `[Backend]` 在 `backend/app/modules/college/service.py` 实现草稿创建/软删除（仅限 `DRAFT`）、单槽 PDF 多版本（`main_thesis`/`plagiarism_report` 强制 `.pdf` 且递增 `version`）与多文件 `attachment` 追加并存隔离、提交/重报校审（无条件强制盲审主文档 PDF + `plagiarism_rate` + `plagiarism_report` PDF，走 `transition_thesis_status` 写审计并 `notify_user` 通知本校启用的教务处账号）；上传与提交执行 fail-closed：主文档 PDF 元数据剥离失败即 `40002` 且不重置 `blind_confirmed`、`.zip` 附件以非空敏感词集合扫描并在提交前按最终身份字段复扫当前附件，失败不递增 `submission_version`
- [ ] 1.3 `[Backend]` 在 `backend/app/modules/college/service.py` 实现按 `(college_id, graduation_year, student_no)` 幂等防重的 UTF-8 CSV 批量导入草稿
- [ ] 1.4 `[Backend]` 在 `backend/app/modules/college/service.py` 与 `router.py` 实现与校级统一口径的统计卡片（`draft_total` + `submitted_to_school_total`）、快捷状态分组筛选、严格读取最新已发布 `school_feedbacks` 快照的结果详情（含组长总结 + 匿名专家明细）与共享中文 PDF 导出，以及强制上传 `rectification_thesis` PDF + `response_note` 并通知本校启用教务处的整改提交接口；整改响应仅 `pending` + `RECTIFYING` 可提交，整改论文先经 `strip_pdf_metadata()` fail-closed 剥离、佐证 `.zip` 扫描敏感词/路径穿越，主文件或任一附件失败时回滚事务并删除本次已写入的全部对象，整改单 `submit_version` 仅在成功后递增

## 2. 二级学院前端页面（统一复用 `tokens.css` / `common.css` / `<PageHeader>` / `<StatusTag>`）

- [ ] 2.1 `[Frontend]` 在 `frontend/src/api/college.ts` 封装二级学院全部 API（含多角色 PDF 上传、草稿删除与 PDF 报告下载）
- [ ] 2.2 `[Frontend]` 实现 `UploadMaterialView.vue`（含届别、学科门类下拉、指导教师、必填查重率与查重报告 PDF、盲审匿名确认提示、多附件追加列表及幂等 CSV 导入抽屉）
- [ ] 2.3 `[Frontend]` 实现 `ResultsView.vue`（含 `draft_total` 与 `submitted_to_school_total` 统一口径统计条、快捷分组与精确状态筛选、草稿删除、退回原地修改重报弹窗、组长总结与匿名专家评语明细展示及中文 PDF 导出）
- [ ] 2.4 `[Frontend]` 实现 `RectificationsView.vue`（强制上传新版整改论文 `rectification_thesis` PDF、可选多份整改佐证附件与整改说明提交）并更新 `router/modules/college.ts`

## 3. 契约测试与 SDD 验收收口

- [ ] 3.1 `[Contract/Test]` 编写 `backend/tests/test_college.py`：覆盖提交校审 13 项必填校验（缺项 42200）、仅改摘要保留原配对报告重报成功、先传报告后传正文/同秒上传成功、换正文复用旧报告 ID 拒交（40000）、误传附件独立软删除（`DELETE /files/{file_id}`）、`.docx` 去属性与 `.zip` 敏感名拦截、纯草稿软删除与非草稿禁删、CSV 幂等、跨学院 40300、校院统一口径与 4 个快捷分组全映射、首次反馈前导出 PDF 返回 `40901`、整改上传 `rectification_thesis` 不失效原 `main_thesis` 且递增 `submit_version` 通知教务处；并覆盖损坏主文档 PDF 被拒且不改 `blind_confirmed`、整改论文 PDF 损坏被拒且整改单/论文状态不变、整改佐证 `.zip` 命中敏感词或路径穿越时整次回滚并清除已写入的整改论文与附件对象、提交校审与整改提交审计 `actor_role = college`
- [ ] 3.2 `[Contract/Test]` 执行 `cd backend && pytest -v` 与 `cd frontend && npm run build` 零错误通过
- [ ] 3.3 `[Contract/Test]` 执行 `openspec validate "college-submission" --strict` 通过且无跨轨道文件越界改动
