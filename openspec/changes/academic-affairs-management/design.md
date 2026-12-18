# Design

## Context

See `proposal.md` - Why. 本变更属于 **Wave 1 Track 2（学校教务处全栈线）**，完全建立在 Wave 0 + Wave 0.5（`foundation-amendment`）冻结的 21 张表、`require_roles(UserRole.ACADEMIC_AFFAIRS)`、`assert_school_scope`、`transition_thesis_status()`、`notify_user()`、`StorageBackend` 与共享 `generate_evaluation_pdf()` 之上。代码严格隔离在 `backend/app/modules/academic_affairs/`、`frontend/src/views/academic_affairs/`、`frontend/src/api/academicAffairs.ts`、`frontend/src/router/modules/academicAffairs.ts`。

## Goals / Non-Goals

**Goals:**
- 实现绑定四川 21 市州 `city_code` 的学校信息补全与维护
- 实现本校二级学院档案及强制首登改密的院级账号管理
- 实现带主文档/查重报告 PDF 在线预览与 ZIP 打包下载的校级论文审核
- 实现精确状态集合口径的全校结果统计、共享引擎中文 PDF 导出、限 1 次复审申请以及整改下发 + **教务处整改验收关闭/退回重改**全闭环

**Non-Goals:**
- 不新增 Alembic 迁移；不在模块内重复造 PDF 库（直接调用 `app.core.pdf_report.generate_evaluation_pdf`）

## Decisions

### 1. REST API 契约（前缀 `/api/v1/academic-affairs`）

