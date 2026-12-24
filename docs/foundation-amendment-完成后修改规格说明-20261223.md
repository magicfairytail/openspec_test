# foundation-amendment 完成后修改规格说明（Spec）

2026-12-23 初稿　｜　2026-12-24 状态更新　｜　基线 `main` `8c4f8c4`　｜　deploy branch `release/YYY-13-foundation-amendment`（`29304667`，已推送 GitHub，PR #9 已合入 `main` `c9d0b127`）

**口径说明**　本文件记录 `foundation-amendment` 初版完成（G2 汇合验证 PASS，`04fd88c`）之后，经 T2 覆盖率评估、G2 业务评审、G2.5 MySQL 8.0 实库 CI 与人类验收复核所完成的全部修改。冻结变更包 `openspec/changes/foundation-amendment/`（proposal / design / specs / tasks）在 apply 阶段不允许改动，故本文档作为最终实现规格的补充说明落档 `docs/`。未涉及条款仍以冻结变更包为准；归档合入 `main` 时，应将本文档中与冻结 `specs/*` 不一致处同步进正式 spec。

> **状态同步（2026-12-24）**：`release/YYY-13-foundation-amendment` @ `29304667` 已推送 GitHub（push CI run `51503765507` success），并经 PR #9（https://github.com/magicfairytail/openspec_test/pull/9）合入 `main` `c9d0b127`（main CI run `51506546939` success、PR CI run `51506516678` success）。评估院端 `release/YYY-34-evaluation-institute-portal` @ `7fbfed23` 亦经 PR #8（https://github.com/magicfairytail/openspec_test/pull/8）合入 `main` `747eb2ed`（main CI run `51504964903` success、PR CI run `51504947157` success）。**代码与测试已全部合入 `main`，不存在“未提交/未合入”状态；当前唯一未完成的流程项是 OpenSpec 变更包归档（`tasks.md` 4.3）。**

---

## 一、修改来源与提交索引

| 来源 Issue | 主题 | 分支 / 提交（最终合入 `release/YYY-13-foundation-amendment`） |
|---|---|---|
| YYY-25 | G2 业务评审（有条件通过，重要项 1–4） | 结论输入，无独立代码提交 |
| YYY-26 | T2 补充用例与覆盖率评估 | `agent/tester/yyy-24-t2`：`e8a2799` → 合并 `ff867a0` |
| YYY-28 | 后端后续修补：Reviewer 重要项 1–4、T2 规格缺口、建议 6–10 | `agent/backenddev/yyy-28-fixes`：`7c6bc01`、`e79d7bb` → 合并 `1202f9d` |
| YYY-29 | 前端后续修补：强制改密页修正与工作台/大屏访问打点 | `agent/frontenddev/yyy-29-fixes`：`13c2f9c`、`438227a` → 合并 `1bac2ce` |
| YYY-30 | G2.5：tasks 4.1 CI MySQL 8.0 作业与实测 | `agent/devops/yyy-30-g2.5`：`218fd3b`、`59c9506`、`6e070ac`、`38c6e07`、`2b97369` → 合并 `d726eb9`；tasks 4.1 勾选 `f6c25e0` → `bc9ec96` |
| YYY-31 / YYY-32 | 0002 迁移 MySQL 8.0 FK 索引顺序、预检前移与半成品 schema 重试 | `agent/backenddev/yyy-32-mysql-fix`：`3aeaec9` → 合并 `ae78e2b`（YYY-31 修复方向一致，合入版以 YYY-32 为准） |
| YYY-35 | 数据库安全修复：补 3 个外键、测试/CI 目标库保护、迁移失败漏检显式断言 | BackendDev `agent/backenddev/yyy-35-ky-fk`：`3f03bd3`、`73bfb52`；DevOps `agent/devops/yyy-35-ci-guard`：`e98c91e`、`f2b7c83`、`8bb851e` → 合并 `d693b46`、`2930466`；推送 `29304667` → PR #9 合入 `main` `c9d0b127` |

