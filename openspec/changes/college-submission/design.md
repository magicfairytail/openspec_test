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
| `POST` | `/api/v1/college/theses/{thesis_id}/files` | `multipart/form-data`: `file`, `file_role` (`main_thesis` \| `plagiarism_report` \| `attachment`)（`main_thesis` fail-closed 剥离 PDF 元数据，成功后才重置 `blind_confirmed=false`；`.docx` 剥离属性；`.zip` 以非空敏感词集合扫描敏感文件名与路径穿越；`attachment` 多文件追加） | `ThesisFileItem`（含 `version`, `is_current: true`） | `40002`、`40300`、`40901` |
| `DELETE` | `/api/v1/college/theses/{thesis_id}/files/{file_id}` | 无（仅限 `DRAFT`/`RETURNED` 下的 `attachment` 多文件附件，置 `is_current = false` 保留历史审计） | `{ deleted: true }` | `40300`、`40901` |
| `POST` | `/api/v1/college/theses/{thesis_id}/submit` | `{}`（强校验 13 项必填字段 + 基于文件 ID 配对校验：换正文必须传新版 `plagiarism_report`、仅改摘要可沿用原配对；提交前用最终身份字段复扫当前 `.zip` 附件；递增 `submission_version` 并通知本校教务处） | `{ thesis_id, submission_version, status: "PENDING_SCHOOL" }` | `40000`、`40002`、`40300`、`40901`、`42200` |
| `POST` | `/api/v1/college/theses/import-csv` | `multipart/form-data`: UTF-8 CSV（按 `college_id + graduation_year + student_no` 判重） | `{ imported_count, failed_rows: [{ row_no, reason }] }` | `40000` |
| `GET` | `/api/v1/college/results/summary` | `graduation_year?` | `{ draft_total, submitted_to_school_total, sampled_total (完整9态), not_sampled_total, reviewed_total (EXISTS school_feedbacks), rechecking_total, returned_total, rectifying_total }` | `40300` |
| `GET` | `/api/v1/college/results` | `graduation_year?`, `keyword?`, `status?`（精确映射 4 快捷分组与 14 态枚举）, `page`, `page_size` | `PageData[CollegeThesisItem]`（分数/等级仅取最新已发布 `school_feedbacks` 快照） | `40300` |
| `GET` | `/api/v1/college/results/{thesis_id}` | 无 | 论文详情 + 多版本文件列表 + 退回原因 + **最新已发布 `school_feedbacks`（统一脱敏字段）** + 只读 `published_feedback_history` + 整改记录 | `40300`、`40400` |
| `GET` | `/api/v1/college/results/{thesis_id}/export-pdf` | 无 | 基于最新已发布 `school_feedbacks` 输出中文 PDF（首次反馈前返回 `40901`） | `40300`、`40400`、`40901` |
| `GET` | `/api/v1/college/rectifications` | `status?`, `page`, `page_size` | `PageData[RectificationItem]`（含 `submit_version`，仅本院） | `40300` |
| `POST` | `/api/v1/college/rectifications/{rect_id}/respond` | `multipart/form-data`: `response_note (必填)`, **`rectification_thesis`（必填 `.pdf`，独立整改槽不失效 `main_thesis`）**, 可选多份 `rectification_attachments`（写入时 `file_role = rectification_attachment`）。整改论文 fail-closed 去元数据后再落盘，附件 `.zip` 做敏感词/路径穿越扫描；任一失败整次回滚并删除已写对象 | `{ rectification_id, submit_version, status: "submitted", thesis_status: "RECTIFIED" }`（并通知本校教务处） | `40002`、`40300`、`40901`、`42200` |

### 2. 上传与提交的 fail-closed 落盘契约

