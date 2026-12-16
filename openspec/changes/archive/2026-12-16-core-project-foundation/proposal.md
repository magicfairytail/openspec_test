# Proposal

## Why

四川省评估院本科论文抽检系统采用 **Vue 3 + Python (FastAPI) + MySQL 8.0**，并由 **评估院、学校教务处、学校二级学院、专家评审** 四条全栈业务线严格按照 SDD 流程并行开发。在并行开发启动前，必须先建立统一的前后端工程基线、全局 API/错误码/状态机契约以及全量核心数据库基线迁移，从源头杜绝多人并发修改 Alembic 迁移链、路由文件与状态枚举导致的集成冲突。

- **归属开发轨道**：`Foundation`（Wave 0-1，公共底座）
- **涉及角色页面**：公共应用外壳（为评估院、学校教务处、学校二级学院、专家组组长、普通评审专家 5 类角色提供统一框架骨架，不含具体业务页面）
- **前置依赖 Change**：无（项目首个基线变更）

## What Changes

- **In Scope**：
  - 建立后端 `backend/`（FastAPI + SQLAlchemy 2.0 + Alembic + Pydantic v2 + PyMySQL）工程结构与四业务模块挂载框架（`modules/institute`、`modules/academic_affairs`、`modules/college`、`modules/expert`）
  - 冻结统一 RESTful API 契约：`/api/v1/` 路由前缀、统一响应信封 `{code, message, data}`、统一分页结构 `{items, total, page, page_size}`、全局错误码与异常处理机制、健康检查接口 `/api/v1/health`
  - 冻结全局共享状态机与领域枚举：用户角色、论文全生命周期状态（含二级学院提交、教务处校审/退回、评估院抽检、专家初审/复审、组长反馈、复审申请与整改闭环）、评审类型、分配方式与等级枚举
  - 建立 MySQL 8.0 全量核心业务表初始基线 DDL 与 Alembic 初始迁移（涵盖三级组织、用户、专家档案、论文、抽检规则/批次、评审指标、指派/评议记录、高校反馈、复审申请、整改记录与审计日志），同时提供本地文件存储与打包下载基础抽象层
  - 建立前端 `frontend/`（Vue 3 + TypeScript + Vite + Pinia + Vue Router 4 + Element Plus + ECharts 5）工程脚手架、Axios 统一请求封装、固定顶部/左侧导航的主框架 LayoutShell 以及按轨道拆分的模块化路由入口
  - 提供本地开发与联调所需的 `deploy/docker-compose.yml`（MySQL 8.0 持久化配置与初始化脚本）与 `.env.example`
- **Out of Scope**：
  - 登录鉴权、JWT 签发、RBAC 角色校验与三级组织数据隔离拦截器（归属 Wave 0-2 `auth-rbac-and-account-center`）
  - 评估院、学校教务处、学校二级学院、专家与组长的具体业务接口与业务页面（归属 Wave 1 四条并行轨道）
  - 外部短信/邮件真实服务商接入及生产级 Nginx/TLS 运维编排（归属后续对应轨道及 Wave 2）

## Capabilities

### New Capabilities
- `platform-contracts`: 统一 API 响应信封、分页契约、全局业务错误码、系统健康检查与跨业务线共享的论文/评审/复审状态机枚举规范
- `storage-and-schema-baseline`: MySQL 8.0 三级组织与论文抽检核心数据表基线（Alembic 迁移管理）以及论文文档上传、安全校验与打包下载基础存储能力
- `frontend-workspace-shell`: Vue 3 统一应用外壳（顶部系统栏、固定左侧导航栏、主体内容区）、请求拦截契约以及四条业务线独立挂载的模块化路由骨架

### Modified Capabilities
<!-- 初始基线变更，无既有规范修改 -->

## Impact

- **允许修改的代码目录边界**：`backend/pyproject.toml`、`backend/alembic/`、`backend/alembic.ini`、`backend/app/main.py`、`backend/app/core/`、`backend/app/db/`、`backend/app/models/`、`backend/app/schemas/`、`backend/app/modules/*/__init__.py`（仅空路由占位）、`frontend/package.json`、`frontend/vite.config.ts`、`frontend/src/{components,stores,utils,router,App.vue,main.ts}`、`deploy/`
- **跨轨道影响与评审要求**：本变更直接冻结全量核心表结构、全局状态机枚举与 API 信封格式，影响全部后续轨道（`Track-Institute`、`Track-AcademicAffairs`、`Track-College`、`Track-Expert`）及 Wave 0-2（`auth-rbac-and-account-center`），**必须经四条全栈轨道负责人联合完成 Spec & Design Review 后方可冻结并进入实施**。
