# Design

## Context

See `proposal.md` - Why. 本变更属于 **Wave 1 Track 3（学校二级学院全栈线）**，完全建立在 Wave 0 + Wave 0.5（`foundation-amendment`）冻结的 21 张表、`require_roles(UserRole.COLLEGE)`、`assert_college_scope`、`transition_thesis_status()`、`StorageBackend` 与共享 `generate_evaluation_pdf()` 之上。代码严格隔离在 `backend/app/modules/college/`、`frontend/src/views/college/`、`frontend/src/api/college.ts`、`frontend/src/router/modules/college.ts`。

## Goals / Non-Goals

**Goals:**
- 落实含 `graduation_year`、`discipline_category`、`supervisor`、`thesis_type` 的完整论文填报与幂等 CSV 批量导入
- 落实 `main_thesis` 与 `plagiarism_report` 强制 `.pdf` 及同角色文件多版本追加不覆盖（`version + 1`）
- 落实单路径 `RETURNED -> PENDING_SCHOOL` 重报、纯新建 `DRAFT` 软删除、四段统计与快捷状态分组、共享引擎中文 PDF 导出及支持退回重改的整改提交闭环

**Non-Goals:**
- 不新增 Alembic 迁移；不在模块内重复造 PDF 库（直接调用 `app.core.pdf_report.generate_evaluation_pdf`）

## Decisions

### 1. REST API 契约（前缀 `/api/v1/college`，全部要求 `require_roles(UserRole.COLLEGE)`）

| Method | Path | Request / Query | Response `data` | 关键错误码 |
|---|---|---|---|---|
| `POST` | `/api/v1/college/theses` | `{ graduation_year, thesis_type?, discipline_category, title, department?, major, class_name?, student_name, student_no, supervisor?, abstract?, plagiarism_rate?, blind_confirmed? }`（草稿允许暂存） | `CollegeThesisDetail`（状态 `DRAFT`） | `40900`（同院同届学号重复）、`42200` |
| `PUT` | `/api/v1/college/theses/{thesis_id}` | 同上（仅限未删除的 `DRAFT` 或 `RETURNED`，保持原状态不变） | `CollegeThesisDetail` | `40300`、`40901` |
| `DELETE` | `/api/v1/college/theses/{thesis_id}` | 无（仅限未删除的纯 `DRAFT` 草稿，置 `is_deleted = true`） | `{ deleted: true }` | `40300`、`40901`（非 `DRAFT`） |
| `POST` | `/api/v1/college/theses/{thesis_id}/files` | `multipart/form-data`: `file`, `file_role` (`main_thesis` \| `plagiarism_report` \| `attachment`)（`main_thesis` 剥离 PDF 元数据并重置 `blind_confirmed=false`；`.docx`/`.zip` 剥离属性/扫描敏感名；`attachment` 多文件追加） | `ThesisFileItem`（含 `version`, `is_current: true`） | `40002`、`40300`、`40901` |
| `DELETE` | `/api/v1/college/theses/{thesis_id}/files/{file_id}` | 无（仅限 `DRAFT`/`RETURNED` 下的 `attachment` 多文件附件，置 `is_current = false` 保留历史审计） | `{ deleted: true }` | `40300`、`40901` |
| `POST` | `/api/v1/college/theses/{thesis_id}/submit` | `{}`（强校验 13 项必填字段 + 基于文件 ID 配对校验：换正文必须传新版 `plagiarism_report`、仅改摘要可沿用原配对；递增 `submission_version` 并通知教务处） | `{ thesis_id, submission_version, status: "PENDING_SCHOOL" }` | `40000`、`40300`、`40901`、`42200` |
| `POST` | `/api/v1/college/theses/import-csv` | `multipart/form-data`: UTF-8 CSV（按 `college_id + graduation_year + student_no` 判重） | `{ imported_count, failed_rows: [{ row_no, reason }] }` | `40000` |
| `GET` | `/api/v1/college/results/summary` | `graduation_year?` | `{ draft_total, submitted_to_school_total, sampled_total (完整9态), not_sampled_total, reviewed_total (EXISTS school_feedbacks), rechecking_total, returned_total, rectifying_total }` | `40300` |
| `GET` | `/api/v1/college/results` | `graduation_year?`, `keyword?`, `status?`（精确映射 4 快捷分组与 14 态枚举）, `page`, `page_size` | `PageData[CollegeThesisItem]`（分数/等级仅取最新已发布 `school_feedbacks` 快照） | `40300` |
| `GET` | `/api/v1/college/results/{thesis_id}` | 无 | 论文详情 + 多版本文件列表 + 退回原因 + **最新已发布 `school_feedbacks`（统一脱敏字段）** + 只读 `published_feedback_history` + 整改记录 | `40300`、`40400` |
| `GET` | `/api/v1/college/results/{thesis_id}/export-pdf` | 无 | 基于最新已发布 `school_feedbacks` 输出中文 PDF（首次反馈前返回 `40901`） | `40300`、`40400`、`40901` |
| `GET` | `/api/v1/college/rectifications` | `status?`, `page`, `page_size` | `PageData[RectificationItem]`（含 `submit_version`，仅本院） | `40300` |
| `POST` | `/api/v1/college/rectifications/{rect_id}/respond` | `multipart/form-data`: `response_note (必填)`, **`rectification_thesis`（必填 `.pdf`，独立整改槽不失效 `main_thesis`）**, 可选多份 `rectification_attachments` | `{ rectification_id, submit_version, status: "submitted", thesis_status: "RECTIFIED" }`（并通知教务处） | `40002`、`40300`、`40901`、`42200` |

### 2. 二级学院填报、单路径退回重报与整改 ASCII 状态流

```text
[新建/幂等CSV] -> DRAFT (仅此态可软删除 is_deleted=True)
                   | 上传 .pdf 主文档 + .pdf 查重报告 -> 提交校审
                   v
             PENDING_SCHOOL ---> [Track 2 校审退回] ---> RETURNED (原地修改保存+传 v2 PDF 仍保持 RETURNED)
                   ^                                        |
                   +------------- 重新提交校审 --------------+

[Track 2 下发整改 / 验收退回重改]
              RECTIFYING ---(必传新版 rectification_thesis PDF + 提交整改说明 + notify_user)---> RECTIFIED ---> [Track 2 教务处验收归档]
```

## Risks / Trade-offs

- **[Risk] 软删除后的 `DRAFT` 草稿占用学号导致学生无法重新建草稿** → **Mitigation**：同院同届同学号判重查询显式过滤 `Thesis.is_deleted == False`，草稿软删除后允许重新创建或导入该学号的新草稿。