- **PDF 不降级**：主文档 `main_thesis`、整改论文 `rectification_thesis` 经共享 `strip_pdf_metadata()` 剥离元数据；输入无法解析或剥离结果不是合法 PDF 时该函数与 `LocalFileStorage.save()` 均抛 `BadRequestError(code=40002)`，不得保留原字节、不得记录文件、不得改动论文/整改单状态。主文档重传成功时才把 `blind_confirmed` 重置为 `false`；失败时原值保持不变。
- **`.docx` 附件**：沿用共享 `strip_docx_metadata()` 清除文档属性、作者、批注作者与显示名。
- **`.zip` 附件**：必须携带非空 `sensitive_keywords`（由共享 `build_thesis_sensitive_keywords(thesis, school_name, college_name)` 组装学号、姓名、校名、学院、导师），空集合直接 `40002`；压缩包不合法、条目名命中敏感词或含路径穿越条目同样 `40002`。草稿阶段允许先传附件后补身份字段，因此提交校审前服务端 MUST 用最终身份字段重新扫描当前 `is_current=true` 的 `.zip` 附件，命中则拒绝提交且不递增 `submission_version`。
- **孤儿文件清理**：上传/整改响应在写存储对象之后、提交数据库事务之前失败时，服务端 MUST `rollback()` 并删除本次已写入的主文件与全部附件对象；整改响应的主文件先写、附件逐个写，任一佐证附件失败必须连同已写入的 `rectification_thesis` 一并清除，整改单保持 `pending`、论文保持 `RECTIFYING`、`submit_version` 不变。

### 3. 教务处通知范围与审计主体

- 提交校审通知（`category = college_submission`）与整改提交通知（`category = rectification_submitted`）只投递到与操作人 `school_id` 相同、`role = academic_affairs` 且 `status = 1`（启用）的账号，按账号 ID 升序、随业务事务一起提交；不得跨校投递，不得通知已停用账号；操作人无学校归属时不产生通知。
- 提交校审（含退回重报）与整改提交的论文状态流转 MUST 经共享 `transition_thesis_status()` 完成并写 `audit_logs`，操作人审计角色为 `actor_role = college`；跨院资源访问在服务层以 `assert_college_scope` 拦截并返回 `40300`。
- 通知与审计均不得包含专家实名、临时密码等敏感信息；通知正文只带论文标识与动作结果（如送审版本 `submission_version`、整改提交版本 `submit_version`）。

### 4. 整改响应的事务、前置条件与版本语义

- 服务端依次对整改单与论文加行锁（`SELECT … FOR UPDATE`）并两次校验学院归属；仅整改单 `status = pending` 且论文 `status = RECTIFYING` 允许响应，否则 `40901`。
- `response_note` 去空白后为空 → `42200`（`data.missing_fields = ["response_note"]`）；缺少必填 `rectification_thesis` multipart 字段由请求校验返回 HTTP `422`；文件名为空、不是 `.pdf`、损坏无法剥离元数据 → `40002`。
- 成功时：整改论文写入独立槽 `rectification_thesis`（新版本，不使原 `main_thesis` 失效），佐证附件写 `rectification_attachment` 多文件并存；整改单 `response_note/submitted_by/submitted_at` 更新、`status = submitted`、`submit_version = 原值 + 1`；论文经统一状态服务推进至 `RECTIFIED`。整改单的 `submit_version` 与论文的 `submission_version` 相互独立，互不增减。

### 5. 二级学院填报、单路径退回重报与整改 ASCII 状态流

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
- **[Risk] 整改响应连续写主文件与多份附件时中途失败，磁盘留下孤儿对象或数据库半提交** → **Mitigation**：全部写入在同一事务内，异常时先回滚数据库再逐个删除本次已写入的存储对象，并测试佐证 `.zip` 命中敏感词/路径穿越时主文件也被清除、整改单与论文状态不变。
- **[Risk] 草稿先传 `.zip` 后补身份字段，使上传时的敏感词集合不完整** → **Mitigation**：提交校审前用最终身份字段对当前 `.zip` 附件复扫，命中即拒绝；已软删或历史版本附件不参与复扫。
- **[Risk] fail-closed 导致历史上可上传的损坏/扫描版 PDF 被拒绝** → **Mitigation**：按 `foundation-amendment` 冻结契约不设降级开关、不保留原字节兜底，由前端提示用户重新导出可解析 PDF；这是安全取舍而非缺陷。