初版完成的合并链（供溯源）：`422ce3e`（合入 backend yyy-13）、`5176d50`（合入 frontend yyy-13）、`04fd88c`（清理基线污染文件 `description.md`、`docs/论文抽检全链路-字段级-架构评审-20261218.html`）。

**完成后修改涉及文件（`git diff --name-status 04fd88c..2930466`，25 个）**

```text
M  .github/workflows/sdd-governance.yml
M  backend/alembic/versions/0002_foundation_amendment.py
M  backend/app/core/audit.py
M  backend/app/core/notifier.py
A  backend/app/core/review_dispatch.py
M  backend/app/core/state_machine.py
M  backend/app/core/storage.py
M  backend/app/core/verification.py
M  backend/app/modules/auth/router.py
M  backend/app/modules/auth/service.py
M  backend/tests/conftest.py
A  backend/tests/db_safety.py
M  backend/tests/test_foundation.py
M  backend/tests/test_foundation_amendment.py
A  backend/tests/test_foundation_amendment_t2.py
A  backend/tests/test_foundation_amendment_yyy28.py
A  backend/tests/test_yyy35_db_safety.py
A  frontend/src/api/access.ts
M  frontend/src/components/LayoutShell.vue
A  frontend/src/utils/accessLog.ts
M  frontend/src/utils/http.ts
M  frontend/src/views/auth/ForceChangePasswordView.vue
M  openspec/changes/foundation-amendment/tasks.md
A  scripts/ci_mysql_check.py
A  scripts/test_ci_mysql_check.py
```

---

## 二、数据库迁移 `0002_foundation_amendment`（MySQL 8.0 兼容与数据安全）

### Requirement: 迁移数据预检前移至任何 DDL 之前，失败零残留且可重试

`0002_foundation_amendment` 的 `upgrade()` MUST 在第一条 DDL 执行前完成全部存量数据冲突预检，预检失败时中止迁移且不产生任何 DDL 残留；`downgrade()` MUST 在任何 DDL 前完成重复派发记录预检。

预检项：

1. 存量邮箱重复 / HMAC 碰撞：按 `str(legacy_email).strip()` 后 `hmac_index()`（内部再 `lower()`）口径校验，覆盖首尾空白与 MySQL `utf8mb4_unicode_ci` 大小写不敏感碰撞；
2. 存量 `expert_profiles.id_card_hash` 重复；
3. 存量 `school_feedbacks (thesis_id, round_no)` 重复；
4. `downgrade()`：存量 `review_assignments` 重复 `(thesis_id, expert_user_id, round_no)` 记录。

#### Scenario: 预检冲突中止后无半成品 schema，修正数据可直接重试
- **GIVEN** `0001_initial_schema` 库中存在重复邮箱（含大小写/空白碰撞）、重复身份证哈希、重复 `(thesis_id, round_no)` 反馈，或 0002 下存在重复派发记录
- **WHEN** 执行 `alembic upgrade head`（或对应 `downgrade 0001_initial_schema`）
- **THEN** 迁移抛 `RuntimeError` 中止；表集合、列（名/类型/可空）、索引、外键、`alembic_version`（保持 `0001_initial_schema` / 原版本）与存量数据均与执行前一致；修正重复数据后重新执行迁移成功，不再出现 `Duplicate column name 'city_code'` 等重试失败

### Requirement: `review_assignments` 约束调整在 MySQL 8.0 上对称可逆

`0002_foundation_amendment` 将 `uq_review_assign_thesis_expert_round` 唯一约束替换为普通索引 `ix_review_assignments_thesis_expert_round` 时，MUST 先创建替代普通索引、再删除唯一约束；`downgrade` 顺序对称：先重建唯一约束、再删除普通索引，保证 FK `review_assignments.thesis_id -> theses.id` 始终有以 `thesis_id` 为最左列的索引支撑，避免 MySQL 错误 1553（`Cannot drop index ... needed in a foreign key constraint`）。