| Method | Path | 权限标注 | Request / Query | Response `data` | 关键错误码 |
|---|---|---|---|---|---|
| `GET` | `/api/v1/academic-affairs/school-profile` | `ACADEMIC_AFFAIRS(allow_first_login=True)` | 无 | `{ id, school_code, school_name, province, city_code, city_address, student_count, profile_completed }` | `40300` |
| `PUT` | `/api/v1/academic-affairs/school-profile` | `ACADEMIC_AFFAIRS(allow_first_login=True)` | `{ province, city_code, city_address, school_name, student_count (>0) }` | 更新后的学校档案（`profile_completed: true`） | `42200` |
| `GET/POST` | `/api/v1/academic-affairs/colleges` | `ACADEMIC_AFFAIRS` | 学院查询/新建 | `PageData[CollegeItem]` / `CollegeItem` | `40300`、`40900` |
| `PUT` | `/api/v1/academic-affairs/colleges/{college_id}` | `ACADEMIC_AFFAIRS` | 学院编辑/启停 | `CollegeItem` | `40300`、`40400` |
| `GET/POST` | `/api/v1/academic-affairs/college-accounts` | `ACADEMIC_AFFAIRS` | 院级账号查询/新建（自动生成 10 位强随机临时密码 + 72h TTL，`must_change_password=true`） | `PageData[CollegeAccountItem]` / `CollegeAccountItem + temp_password` | `40300`、`40900` |
| `PUT` | `/api/v1/academic-affairs/college-accounts/{user_id}` | `ACADEMIC_AFFAIRS` | 编辑/启停 | `CollegeAccountItem` | `40300`、`40400` |
| `POST` | `/api/v1/academic-affairs/college-accounts/{user_id}/reset-password` | `ACADEMIC_AFFAIRS` | 重置/补发 72h 随机临时密码（+`token_version+=1`+解锁，仅限本校学院账号） | `{ reset: true, temp_password, initial_password_expires_at }` | `40300`、`40400` |
| `POST` | `/api/v1/academic-affairs/college-accounts/{user_id}/force-logout` | `ACADEMIC_AFFAIRS` | 强制下线（仅 `token_version += 1`，仅限本校 `college` 账号） | `{ user_id, token_version }` | `40300`、`40400` |
| `GET` | `/api/v1/academic-affairs/theses/audit-queue` | `ACADEMIC_AFFAIRS` | `graduation_year?`, `college_id?`, `discipline_category?`, `keyword?`, `page`, `page_size` | `PageData[ThesisAuditItem]`（仅本校 `PENDING_SCHOOL`） | `40300` |
| `GET` | `/api/v1/academic-affairs/theses/{thesis_id}/preview-pdf` | `ACADEMIC_AFFAIRS` | `file_role?: "main_thesis" \| "plagiarism_report" \| "rectification_thesis"`（默认 `main_thesis`） | 当前版本 PDF 在线预览流（`inline`） | `40300`、`40400` |
| `GET` | `/api/v1/academic-affairs/theses/{thesis_id}/download-bundle` | `ACADEMIC_AFFAIRS` | 无 | 当前版本主文档+查重报告+全部附件流式 ZIP | `40300`、`40400` |
| `POST` | `/api/v1/academic-affairs/theses/batch-approve` | `ACADEMIC_AFFAIRS` | `{ items: [{ thesis_id, expected_submission_version }], anonymity_verified: true (必填确认) }`（任一篇版本过期整批回滚） | `{ approved_count, thesis_ids }` | `40300`、`40901`、`42200` |
| `POST` | `/api/v1/academic-affairs/theses/{thesis_id}/return` | `ACADEMIC_AFFAIRS` | `{ reason (必填非空) }` | `{ thesis_id, status: "RETURNED" }` | `40300`、`40901`、`42200` |
| `GET` | `/api/v1/academic-affairs/results/summary` | `ACADEMIC_AFFAIRS` | `graduation_year?` | `{ draft_total, submitted_to_school_total, submitted_to_institute_total, sampled_total (完整9态), not_sampled_total, reviewed_total (EXISTS school_feedbacks 不倒退), rechecking_total, passed_total, failed_total }` | `40300` |
| `GET` | `/api/v1/academic-affairs/results` | `ACADEMIC_AFFAIRS` | `graduation_year?`, `college_id?`, `discipline_category?`, `status?`, `keyword?`, `page`, `page_size` | `PageData[SchoolThesisResultItem]`（分数/等级仅取最新已发布 `school_feedbacks` 快照） | `40300` |
| `GET` | `/api/v1/academic-affairs/results/{thesis_id}` | `ACADEMIC_AFFAIRS` | 无 | 论文详情 + 版本文件列表 + **最新已发布 `school_feedbacks`（统一脱敏字段）** + 只读 `published_feedback_history` + 复审/整改记录 | `40300`、`40400` |
| `GET` | `/api/v1/academic-affairs/results/{thesis_id}/export-pdf` | `ACADEMIC_AFFAIRS` | 无 | 基于最新已发布 `school_feedbacks` 快照输出中文 PDF（首次反馈前返回 `40901`） | `40300`、`40400`、`40901` |
| `POST` | `/api/v1/academic-affairs/theses/{thesis_id}/recheck` | `ACADEMIC_AFFAIRS` | `{ reason (必填) }`（事务内锁 `theses` 行互斥校验 `COUNT(recheck_requests) < 1`，提交即通知评估院） | `{ recheck_id, thesis_status: "RECHECK_APPLIED" }` | `40300`、`40901` |
| `POST` | `/api/v1/academic-affairs/theses/{thesis_id}/rectify` | `ACADEMIC_AFFAIRS` | `{ issue_note (必填) }`（事务内锁 `theses` 行与复审互斥） | `{ rectification_id, thesis_status: "RECTIFYING" }` | `40300`、`40901` |
| `GET` | `/api/v1/academic-affairs/rectifications` | `ACADEMIC_AFFAIRS` | `status?`, `college_id?`, `page`, `page_size` | `PageData[SchoolRectificationItem]`（含 `submit_version`，仅本校） | `40300` |
| `POST` | `/api/v1/academic-affairs/rectifications/{rect_id}/verify` | `ACADEMIC_AFFAIRS` | `{ decision: "approved" \| "returned", expected_submit_version (必填乐观锁), verify_comment (必填) }` | `{ rectification_id, status: "closed" \| "pending", thesis_status: "RECTIFIED_CLOSED" \| "RECTIFYING" }` | `40300`、`40901` |

### 2. 教务处审核、限次复审与整改验收 ASCII 状态流

```text
[Track 3 学院提交] -> PENDING_SCHOOL --(预览PDF/查重报告 -> 批量通过)--> SUBMITTED
                            |
                            +--(退回 + notify_user)--> RETURNED

[Track 4 反馈回流(只读最新已发布 school_feedbacks 快照)]
                     -> FAILED --(COUNT(recheck_requests) < 1 提交即计次)--> RECHECK_APPLIED
                         |
                         +--(下发整改 + notify_user)--> RECTIFYING
                                                           ^   | [学院提交必交新版 rectification_thesis PDF]
                                    教务处退回重改(returned)|   v
                                                           +-- RECTIFIED --(在线预览验收通过 approved)--> RECTIFIED_CLOSED
```

## Risks / Trade-offs

- **[Risk] 批量校审通过时若混入一篇已被撤回或他校的论文** → **Mitigation**：单一数据库事务内锁定全部目标行，逐一校验 `school_id == current_user.school_id` 且 `status == PENDING_SCHOOL`，任一不满足立即整批回滚并报错，全部通过则逐篇调用 `transition_thesis_status()` 记审计。
