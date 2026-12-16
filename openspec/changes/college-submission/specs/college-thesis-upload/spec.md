# Spec Delta

## Purpose

定义学校二级学院用户在本学院范围内填报毕业论文元数据、上传论文主文档与附件、批量导入论文清单、提交教务处校审以及对被退回论文修改重报的规范。

## ADDED Requirements

### Requirement: 二级学院单篇论文元数据填报与主文档上传
系统 SHALL 允许 `college` 角色填写论文题目、院系、专业、简介、班级、学生姓名、学号与可选查重率，并通过统一存储服务上传合法格式主文档与补充附件；系统 MUST 自动绑定操作人所属的 `school_id`、`college_id` 与自动生成的唯一 `thesis_code`，拒绝无主文档的直接提交校审请求。

#### Scenario: 二级学院上传主文档并直接提交教务处校审成功
- **GIVEN** 当前登录用户为四川示例大学计算机学院 `cs_scu`（`school_id = 1, college_id = 1`）
- **WHEN** 用户填写完整论文表单并上传合法 `.pdf` 主文档，选择“确认提交校审”
- **THEN** 系统落盘主文档至 `thesis_files`（`file_role = main_thesis`），创建归属该学院的 `theses` 记录且状态为 `PENDING_SCHOOL`，前端可在“查询结果”中立即查到该论文

#### Scenario: 缺少主文档尝试提交校审或上传非法格式文件被拒绝
- **GIVEN** `college` 用户仅保存了论文草稿（未上传 `main_thesis`），或尝试上传 `.exe` 非法文件
- **WHEN** 用户触发提交校审或上传该文件
- **THEN** 缺主文档提交 MUST 返回 HTTP `400`（`code = 40000`，“请先上传论文主文档后再提交校审”），非法文件 MUST 返回 HTTP `400`（`code = 40002`）

### Requirement: 退回论文修改重报与锁定态只读保护
系统 SHALL 允许 `college` 角色查看教务处退回原因并仅对本学院处于 `DRAFT` 或 `RETURNED` 状态的论文修改元数据或替换文档并重新提交至 `PENDING_SCHOOL`；对于已进入 `PENDING_SCHOOL`、`SUBMITTED`、`SAMPLED`、`REVIEWING` 等后续状态的论文，系统 MUST 禁止二级学院修改或删除。

#### Scenario: 修改教务处退回论文后重新提交校审成功
- **GIVEN** 本学院 1 篇论文已被教务处退回（`status = RETURNED`，含退回意见）
- **WHEN** 本院 `college` 用户更新论文简介/替换主文档后点击“重新提交校审”
- **THEN** 系统经状态机将其状态从 `RETURNED` 推进回 `PENDING_SCHOOL`，供教务处再次审核

#### Scenario: 尝试修改已上报或评审中论文或跨学院修改被拒绝
- **GIVEN** 目标论文属于本院但状态为 `SUBMITTED`/`REVIEWING`，或属于同校其他二级学院
- **WHEN** `college` 用户尝试修改该论文元数据或重新上传文件
- **THEN** 跨学院访问 MUST 返回 HTTP `403`（`code = 40300`），不可编辑状态 MUST 返回 HTTP `409`（`code = 40901`）

### Requirement: 二级学院 CSV 论文清单批量导入草稿
系统 SHALL 支持 `college` 角色上传标准 UTF-8 CSV 论文清单，批量在本学院下创建 `DRAFT` 状态论文记录并返回成功条数与行级错误明细，所有导入记录强制归属当前用户所属学院。

#### Scenario: 上传合法 CSV 批量导入本院论文草稿成功
- **GIVEN** `college` 用户上传包含 3 行合法论文元数据（题目、专业、班级、姓名、学号、简介、查重率）的 UTF-8 CSV 文件
- **WHEN** 系统解析并入库
- **THEN** 系统返回 HTTP `200`，在本学院下新增 3 条 `DRAFT` 状态记录并返回 `imported_count = 3` 与空错误列表