#### Scenario: MySQL 8.0 迁移往返不触发 1553
- **GIVEN** 从 0001 升级到 head、再 downgrade 回 0001、再升级到 head
- **THEN** 全程成功；head 存在普通索引 `ix_review_assignments_thesis_expert_round` 且无旧唯一约束；0001 恢复唯一约束 `uq_review_assign_thesis_expert_round` 且无普通索引

### Requirement: 迁移后外键集合与 `Base.metadata` 完全一致（43 个）

`0002_foundation_amendment` MUST 补齐初版遗漏的三个可空外键，约束名与模型命名约定一致；`downgrade` 在同一批处理中先删外键约束再删列，与 `upgrade` 对称：

| 表.列 | 引用 | 约束名 |
|---|---|---|
| `rectification_records.closed_by` | `sys_users.id` | `fk_rectification_records_closed_by_sys_users` |
| `review_assignments.rubric_id` | `review_rubrics.id` | `fk_review_assignments_rubric_id_review_rubrics` |
| `review_records.thesis_file_id` | `thesis_files.id` | `fk_review_records_thesis_file_id_thesis_files` |

三列均为 0002 新增可空列，对 0001 存量数据无回填要求；默认行为为 `RESTRICT`。

回归测试 `backend/tests/test_yyy35_db_safety.py::test_migration_foreign_keys_match_models_sqlite_and_mysql` MUST 断言：迁移后 schema 的外键结构集合、数量（43）与约束名与 `Base.metadata` 完全一致；`downgrade 0001` 后 3 个外键及对应列全部消失；再次 `upgrade head` 恢复一致。SQLite 路径每次使用全新临时库执行真实 Alembic；设置 `TEST_DATABASE_URL` 时同一用例在 MySQL 8.0 测试库执行 `0001 -> head -> 0001 -> head` 并断言后恢复 schema。

#### Scenario: SQLite 与 MySQL 路径外键 43/43 一致
- **GIVEN** 空库执行 `0001 -> head`
- **THEN** `expected 43 actual 43 / missing [] / unexpected []`；downgrade/upgrade 往返后仍一致

### Requirement: 存量邮箱验证码目标哈希刷新

`0002_foundation_amendment` 的 `upgrade()` MUST 将存量 `verification_codes` 中 `channel='email'` 且 `target` 含 `@` 的明文目标刷新为与 `core/verification.py` 一致的 HMAC-SHA256 哈希（保留记录、不删除，避免升级瞬间使在途 5 分钟 TTL 验证码失效）；已是哈希的目标幂等跳过；`downgrade` 不还原明文邮箱目标（旧验证码将失效）。

### Requirement: MySQL 非事务性 DDL 失败恢复说明

迁移模块 docstring MUST 说明 MySQL 8.0 非事务性 DDL 的残余风险与恢复预案：预检覆盖范围、意外失败后的 `mysqldump` 备份、`SHOW CREATE TABLE` / `information_schema` 核对、按备份整库恢复或手工回退到 0001 基线后重试。

---

## 三、目标数据库 fail-closed 保护（测试配置与 CI 检查脚本）

### Requirement: pytest 测试库连接强制校验（`backend/tests/db_safety.py` + `conftest.py`）

pytest 的 MySQL 路径在执行任何 `Base.metadata.drop_all()` / `TRUNCATE` 之前 MUST 调用 `validate_test_database_url()` 校验 `TEST_DATABASE_URL`，校验失败抛 `UnsafeTestDatabaseError`，不得创建连接或执行任何删表操作；`_truncate_mysql_tables()` 在每次 `TRUNCATE` 前对 `engine.url` 再次校验作为第二道防线。

校验规则：

- 仅允许 MySQL 连接串后端；
- 主机仅允许 loopback：`127.0.0.1` / `localhost` / `::1`；
- 必须显式指定库名；库名以 `_test` 结尾，或列入 `TEST_DATABASE_NAME_ALLOWLIST` 且同时设置 `TEST_DATABASE_ALLOWLIST_CONFIRM=1`；
- 保留/业务库名永远拒绝（白名单亦不可绕过）：`mysql`、`information_schema`、`performance_schema`、`sys`、`thesis_spotcheck`、`thesis_spotcheck_ci`；
- 必须显式提供非空账号。

