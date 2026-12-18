# Proposal

## Why

根据全链路需求与字段级架构评审两轮闭环结论（含 v2.1 1A~8A 及 v2.2 21 项定稿修订），在 Wave 1 四条全栈业务线并行开工前，需要通过一次统一的 **Wave 0.5 公共底座增补（`foundation-amendment`）**，一次性完成增量数据库迁移（`0002_foundation_amendment`，18 表升级为 21 表）、14 态全局状态机与强制审计封装、动态评分模板及格线与等级契约（兼容临床医学/护理学 `9/8/7/5` 分制）、改密与档案初始化守卫解耦、72 小时随机临时密码失效与补发机制、邮箱加密与 `token_version` 强制下线、单槽版本化与多附件追加隔离存储、盲审安全流式 ZIP、含匿名专家评语的公共中文 PDF 报告渲染引擎、生产级 SMTP/短信通知适配与超时扫描以及 CI MySQL 8.0 真实容器验证，彻底消除四条轨道并行编码时的跨模块契约冲突。

- **归属开发轨道**：`Foundation`（Wave 0.5，公共底座闭环增补）
- **涉及角色页面**：公共顶部栏消息铃铛（`NotificationBell`）、公共首次强制改密页/弹窗（覆盖含二级学院在内的全部 5 类角色）以及底座公共库
- **前置依赖 Change**：`core-project-foundation`（已归档）、`auth-rbac-and-account-center`（已归档）

## What Changes

- **In Scope**：
  - **单一共享增量迁移 `0002_foundation_amendment`（18 表 → 21 表）**：
    - 新增 3 张表：`sampling_batch_items`（抽检批次不可篡改明细）、`notifications`（站内与多通道通知记录）、`access_logs`（大屏 PV/UV 真实访问日志，带时间索引）；
    - 增强既有表：`schools.city_code`（四川 21 市州编码）；`sys_users` 拆 `must_change_password`、增 `initial_password_expires_at` 与 `token_version`、将明文 `email` 升级为 **`email_enc VARCHAR(512)`** + `email_hash`(UK)；`expert_profiles` 增 `is_external` 并为 **`id_card_hash` 建立数据库唯一约束（UK）**；`sampling_batches` 增 `graduation_year`、`status`(`active/closed/voided`)、`voided_*`、`closed_*`；`theses` 增 `discipline_category`、`supervisor`、`graduation_year`、`thesis_type`、`blind_confirmed`、`current_round_target_experts`、`recheck_count`、`is_deleted`；`thesis_files` 增 `version`、`is_current`、`replaced_by_id`；`review_rubrics` 增 `pass_score`、`grade_thresholds_json`（统一标准 JSON 对象）、`version`、`parent_rubric_id`；`review_assignments` 增 `rubric_id`、`due_at`、`revoked_at`、`revoked_reason` 及 `cancelled` 状态；`review_records.thesis_file_id`；`review_item_scores` 增 `max_score_snapshot`、`weight_snapshot`；`school_feedbacks.expert_opinions_snapshot_json`（冻结当轮匿名专家评分/等级/评语快照）；`rectification_records` 增 `closed_by`、`closed_at`、`verify_comment`；`audit_logs` 增独立 `created_at` 索引
  - **14 态全局论文状态机、强制审计与动态等级契约**：新增 `NOT_SAMPLED` 与 `RECTIFIED_CLOSED`，取消 `RETURNED -> DRAFT`，新增未派发批次作废回退；提供统一 `transition_thesis_status()` 强制同事务写 `audit_logs`；提供按 `rubric.pass_score` 与标准 JSON 对象 `grade_thresholds_json`（`{"A":..,"B":..,"C":..,"D":0}`）判定的动态等级映射函数（禁止硬编码 60 分）
  - **安全与守卫升级**：密码强制 `<= 72` UTF-8 字节防 bcrypt 截断；创建/重置账号自动生成 10 位强随机临时密码并设 72 小时有效期（`initial_password_expires_at`），过期拒登并支持补发；明确强制下线与重置密码的角色权限及副作用边界；JWT 校验 `token_version` 支持管理员一键强制下线；解耦 `must_change_password` 与 `profile_completed`；邮箱加密存储（`VARCHAR(512)`）与脱敏输出
  - **双盲防泄密存储、流式 ZIP 与公共中文 PDF 引擎**：严格区分单槽版本化 PDF 角色与多文件追加角色；`main_thesis` PDF 落盘/专家访问剥离文档属性元数据，`.zip` 附件扫描条目名拦截敏感身份词；`SpooledTemporaryFile` 流式 ZIP 在专家 `blind_mode=true` 下**严禁包含 `plagiarism_report` 查重报告**且使用匿名文件名；新增 `backend/app/core/pdf_report.py` 共享中文 PDF 评议报告生成器
  - **站内通知、生产级 SMTP/HTTP 短信适配与超时扫描底座**：新增 `/api/v1/notifications/*`、三通道通知服务 `notify_user()`（含基于 `smtplib` 的 `SmtpEmailProvider` 与通用 HTTP 短信网关 `HttpSmsProvider`，未配短信凭据自动告警并降级为站内信+SMTP 双通道保底）、不合格满 15 个工作日超时提醒扫描函数 `scan_overdue_failed_theses()`（复审驳回后自 `decided_at` 重新起算）、访问打点服务 `record_access_log()` 以及前端顶部栏消息铃铛组件 `NotificationBell.vue`
  - **CI MySQL 8.0 真实容器门禁**：在 `.github/workflows/sdd-governance.yml` 增加 MySQL 8.0 服务容器实测 `alembic upgrade head` 与事务测试
