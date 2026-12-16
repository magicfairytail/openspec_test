# Design

## Context

See `proposal.md` - Why. 本变更建立在 Wave 0-1（`core-project-foundation`）之上，复用其基线表 `sys_users`、`schools`、`colleges`、`expert_profiles`、`verification_codes`、统一响应信封与前端 `LayoutShell`，为 Wave 1 的 4 条全栈并行线提供统一的认证、RBAC 角色鉴权、三级组织数据范围守卫与首次登录强制引导基座。

## Goals / Non-Goals

**Goals:**
- 冻结认证与会话接口契约（`/api/v1/auth/*`），支撑 5 类角色统一登录、记住密码安全续期、忘记密码验证码重置、密码强度检测与改密重登
- 冻结跨轨道复用的后端安全与权限依赖签名（`CurrentUser`、`require_roles`、`require_initialized_user`、`assert_school_scope`、`assert_college_scope`）
- 实现可插拔验证码通知抽象 `VerificationProvider`（开发期 `ConsoleMockProvider` 输出日志/固定测试码，生产期可替换为 SMS/SMTP）
- 落地前端 `LoginView`、`ForgotPasswordView`、`authStore` 及路由守卫（认证 + 角色 + 首次登录强引导）
- 提供覆盖 5 类角色与示例学校/二级学院的幂等种子数据初始化脚本，供四条轨道本地联调

**Non-Goals:**
- 不新增 Alembic 迁移脚本（完全复用 `0001_initial_schema`）
- 不实现管理员/教务处账号管理 CRUD 界面及专家首次档案填写表单（由 Wave 1 对应轨道调用本层鉴权与加密工具实现）
- 不引入 Redis 作为强制依赖（登录失败锁定与验证码均基于 MySQL `sys_users` 与 `verification_codes` 表，降低本地多人启动门槛；后续需要可平滑外置缓存）

## Decisions

### 1. REST API 契约（`/api/v1/auth/*`）

| Method | Path | 权限标注 | Request Schema | Response `data` Schema | 错误码 |
|---|---|---|---|---|---|
| `POST` | `/api/v1/auth/login` | 公开 | `{ "account": str, "password": str, "remember_me": bool = false }` | `{ "access_token": str, "refresh_token": str, "token_type": "bearer", "expires_in": int, "user": UserContext }` | `40100`（账号或密码错误）、`40300`（账号禁用/锁定） |
| `POST` | `/api/v1/auth/refresh` | 持有效 `refresh_token` | `{ "refresh_token": str }` | `{ "access_token": str, "expires_in": int }` | `40100`（刷新令牌无效/过期） |
| `POST` | `/api/v1/auth/logout` | 已登录任意角色 | `{}` | `{ "logged_out": true }` | `40100` |
| `GET` | `/api/v1/auth/me` | 已登录任意角色（不受首次登录拦截） | 无 | `UserContext`: `{ "id", "username", "real_name", "role", "school_id", "school_name", "college_id", "college_name", "phone_masked", "email", "is_first_login", "onboarding_required_type" }` | `40100` |
| `POST` | `/api/v1/auth/change-password` | 已登录任意角色（不受首次登录拦截） | `{ "old_password": str, "new_password": str, "confirm_password": str }` | `{ "relogin_required": true }` | `40000`（原密码错/两次不一致）、`42200`（密码强度为 low） |
| `POST` | `/api/v1/auth/password/strength` | 公开或已登录 | `{ "password": str }` | `{ "level": "low" \| "medium" \| "high", "passed": bool, "hints": list[str] }` | `42200` |
| `POST` | `/api/v1/auth/forgot-password/send-code` | 公开 | `{ "channel": "sms" \| "email", "target": str }` | `{ "sent": true, "ttl_seconds": 300 }` | `40000`（冷却期内重复发送） |
| `POST` | `/api/v1/auth/forgot-password/reset` | 公开 | `{ "channel": "sms" \| "email", "target": str, "code": str, "new_password": str, "confirm_password": str }` | `{ "reset": true }` | `40000`（验证码错误/过期）、`42200`（弱密码） |

> `onboarding_required_type` 枚举值：`null`（无需引导）、`"school_profile"`（教务处首次完善学校信息）、`"expert_profile_and_password"`（专家/组长首次完善档案并改密）。

### 2. JWT、Token 失效与“记住密码”安全策略
- **决策**：采用双令牌模式（短效 `access_token` 默认 2 小时 + 刷新令牌 `refresh_token`：未勾选“记住密码”时 8 小时，勾选“记住密码”时 7 天），并在 `sys_users` 表通过校验密码修改时间 / Token 签发时间 `iat` 实现改密后旧 Token 立即失效（`iat < password_changed_at` 或通过 `token_version` 校验，注：如无独立列可比较 `updated_at` 或使用 `sys_users` 密码哈希前 8 位摘要作为 JWT `pwd_sig` Claim！）。
- **关键巧思（零新增列实现改密全端失效）**：将 `sha256(password_hash)[:12]` 写入 JWT Claim `pwd_sig`；鉴权依赖核验 `token.pwd_sig == current_user_pwd_sig`，一旦用户修改或重置密码，`password_hash` 变化，所有旧 `access_token` 和 `refresh_token` 瞬间失效，无需新增数据库表或 Redis 黑名单！
- **记住密码安全**：前端绝对不在 `localStorage` 中保存明文密码；勾选“记住密码”时将 `refresh_token` 存于持久化存储（未勾选存 `sessionStorage`），打开页面时静默换取新 `access_token`。