#### Scenario: 错误配置在 fixture 初始化前 fail-closed 退出
- **GIVEN** `TEST_DATABASE_URL` 指向业务库 `thesis_spotcheck` 或非 loopback 主机 `10.0.0.8`
- **WHEN** 启动 pytest
- **THEN** 在 fixture 初始化前报错退出；输出中无任何连接尝试（无 `Can't connect` / `Connection refused`），未执行任何 drop/truncate

### Requirement: CI 检查脚本与 Workflow 目标库保护（`scripts/ci_mysql_check.py`）

- MUST 移除 `MYSQL_ROOT_URL` / `MYSQL_APP_URL` 的默认 root/app 凭据回退；`MYSQL_ROOT_URL`、`MYSQL_APP_URL`、`MYSQL_TEST_DB` 缺失或为空时在入口直接返回非零（2），不建立任何数据库连接、不执行 Drop；
- 强制 MySQL 后端、loopback 主机白名单、显式非空用户名与密码；应用用户不得为 `root`，并校验标识符格式；
- 库名白名单：仅允许 `thesis_spotcheck_ci*` 前缀（基础库及 `_dup_email` / `_dup_idcard` 派生库）或 `*_test` 后缀；显式拒绝 `thesis_spotcheck`、`mysql`、`information_schema`、`performance_schema`、`sys`，拒绝含 `prod` / `production` / `staging` / `release` / `master` 片段的库名及非法字符 / 注入串；
- `_ensure_db(..., drop=...)` MUST 在任何 `DROP DATABASE` / `CREATE DATABASE` / `GRANT` 前重新校验库名、主机、凭据、应用用户；校验失败抛 `UnsafeDatabaseTargetError`，不调用 `create_engine`；
- 提供 `--check-test-database-url` 子命令，校验 `TEST_DATABASE_URL` 仅指向 loopback 上的 CI 测试库，不安全时返回非零。

### Requirement: 迁移失败 / 结构残留 / 重试改为显式断言（fail-closed）

- `_verify_duplicate_email`、`_verify_duplicate_id_card` MUST 在升级失败后断言「失败前后完整结构快照一致」（表集合、列名/类型/可空、索引、外键），并断言 `sys_users` 无 5 个新列残留、旧 `email` 列仍在、`alembic_version=0001`、数据无损；修正重复数据后重试 `upgrade head` MUST 返回 0，并断言 21 表、回填可解密、唯一索引存在、外键集合与模型一致；任一失败计入 `errors`，脚本以非零退出；
- 删除原「半成品 schema 分支」仅记录日志的观察逻辑；
- `_verify_main_round_trip` 在 head 升级后及往返再次 head 升级后 MUST 调用 `_verify_foreign_keys`，比对数据库实际外键集合与 `Base.metadata`（输出 missing / unexpected 并以非零失败）；重复数据重试成功后同样校验。

#### Scenario: 未设置环境变量或指向业务库时脚本拒绝执行
- **GIVEN** 未设置 `MYSQL_ROOT_URL` / `MYSQL_APP_URL` / `MYSQL_TEST_DB`，或目标库名为 `thesis_spotcheck`
- **WHEN** 运行 `python scripts/ci_mysql_check.py`
- **THEN** 输出 `[FAILED] target_guard: ...` 并返回码 2，不执行任何 Drop / DDL

---

## 四、CI MySQL 8.0 作业（tasks 4.1）

### Requirement: `mysql-8-tests` 在真实 MySQL 8.0 上验证迁移与全量后端测试