- **Out of Scope**：
  - 评估院、教务处、二级学院、专家与组长四条轨道的业务 CRUD 与专属业务页面（由 Wave 1 四条轨道在各自变更包内调用本底座实现）

## Capabilities

### New Capabilities
- `in-app-notifications`: 面向全部五类角色的站内消息列表、未读计数、已读核销、顶部消息铃铛交互、生产级 SMTP 邮件/可插拔短信多通道通知分发、不合格论文超时未处理提醒扫描以及系统访问日志打点能力

### Modified Capabilities
- `platform-contracts`: 扩展全局论文状态机至 14 态（含 `NOT_SAMPLED`、`RECTIFIED_CLOSED` 与批次作废回退，移除 `RETURNED -> DRAFT` 歧义边），新增统一状态流转强制审计与基于模板 `pass_score` / `grade_thresholds_json` 的动态等级判定契约
- `storage-and-schema-baseline`: 升级至 21 张核心表迁移基线，区分单槽版本化 PDF 角色与多文件追加附件角色、支持双盲脱敏文件名的 `SpooledTemporaryFile` 流式 ZIP 打包与含匿名专家评语的公共中文 PDF 评议报告生成能力
- `user-authentication`: 增加密码 72 字节上限校验、72 小时随机临时密码失效与补发机制、生产级 SMTP 验证码网关、邮箱落库加密与脱敏（`email_enc` + `email_hash`）以及基于 `token_version` 的全端会话即时强制吊销能力
- `rbac-and-org-scope`: 将首次登录守卫解耦为全角色通用的强制改密守卫（覆盖二级学院）与教务处/专家独立的档案初始化守卫

## Impact

- **允许修改的代码目录边界**：`backend/pyproject.toml`、`backend/alembic/versions/0002_foundation_amendment.py`、`backend/app/core/*`、`backend/app/models/*`、`backend/app/db/seed.py`、`backend/app/modules/{auth,notifications}/*`、`backend/app/main.py`、`backend/tests/*`、`frontend/src/{types,stores,api,components,router,views/auth}/*`、`.github/workflows/sdd-governance.yml`
- **跨轨道影响**：本变更合入并归档后，Wave 1 全部 4 条全栈业务线将获得完整的 21 表冻结基线、共享中文 PDF 报告生成器、统一审计状态流转函数与站内通知服务，**Wave 1 期间不再产生任何跨轨道 DDL 或公共依赖修改**。
