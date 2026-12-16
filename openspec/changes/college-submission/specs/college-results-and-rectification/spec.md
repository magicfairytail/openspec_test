# Spec Delta

## Purpose

定义学校二级学院用户严格限定在本学院数据范围内查询论文抽检进度与最终评议结果、导出本院单篇 PDF 评议报告以及响应教务处整改任务的规范。

## ADDED Requirements

### Requirement: 本学院范围结果查询与统计卡片
系统 SHALL 仅向 `college` 角色返回所属 `school_id` 且 `college_id` 范围内的已上传总数、已评审总数及分页论文列表，支持按论文题目关键词与状态（含原原型 `评审中`、`已评审`、`未通过` 及完整状态筛选）检索，绝不泄露同校其他学院数据。

#### Scenario: 二级学院查询结果仅展示本院论文与本院统计数
- **GIVEN** 同校计算机学院上传 2 篇论文、电子信息学院上传 3 篇论文
- **WHEN** 计算机学院 `cs_scu` 请求统计摘要与论文查询列表
- **THEN** 统计卡片返回 `uploaded_total = 2`，列表仅返回计算机学院的 2 篇论文，完全不包含电子信息学院记录

#### Scenario: 二级学院尝试查看或导出同校其他学院论文详情被拒绝
- **GIVEN** 某论文归属同校电子信息学院（`college_id = 2`）
- **WHEN** 计算机学院用户（`college_id = 1`）尝试请求该论文详情或 PDF 导出接口
- **THEN** 系统 MUST 通过 `assert_college_scope` 返回 HTTP `403`（`code = 40300`）

### Requirement: 本院单篇评议结果详情与 PDF 导出
系统 SHALL 允许 `college` 角色查看本院论文的完整评议详情（论文基本信息、状态、最终分数、评分等级、退回原因或组长反馈总结）并导出标准 PDF 文档。

#### Scenario: 二级学院查看已评议论文详情并成功导出 PDF
- **GIVEN** 本院 1 篇论文已由专家组组长反馈为 `PASSED`（分数 `88.50`，等级 `B`）
- **WHEN** 本院 `college` 用户查看详情并点击底部“导出”按钮
- **THEN** 详情接口返回分数、等级与组长总结，导出接口返回 `Content-Type: application/pdf` 且头部为 `%PDF-` 的有效 PDF 文件

### Requirement: 二级学院整改通知查看与整改提交闭环
系统 SHALL 允许 `college` 角色查看教务处下发给本院的整改通知列表（`rectification_records`），并对 `pending` 状态的整改任务填写整改回复与可选上传整改佐证材料；提交后 MUST 将整改记录更新为 `submitted` 并将论文状态从 `RECTIFYING` 流转至 `RECTIFIED`。

#### Scenario: 二级学院提交整改说明与附件完成整改闭环
- **GIVEN** 本院 1 篇论文处于 `RECTIFYING` 状态且存在 `status = "pending"` 的整改记录
- **WHEN** 本院 `college` 用户上传整改报告 `.pdf` 并填写整改说明提交
- **THEN** 系统落盘整改材料（`file_role = rectification`），更新整改记录为 `submitted`，并通过状态机将论文状态推进至 `RECTIFIED`

#### Scenario: 对非本院整改任务或已提交任务重复提交被拒绝
- **GIVEN** 整改记录归属其他学院，或已处于 `submitted`/`closed` 状态
- **WHEN** `college` 用户尝试提交整改回复
- **THEN** 跨院访问 MUST 返回 HTTP `403`（`code = 40300`），重复提交 MUST 返回 HTTP `409`（`code = 40901`）