- Workflow 触发范围：`pull_request` / `push` 的 `branches` 包含 `main` 与 `release/**`，并支持 `workflow_dispatch`；
- 新增 `mysql-8-tests` 作业：services 使用 `mysql:8.0`，`MYSQL_DATABASE=thesis_spotcheck_ci`、`MYSQL_USER=thesis_app`，健康检查 `mysqladmin ping`；
  - 步骤 `Verify MySQL 8.0 migrations and schema (0001 -> head -> 0001 -> head)`：运行 `python ../scripts/ci_mysql_check.py`，执行真实 MySQL 往返、21 表 / 列 / 唯一索引 / 外键集合校验、重复邮箱与重复身份证哈希阻断后零残留与修正重试断言；
  - 步骤 `Run backend pytest suite on MySQL 8.0`（`if: always()`）：设置 `TEST_DATABASE_URL=mysql+pymysql://...@127.0.0.1:3306/thesis_spotcheck_test?charset=utf8mb4`，先执行 `python ../scripts/ci_mysql_check.py --check-test-database-url`，再执行 `pytest -v -o addopts=""`；
- `backend-tests` 作业新增 `pytest scripts/test_ci_mysql_check.py -v`；
- `backend/tests/conftest.py` 在设置 `TEST_DATABASE_URL`（mysql）时切换真实 MySQL（session 级建表 + 每用例 `TRUNCATE` 隔离）；未设置时仍走 SQLite，不影响既有作业；
- `openspec/changes/foundation-amendment/tasks.md` 中 4.1 勾选完成后置 `[x]`。

---

## 五、文件存储与双盲脱敏（fail-closed）

### Requirement: PDF 元数据剥离 fail-closed

`strip_pdf_metadata()` MUST 在无法解析或剥离结果不是合法 PDF 时抛出 `BadRequestError(code=40002)` 拒绝上传，不得保留原字节兜底；上传入口（`LocalFileStorage.save`）同步拒绝。

### Requirement: DOCX 全身份字段剥离

`strip_docx_metadata()` MUST 清除：
- `docProps/core.xml` 文档属性；
- `docProps/app.xml`（`Company` / `Manager` / `HyperlinkBase` / `Template`）；
- `docProps/custom.xml` 属性值；
- `word/comments*.xml` 的 `author` / `initials`；
- `word/people.xml` 的 `author` / `userId` 与显示名。

### Requirement: 双盲 ZIP 全条目二次脱敏

`build_thesis_zip_stream(..., blind_mode=True)` MUST 对包内全部 PDF / `.docx` 条目统一二次剥离元数据（不再仅 `main_thesis`）；PDF 不可解析同样拒绝；同时保留冻结契约：剔除 `plagiarism_report`，全部条目名匿名化、不含学校/学院/学生/导师信息。

#### Scenario: 双盲 ZIP 内补充附件同样无身份元数据
- **GIVEN** 论文含主文档 PDF 与 `.docx` 补充附件
- **WHEN** 普通专家（`blind_mode=True`）下载打包 ZIP
- **THEN** 每个 PDF 与 `.docx` 条目均已剥离元数据，PDF 不可解析时整包下载被拒绝（不降级放行）

### Requirement: `.zip` 上传敏感词扫描不可跳过

`.zip` 附件上传 MUST 提供非空 `sensitive_keywords`；缺省或空列表直接 `40002` 拒绝；`LocalFileStorage.save()` 同样拒绝；提供 `build_thesis_sensitive_keywords(thesis, school_name, college_name)` 组装默认集合（学号 / 姓名 / 校名 / 学院 / 导师）。

---

## 六、评审派发、状态流转、通知与访问日志

### Requirement: 同轮有效派发防重（`backend/app/core/review_dispatch.py`）

在取消 `review_assignments` 唯一约束后，`create_review_assignment()` MUST 在事务内：
1. 对 `theses` 目标行加 `SELECT ... FOR UPDATE` 行锁；
2. 锁定读取同 `(thesis_id, expert_user_id, round_no)` 且 `status != 'cancelled'` 的记录；存在则抛 `ConflictError(code=40901)`；
3. 历史 `cancelled` 记录不阻塞同轮重新派发；
4. `flush()`（可选 `commit`）后返回新建派发记录。

#### Scenario: 重复有效派发被拒绝，取消后允许重派
- **GIVEN** 同轮同专家已存在 `pending` 派发记录，或仅存在 `cancelled` 记录
- **WHEN** 调用 `create_review_assignment()`
- **THEN** 前者抛 `40901`；后者成功创建新派发记录

