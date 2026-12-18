# Design

## Context

See `proposal.md` - Why. 本变更作为 **Wave 0.5 公共底座闭环增补**，在 Wave 1 四条并行轨道编写任何业务代码之前，统一落地两轮评审（v2.1 + v2.2）确认的全部表结构增补（`0002_foundation_amendment`）、14 态状态机与强制审计函数、动态评分模板及格线与等级契约、72 小时随机临时密码失效机制、生产级 SMTP 邮件适配、单槽版本化与多附件追加隔离存储、双盲脱敏流式 ZIP、含匿名专家明细的共享中文 PDF 报告生成器、站内消息通知与超时扫描模块以及 CI MySQL 8.0 服务容器。

## Goals / Non-Goals

**Goals:**
- 通过单一可逆 Alembic 迁移 `0002_foundation_amendment.py` 将核心模型定型为 **21 张表**，彻底冻结 Wave 1 数据层
- 提供跨轨道共享的 6 大公共能力函数：`transition_thesis_status()`（强制审计）、`evaluate_rubric_grade()`（按模板 `pass_score` 与 `grade_thresholds_json` 判定，零硬编码 60 分）、`generate_temp_password()`（10 位强随机 + 72h TTL）、`notify_user()` + `scan_overdue_failed_theses()`（站内 + 真实 SMTP / 短信适配 + 超时扫描）、`generate_evaluation_pdf()`（内置 `STSong-Light` 中文 PDF，同时渲染组长总结与匿名专家明细）、`record_access_log()`（大屏 PV/UV 打点）
- 闭环全部安全与守卫缺口：72 字节密码上限、`initial_password_expires_at` 失效校验、`email_enc` + `email_hash`、`token_version` 强制下线、`must_change_password` 全角色解耦、`SpooledTemporaryFile` 防 OOM 与专家双盲文件名脱敏

**Non-Goals:**
- 不实现 Wave 1 四条业务线的具体业务端点与页面（仅在底座暴露 `/api/v1/notifications/*`、`/api/v1/access/ping` 与更新后的 `/api/v1/auth/*`）

## Decisions

### 1. REST API 契约（新增与修订端点）

| Method | Path | 权限标注 | Request / Query | Response `data` | 错误码 |
|---|---|---|---|---|---|
| `GET` | `/api/v1/notifications/unread-count` | 已登录任意角色 | 无 | `{ unread_count: int }` | `40100` |
| `GET` | `/api/v1/notifications` | 已登录任意角色 | `unread_only?: bool`, `page`, `page_size` | `PageData[NotificationItem]`（仅本人） | `40100` |
| `POST` | `/api/v1/notifications/{notification_id}/read` | 已登录任意角色 | `{}` | `{ id, is_read: true }` | `40300` / `40400` |
| `POST` | `/api/v1/notifications/read-all` | 已登录任意角色 | `{}` | `{ marked_count: int }` | `40100` |
| `POST` | `/api/v1/access/ping` | 已登录任意角色 | `{ event_type: "workspace_open" \| "dashboard_open", path: str }` | `{ recorded: true }` | `40100` |
| `GET` | `/api/v1/meta/enums` | 公开或登录只读 | 无 | 扩展返回 14 态 `thesis_statuses`、四川省 21 市州 `sichuan_cities`、标准学科门类 `discipline_categories` 与等级映射 | 无 |

> `/api/v1/auth/me` 扩展：`email` 字段升级为脱敏字段 `email_masked`，新增 `must_change_password: bool`，`onboarding_required_type` 精确返回 `"change_password"` | `"school_profile"` | `"expert_onboarding"` | `null`。

### 2. 全局论文 14 态 ASCII 状态机（对齐 `state_machine.py`）

