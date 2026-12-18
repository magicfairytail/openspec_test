# Spec Delta

## Purpose

定义学校二级学院严格限定在本学院数据范围内查询四段统计与快捷状态分组结果、调用共享引擎导出单篇中文 PDF 报告，以及提交与重提问题论文整改材料的闭环规范。

## ADDED Requirements

### Requirement: 本院隔离的校院统一口径统计卡片与精确快捷分组检索
系统 SHALL 仅向 `college` 返回本学院未删除论文的统计计数（`draft_total`、`submitted_to_school_total`、`sampled_total` 完整 9 态、`not_sampled_total`、`rechecking_total`；`reviewed_total` 按 `EXISTS(school_feedbacks)` 统计复审不倒退）及分页列表，精确映射 4 个快捷分组：`group:reviewing`（`SAMPLED/REVIEWING/REVIEWED_PENDING/RECHECK_APPLIED`）、`group:reviewed`（`PASSED/FAILED/RECTIFYING/RECTIFIED/RECTIFIED_CLOSED`）、`group:failed`（`FAILED/RECHECK_APPLIED/RECTIFYING/RECTIFIED/RECTIFIED_CLOSED`）与 `group:not_sampled`（`NOT_SAMPLED`）。

#### Scenario: 二级学院查看校院统一口径统计与分组筛选仅限本院
- **GIVEN** 计算机学院存在 `DRAFT` 1 篇及 `NOT_SAMPLED`、`REVIEWING`、`PASSED` 论文共 3 篇，同校电子信息学院存在 2 篇论文
- **WHEN** 计算机学院 `cs_scu` 查询统计卡片并以 `status = "group:not_sampled"` 检索列表
- **THEN** 统计卡片返回本院 `draft_total = 1, submitted_to_school_total = 3, not_sampled_total = 1`，列表仅返回本院该篇 `NOT_SAMPLED` 论文；跨学院访问详情或导出 MUST 返回 HTTP `403`（`code = 40300`）

### Requirement: 本院单篇评议详情（发布快照隔离+匿名专家评语）与中文 PDF 导出
系统 SHALL 允许 `college` 查看本院论文详情并调用共享中文 PDF 引擎导出 `%PDF-` 报告（首次反馈发布前调用 `/export-pdf` 返回 `40901`）；主视图与 PDF 严格读取最新已发布 `school_feedbacks` 快照（历史已发布轮次单列 `published_feedback_history`），对外匿名专家明细统一为 `{expert_alias, total_score, grade, grade_label, is_passed, veto_triggered, veto_reason, comment}`。

#### Scenario: 二级学院查看并导出含组长总结与匿名专家评语的中文 PDF 报告
- **GIVEN** 本院论文 A 已由组长发布 `school_feedbacks` 快照（含组长总结与 2 位匿名专家评语），论文 B 尚未发布过任何反馈
- **WHEN** 本院 `college` 用户查看论文 A 详情/导出 PDF，以及请求导出论文 B 的 PDF
- **THEN** 论文 A 详情与 `%PDF-` 文件均完整呈现组长总结及统一脱敏字段匿名专家明细且不含专家实名/单位；论文 B 导出 PDF 返回 HTTP `409`（`code = 40901`）

### Requirement: 二级学院必交新版整改论文 PDF 的版本化提交与退回重改响应
系统 SHALL 允许 `college` 查看本院 `RECTIFYING` 整改任务，提交时 MUST 上传新版整改论文 `.pdf`（`rectification_thesis`，独立整改槽不失效原 `main_thesis`）并填写非空整改说明（另可选多份 `rectification_attachment`），提交后递增 `rectification_records.submit_version` 供教务处跨版本乐观锁验收、推进至 `RECTIFIED` 并通知教务处。

#### Scenario: 二级学院上传新版整改论文 PDF 并提交整改说明成功
- **GIVEN** 本院 1 篇论文处于 `RECTIFYING` 状态（初次整改或被教务处退回重改）
- **WHEN** 本院 `college` 用户上传新版 `rectification_thesis` PDF 与可选佐证附件并提交非空整改说明
- **THEN** 新版整改论文以单槽新版本保存，整改单状态置为 `submitted`，论文经统一状态服务推进至 `RECTIFIED`、写 `audit_logs` 并通知本校教务处验收

#### Scenario: 未上传新版整改论文 PDF 直接提交整改被拒绝
- **GIVEN** 本院 1 篇论文处于 `RECTIFYING` 状态
- **WHEN** `college` 用户仅填写整改说明未上传 `rectification_thesis` PDF（或上传非 `.pdf` 文件）
- **THEN** 系统 MUST 拒绝提交并返回 HTTP `400`/`422`（`code = 40002` 或 `42200`）