### 3. 认证、首次登录拦截与三级组织隔离流程（ASCII 状态流）

```text
[Client Request]
       |
       v
+-------------------------------+     无效/过期/pwd_sig失配
| 1. JWT 解析与用户状态校验     | ---------------------------> 401 (40100)
|    (status == active)         |
+---------------+---------------+
                | 通过
                v
+-------------------------------+     is_first_login == true
| 2. 首次登录守卫               |     且请求非白名单(me/logout/首次初始化)
|    (require_initialized_user) | ---------------------------> 403 (40301)
+---------------+---------------+
                | 通过
                v
+-------------------------------+     user.role not in allowed_roles
| 3. 五角色 RBAC 守卫           | ---------------------------> 403 (40300)
|    (require_roles(...))       |
+---------------+---------------+
                | 通过
                v
+-------------------------------+     越权访问他校或他院资源
| 4. 三级组织数据范围守卫       | ---------------------------> 403 (40300)
|    province -> school ->      |
|    college / expert_assigned  |
+---------------+---------------+
                | 通过
                v
      [执行各轨道业务逻辑]
```

### 4. 跨轨道复用依赖契约（冻结于 `backend/app/core/deps.py`）

Wave 1 四条全栈轨道直接通过 FastAPI `Depends(...)` 复用以下签名：
- `get_current_user(...) -> CurrentUser`（仅校验登录与有效 Token，用于 `/auth/me`、退出及首次初始化接口）
- `require_initialized_user(...) -> CurrentUser`（额外强制校验 `is_first_login == False`，否则抛 `40301`）
- `require_roles(*roles: UserRole, allow_first_login: bool = False) -> Callable[..., CurrentUser]`
- `assert_school_scope(user: CurrentUser, target_school_id: int) -> None`（`institute_admin` 放行；`academic_affairs`/`college` 必须满足 `user.school_id == target_school_id`，否则抛 `40300`）
- `assert_college_scope(user: CurrentUser, target_school_id: int, target_college_id: int) -> None`（`institute_admin` 放行；`academic_affairs` 校验同校；`college` 必须同时满足 `school_id` 与 `college_id` 匹配，否则抛 `40300`）

### 5. 密码强度分级与敏感数据加密脱敏规则
- **密码强度算法**（`backend/app/core/security.py` 与前端同步）：
  - 字符类别：小写字母、大写字母、数字、特殊符号（共 4 类）
  - `low`（不通过）：长度 `< 8` 或仅包含 `<= 1` 类字符
  - `medium`（通过）：长度 `>= 8` 且包含 `2` 类字符
  - `high`（通过）：长度 `>= 10` 且包含 `>= 3` 类字符（或长度 `>= 8` 且包含全部 4 类）
- **敏感字段加密与脱敏**：
  - 使用配置项 `DATA_ENCRYPTION_KEY`（Fernet / AES-128-CBC + HMAC-SHA256）对 `phone_enc`、`bank_card_enc`、`id_card_enc` 加密落库；同时对手机号与身份证号写入带服务端 Pepper 的 HMAC-SHA256 哈希列（`phone_hash`、`id_card_hash`）以支持精确登录查找与唯一约束。
  - 脱敏工具：`mask_phone`（保留前 3 后 4）、`mask_id_card`（保留前 4 后 4）、`mask_bank_card`（保留前 4 后 4）。

### 6. MySQL 与 Alembic 迁移说明
- **是否新增 Alembic 迁移**：**否**。完全复用 `core-project-foundation` 建立的 `sys_users`、`schools`、`colleges`、`expert_profiles`、`verification_codes`、`audit_logs` 表。
- **开发种子数据**（`backend/app/db/seed.py`）：幂等初始化 1 所示例高校（四川示例大学）、2 个示例二级学院（计算机学院、电子信息学院）及 5 个对应角色的测试账号（`admin`、`jwc_scu`、`cs_scu`、`leader_01`、`expert_01`），便于 Wave 1 四条轨道随时测试。

## Risks / Trade-offs

- **[Risk] 使用 `pwd_sig` 实现无状态改密失效，但单次主动退出登录若不建黑名单，旧 Access Token 在剩余 TTL 内仍有效** → **Mitigation**：Access Token 有效期控制在 2 小时以内，退出登录立即清理前端全部令牌；Wave 2 若有等保强制即刻吊销需求，可在 `deps.py` 无痛接入 Redis Token 黑名单而不影响接口契约。
- **[Risk] 开发环境模拟短信/邮件验证码误入生产环境** → **Mitigation**：`VERIFICATION_PROVIDER=mock` 仅在 `APP_ENV=development/test` 下允许启动；当 `APP_ENV=production` 且未配置真实 SMS/SMTP 凭据时服务启动直接失败（Fail-Fast）。
- **[Risk] 前端与后端密码强度提示口径不一致** → **Mitigation**：提供 `/api/v1/auth/password/strength` 权威接口，同时前端本地复用同套规则做实时无延迟红/黄/绿三格强度条展示，提交时以后端校验为准。

## Migration Plan

1. 确认 `core-project-foundation` 已合并至 `main` 且 `alembic upgrade head` 已执行。
2. 部署本变更代码后，在开发/测试环境执行 `python -m app.db.seed` 幂等写入 5 类角色初始账号。
3. 回滚策略：无数据库 DDL 变更，直接回滚应用代码即可安全恢复。