```text
+-------+  [college]   +----------------+  [academic_affairs]  +-----------+
| DRAFT | -----------> | PENDING_SCHOOL | -------------------> | SUBMITTED |
+-------+              +-------+--------+                      +-----+-----+
                               | [academic_affairs 退回]             | [institute_admin 抽检]
                               v                                     +--------------------+
                         +----------+                                |                    |
                         | RETURNED | ---- [college 重报] ---> PENDING_SCHOOL             v
                         +----------+                                |             +-------------+
                                                                     |             | NOT_SAMPLED |
                                                                     v             +------+------+
                                                               +-----------+              |
                                                               |  SAMPLED  | <---+        | (未派发批次作废回退 SUBMITTED)
                                                               +-----+-----+     |        |
                                                                     | [leader]  |        +---> SUBMITTED
                                                                     v           |
                                                               +-----------+     |
                                                               | REVIEWING |     |
                                                               +-----+-----+     |
                                                                     | [系统自动:全员submitted]
                                                                     v           |
                                                            +------------------+ |
                                                            | REVIEWED_PENDING | |
                                                            +--------+---------+ |
                                                                     | [leader]  |
                                              +----------------------+-------+   |
                                              v                              v   |
                                         +--------+                     +--------+
                                         | PASSED |                     | FAILED |
                                         +--------+                     +---+----+
                                                                            |
                                                  +-------------------------+-------------------+
                                                  | [教务处复审: 申请表历史计数 < 1]              | [教务处下发整改]
                                                  v                                             v
                                         +-----------------+                             +------------+
                                         | RECHECK_APPLIED | --[评估院批准]------------+  | RECTIFYING |
                                         +--------+--------+     回到 SAMPLED            +------+-----+
                                                  | [评估院驳回(不退还次数)]                    ^  | [学院提交]
                                                  +------------> 回到 FAILED                    |  v
                                                                                  [教务处退回]  | +-----------+
                                                                                  +------------+ | RECTIFIED |
                                                                                                 +-----+-----+
                                                                                                       | [教务处验收关闭]
                                                                                                       v
                                                                                              +------------------+
                                                                                              | RECTIFIED_CLOSED |
                                                                                              +------------------+
```

### 3. MySQL 8.0 增量迁移 `0002_foundation_amendment`（18 表 → 21 表）

- **新增迁移脚本**：`backend/alembic/versions/0002_foundation_amendment.py`（`down_revision = "0001_initial_schema"`，完整实现 `upgrade()` 与 `downgrade()`）。
- **新增 3 张表**：
  1. `sampling_batch_items`: `id`, `batch_id`(FK), `thesis_id`(FK), `outcome`(`sampled`/`not_sampled`), `created_at`, `updated_at`, `UK(batch_id, thesis_id)`
  2. `notifications`: `id`, `recipient_user_id`(FK), `category`, `title`, `content`, `related_thesis_id`, `channel_delivery_json`, `is_read`, `read_at`, `created_at`, `updated_at`, `IDX(recipient_user_id, is_read, created_at)`
  3. `access_logs`: `id`, `user_id`(FK nullable), `role`, `event_type`, `path`, `ip_hash`, `created_at`, `updated_at`, `IDX(created_at)`, `IDX(event_type, created_at)`