### Requirement: 系统自动流转角色（`system`）

- `state_machine.py` 新增 `SYSTEM_ACTOR_ROLE = "system"`；`REVIEWING -> REVIEWED_PENDING` 允许 `system`（同时保留 `expert` / `expert_leader`）；
- `can_transition_thesis` / `assert_thesis_transition` 接受 `UserRole | str | None`，不再强制转换 `UserRole`；未知角色统一抛 `40300`（不抛 `ValueError`）；
- `audit.transition_thesis_status` 在 `actor=None` 或 `{"role": "system"}` 时审计 `actor_role='system'`。

### Requirement: 多组长通知路由

`core/notifier.py` MUST 提供公共路由函数：`list_active_expert_leaders`、`resolve_round_dispatch_leaders`、`resolve_leader_notification_recipients`、`notify_expert_leaders`。路由规则：

| 场景键 | 通知对象 |
|---|---|
| `new_batch`、`recheck_approved` | 全体启用状态的组长 |
| `in_transit_cancel`、`all_submitted` | 当轮非 `cancelled` 派发组长；无启用状态的当轮派发组长时兜底全体启用组长 |

`cancelled` 派发记录不计入当轮派发组长。

### Requirement: 登录成功写入独立访问日志

`authenticate_user()` 登录成功 MUST 调用 `record_access_log()` 写入 `access_logs`（`event_type='login'`、`ip_hash` 脱敏、router 传入客户端 IP）；登录失败不写；不得写入或污染 `audit_logs`；`/api/v1/access/ping` 事件类型仍限定 `workspace_open | dashboard_open`。

### Requirement: 逾期催办渠道收窄、验证码与忘记密码边界

- `scan_overdue_failed_theses()` 通知渠道收窄为 `("in_app", "email")`；
- 生产环境 `verification_provider=mock` 改为抛 `ServiceUnavailableError(50300)`；
- `issue_verification_code` 校验顺序：先通道/目标校验，再检查短信网关可用性，最后构造 provider；所有短信渠道不可用场景统一返回 `50300`；
- `reset_forgot_password` 在核销验证码前校验 `user.status == 1`；禁用账号抛 `40300`，不改密码、不消耗验证码。

---

## 七、前端：强制改密修正与访问打点

### Requirement: 强制改密页异常处理与密码规则对齐

- `ForceChangePasswordView.vue` 的 `handleSubmit` MUST 捕获改密请求异常（错误提示由 `http` 拦截器统一处理，页面吞掉 rejection 避免未处理 Promise rejection），`finally` 恢复 `submitting`；
- 移除前端额外「新密码不能与初始临时密码相同」校验，与后端冻结规则对齐：两次一致、`8–64` 字符且 UTF-8 `<= 72` 字节、强度达 `medium` 及以上；
- 样式继续复用 `var(--sc-*)` 与 `PageHeader`，不硬编码色值。

### Requirement: 工作台 / 大屏访问日志打点

- 新增 `frontend/src/api/access.ts`：`accessApi.ping({ event_type, path })` → `POST /api/v1/access/ping`，配置 `silentError: true`；
- 新增 `frontend/src/utils/accessLog.ts`：
  - path 规范化：去除 query / hash，截断至 255 字符；
  - `reportWorkspaceOpen(path, sessionKey)`：按「会话 access token + 路径」在内存 Set 中去重；上报失败时回滚去重标记，允许后续访问重试；
  - `reportDashboardOpen(path)`：上报 `dashboard_open`；
- `LayoutShell.vue`：
  - 挂载（登录后进入主工作台）时上报一次 `workspace_open`；若落地路由本身为评估院大屏，同时上报 `dashboard_open`；
  - 大屏识别：`RouteRecordName === 'InstituteDashboard'` 或路径 `/institute/dashboard`（含子路径）；仅「非大屏 → 大屏」切换时上报 `dashboard_open`，同一大屏内 query 变化/普通切换不重复上报；离开后再次进入视为新打开；
  - 工作台内子路由切换不重新挂载 `LayoutShell`，不重复上报 `workspace_open`；重新登录 token 变化后重新记录；
