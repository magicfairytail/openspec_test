# Tasks

> **归属轨道**：`Foundation`（Wave 0-2，公共安全与身份底座）  
> **前置依赖**：`core-project-foundation` 已实施并合入 `main`  
> **执行拓扑**：`1. 安全原语与权限依赖`（串行前置）→ `2. 认证接口与种子数据` + `3. 前端认证与路由守卫`（可并行）→ `4. 安全与越权测试验收`（串行收口）

## 1. 密码安全、加密脱敏、验证码抽象与 RBAC 依赖（串行前置）

- [x] 1.1 `[Backend]` 在 `backend/app/core/security.py` 实现 bcrypt 密码哈希校验、密码强度分级函数（`low`/`medium`/`high`）、JWT Access/Refresh 令牌签发与 `pwd_sig` 校验、以及敏感字段（手机号、身份证号、银行卡号）Fernet 加密/HMAC 哈希/掩码脱敏工具
- [x] 1.2 `[Backend]` 在 `backend/app/core/verification.py` 实现 `VerificationProvider` 抽象、开发期 `ConsoleMockProvider`（含生产环境 Fail-Fast 检查）及基于 `verification_codes` 表的验证码生成、60 秒发送冷却与一次性核销服务
- [x] 1.3 `[Backend]` 在 `backend/app/core/deps.py` 冻结并实现 `CurrentUser`、`get_current_user`、`require_initialized_user`（拦截 `is_first_login = true` 返回 `40301`）、`require_roles`、`assert_school_scope` 与 `assert_college_scope`

## 2. 认证路由实现与五角色种子数据（依赖 1.1~1.3，可与 3 并行）

- [x] 2.1 `[Backend]` 在 `backend/app/modules/auth/schemas.py` 与 `service.py` 实现多标识登录（手机号/邮箱/昵称）、“账号或密码错误”统一响应、连续失败 5 次锁定 15 分钟、记住密码长效刷新令牌与退出登录逻辑
- [x] 2.2 `[Backend]` 在 `backend/app/modules/auth/router.py` 暴露 `/api/v1/auth/{login,refresh,logout,me,change-password,password/strength,forgot-password/send-code,forgot-password/reset}` 全部契约端点
- [x] 2.3 `[DB]` 编写幂等种子初始化脚本 `backend/app/db/seed.py`，初始化示例高校、2 个示例二级学院及覆盖全部 5 类角色的测试账号（含 1 个常规账号与 1 个 `is_first_login = true` 首次登录验证账号）

## 3. 前端登录、忘记密码与认证/角色/首次登录守卫（依赖 1.3 契约冻结，可与 2 并行）

- [x] 3.1 `[Frontend]` 在 `frontend/src/api/auth.ts` 与 `frontend/src/stores/auth.ts` 实现登录、记住密码持久化刷新令牌（严禁明文存密码）、`/auth/me` 上下文拉取与退出清理逻辑
- [x] 3.2 `[Frontend]` 实现 `frontend/src/views/auth/LoginView.vue`（对齐原原型图蓝白登录布局，含账号/密码输入、记住密码复选框、忘记密码入口与错误提示）与 `ForgotPasswordView.vue`（验证码倒计时 + 密码强度三格指示条）
- [x] 3.3 `[Frontend]` 在 `frontend/src/router/guard.ts` 接入认证检查、5 角色 `meta.roles` 拦截以及 `is_first_login = true` 强制跳转至对应引导占位页的路由守卫

## 4. 契约、权限与安全验收收口（串行，依赖 2、3 全部完成）

- [x] 4.1 `[Contract/Test]` 编写 `backend/tests/test_auth_rbac.py`：完整覆盖多标识登录、统一错误文案、5 次失败锁定、低强度密码拒绝、改密后旧 Token 立即失效、忘记密码验证码核销与防重放、敏感字段密文落库与脱敏返回
- [x] 4.2 `[Contract/Test]` 在 `backend/tests/test_auth_rbac.py` 补充 5 角色 RBAC 与三级组织数据范围越权测试（二级学院跨院 403、教务处跨校 403、评估院跨校放行、教务处与专家首次登录访问常规端点返回 40301）
- [x] 4.3 `[Contract/Test]` 执行后端 `pytest` 全部通过、前端 `vue-tsc --noEmit` 与 `vite build` 零错误通过，并执行 `openspec validate "auth-rbac-and-account-center" --strict` 校验通过后准备归档合入 `main`
