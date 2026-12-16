# Proposal

## Why

在省-校-院三级协同架构（1A + 3A）下，学校教务处承上启下：对内负责完善学校基本信息、维护本校二级学院及院级账号、把关二级学院上报的毕业论文并下发问题论文整改；对外负责统一向四川省评估院上报合格论文清单、查询全校抽检结果并导出 PDF 报告，以及针对未通过论文向评估院发起复审申请。

- **归属开发轨道**：`Track 2 - AcademicAffairs`（学校教务处全栈并行线）
- **涉及角色页面**：学校教务处（`academic_affairs`）专属页面——`校级论文审核`、`全校抽检结果`、`二级学院管理`、`学校信息`（含首次登录强制学校信息填写弹窗）
- **前置依赖 Change**：`core-project-foundation`（已归档）、`auth-rbac-and-account-center`（已归档）

## What Changes

- **In Scope**：
  - **学校基本信息首次完善与维护**：首次登录（`is_first_login=true`）强制弹出/进入学校信息表单（省份、市区地址、学校名称、学生人数），提交后写入 `schools`、标记 `profile_completed=true` 与 `sys_users.is_first_login=false` 解除全局拦截；日常可随时查看并保存修改
  - **本校二级学院与院级账号管理**：教务处仅在本校（`user.school_id`）范围内新增/编辑/启停二级学院，并为各二级学院创建、启停及重置密码院级填报账号（`role=college`）
  - **校级论文审核（二级审核上报制）**：查看本校全部二级学院提交的 `PENDING_SCHOOL` 论文，支持按学院/专业/题目筛选及附件下载预览；支持单篇或批量审核通过（流转至 `SUBMITTED` 并记录 `submitted_at` 统一上报评估院）或填写退回原因退回二级学院修改（流转至 `RETURNED`）
  - **全校抽检结果查询与 PDF 导出**：展示本校已上传总数、已上报总数、已抽检总数、已评审总数统计卡片；支持按学院、题目、状态筛选全校论文，查看评议详情（含组长反馈总结）并导出单篇标准 PDF 评议报告
  - **问题论文复审申请与下发学院整改**：针对本校处于 `FAILED` 状态的未通过论文，教务处可填写理由向评估院提交复审申请（写入 `recheck_requests` 并流转至 `RECHECK_APPLIED`），或填写整改要求下发所属二级学院整改（写入 `rectification_records` 并流转至 `RECTIFYING`）
- **Out of Scope**：
  - 评估院抽检规则配置、抽查名单生成、复审审批与数据大屏（归属 Track 1 `evaluation-institute-portal`）
  - 二级学院论文上传表单、退回重报与整改回复提交（归属 Track 3 `college-submission`）
  - 专家推送、评分与组长反馈高校（归属 Track 4 `expert-review-and-feedback`）
  - 新增数据库表或 Alembic 迁移脚本（完全复用 Wave 0 基线表）

## Capabilities

### New Capabilities
- `school-org-and-college-admin`: 学校教务处首次登录学校信息强制完善、日常学校档案维护以及本校二级学院与院级填报账号隔离管理能力
- `school-thesis-audit-and-governance`: 教务处对本校各二级学院论文的校级审核上报/退回、全校抽检结果统计查询与 PDF 报告导出、以及问题论文复审申请与整改下发闭环能力

### Modified Capabilities
<!-- 仅引入教务处端新能力域，不修改 Wave 0 已归档主规范 -->

## Impact

- **允许修改的代码目录边界**（严禁越界修改其他轨道目录）：
  - 后端：`backend/app/modules/academic_affairs/*`、`backend/tests/test_academic_affairs.py`
  - 前端：`frontend/src/api/academicAffairs.ts`、`frontend/src/views/academic_affairs/*`、`frontend/src/router/modules/academicAffairs.ts`
- **跨轨道协作契约**：
  - 消费 Track 3 提交至 `PENDING_SCHOOL` 的论文与 Track 4 反馈回流至 `PASSED`/`FAILED` 的评议结果；
  - 向 Track 1 输出 `SUBMITTED` 论文与 `RECHECK_APPLIED` 复审申请，向 Track 3 输出 `RETURNED` 退回论文与 `RECTIFYING` 整改任务；
  - 所有接口严格调用 `require_roles(UserRole.ACADEMIC_AFFAIRS)` 与 `assert_school_scope`，确保跨校访问绝对返回 `403`。