- **既有表新增/重构列清单**：
  - `schools`: 新增 `city_code VARCHAR(32) NOT NULL DEFAULT '510100'` + `IDX(city_code)`
  - `sys_users`: 删除明文 `email` 唯一列（先执行存量数据无损加密回填与哈希唯一冲突校验后再删旧列），新增 **`email_enc VARCHAR(512) NULL`**（实测 254 字节邮箱 Fernet 密文 420 字符，彻底无截断风险）、`email_hash VARCHAR(64) NULL UNIQUE`、`must_change_password BOOL NOT NULL DEFAULT TRUE`（由存量 `is_first_login` 回填）、`initial_password_expires_at DATETIME NULL`、`token_version INT NOT NULL DEFAULT 0`；同时同步放宽 `modules/auth/schemas.py` 邮箱入参上限至 `254` 字符，并将 `core/verification.py` 对邮箱目标统一做小写规范化 + HMAC-SHA256 哈希写入 `verification_codes.target`
  - `expert_profiles`: 新增 `is_external BOOL NOT NULL DEFAULT FALSE`，并为 **`id_card_hash` 新增数据库级唯一约束 `uq_expert_profiles_id_card_hash`**（允许 `NULL` 互不冲突）
  - `sampling_batches`: 新增 `graduation_year INT NOT NULL DEFAULT 2026`、`status VARCHAR(16) NOT NULL DEFAULT 'active'`（`active/closed/voided`）、`voided_by BIGINT NULL`、`voided_at DATETIME NULL`、`void_reason VARCHAR(500) NULL`、`closed_by BIGINT NULL`、`closed_at DATETIME NULL`
  - `theses`: 新增 `discipline_category VARCHAR(64) NOT NULL DEFAULT '通用本科类'`、`supervisor VARCHAR(64) NOT NULL DEFAULT ''`、`graduation_year INT NOT NULL DEFAULT 2026`、`thesis_type VARCHAR(32) NOT NULL DEFAULT '毕业论文'`、`blind_confirmed BOOL NOT NULL DEFAULT FALSE`、`submission_version INT NOT NULL DEFAULT 0`（每次送审递增，供批量校审跨版本乐观锁）、`last_submitted_main_file_id BIGINT NULL`、`last_submitted_plagiarism_file_id BIGINT NULL`（版本配对锚点替代脆弱时间戳）、`current_round_target_experts INT NOT NULL DEFAULT 2`、`recheck_count INT NOT NULL DEFAULT 0`、`is_deleted BOOL NOT NULL DEFAULT FALSE`；新增 `IDX(graduation_year, discipline_category, status)`
  - `thesis_files`: 新增 `version INT NOT NULL DEFAULT 1`、`is_current BOOL NOT NULL DEFAULT TRUE`、`replaced_by_id BIGINT NULL`；明确区分**单槽独立版本化角色**（`main_thesis`、`plagiarism_report`、`rectification_thesis` 互不影响）与**多文件追加角色**（`attachment`、`rectification_attachment`）
  - `review_rubrics`: 新增 `pass_score NUMERIC(5,2) NOT NULL DEFAULT 60.00`、`grade_thresholds_json TEXT NULL`（全项目统一标准 JSON 对象：`{"A":90,"B":75,"C":60,"D":0}` 或临床 `{"A":9,"B":8,"C":7,"D":0}`，强约束 **`max_score >= A > B > C == pass_score > D == 0`**）、`version INT NOT NULL DEFAULT 1`、`parent_rubric_id BIGINT NULL`
  - `review_assignments`: 新增 `rubric_id BIGINT NULL`(FK `review_rubrics.id`)、`due_at DATETIME NULL`、`revoked_at DATETIME NULL`、`revoked_reason VARCHAR(255) NULL`；调整唯一约束支持收回改派（`cancelled` 状态不阻塞改派其他专家）
  - `review_records`: 新增 `thesis_file_id BIGINT NULL`(FK `thesis_files.id`)
  - `review_item_scores`: 新增 `max_score_snapshot NUMERIC(5,2) NOT NULL DEFAULT 0`、`weight_snapshot NUMERIC(5,2) NOT NULL DEFAULT 0`
  - `school_feedbacks`: 新增 **`UniqueConstraint("thesis_id", "round_no", name="uq_school_feedbacks_thesis_round")`** 与 `expert_opinions_snapshot_json TEXT NULL`（对外高校详情与 PDF 采用唯一统一脱敏字段集 `[{expert_alias, total_score, grade, grade_label, is_passed, veto_triggered, veto_reason, comment}]`；全系统冻结 `round_no = feedback_version + 1` 轮次映射）
  - `rectification_records`: 新增 `submit_version INT NOT NULL DEFAULT 0`（供教务处跨版本整改验收乐观锁）、`closed_by BIGINT NULL`(FK `sys_users.id`)、`closed_at DATETIME NULL`、`verify_comment TEXT NULL`
  - `audit_logs`: 新增单列时间索引 `ix_audit_logs_created_at(created_at)`

