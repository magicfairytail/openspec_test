# Design

## Context

See `proposal.md` - Why. 本变更属于 **Wave 1 Track 3（学校二级学院全栈线）**，复用 Wave 0 冻结的 18 张表、`require_roles(UserRole.COLLEGE)`、`assert_college_scope`、`assert_thesis_transition` 与 `StorageBackend`。所有代码严格隔离在 `backend/app/modules/college/`、`frontend/src/views/college/`、`frontend/src/api/college.ts`、`frontend/src/router/modules/college.ts`。

## Goals / Non-Goals

**Goals:**
- 提供完整的二级学院论文填报（表单+主文档/附件上传）、CSV 批量导入草稿、退回修改重报与提交校审闭环
- 严格限定本学院（`school_id + college_id`）数据隔离，支持查询结果页统计卡片、筛选、详情查看与单篇 PDF 导出
- 完整承接教务处下发的问题论文整改闭环（`RECTIFYING -> RECTIFIED`）

**Non-Goals:**
- 不新增 Alembic 迁移（复用 `theses`、`thesis_files`、`school_feedbacks`、`rectification_records`、`audit_logs`）
- 不修改其他轨道代码或公共 `pyproject.toml`；单篇 PDF 导出器独立内聚于 `backend/app/modules/college/pdf_exporter.py`

## Decisions

### 1. REST API 契约（前缀 `/api/v1/college`，全部要求 `require_roles(UserRole.COLLEGE)`）

| Method | Path | Request / Query | Response `data` | 关键错误码 |
|---|---|---|---|---|
| `POST` | `/api/v1/college/theses` | `{ title, department?, major, class_name?, student_name, student_no, abstract?, plagiarism_rate? }` | 创建后的 `CollegeThesisDetail`（状态 `DRAFT`，自动生成唯一 `thesis_code`） | `42200`、`40300` |
| `PUT` | `/api/v1/college/theses/{thesis_id}` | 同上（仅限 `DRAFT` 或 `RETURNED`） | 更新后的 `CollegeThesisDetail` | `40300`（跨院）、`40901`（非可编辑状态） |
| `POST` | `/api/v1/college/theses/{thesis_id}/files` | `multipart/form-data`: `file`, `file_role` (`main_thesis` \| `attachment`) | `ThesisFileItem`（`object_key`, `original_name`, `file_size`, `sha256`） | `40002`（格式/路径/体积非法）、`40300`、`40901` |
| `POST` | `/api/v1/college/theses/{thesis_id}/submit` | `{}`（校验已存在 `main_thesis`） | `{ thesis_id, status: "PENDING_SCHOOL" }` | `40000`（未传主文档）、`40300`、`40901` |
| `POST` | `/api/v1/college/theses/import-csv` | `multipart/form-data`: UTF-8 CSV 文件 | `{ imported_count, failed_rows: [{ row_no, reason }] }` | `40000`（表头缺失或编码非法） |
| `GET` | `/api/v1/college/results/summary` | 无 | `{ uploaded_total, reviewed_total, returned_total, rectifying_total }` | `40300` |
| `GET` | `/api/v1/college/results` | `keyword?`, `status?`（支持原型分组 `reviewing`/`reviewed`/`failed` 或精确枚举）, `page`, `page_size` | `PageData[CollegeThesisItem]`（仅本院） | `40300` |
| `GET` | `/api/v1/college/results/{thesis_id}` | 无 | 论文详情 + 附件列表 + 退回原因 + 最新组长总结 + 整改状态 | `40300`、`40400` |
| `GET` | `/api/v1/college/results/{thesis_id}/export-pdf` | 无 | `application/pdf` 二进制流下载 | `40300`、`40400` |
| `GET` | `/api/v1/college/rectifications` | `status?`, `page`, `page_size` | `PageData[RectificationItem]`（仅本院） | `40300` |
| `POST` | `/api/v1/college/rectifications/{rect_id}/respond` | `multipart/form-data` 或 JSON: `response_note (必填)`, 可选整改附件 `file` | `{ rectification_id, status: "submitted", thesis_status: "RECTIFIED" }` | `40300`、`40901`、`42200` |

### 2. 二级学院填报、重报与整改 ASCII 状态流

```text
[学院表单/CSV] ---> +-------+  上传主文档 & 提交校审  +----------------+
                    | DRAFT | ---------------------> | PENDING_SCHOOL | ---> [Track 2 教务处审核]
                    +-------+                        +-------+--------+
                        ^                                    | 教务处退回修改
                        | [学院编辑/替换文档]                 v
                        |                               +----------+
                        +-------------------------------| RETURNED |
                                                        +----+-----+
                                                             | [学院修改后直接重报]
                                                             +---> 回到 PENDING_SCHOOL

[Track 2 教务处下发整改]
                  +------------+  学院填写整改说明 + 上传整改材料  +-----------+
                  | RECTIFYING | ------------------------------> | RECTIFIED |
                  +------------+                                 +-----------+
```

### 3. MySQL 表使用与唯一编号生成
- **是否新增 Alembic 迁移**：**否**。复用 `0001_initial_schema` 的 `theses`、`thesis_files`、`school_feedbacks`、`rectification_records`、`audit_logs`。
- **论文编号生成**：格式 `SC<YYYY><8位大写随机HEX>`（如 `SC2026A1B2C3D4`），落库时依托 `uq_theses_thesis_code` 唯一约束保证绝对不重。
- **前端上传交互对齐原原型**：前端“上传材料”页提供单步直观操作（填写题目/院系/专业/简介/班级/姓名/学号/查重率 → 选择主文档/附件 → 点击“确认”自动顺序调用创建草稿 + 上传文件 + 提交校审，同时提供“保存草稿”与“CSV 批量导入”按钮）。

## Risks / Trade-offs

- **[Risk] 单步提交前端编排（先建草稿再上传再提交）若中间某步失败可能留下草稿** → **Mitigation**：草稿自然留在“查询结果”列表的 `DRAFT` 状态，用户可直接点击“继续编辑/提交”完成后续步骤，避免重复填写表单。
- **[Risk] 二级学院查询状态下拉与原型图“评审中 / 已评审 / 未通过”口径映射** → **Mitigation**：后端 `GET /results` 的 `status` 参数同时兼容精确状态枚举与快捷别名（`group:reviewing` 匹配 `SAMPLED`/`REVIEWING`/`REVIEWED_PENDING`，`group:reviewed` 匹配 `PASSED`/`FAILED`/`RECTIFYING`/`RECTIFIED`，`group:failed` 匹配 `FAILED`），兼顾原原型体验与精细状态查询。
