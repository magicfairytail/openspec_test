# Spec Delta

## Purpose

定义学校二级学院用户在本学院范围内填报含学科门类/指导教师/毕业届别的论文元数据、上传多版本 PDF 主文档与查重报告、幂等导入 CSV 清单、删除未提交草稿以及原地修改退回论文并重报校审的规范。

## ADDED Requirements

### Requirement: 13项必填完整校验、盲审去元数据与版本配对查重约束
系统 SHALL 允许 `college` 暂存草稿，但正式提交校审 MUST 强校验全部 13 项必填字段（含 `blind_confirmed=true`）及盲审 `main_thesis` PDF 与 `plagiarism_report` PDF 齐备，并递增 `submission_version` 记录配对文件 ID；退回仅改元数据允许沿用已配对查重报告，一旦更换 `main_thesis` 则失效原 `blind_confirmed` 且 MUST 上传新版 `plagiarism_report`（基于文件 ID 配对而非时间戳）；`.docx`/`.zip` 附件执行去属性与敏感文件名扫描。

#### Scenario: 13项字段与新版盲审文档/查重报告齐备时提交校审并通知教务处
- **GIVEN** 计算机学院 `cs_scu` 完整填写全部 13 项必填字段（含 `blind_confirmed = true`、查重率 `8.50`）
- **WHEN** 用户上传去元数据 `.pdf` 主文档、对应 `.pdf` 查重报告（无论先传正文还是先传报告或同一秒上传）及 2 份不含敏感文件名的 `attachment` 附件并提交校审
- **THEN** 主文档与查重报告记录为 `version = 1, is_current = true`，`submission_version` 递增并锁定配对文件 ID，2 份 `attachment` 并存互不覆盖，论文推进至 `PENDING_SCHOOL`、写 `audit_logs` 并通知教务处

#### Scenario: 缺13项必填字段、换正文仍复用旧查重报告ID或传非法附件提交被拒绝
- **GIVEN** `college` 用户提交校审时缺少导师或未勾选 `blind_confirmed`，或退回后上传了新版 `main_thesis`（`id != last_submitted_main_file_id`）却未上传新版 `plagiarism_report`（仍为旧配对 ID），或上传含学生姓名的 `.zip` 附件
- **WHEN** 服务端执行提交与存储安全校验
- **THEN** 缺 13 项必填返回 HTTP `422`（`code = 42200` 列出缺失字段）；换正文复用旧报告返回 HTTP `400`（`code = 40000`）；非 PDF 主文档或敏感 `.zip` 附件返回 HTTP `400`（`code = 40002`）

### Requirement: 上传与提交的 fail-closed 脱敏、ZIP 复扫与失败零副作用
系统 MUST 对 `main_thesis` 执行共享 `strip_pdf_metadata()` 且不得降级：PDF 无法解析或剥离结果不是合法 PDF 时以 `40002` 拒绝，不保留原字节、不新增文件记录、不递增版本；仅主文档上传成功后才把 `blind_confirmed` 重置为 `false`，失败时保持原值。`.docx` 附件 MUST 经共享 `strip_docx_metadata()` 清除文档属性与身份字段。所有 `.zip` 附件 MUST 携带非空敏感词集合（学号、姓名、校名、学院、导师）执行敏感文件名与路径穿越扫描，缺省/空集合、压缩包非法、命中敏感词或路径穿越条目均以 `40002` 拒绝。草稿阶段允许先传附件后补身份字段，提交校审 MUST 先用最终身份字段重新扫描当前 `is_current = true` 的 `.zip` 附件，命中则拒绝提交且论文保持原状态、`submission_version` 不变、不产生状态流转审计与通知。

#### Scenario: 损坏或无法剥离元数据的主文档 PDF 被拒绝且不改变盲审确认
- **GIVEN** 本院一篇未删除 `DRAFT` 论文为当前 `main_thesis` 已上传合规 PDF 且 `blind_confirmed = true`
- **WHEN** 用户把损坏或无法解析的 PDF 作为新版 `main_thesis` 上传
- **THEN** 服务端返回 HTTP `400`（`code = 40002`），不保留原始字节兜底，不新增 `ThesisFile` 记录与存储对象，`main_thesis` 仍为上一合规版本，`blind_confirmed` 仍为 `true`

#### Scenario: 含学生姓名或路径穿越条目的 ZIP 附件被拒绝且敏感词集合不可为空
- **GIVEN** 本院一篇论文的学生姓名为“张三”，草稿或退回态允许上传 `attachment`
- **WHEN** 用户上传文件名为 `.zip`、内部条目名含“张三”或含 `../` 路径穿越的附件；或存储层收到 `.zip` 上传但 `sensitive_keywords` 缺失/为空
- **THEN** 服务端返回 HTTP `400`（`code = 40002`），不写入附件记录、不改变论文主文档与查重报告

