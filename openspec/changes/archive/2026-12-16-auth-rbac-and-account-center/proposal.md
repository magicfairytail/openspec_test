# Proposal

## Why

在 Wave 1 的评估院、学校教务处、学校二级学院、专家评审四条全栈业务线并行启动前，必须先落地统一的身份认证、JWT 会话管理、五角色 RBAC 权限校验、三级组织数据范围隔离中间件以及首次登录强制初始化守卫，并提供覆盖全部 5 类角色的初始化测试账号与登录页面，确保四条业务线具备开箱即用的安全基座与一致的越权拒绝行为。

- **归属开发轨道**：`Foundation`（Wave 0-2，公共安全与身份底座）
- **涉及角色页面**：公共登录页（`LoginView`）、忘记密码重置页（`ForgotPasswordView`），以及面向 5 类角色（`institute_admin`、`academic_affairs`、`college`、`expert_leader`、`expert`）的统一鉴权、路由守卫与首次登录拦截机制
- **前置依赖 Change**：`core-project-foundation`（依赖基线表 `sys_users`、`schools`、`colleges`、`expert_profiles`、`verification_codes`、统一响应信封与前端 `LayoutShell`）

## What Changes

- **In Scope**：
  - 统一账号登录（支持手机号、邮箱或昵称 + 密码）、错误统一提示“账号或密码错误”、支持“记住密码”（受控安全凭证续期）与连续登录失败保护
  - 忘记密码重置流程（基于验证码发送与核验，开发期内置可切换的模拟 SMS/Email Provider，生产期预留网关扩展口）
  - 统一密码安全策略：bcrypt 哈希存储、密码强度分级（低/中/高）校验，拒绝“低”强度密码设置，敏感字段（身份证号、银行卡号、手机号）对称加密与脱敏工具函数
  - JWT Bearer 认证与退出登录接口（含当前用户上下文 `/api/v1/auth/me`，返回角色、组织层级 `school_id`/`college_id` 与首次登录状态标记）
  - 后端可复用 RBAC 与三级组织数据隔离依赖（`require_roles`、`require_initialized_profile`、`assert_school_scope`、`assert_college_scope`），供 Wave 1 四条轨道直接注入使用
  - 前端登录页、忘记密码页、Pinia `authStore` 与 Vue Router 认证/角色/首次登录拦截守卫
  - 提供开发联调用 5 类角色种子账号初始化脚本（含评估院管理员、示例高校教务处、示例二级学院、专家组组长、普通评审专家）
- **Out of Scope**：
  - 评估院管理员端“账号中心”批量增删改查管理界面（归属 Wave 1 `evaluation-institute-portal`）
  - 学校教务处端“学校信息维护”与“二级学院账号管理”页面（归属 Wave 1 `academic-affairs-management`）
  - 专家首次登录信息完善弹窗与个人中心手机号/邮箱换绑页面（归属 Wave 1 `expert-review-and-feedback`）

## Capabilities

### New Capabilities
- `user-authentication`: 多标识账号密码登录（手机号/邮箱/昵称）、记住密码与会话管理、密码强度分级校验、验证码找回密码重置及敏感信息加密脱敏基础能力
- `rbac-and-org-scope`: 五角色 RBAC 访问控制、省/校/院三级组织数据范围隔离校验以及教务处/专家首次登录强制初始化守卫

### Modified Capabilities
<!-- 基于 Wave 0-1 新增独立认证与权限能力域，不修改既有 Spec -->

## Impact

- **允许修改的代码目录边界**：`backend/app/core/security.py`、`backend/app/core/deps.py`、`backend/app/core/verification.py`、`backend/app/modules/auth/`、`backend/app/db/seed.py`、`backend/tests/test_auth_rbac.py`、`frontend/src/stores/auth.ts`、`frontend/src/api/auth.ts`、`frontend/src/views/auth/`、`frontend/src/router/guard.ts`
- **跨轨道影响与评审要求**：本变更提供 Wave 1 全部四条全栈轨道直接依赖的后端鉴权依赖函数、JWT Payload 契约与 `/api/v1/auth/me` 用户上下文结构；不新增 Alembic 迁移（复用 `core-project-foundation` 基线表），须经四条轨道联合确认 `CurrentUser` 与组织范围校验接口签名后冻结。
