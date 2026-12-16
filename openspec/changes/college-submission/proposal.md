# Proposal

## Why

在省-校-院三级协同架构（1A + 3A）下，学校二级学院是毕业生论文数据与材料的源头填报单位。二级学院端需独立承载本学院论文元数据与文档上传（含草稿保存、提交校审、教务处退回修改重报及 CSV 批量导入）、严格限定本院数据范围的抽检结果查询与单篇 PDF 报告导出，以及响应教务处下发的问题论文整改闭环。

- **归属开发轨道**：`Track 3 - College`（学校二级学院全栈并行线）
- **涉及角色页面**：学校二级学院（`college`）专属页面——`查询结果`、`上传材料`、`整改通知`（以及退回论文编辑弹窗与评议详情/PDF 导出）
- **前置依赖 Change**：`core-project-foundation`（已归档）、`auth-rbac-and-account-center`（已归档）

## What Changes

- **In Scope**：
  - **论文材料填报与上传**：按原型图表单填写题目、院系、专业、简介、班级、学生姓名、学号、查重率（可选），通过 `StorageBackend` 上传论文主文档（`.pdf`/`.doc`/`.docx`）与补充附件（`.zip`/`.pdf` 等），自动归属当前用户的 `school_id` 与 `college_id`，生成唯一论文编号 `thesis_code`，支持保存草稿（`DRAFT`）或直接提交教务处审核（`PENDING_SCHOOL`）
  - **CSV 论文清单批量导入**：支持下载标准 CSV 模板并批量导入本院学生论文元数据草稿，随后按篇补传主文档后提交校审
  - **被退回论文修改重报**：查看教务处退回意见（`school_review_comment`），仅允许在 `DRAFT` 或 `RETURNED` 状态下修改元数据与替换文档，修改完成后重新提交至 `PENDING_SCHOOL`
  - **本院抽检结果查询与单篇 PDF 导出**：展示本院已上传总数、已评审总数统计卡片；支持按论文题目与状态筛选本院论文表格（序号、题目、学校、作者、等级、分数、状态、操作）；点击查看评议详情（含组长反馈总结）并点击底部“导出”按钮导出标准 PDF 文档
  - **本院整改通知响应**：查看教务处下发至本院的整改任务（`RECTIFYING`），填写整改说明并上传整改佐证材料，提交后将整改记录更新为 `submitted` 并将论文状态流转至 `RECTIFIED`
- **Out of Scope**：
  - 学校基本信息维护、二级学院/院级账号管理、校级论文审核及向评估院申请复审（归属 Track 2 `academic-affairs-management`）
  - 评估院抽检与数据大屏（归属 Track 1 `evaluation-institute-portal`）
  - 专家评审与组长反馈（归属 Track 4 `expert-review-and-feedback`）
  - 新增数据库表或 Alembic 迁移脚本（完全复用 Wave 0 基线表）

## Capabilities

### New Capabilities
- `college-thesis-upload`: 二级学院毕业论文元数据填报、CSV 批量导入、主文档/附件安全上传、草稿编辑、提交校审以及被退回论文修改重报能力
- `college-results-and-rectification`: 二级学院严格限本院范围的抽检结果统计查询、详情查看与单篇 PDF 导出，以及问题论文整改任务响应与佐证材料提交能力

### Modified Capabilities
<!-- 仅引入二级学院端新能力域，不修改 Wave 0 已归档主规范 -->

## Impact

- **允许修改的代码目录边界**（严禁越界修改其他轨道目录）：
  - 后端：`backend/app/modules/college/*`、`backend/tests/test_college.py`
  - 前端：`frontend/src/api/college.ts`、`frontend/src/views/college/*`、`frontend/src/router/modules/college.ts`
- **跨轨道协作契约**：
  - 向 Track 2 投递 `PENDING_SCHOOL` 待审论文与 `RECTIFIED` 整改完成结果；
  - 消费 Track 2 退回的 `RETURNED` 论文与 `RECTIFYING` 整改任务，以及 Track 4 反馈落盘的最终评议结果；
  - 所有接口严格调用 `require_roles(UserRole.COLLEGE)` 与 `assert_college_scope`，保证同校跨学院及跨校访问绝对返回 `403`。