#### Scenario: 草稿先传附件后补身份字段，提交前复扫命中被拒绝
- **GIVEN** 论文草稿先以临时身份字段上传了一份当时未命中敏感词的 `.zip` 附件，随后补填真实姓名/学号/导师等字段使该附件条目名命中最终敏感词集合
- **WHEN** 用户点击提交校审
- **THEN** 服务端在提交事务前复扫当前 `.zip` 附件并返回 HTTP `400`（`code = 40002`），论文仍为 `DRAFT`、`submission_version` 不变，不写提交审计、不通知教务处

### Requirement: 提交校审的教务处通知仅投递本校启用账号且审计主体为学院
提交校审（含退回重报）成功时，系统 MUST 经共享 `transition_thesis_status()` 写 `audit_logs` 且 `actor_role = college`，并只向操作人所属学校 `role = academic_affairs` 且 `status = 1` 的启用账号发送 `category = college_submission` 通知；不得通知他校教务处、停用账号或其他角色，操作人无学校归属时不发送通知。

#### Scenario: 同校启用教务处分管账号收到提交通知而停用、他校及非教务处账号不收到
- **GIVEN** 计算机学院 `college` 用户所在学校有 2 个启用教务处账号与 1 个停用教务处账号，另有一所学校的启用教务处账号、以及本校的专家/校级管理员账号
- **WHEN** 学院用户提交一篇齐备的论文并流转至 `PENDING_SCHOOL`
- **THEN** 仅 2 个本校启用教务处账号各收到一条 `college_submission` 通知，其余账号无通知；`audit_logs` 中本次状态流转的 `actor_role = college`

### Requirement: 退回论文原地编辑重报、单附件软删除与纯草稿软删除控制
系统 SHALL 仅允许 `college` 角色编辑本学院处于 `DRAFT` 或 `RETURNED` 状态的论文；`RETURNED` 论文保存修改或上传新版 PDF 时 MUST 保持 `RETURNED`（禁止回退至 `DRAFT`）；在 `DRAFT`/`RETURNED` 态允许软删除误传的单个 `attachment`（`is_current = false`，磁盘留痕）；仅从未提交过的 `DRAFT` 草稿允许整篇软删除。

#### Scenario: 退回论文换正文同步重传新版查重报告或仅改摘要重报，且支持撤回误传附件
- **GIVEN** 本学院某论文处于 `RETURNED` 状态（已配对 `main_thesis` v1 与 `plagiarism_report` v1，并误传了 1 份具名 `attachment`）
- **WHEN** 用户软删除该误传附件，若更换 `main_thesis` v2 则同步上传 `plagiarism_report` v2、核对查重率并重新勾选 `blind_confirmed = true`（若仅改摘要未换正文则保留原配对报告），随后点击“重新提交校审”
- **THEN** 系统保留 v1 历史原件、误传附件置 `is_current = false`、递增 `submission_version` 更新配对文件 ID，并将论文从 `RETURNED` 推进回 `PENDING_SCHOOL`

#### Scenario: 删除未提交草稿成功而删除退回或已上报论文被拒绝
- **GIVEN** 论文 A 为新建 `DRAFT` 草稿，论文 B 为 `RETURNED` 或 `SUBMITTED` 状态
- **WHEN** 本院 `college` 用户分别请求删除论文 A 和论文 B
- **THEN** 论文 A 标记 `is_deleted = true` 不再出现在常规列表，论文 B MUST 被拒绝并返回 HTTP `409`（`code = 40901`）

### Requirement: 按学院+届别+学号幂等防重的 CSV 清单批量导入
系统 SHALL 支持 `college` 角色上传含毕业届别、学科门类、专业、班级、姓名、学号、指导教师、题目等列的 UTF-8 CSV 清单批量创建 `DRAFT` 草稿，并对本院同届同学号已存在未删除记录的行拒绝重复创建。

#### Scenario: 重复上传同一份 CSV 清单不会产生重复学生草稿
- **GIVEN** 本院 `2026` 届学号 `20220001` 已通过首次 CSV 导入创建了未删除记录
- **WHEN** 用户再次上传包含 `(2026, 20220001)` 与 1 条新学号 `20220002` 的 CSV 文件
- **THEN** 系统仅导入新学号（`imported_count = 1`），并将重复学号列入 `failed_rows` 返回明确重复提示
