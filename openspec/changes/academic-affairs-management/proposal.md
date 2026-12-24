# Proposal

## Why

根据两轮全链路评审闭环结论（v2.1 + v2.2），学校教务处端不仅负责补全学校市州档案、管理本校二级学院及 72 小时临时密码院级账号、完成带盲审匿名性与必交查重报告核验的校级论文审核，还需遵循与院级严格一致的统计口径、基于已发布反馈快照实现复审读写隔离并展示组长总结与匿名专家评语明细、在提交复审申请时即计次封堵驳回无限重申漏洞，并承担二级学院必交新版整改论文 PDF 的最终校内验收关闭（`RECTIFIED -> RECTIFIED_CLOSED`）或退回重改职责。

- **归属开发轨道**：`Track 2 - AcademicAffairs`（学校教务处全栈并行线）
- **涉及角色页面**：学校教务处（`academic_affairs`）专属页面——`校级论文审核`（含盲审 PDF 正文与必交查重报告在线预览）、`全校抽检结果`、`整改验收管理`、`二级学院管理`、`学校信息`
- **前置依赖 Change**：`core-project-foundation`（已归档）、`auth-rbac-and-account-center`（已归档）、`foundation-amendment`（Wave 0.5）

## What Changes

- **In Scope**：
  - **学校基本信息首次补全与维护**：教务处首次改密后填写省份、四川省 21 市州编码 `city_code`、详细地址、学校名称与学生人数（`student_count` 为正整数，范围 `1..2_147_483_647`），提交后置 `schools.profile_completed = true`（因 `must_change_password` 已独立解耦，后续重置密码不再误触发重填学校信息）
  - **本校二级学院与院级账号管理**：在本校 `school_id` 范围内增改启停二级学院（`college_code` 创建后不可编辑）及 `college` 院级账号（所属 `college_id` 创建后不可编辑，更新仅允许 `real_name`、`status`；手机与邮箱加密脱敏，新建/重置/补发自动生成 10 位强随机临时密码并设 72 小时有效期，触发院级首登改密；重置密码与强制下线仅可作用于 `college` 账号，目标不存在或为非 `college` 账号统一返回 `40400`）
  - **校级论文审核（含匿名性核验、PDF 在线预览与打包下载）**：查看本校 `PENDING_SCHOOL` 论文（含届别、学科门类、导师、必填查重率），**提供盲审主文档 PDF、必交查重报告 PDF 在线预览流与流式 ZIP 打包下载**；教务处核验论文匿名性与格式合规后，支持批量/单篇通过上报（`SUBMITTED`）或填写退回原因退回学院（`RETURNED` 并发送通知）
  - **全校统一口径统计、发布快照读写隔离与含匿名专家评语的 PDF 导出**：统计口径显式拆分为 `draft_total`（草稿数，不含于已提交口径）与 `submitted_to_school_total`（全校非草稿已提交总数 === 下属学院之和）；**详情与中文 PDF 导出严格只读最新已发布 `school_feedbacks` 快照**（复审打分未发布前绝不混入新分与旧评语），同时展示**组长反馈总结 + 当轮匿名专家评分/等级/评语明细**（隐藏专家实名、账号与单位）
  - **问题论文复审申请（提交即计次限 1 次）与整改下发/验收闭环**：对 `FAILED` 且历史 `recheck_requests` 记录数 `< 1` 的论文可提交复审申请（提交即占用唯一 1 次额度，驳回不退还），超过则仅允许下发整改；下发整改流转至 `RECTIFYING` 并通知学院；对学院上传必交新版整改论文 PDF（`rectification_thesis`）进入 `RECTIFIED` 的记录执行**在线预览验收通过关闭**（`rectification_records.status = 'closed'`、写 `closed_by/closed_at`，论文归档为终态 `RECTIFIED_CLOSED`）或**退回重改**（退回 `RECTIFYING`）
- **Out of Scope**：
  - 评估院抽检、复审审批与数据大屏（归属 Track 1）
  - 二级学院论文填报与整改材料提交（归属 Track 3）
  - 专家派发、评分与组长反馈（归属 Track 4）
  - 新增数据库表或修改公共 `pyproject.toml`（完全复用 Wave 0.5 冻结的 21 张表与共享 `pdf_report.py`）

## Capabilities

### New Capabilities
- `school-org-and-college-admin`: 学校教务处绑定市州编码补全与维护学校档案，以及在本校范围内隔离管理二级学院与院级强制改密账号能力
- `school-thesis-audit-and-governance`: 教务处带 PDF 预览的校级论文审核上报/退回、精确口径全校结果查询与共享中文 PDF 导出、限 1 次复审申请以及问题论文整改下发与验收关闭闭环能力

### Modified Capabilities
<!-- 仅引入教务处端新能力域，不修改已归档主规范 -->

## Impact

- **允许修改的代码目录边界**（严禁越界修改其他轨道目录）：
  - 后端：`backend/app/modules/academic_affairs/*`、`backend/tests/test_academic_affairs.py`
  - 前端：`frontend/src/api/academicAffairs.ts`、`frontend/src/views/academic_affairs/*`、`frontend/src/router/modules/academicAffairs.ts`
- **跨轨道协作契约**：直接调用 Wave 0.5 的 `transition_thesis_status()`、`notify_user()`、`generate_evaluation_pdf()`、`StorageBackend` 与 `assert_school_scope`。
