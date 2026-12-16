# Tasks

> **归属轨道**：`Foundation`（Wave 0-1，公共底座）  
> **执行拓扑**：`1. 环境与契约骨架`（串行）→ `2. 数据库基线` + `3. 后端底座` + `4. 前端底座`（可并行）→ `5. 契约测试与 SDD 验收`（串行收口）

## 1. 环境配置与跨轨道契约基线（串行前置）

- [x] 1.1 `[DB]` 创建 `deploy/docker-compose.yml` 与 `.env.example`，配置本地 MySQL 8.0（InnoDB、`utf8mb4_unicode_ci`）、健康检查与持久化卷
- [x] 1.2 `[Backend]` 初始化 `backend/pyproject.toml`（FastAPI、Uvicorn、SQLAlchemy 2.0、Alembic、PyMySQL、Pydantic v2、pytest、httpx）及 `backend/app/core/config.py`
- [x] 1.3 `[Backend]` 在 `backend/app/core/enums.py` 冻结全局枚举（`UserRole`、`ThesisStatus`、`ReviewType`、`DispatchMode`、`ReviewGrade`）并在 `backend/app/core/state_machine.py` 实现论文状态机合法流转守卫
- [x] 1.4 `[Frontend]` 初始化 `frontend/`（Vue 3 + TypeScript + Vite + Pinia + Vue Router 4 + Element Plus + ECharts 5 + Axios），并在 `frontend/src/types/enums.ts` 与后端枚举 1:1 对齐

## 2. MySQL 8.0 全量核心表基线与 Alembic 迁移（依赖 1.1、1.2，可与 3/4 并行）

- [x] 2.1 `[DB]` 初始化 `backend/app/db/base.py`、`backend/app/db/session.py` 与 `backend/alembic/` 环境配置
- [x] 2.2 `[DB]` 在 `backend/app/models/` 定义全部 18 张 SQLAlchemy 2.0 ORM 模型（`schools`、`colleges`、`sys_users`、`expert_profiles`、`verification_codes`、`theses`、`thesis_files`、`sampling_rules`、`sampling_batches`、`review_rubrics`、`review_rubric_items`、`review_assignments`、`review_records`、`review_item_scores`、`school_feedbacks`、`recheck_requests`、`rectification_records`、`audit_logs`）
- [x] 2.3 `[DB]` 生成并核验基线迁移脚本 `0001_initial_schema.py`，验证 `alembic upgrade head`、`alembic downgrade base` 与再次 `upgrade head` 在空 MySQL 8.0 库中无错通过

## 3. 后端统一响应、异常处理、文件存储与模块挂载框架（依赖 1.2、1.3，可与 2/4 并行）

- [x] 3.1 `[Backend]` 在 `backend/app/schemas/common.py` 实现统一响应信封 `ApiResponse[T]`、分页参数校验 `PageQuery`（`page >= 1`, `1 <= page_size <= 100`）与 `PageData[T]`
- [x] 3.2 `[Backend]` 在 `backend/app/core/exceptions.py` 实现全局错误码体系与 FastAPI 异常处理器（400/401/403/404/409/422/500/503 统一信封，屏蔽未捕获堆栈）
- [x] 3.3 `[Backend]` 在 `backend/app/core/storage.py` 实现 `StorageBackend` 抽象与 `LocalFileStorage`（扩展名白名单、50MB 体积上限、路径穿越拦截、SHA-256 计算、单论文 ZIP 流式打包下载）
- [x] 3.4 `[Backend]` 在 `backend/app/main.py` 挂载 `/api/v1/health`（含 MySQL 连通性探针）、`/api/v1/meta/enums` 及 5 个隔离业务模块空路由占位（`modules/{auth,institute,academic_affairs,college,expert}`）

## 4. 前端工作台外壳与四轨道模块化路由框架（依赖 1.4，可与 2/3 并行）

- [x] 4.1 `[Frontend]` 在 `frontend/src/utils/http.ts` 封装 Axios 客户端（统一 `/api/v1/` 前缀、Bearer Token 注入、非零 `code` 错误提示、`401` 清理登录态并跳转登录页）
- [x] 4.2 `[Frontend]` 实现 `frontend/src/components/LayoutShell.vue`（固定顶部系统栏与退出按钮、按角色过滤渲染的固定左侧导航栏、可滚动中间主体内容区）
- [x] 4.3 `[Frontend]` 实现 `frontend/src/router/index.ts`、`guard.ts` 与四轨道独立路由模块占位（`router/modules/{institute,academicAffairs,college,expert}.ts`），确保越权路径被拦截重定向

## 5. 契约测试与 SDD 验收收口（串行，依赖 2、3、4 全部完成）

- [x] 5.1 `[Contract/Test]` 编写后端 `pytest` 测试：覆盖 `/api/v1/health`（正常与数据库异常降级 503）、统一信封与 422/403/409 错误码、分页上下限校验、论文状态机合法/非法跳步流转、文件存储白名单/路径穿越/ZIP 打包下载
- [x] 5.2 `[Contract/Test]` 执行后端 `pytest` 全部通过，并执行前端 `vue-tsc --noEmit` 与 `vite build` 零错误通过
- [x] 5.3 `[Contract/Test]` 执行 `openspec validate "core-project-foundation" --strict` 校验无错误，完成四轨道联合评审并准备归档合入 `main`
