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
系统 SHALL 允许 `college` 查看本院整改任务并提交整改响应。响应 MUST 上传新版整改论文 `.pdf`（`rectification_thesis`，独立单槽，不使原 `main_thesis` 失效）及去空白后非空的整改说明，可选多份 `rectification_attachments`（写入 `file_role = rectification_attachment`）。成功时整改单置 `submitted`、`submit_version` 递增 1（独立于论文 `submission_version`）、记录 `submitted_by/submitted_at`，论文经共享 `transition_thesis_status()` 推进至 `RECTIFIED`。

#### Scenario: 二级学院上传新版整改论文 PDF 并提交整改说明成功
- **GIVEN** 本院 1 篇论文处于 `RECTIFYING` 状态（初次整改或被教务处退回重改）
- **WHEN** 本院 `college` 用户上传新版 `rectification_thesis` PDF 与可选佐证附件并提交非空整改说明
- **THEN** 新版整改论文以单槽新版本保存，整改单状态置为 `submitted` 且 `submit_version` 递增 1，论文经统一状态服务推进至 `RECTIFIED`、写 `audit_logs` 并通知本校教务处验收

### Requirement: 整改材料 fail-closed 落盘与事务回滚
服务端 MUST 在落盘前对 `rectification_thesis` 执行共享 `strip_pdf_metadata()`：无法解析或剥离结果不是合法 PDF 时以 `40002` 拒绝，不得保留原字节兜底。佐证 `.zip` 附件 MUST 以学号、姓名、校名、学院、导师关键词扫描敏感文件名与路径穿越；空关键词集合、非法压缩包、命中敏感词或路径穿越均以 `40002` 拒绝。主文件或任一附件失败时 MUST 回滚数据库并逐个删除本次已写入的存储对象，整改单保持 `pending`、`submit_version` 不变，论文保持 `RECTIFYING`，不产生审计与通知。

#### Scenario: 整改论文 PDF 损坏无法剥离元数据时拒绝且整改单与论文状态不变
- **GIVEN** 本院 1 篇论文处于 `RECTIFYING`、整改单为 `pending` 且 `submit_version = 1`
- **WHEN** `college` 用户填写非空整改说明并上传损坏或无法解析的 PDF 作为 `rectification_thesis`
- **THEN** 服务端返回 HTTP `400`（`code = 40002`），不保留原始字节，不新增整改论文文件记录与存储对象，整改单仍为 `pending`、`submit_version = 1`，论文仍为 `RECTIFYING`，不发送整改提交通知

#### Scenario: 佐证 ZIP 命中敏感词或路径穿越时整次回滚并清除已写入的整改论文
- **GIVEN** 本院 1 篇论文处于 `RECTIFYING`、整改单为 `pending` 且 `submit_version = 1`
- **WHEN** `college` 用户上传合规新版 `rectification_thesis` PDF 与整改说明，同时附带一个条目名含学生姓名、导师姓名或 `../` 路径穿越的 `.zip` 佐证附件
- **THEN** 服务端返回 HTTP `400`（`code = 40002`），数据库事务回滚，本次已写入的整改论文主文件与已写入的佐证附件对象全部删除，无 `rectification_thesis`/`rectification_attachment` 新记录，原 `main_thesis` 不受影响，整改单仍为 `pending`、`submit_version = 1`，论文仍为 `RECTIFYING`，不写整改提交审计、不发通知

### Requirement: 整改响应的前置条件与错误语义
整改响应仅允许本院且整改单 `status = pending`、论文 `status = RECTIFYING` 时提交，否则 MUST 返回 `40901`。`response_note` 去空白后为空 MUST 返回 `42200`（`data.missing_fields = ["response_note"]`）。未提供 `rectification_thesis` 的 multipart 字段由请求校验返回 HTTP `422`；文件名空、非 `.pdf` 或不合法 PDF 返回 `40002`。任一失败 MUST NOT 递增 `submit_version`、新增文件记录或改变论文状态。

#### Scenario: 未上传新版整改论文 PDF 直接提交整改被拒绝
- **GIVEN** 本院 1 篇论文处于 `RECTIFYING` 状态
- **WHEN** `college` 用户仅填写整改说明未上传 `rectification_thesis` PDF 字段，或上传非 `.pdf` 文件
- **THEN** 缺少必填文件字段返回 HTTP `422`；非 PDF 文件返回 HTTP `400`（`code = 40002`）；两种情形整改单与论文状态均不变

#### Scenario: 整改说明为空、整改单已提交或论文不在整改态时拒绝重复提交
- **GIVEN** 本院 1 篇论文的整改单为 `pending` 且论文为 `RECTIFYING`，或该整改单已成功提交（`submitted`、论文 `RECTIFIED`）
- **WHEN** 前者提交仅含空白的整改说明，或后者再次调用整改响应接口
- **THEN** 空整改说明返回 HTTP `422`（`code = 42200`，`missing_fields` 含 `response_note`）且不改变状态；整改单非 `pending` 或论文非 `RECTIFYING` 返回 HTTP `409`（`code = 40901`）且不递增 `submit_version`、不新增文件

### Requirement: 整改提交通知与审计主体
整改提交成功时，系统 MUST 经共享 `transition_thesis_status()` 写 `audit_logs` 且 `actor_role = college`，并只向操作人所属学校 `role = academic_affairs` 且 `status = 1` 的启用账号发送 `category = rectification_submitted` 通知；不得投递他校教务处、停用账号或其他角色，操作人无学校归属时不发送通知。

#### Scenario: 整改提交只通知本校启用的教务处账号并记录学院审计主体
- **GIVEN** 学院用户所在学校有 2 个启用的教务处账号与 1 个停用教务处账号，另有他校启用教务处账号及本校专家账号
- **WHEN** 学院用户成功提交合规整改材料
- **THEN** 仅 2 个本校启用教务处账号各收到一条 `rectification_submitted` 通知，其余账号无通知；`audit_logs` 中本次流转记录 `actor_role = college`