- `utils/http.ts` 请求配置新增可选 `silentError`：仅抑制非 401 的全局错误弹窗；401 仍走既有 warning + `unauthorizedHandler` 鉴权流程；访问日志上报失败静默降级、不阻塞界面。

---

## 八、测试与验证证据

### 测试用例演进

| 阶段 | 后端 pytest（SQLite） | 新增测试文件 / 用例 |
|---|---|---|
| 初版 G2（`04fd88c`） | 27 passed | `test_foundation_amendment.py` 14 例 |
| T2（YYY-26，`ff867a0`） | 43 passed | `test_foundation_amendment_t2.py` 16 例；后端行覆盖 89% → 94% |
| YYY-28（`1202f9d`） | 54 passed | `test_foundation_amendment_yyy28.py` 11 例 |
| YYY-31 / YYY-32（`ae78e2b`） | 58–59 passed | 0002 预检/重试/索引顺序回归用例 |
| YYY-35（`2930466`） | **73 passed**（+1 warning） | `test_yyy35_db_safety.py` 15 例 |
| 合入 `main` 后（`c9d0b127`，含评估院端 YYY-34） | **94 passed** | 评估院端 `test_institute.py` 21 例随 PR #8 合入 main |

- CI 守卫与 SDD 守卫测试：`scripts/test_ci_mysql_check.py`（34 例）+ `scripts/test_sdd_guard.py` → **37 passed**；`ruff check app alembic tests scripts --select F,E9` → `All checks passed!`；
- 前端：`npm ci && npm run build`（`vue-tsc --noEmit && vite build`）退出码 0（1719 modules）；
- 规格：`openspec validate "foundation-amendment" --strict` → `Change 'foundation-amendment' is valid`；
- 迁移与外键：SQLite `alembic upgrade head -> downgrade 0001 -> upgrade head` 往返通过，`model 43 db 43 / missing [] / unexpected []`；
- 目标库保护：未设环境变量 / 业务库 `thesis_spotcheck` / 非回环主机 / 白名单未确认等场景均返回拒绝（rc=2 / 子进程测试在 fixture 前退出，无连接尝试）；合法 CI 目标 `thesis_spotcheck_ci`、`thesis_spotcheck_test` 放行；
- 真实 MySQL 8.0 CI（G2.5）：GitHub Actions run `51029814459`（push `ae78e2b`，conclusion success）中 `mysql-8-tests` 作业通过：MySQL 8.0.46 / utf8mb4 / utf8mb4_unicode_ci、21 表、列/唯一索引/约束调整、`0001 -> 0002 -> 0001 -> 0002` 往返、重复数据中止后零残留与修正重试、后端 pytest **58 passed**；`bc9ec96` 仅勾选 tasks 4.1，触发 run `51031476773`；
- **最终 HEAD 实库复核（2026-12-24 更新）**：`release/YYY-13-foundation-amendment` @ `29304667` 已推送 GitHub，push CI run `51503765507` 全部作业 success（含 MySQL 8.0 迁移与全量测试，覆盖 43 个外键、目标库保护脚本、失败/重试断言与 `--check-test-database-url` 守卫）；PR #9 CI run `51506516678` success；合入 `main` `c9d0b127` 后 main CI run `51506546939` success。`main` 已核对 `0002_foundation_amendment.py` 含 3 个 `create_foreign_key`，且 `backend/tests/db_safety.py`、`backend/tests/test_yyy35_db_safety.py`、`scripts/test_ci_mysql_check.py` 均已入库；
- **评估院端合入（2026-12-24 更新）**：PR #8（`release/YYY-34-evaluation-institute-portal` → `main`）已 merged，merge commit `747eb2ed`；main CI run `51504964903` success、PR CI run `51504947157` success；main 已确认评估院端后端/前端/测试与 `docs/评估院端修改规格说明-YYY-34-20261223.md` 存在；T3 本地 API 71/71、UI 47/47。

