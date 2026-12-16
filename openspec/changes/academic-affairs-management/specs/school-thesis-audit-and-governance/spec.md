# Spec Delta

## Purpose

定义学校教务处对本校二级学院上报论文的校级审核（通过统一上报或退回修改）、全校抽检结果统计查询与 PDF 评议报告导出，以及对未通过论文发起复审申请或下发二级学院整改的闭环行为规范。

## ADDED Requirements

### Requirement: 校级论文审核通过上报与退回修改
系统 SHALL 仅允许 `academic_affairs` 查看并审核所属本校处于 `PENDING_SCHOOL` 状态的论文；审核通过时 MUST 将状态流转至 `SUBMITTED` 并写入 `submitted_at` 统一进入评估院待抽检库；审核退回时 MUST 要求填写非空退回原因并将状态流转至 `RETURNED`。

#### Scenario: 教务处批量审核通过本校待审论文统一上报评估院
- **GIVEN** 本校下属二级学院提交了 3 篇处于 `PENDING_SCHOOL` 状态的论文
- **WHEN** 本校 `academic_affairs` 执行批量审核通过操作
- **THEN** 3 篇论文状态均经状态机更新为 `SUBMITTED` 并记录 `submitted_at`，可供评估院后续抽检

#### Scenario: 教务处填写退回原因将论文退回二级学院修改
- **GIVEN** 本校存在 1 篇处于 `PENDING_SCHOOL` 状态的论文
- **WHEN** 本校 `academic_affairs` 填写退回原因“缺少封面与查重报告”并执行退回
- **THEN** 论文状态更新为 `RETURNED` 且 `school_review_comment` 保存退回原因；若退回原因为空则系统返回 HTTP `422`

#### Scenario: 教务处越权审核其他高校论文或非法状态论文被拒绝
- **GIVEN** 目标论文属于其他高校，或属于本校但当前状态为 `DRAFT`
- **WHEN** `academic_affairs` 尝试对其执行审核通过或退回操作
- **THEN** 跨校访问 MUST 返回 HTTP `403`（`code = 40300`），非法状态 MUST 返回 HTTP `409`（`code = 40901`）

### Requirement: 全校抽检结果查询、详情查看与 PDF 报告导出
系统 SHALL 向 `academic_affairs` 展示本校维度的统计汇总（已上传总数、已上报总数、已评审总数）及分页论文列表（支持按二级学院、论文题目、状态筛选）；点击查看详情展示最新专家评议结果与组长总结，并支持导出包含论文信息、分数等级与评议总结的标准 PDF 文件。

#### Scenario: 教务处筛选全校抽检结果并导出单篇 PDF 评议报告
- **GIVEN** 本校存在多学院的已评审论文，其中 1 篇已收到组长反馈结果（`PASSED` 或 `FAILED`）
- **WHEN** 本校 `academic_affairs` 按学院与状态检索结果并点击该论文的“导出 PDF”按钮
- **THEN** 查询接口仅返回本校论文数据，PDF 导出接口返回 `Content-Type: application/pdf` 且二进制头部以 `%PDF-` 开头的有效报告文件

#### Scenario: 教务处尝试导出他校论文 PDF 被拒绝
- **GIVEN** 目标论文属于其他高校
- **WHEN** 本校 `academic_affairs` 请求该论文详情或 PDF 导出接口
- **THEN** 系统 MUST 返回 HTTP `403`（`code = 40300`）

### Requirement: 问题论文复审申请与下发学院整改
系统 SHALL 允许 `academic_affairs` 对本校处于 `FAILED` 状态的未通过论文执行以下二选一治理动作：填写复审理由提交评估院复审（写入 `recheck_requests` 并流转至 `RECHECK_APPLIED`），或填写整改要求下发对应二级学院整改（写入 `rectification_records` 并流转至 `RECTIFYING`）。

#### Scenario: 教务处对未通过论文发起复审申请成功
- **GIVEN** 本校 1 篇论文已被组长反馈为 `FAILED` 状态
- **WHEN** 本校 `academic_affairs` 填写复审理由提交复审申请
- **THEN** 系统新建 `status = "pending"` 的 `recheck_requests` 记录，并将论文状态推进至 `RECHECK_APPLIED` 供评估院审批

#### Scenario: 教务处对未通过论文下发二级学院整改成功
- **GIVEN** 本校 1 篇论文处于 `FAILED` 状态且归属某二级学院
- **WHEN** 本校 `academic_affairs` 填写整改要求下发整改
- **THEN** 系统创建绑定该 `college_id` 且 `status = "pending"` 的 `rectification_records` 记录，并将论文状态推进至 `RECTIFYING`

#### Scenario: 对已通过论文发起复审或下发整改被状态机拒绝
- **GIVEN** 本校 1 篇论文处于 `PASSED` 状态
- **WHEN** `academic_affairs` 尝试对其发起复审申请或下发整改
- **THEN** 系统 MUST 拒绝并返回 HTTP `409`（`code = 40901`）
