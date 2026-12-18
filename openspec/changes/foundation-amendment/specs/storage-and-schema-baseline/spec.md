# Spec Delta

## MODIFIED Requirements

### Requirement: 论文文档与附件安全上传校验
系统文件存储基础能力 SHALL 按文件角色执行白名单校验（`main_thesis`/`plagiarism_report`/`rectification_thesis` 仅允许 `.pdf`，`attachment`/`rectification_attachment` 允许 `.pdf/.doc/.docx/.zip`）、50MB 上限与路径穿越防护；`main_thesis` PDF 与 `.docx` 附件落盘 MUST 剥离文档属性元数据，`.zip` 附件 MUST 扫描条目名拦截敏感身份词。

#### Scenario: 合法 PDF 论文文件上传并持久化成功
- **GIVEN** 已授权的二级学院或教务处调用存储服务上传含 `Author` 文档属性的 8MB `.pdf` 毕业论文文件作为 `main_thesis`
- **WHEN** 文件存储基础服务执行校验、元数据剥离与落盘
- **THEN** 系统返回唯一安全存储键 `object_key`、文件大小、原始文件名与 SHA-256 校验值，落盘后的 PDF 文档属性中 `Author`/`Title`/`Creator` 等作者元信息已被清空，且文件可按权限读取

#### Scenario: 非法文件类型或路径穿越文件名被拒绝
- **GIVEN** 调用方上传 `.exe`/`.sh`、将 `.docx` 作为 `main_thesis`/`plagiarism_report`/`rectification_thesis` 上传、含 `../`、超 50MB，或 `.zip` 附件内含学生姓名/学号/校名命名的子文件
- **WHEN** 文件存储基础服务执行安全校验
- **THEN** 系统 MUST 拒绝保存该文件并返回 HTTP `400` 及错误码 `code = 40002`

### Requirement: 论文及关联材料打包下载基础能力
系统文件存储基础能力 SHALL 使用 `SpooledTemporaryFile` 流式缓冲聚合单篇论文当前有效文件生成 ZIP 下载流，且下载前通过权限范围校验；当下载者为普通评审专家（`blind_mode = true`）时，ZIP 归档 MUST **严禁包含 `plagiarism_report` 查重报告**，且压缩包名与包内条目名均使用不含学校/学院/学生/导师信息的匿名编号。

#### Scenario: 授权角色成功打包下载论文与附件
- **GIVEN** 某论文已关联 1 份 `main_thesis`、1 份 `plagiarism_report` 与 2 份 `attachment` 补充附件
- **WHEN** 教务处/组长（`blind_mode = false`）与获派普通专家（`blind_mode = true`）分别调用打包下载能力
- **THEN** 教务处/组长获得含全部 4 份文件的流式 ZIP；普通专家获得的 ZIP 中仅含去元数据的 `main_thesis` 与 2 份 `attachment`（**彻底剔除 `plagiarism_report`**）且所有条目文件名均为匿名论文编号

#### Scenario: 未授权跨组织或未分配专家下载被拒绝
- **GIVEN** 某普通评审专家未被指派（或指派已被收回改派）评审目标论文，或某二级学院尝试下载其他学院的论文存储键
- **WHEN** 其尝试访问对应文件下载能力
- **THEN** 系统 MUST 返回 HTTP `403`（`code = 40300`），且不得泄露文件是否存在于磁盘

## ADDED Requirements

### Requirement: 21 表增量迁移、敏感字段约束与单槽/多附件存储隔离
系统增量迁移 MUST 无损扩展至 21 表（含 `email_enc VARCHAR(512)` 存量回填与超 128B 防有损降级、`id_card_hash` 唯一约束、`submission_version`、配对文件 ID、`school_feedbacks UK(thesis_id, round_no)`、`rectification_records.submit_version`）；单槽角色各自独立版本化（整改稿不失效原主文档），多文件附件并存不覆盖。

#### Scenario: 退回重传主文档保留历史证据且首次提交整改稿不失效原主文档
- **GIVEN** 某篇论文已存在 `version = 1, is_current = true` 的 `main_thesis` 主文档 PDF
- **WHEN** 二级学院在退回阶段重传 `main_thesis` v2，或在整改阶段首次上传 `rectification_thesis` v1
- **THEN** 重传主文档生成 `main_thesis` v2（`is_current = true`）并将 v1 置 `is_current = false` 保留原件；而首次上传 `rectification_thesis` 仅在整改槽创建 `version = 1, is_current = true`，绝不将原 `main_thesis` 置为失效

#### Scenario: 上传多份补充附件互不覆盖并存生效
- **GIVEN** 某篇论文已上传 1 份 `file_role = attachment` 的实验数据附件（`is_current = true`）
- **WHEN** 二级学院继续上传第 2 份 `file_role = attachment` 的代码压缩包附件
- **THEN** 两份附件记录均保持 `is_current = true` 且在下载列表与打包 ZIP 中同时完整保留，不会被误判为版本替换

### Requirement: 共享中文 PDF 评议报告生成引擎
系统底座 SHALL 提供跨轨道复用的中文 PDF 评议报告生成服务，基于最新已发布 `school_feedbacks` 快照输出含中文字体渲染的论文信息、舍入后评分/等级、组长总结及统一脱敏字段的匿名专家明细（`{expert_alias, total_score, grade, grade_label, is_passed, veto_triggered, veto_reason, comment}`，严禁含专家姓名/账号/单位）的标准 `%PDF-` 流。

#### Scenario: 调用共享引擎生成含组长总结与匿名专家评语的中文报告
- **GIVEN** 传入包含中文论文信息、组长反馈总结及 2 条匿名专家评语明细（仅含“专家1/专家2”、评分、等级与评语）的报告数据对象
- **WHEN** 教务处端或二级学院端调用共享 PDF 报告服务
- **THEN** 服务返回以 `%PDF-` 开头、内嵌中文字体映射的合法 PDF 数据流，正文完整呈现组长总结与匿名专家明细且不含专家实名/单位信息