### tasks.md 状态（2026-12-24 更新）

`1.1–1.3`、`2.1–2.4`、`3.1–3.3`、`4.1`、`4.2` 已勾选 `[x]`；`4.3`（归档合入 `main`）仍为 `[ ]`。**说明**：代码与测试已全部合入 `main`；`4.3` 剩余的是 OpenSpec 归档动作（`openspec/specs/` 目前仍只有 5 个基线 spec，`openspec/changes/foundation-amendment` 与 `openspec/changes/evaluation-institute-portal` 尚在 `changes/` 下，未合并进主规格），不是代码未提交或未合入。

---

## 九、遗留事项与后续约束

1. **已完成（2026-12-24 更新）：推送与 MySQL 8.0 实库复核**：`release/YYY-13-foundation-amendment` @ `29304667` 已推送 GitHub，push CI run `51503765507` 全绿；PR #9 已合入 `main` `c9d0b127`，PR CI run `51506516678` 与 main CI run `51506546939` 均 success。实库已覆盖 43 个外键与模型一致、目标库守卫拒绝逻辑、重复数据中止后零残留与修正重试、`--check-test-database-url` 守卫。本项已闭环，不再作为遗留事项。
2. **待收口：OpenSpec 归档（tasks 4.3）**：当前 `openspec/specs/` 仍只有 5 个基线 spec；`openspec/changes/foundation-amendment` 与 `openspec/changes/evaluation-institute-portal` 仍在 `changes/` 下，未归档合并入主规格；`foundation-amendment/tasks.md` 的 `4.3` 仍为 `[ ]`。需在归档 PR 中将本文档与冻结 `openspec/changes/foundation-amendment/specs/*` 的差异同步至 `openspec/specs/` 正式规格，再归档两个变更包。**这是当前唯一未完成的流程项，与代码是否提交/合入无关。**
3. **评审非阻断建议（记录）**：
   - 对齐 `backend/tests/db_safety.py` 与 `scripts/ci_mysql_check.py` 的库名黑名单规则（如共享 `prod/production/staging/release/master` 片段规则），并在 `CI=true` 时禁用 `TEST_DATABASE_NAME_ALLOWLIST` + `TEST_DATABASE_NAME_ALLOWLIST_CONFIRM` 白名单通道；
   - 若存在已迁移到 0002 的持久共享环境，本次是在原修订 0002 内补外键（未新增 0003），需 `downgrade 0001` 后重新 `upgrade head` 或手工补 3 个外键；
   - `downgrade` 会丢弃 0002 新增列数据（`rubric_id` / `thesis_file_id` / `closed_by`），属运维注意事项。
4. **测试环境限制**：T3（YYY-33）因缺少部署环境 / 登录凭据仍为 BLOCKED；前端无单测框架，交互走查由 Tester 承担；YAML 解析与 CI 路径变更以后续 GitHub Actions 实际运行为准。
5. **业务口径待人类确认**：评估院端 6 项待确认口径（作废范围与 `reverted_count`、大屏合格/等级口径、今日 PV/UV 时区、复审批准是否清空上轮快照、`city_code` 冲突、`9/8/7/5` 与 `D=0` 术语统一）详见《评估院端修改规格说明-YYY-34-20261223.md》第八章 OP-；不阻断当前代码合入与验收，建议归档前定口径。

## 十、修订记录

| 版本 | 日期 | 修订内容 | 编写 |
|---|---|---|---|
| v1.0 | 2026-12-23 | 初稿：记录 `foundation-amendment` 完成后全部修改与验证证据。 | ProductManager |
| v1.1 | 2026-12-24 | 按 GitHub 实际状态更新：`release/YYY-13-foundation-amendment` @ `29304667` 已推送并通过 PR #9 合入 `main` `c9d0b127`；评估院端经 PR #8 合入 `main` `747eb2ed`；更新 CI/测试证据（main 全量 94 passed）；将“未推送/未合入”表述替换为已闭环，遗留事项仅保留 OpenSpec 归档（tasks 4.3）。 | ProductManager |
