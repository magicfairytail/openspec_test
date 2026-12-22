# Tasks

> **归属轨道**：`Foundation`（Wave 0.5，公共底座闭环增补）  
> **前置依赖**：`core-project-foundation`、`auth-rbac-and-account-center`（均已归档）  
> **执行拓扑**：`1. 模型与 0002 迁移` → `2. 核心服务(状态审计/安全/存储/PDF/通知)` + `3. 前端强制改密与消息铃铛`（可并行）→ `4. CI MySQL 8.0 与全量回归验收`

## 1. 21 表数据模型升级与 Alembic 0002 增量迁移

- [x] 1.1 `[Backend]` 在 `backend/pyproject.toml` 增加 `reportlab>=4.2.0,<5.0.0` 与 `pypdf>=5.0.0,<6.0.0` 依赖，并在 `backend/app/core/enums.py` 扩展 14 态 `ThesisStatus`、四川省 21 市州字典、标准学科门类字典与基于 `pass_score` / 标准 JSON 对象 `grade_thresholds_json` 的 `evaluate_rubric_grade()` 动态等级判定及 Schema 校验函数
- [x] 1.2 `[DB]` 更新 `backend/app/models/` 既有模型列（含 `sys_users.email_enc VARCHAR(512)`、`expert_profiles.id_card_hash` 唯一约束、`theses.blind_confirmed`/`submission_version`/`last_submitted_main_file_id`/`last_submitted_plagiarism_file_id`/`current_round_target_experts`、`review_rubrics.pass_score`/`grade_thresholds_json`、`sampling_batches.graduation_year`/`closed_*`、`school_feedbacks UK(thesis_id, round_no)`、`rectification_records.submit_version`）并新增 `SamplingBatchItem`、`Notification`、`AccessLog` 三张模型
- [x] 1.3 `[DB]` 编写可逆迁移脚本 `backend/alembic/versions/0002_foundation_amendment.py`（内置存量 `email` 无损加密回填与 `is_first_login -> must_change_password` 同步；`downgrade` 遇到 `>128B` 邮箱主动阻断防截断），并更新 `backend/app/db/seed.py`

## 2. 安全升级、统一状态审计、多版本存储、共享中文 PDF 与通知底座

- [x] 2.1 `[Backend]` 更新 `backend/app/core/security.py`、`verification.py`、`deps.py` 与 `modules/auth/`：加入密码 72 字节上限、10 位强随机 72h 临时密码、全模型邮箱长度放宽至 `254` 字符、验证码目标对手机与邮箱统一 HMAC 哈希存储（消除明文邮箱）、`email_enc`/`email_hash`/`mask_email`、JWT `token_version` 校验以及解耦 `must_change_password` 与 `profile_completed` 守卫
- [x] 2.2 `[Backend]` 更新 `backend/app/core/state_machine.py` 并新建 `backend/app/core/audit.py` 实现 14 态流转表与强制同事务写 `audit_logs` 的 `transition_thesis_status()` 服务；在 `enums.py` 实现严格 `max_score >= A > B > C == pass_score > D == 0` 校验与先 `ROUND_HALF_UP` 舍入再判定的 `evaluate_rubric_grade()`
- [x] 2.3 `[Backend]` 更新 `backend/app/core/storage.py` 实现单槽独立版本化与多文件追加角色隔离校验、`main_thesis` PDF 与 `.docx` 附件文档属性剥离、`.zip` 附件条目敏感词扫描以及支持 `blind_mode`（剔除查重报告 + 匿名文件名）的 `SpooledTemporaryFile` 流式 ZIP 打包；新建 `backend/app/core/pdf_report.py` 实现共享中文 PDF 评议报告生成器
- [x] 2.4 `[Backend]` 新建 `backend/app/core/notifier.py`（含 `SmtpEmailProvider`、`HttpSmsProvider`——仅普通通知降级、手机绑定验证码严禁降级、`ConsoleMockProvider` 与按 `elapsed_business_days > 15` 第 16 工作日起触发且按锚点去重的 `scan_overdue_failed_theses()`）与 `backend/app/modules/notifications/`，同步在 `main.py` 挂载 `/api/v1/notifications/*` 与 `/api/v1/access/ping`

## 3. 前端首次强制改密闭环与顶部未读消息铃铛

- [x] 3.1 `[Frontend]` 同步更新 `frontend/src/types/enums.ts`、`StatusTag.vue`（补齐 `NOT_SAMPLED` 与 `RECTIFIED_CLOSED` 14 态徽章）、`api/auth.ts` 与 `stores/auth.ts`
- [x] 3.2 `[Frontend]` 新增通用首次强制改密页 `frontend/src/views/auth/ForceChangePasswordView.vue` 并更新 `router/guard.ts`（当 `onboarding_required_type === 'change_password'` 时覆盖二级学院等全部角色强制先改密重登）
- [x] 3.3 `[Frontend]` 新增 `frontend/src/api/notifications.ts` 与顶部消息铃铛组件 `frontend/src/components/NotificationBell.vue` 并集成至 `LayoutShell.vue`（支持未读角标、通知抽屉与一键已读）

## 4. CI MySQL 8.0 服务容器与契约验收收口

- [ ] 4.1 `[Contract/Test]` 更新 `.github/workflows/sdd-governance.yml` 增加 `mysql:8.0` 服务容器作业，在 CI 中实测真实 MySQL `alembic upgrade head` 与后端测试套件
- [x] 4.2 `[Contract/Test]` 编写 `backend/tests/test_foundation_amendment.py` 完整覆盖：含存量数据的 `0001 -> 0002 -> 0001` 无损迁移回填与 `>128B` 邮箱阻止有损降级、14 态流转与强制 `audit_logs`、动态模板 `C == pass_score` 与 `D == 0` 强校验及 `59.995 -> 60.00` 先舍入再判定、72 字节密码拦截、72h 临时密码过期拒登、254 字节邮箱经登录/发码/重置全模型放行入 `VARCHAR(512)` 与 `verification_codes.target` 哈希无明文、`id_card_hash` 唯一约束冲突、`token_version` 强制下线、单槽整改稿不失效原主文档、PDF/`.docx` 元数据剥离与 `.zip` 敏感词拦截、双盲 ZIP 剔除查重报告、共享中文 `%PDF-`、手机换绑短信不可用拒绑与普通通知降级、第 15 日不催办/第 16 日催办/驳回重算及站内消息个人隔离核销
- [ ] 4.3 `[Contract/Test]` 执行后端 `pytest -v` 全部通过、前端 `npm run build` 零错误通过，并执行 `openspec validate "foundation-amendment" --strict` 校验通过后归档合入 `main`
