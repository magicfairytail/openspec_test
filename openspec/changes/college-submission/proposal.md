# Proposal

## Why

根据两轮全链路评审闭环结论（v2.1 + v2.2），学校二级学院端作为论文数据与匿名盲审定稿文件的源头填报入口，需补齐毕业届别、学科门类、指导教师与论文类型 4 个核心业务字段，强制提交校审时同时具备盲审匿名主文档 PDF、查重率与查重报告 PDF 并通知教务处，严格区分单槽版本化 PDF（永不覆盖原件）与多文件追加附件（互不覆盖并存），统一校院两级统计口径、基于已发布反馈快照查看含组长总结与匿名专家评语明细的评审结果，并强制整改响应上传新版整改论文 PDF（`rectification_thesis`）及整改说明。

本修订为 YYY-20 实现对齐：在既有契约上补齐已合入 `main` 的 `foundation-amendment` fail-closed 要求（PDF 元数据剥离不可降级、`.zip` 附件敏感词/路径穿越不可跳过、整改提交失败整次回滚不留孤儿文件），并明确通知只发本校启用的教务处账号、学院动作审计主体为 `college`。原变更中尚未满足独立验收与正式环境门禁的任务保持未勾选，不因本修订改变状态。

- **归属开发轨道**：`Track 3 - College`（学校二级学院全栈并行线）
- **涉及角色页面**：学校二级学院（`college`）专属页面——`查询结果`、`上传材料`、`整改通知`
- **前置依赖 Change**：`core-project-foundation`（已归档）、`auth-rbac-and-account-center`（已归档）、`foundation-amendment`（Wave 0.5）

## What Changes

- **In Scope**：
  - **完整元数据填报、必交盲审与查重材料及版本/多附件隔离上传**：填报毕业届别（`graduation_year`）、论文类型（`thesis_type`）、学科门类（`discipline_category`）、院系、专业、班级、学生姓名、学号、指导教师（`supervisor`）、论文题目、简介与查重率；提交校审时**无条件强制校验盲审主文档 `main_thesis`（`.pdf`）、查重率 `plagiarism_rate` 与查重报告 `plagiarism_report`（`.pdf`）全部齐备**，并调用 `notify_user()` 通知本校教务处；单槽角色重传递增 `version + 1` 保留历史原件，多文件角色 `attachment` 允许多份 `is_current=true` 并存互不覆盖
  - **幂等 CSV 批量导入与纯草稿软删除**：上传 UTF-8 CSV 批量建 `DRAFT` 草稿，强制校验本院内 `(graduation_year, student_no)` 不重复，重复行计入 `failed_rows` 不产生脏草稿；支持对从未提交过的 `DRAFT` 草稿执行软删除（`is_deleted = true`）
  - **退回论文原地修改重报**：取消 `RETURNED -> DRAFT` 歧义路径，`RETURNED` 论文编辑元数据或上传新版 PDF 保存时保持 `RETURNED`，点击“重新提交校审”经统一状态服务流转至 `PENDING_SCHOOL` 并通知教务处
  - **与校级统一口径的统计、发布快照读写隔离与含匿名专家评语 PDF 导出**：统计条显式拆分 `draft_total`（草稿数）与 `submitted_to_school_total`（非草稿已提交数，各学院加总严格等于校级同名指标），并展示已抽中、未抽中（`NOT_SAMPLED`）与已评审总数；精确映射 `group:reviewing`/`group:reviewed`/`group:failed`/`group:not_sampled` 与 14 态枚举；**详情与中文 PDF 导出仅读取最新已发布 `school_feedbacks` 快照**，同时展示组长反馈总结与匿名专家评分/等级/评语明细
  - **强制上传新版整改论文的整改响应闭环**：对 `RECTIFYING` 状态整改单（含初次下发及教务处验收不通过退回重改）**强制上传新版整改论文 PDF（`file_role = rectification_thesis`，单槽版本化）并填写非空整改说明**（另可追加多份 `rectification_attachment` 佐证附件），提交后流转至 `RECTIFIED` 并通知教务处验收
  - **安全落盘与通知审计边界（fail-closed）**：主文档与整改论文 PDF 无法解析或剥离元数据后不是合法 PDF 时 MUST 以 `40002` 拒绝，不保留原字节兜底、不写文件记录、不推进状态；`.zip` 附件缺少敏感词集合或命中敏感词/路径穿越条目时 MUST 拒绝；整改响应中主文件或任一佐证附件失败 MUST 整次回滚并删除已写入对象；提交校审与整改提交通知只投递本校 `status = 1` 的教务处账号，审计 `actor_role = college`
- **Out of Scope**：
  - 教务处校审、复审申请与整改验收关闭（归属 Track 2）
  - 评估院抽检与数据大屏（归属 Track 1）
  - 专家评审与组长反馈（归属 Track 4）
  - 新增数据库表或重复造 PDF 库（完全复用 Wave 0.5 冻结的 21 张表与共享 `pdf_report.py`）

## Capabilities

### New Capabilities
- `college-thesis-upload`: 二级学院含学科/导师/届别的论文填报、强制 PDF 主文档与查重报告多版本追加上传、幂等 CSV 批量导入、纯草稿软删除及退回原地修改重报能力
- `college-results-and-rectification`: 二级学院限本院范围的精确四段统计与快捷状态分组检索、共享引擎单篇中文 PDF 导出，以及支持退回重改的整改材料提交闭环能力

### Modified Capabilities
<!-- 仅引入二级学院端新能力域，不修改已归档主规范 -->

## Impact

- **允许修改的代码目录边界**（严禁越界修改其他轨道目录）：
  - 后端：`backend/app/modules/college/*`、`backend/tests/test_college.py`
  - 前端：`frontend/src/api/college.ts`、`frontend/src/views/college/*`、`frontend/src/router/modules/college.ts`
- **跨轨道协作契约**：复用 Wave 0.5 的 `transition_thesis_status()`、`generate_evaluation_pdf()`、`StorageBackend` 与 `assert_college_scope`。