### 4. 跨轨道共享核心服务接口（冻结于 `backend/app/core/`）
- `audit.py` -> `record_audit_log(...)` 与 `transition_thesis_status(db, thesis, target_status, actor, reason="", request=None)`：校验状态机 + 更新 `thesis.status` + 同事务写 `audit_logs`
- `enums.py` -> `evaluate_rubric_grade(raw_score, rubric, veto_triggered=False)`：先将分值按 **Decimal `ROUND_HALF_UP` 舍入至 2 位小数**，再按 `max_score >= A > B > C == pass_score > D == 0` 的 `grade_thresholds_json` 唯一计算 `(is_passed, grade_code, grade_label, rounded_score)`
- `security.py` -> `generate_temp_password(ttl_hours=72)`：使用 `secrets` 生成 10 位含大小写+数字强随机临时密码并计算过期时间戳
- `pdf_report.py` -> `generate_evaluation_pdf(payload: EvaluationPdfPayload) -> bytes`：基于 `reportlab` 注册内置 `STSong-Light` CID 中文字体，渲染论文信息、汇总成绩、组长反馈总结及统一脱敏字段的 `expert_opinions` 匿名明细列表
- `storage.py` -> 扩展基于 `pypdf` 的 `strip_pdf_metadata()`（清空 `main_thesis` 文档属性元数据）、`strip_docx_metadata()`（剥离 `.docx` 附件 `docProps/core.xml` 属性）、`scan_zip_sensitive_names(file_bytes, keywords)` 以及 `build_thesis_zip_stream(..., blind_mode=False)`（`blind_mode=True` 彻底剔除 `plagiarism_report` 并匿名化条目文件名）
- `notifier.py` -> `notify_user(...)`、`SmtpEmailProvider`、`HttpSmsProvider`（仅普通业务通知在短信未配置时告警降级至站内信 + SMTP；新手机号绑定验证码严禁降级）、`ConsoleMockProvider` 以及 `scan_overdue_failed_theses(db, business_days=15, holidays=None)`（严格 `elapsed_business_days > 15` 即第 16 工作日起触发，锚点 `MAX(最新反馈发布时间, 最新驳回复审时间)`，按 `(thesis_id, anchor_date)` 去重）

## Risks / Trade-offs

- **[Risk] 中文字体跨平台缺失导致 PDF 中文方块乱码** → **Mitigation**：采用 `reportlab.pdfbase.cidfonts.UnicodeCIDFont('STSong-Light')`，这是 ReportLab 原生内置的 Adobe 标准简体中文 CID 字体，无需安装操作系统字体包，Windows 与 Ubuntu CI 100% 一致渲染中文。
- **[Risk] SQLite `ALTER TABLE DROP COLUMN` 在旧版受限** → **Mitigation**：Python 3.13 内置 SQLite >= 3.45 原生支持 `DROP COLUMN`，且 Alembic 对 SQLite 启用 `render_as_batch=True`（`batch_alter_table`），保证 SQLite 与 MySQL 8.0 双端 `upgrade / downgrade` 无缝可逆。

## Migration Plan

1. 执行 `alembic upgrade head` 从 `0001_initial_schema` 无损升迁至 `0002_foundation_amendment`：
   - 升迁内置存量数据回填步骤：先增列，再对非空旧 `sys_users.email` 加密回填 `email_enc`/`email_hash`（遇哈希重复立即中止报错），同步 `is_first_login -> must_change_password`，核验 `id_card_hash` 无重复非空值，确认全部回填完成后再删旧 `email` 列。
2. 执行更新后的 `python -m app.db.seed` 初始化带 `city_code`、`email_enc/email_hash`、专家 `school_id` 与默认 100 分 + 临床 `9/8/7/5` 评审模板的种子数据。
3. **有损降级防护策略**：执行 `alembic downgrade 0001_initial_schema` 前，脚本先解密全部 `email_enc` 校验明文长度；若存在 `> 128` 字节邮箱则主动抛出 `RuntimeError` 阻止有损截断并提示运维先备份/处理超长邮箱；均 `<= 128` 字节时方可无损还原写回旧 `email VARCHAR(128)` 列。
