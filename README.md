# 四川省评估院本科论文抽检系统

> **技术栈**：Vue 3 (TypeScript + Vite + Pinia + Element Plus + ECharts 5) + Python (FastAPI + SQLAlchemy 2.0 + Alembic + Pydantic v2) + MySQL 8.0  
> **工程规范**：严格遵循 **OpenSpec（Spec-Driven Development）** 流程，支持 **评估院 / 学校教务处 / 学校二级学院 / 专家评审** 四条全栈业务线零冲突并行开发。

## 一、目录隔离与四轨道所有权架构

> **目录隔离原则（各住各的房间）**：规格文档留在 `openspec/`，治理与门禁留在 `.github/` `.githooks/` `scripts/`，业务代码留在 `backend/` 与 `frontend/`，互不串门。

```text
├── openspec/                         # [规格房] OpenSpec 单一事实来源（仅 spec: 提交）
│   ├── config.yaml                   # 全局约束、SDD 门禁与 AI 防偷改 Spec 红线
│   ├── specs/                        # 主规格（仅 archive/* 分支归档时合并）
│   └── changes/                      # 增量变更包（proposal/specs/design/tasks）
│       ├── archive/                  # 已归档历史变更（含 Wave 0 两个底座）
│       ├── evaluation-institute-portal/   # Wave 1 Track 1 规格包
│       ├── academic-affairs-management/   # Wave 1 Track 2 规格包
│       ├── college-submission/            # Wave 1 Track 3 规格包
│       └── expert-review-and-feedback/    # Wave 1 Track 4 规格包
├── .github/                          # [评审与CI房] 权限与双 PR 强制门禁
│   ├── CODEOWNERS                    # Spec / 底座 / 四轨道分目录必审负责人
│   ├── PULL_REQUEST_TEMPLATE/        # spec_pr / code_pr / archive_pr 三套模板
│   └── workflows/sdd-governance.yml  # 双 PR、主规格、轨道防越界、pytest、build CI
├── .githooks/                        # [本地提交守卫] pre-commit & commit-msg
├── .agents/skills/                   # 项目级 OpenSpec AI 技能配置
├── scripts/                          # SDD 守卫脚本、单测与 Hooks 一键安装脚本
├── deploy/                           # 本地 MySQL 8.0 Docker Compose 与初始化 SQL
├── backend/                          # [后端代码房] FastAPI + SQLAlchemy 2.0
│   ├── alembic/                      # 基线迁移（0001_initial_schema，18 张表）
│   ├── tests/                        # 后端测试（按底座与四轨道独立拆文件）
│   └── app/
│       ├── core/                     # Wave 0 冻结底座（配置/枚举/状态机/鉴权/存储）
│       ├── models/                   # Wave 0 冻结模型（18 张核心表）
│       └── modules/
│           ├── auth/                 # Wave 0 公共认证（/api/v1/auth/*）
│           ├── institute/            # Track 1（评估院线独占）
│           ├── academic_affairs/     # Track 2（教务处线独占）
│           ├── college/              # Track 3（二级学院线独占）
│           └── expert/               # Track 4（专家评审线独占）
└── frontend/                         # [前端代码房] Vue 3 + TypeScript + Vite
    └── src/
        ├── assets/                   # 冻结视觉令牌（tokens/common/echarts-theme）
        ├── components/               # 冻结公共组件（LayoutShell/PageHeader/StatusTag）
        ├── api/                      # auth.ts + 四轨道独立 API 客户端
        ├── router/modules/           # 四轨道独立路由模块（互不冲突）
        └── views/                    # auth / common + 四轨道独立业务视图目录
```

### 四轨道独占目录速查表（Wave 1 并行零冲突边界）

| 开发轨道 | 分支名 (`Code PR`) | 后端与测试独占目录 | 前端独占目录 |
|---|---|---|---|
| **Track 1 评估院线** | `feat/evaluation-institute-portal` | `backend/app/modules/institute/`<br>`backend/tests/test_institute.py` | `frontend/src/api/institute.ts`<br>`frontend/src/views/institute/`<br>`frontend/src/router/modules/institute.ts` |
| **Track 2 教务处线** | `feat/academic-affairs-management` | `backend/app/modules/academic_affairs/`<br>`backend/tests/test_academic_affairs.py` | `frontend/src/api/academicAffairs.ts`<br>`frontend/src/views/academic_affairs/`<br>`frontend/src/router/modules/academicAffairs.ts` |
| **Track 3 二级学院线** | `feat/college-submission` | `backend/app/modules/college/`<br>`backend/tests/test_college.py` | `frontend/src/api/college.ts`<br>`frontend/src/views/college/`<br>`frontend/src/router/modules/college.ts` |
| **Track 4 专家评审线** | `feat/expert-review-and-feedback` | `backend/app/modules/expert/`<br>`backend/tests/test_expert.py` | `frontend/src/api/expert.ts`<br>`frontend/src/views/expert/`<br>`frontend/src/router/modules/expert.ts` |

## 二、本地快速启动（Wave 0 底座）

### 1. 启动 MySQL 8.0
```bash
cp .env.example .env
docker compose -f deploy/docker-compose.yml up -d
```

### 2. 初始化后端环境、数据库迁移与五角色测试账号
```bash
cd backend
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

# 应用 18 张表基线迁移
alembic upgrade head

# 写入五角色与三级组织开发测试账号（幂等）
python -m app.db.seed

# 启动后端服务 (默认 http://127.0.0.1:8000，Swagger: /api/docs)
uvicorn app.main:app --reload --port 8000
```

### 3. 启动前端开发服务器
```bash
cd frontend
npm install
npm run dev
# 访问 http://localhost:5173
```

### 4. 开发联调测试账号（默认密码：`ScThesis@2026`，Mock 验证码：`123456`）

| 账号 (`username`) | 手机号 | 角色 | 所属组织 | 首次登录状态 |
|---|---|---|---|---|
| `admin` | `13800000001` | `institute_admin`（评估院管理员） | 四川省教育评估院 | 已完成 |
| `jwc_scu` | `13800000002` | `academic_affairs`（学校教务处） | 四川示例大学 | 已完成 |
| `jwc_new` | `13800000006` | `academic_affairs`（学校教务处） | 成都理工示例大学 | **需首次完善学校信息** |
| `cs_scu` | `13800000003` | `college`（学校二级学院） | 四川示例大学 / 计算机学院 | 已完成 |
| `ee_scu` | `13800000008` | `college`（学校二级学院） | 四川示例大学 / 电子信息学院 | 已完成 |
| `leader_01` | `13800000004` | `expert_leader`（专家组组长） | 专家组 | 已完成 |
| `expert_01` | `13800000005` | `expert`（普通评审专家） | 专家组 | 已完成 |
| `expert_new` | `13800000007` | `expert`（普通评审专家） | 专家组 | **需首次完善档案并改密** |

## 三、多人并行 SDD 三重隔离规范（强制执行）

本项目通过 **`.github/CODEOWNERS` + 双 PR 模板 + 本地 `.githooks/` + GitHub Actions CI (`sdd-governance.yml`)** 强制落实三重隔离，防止“多人同时改主规格冲突”与“AI Agent 偷偷改 Spec 迁就代码”：

### 0. 首次克隆后必须启用本地 Git Hooks（仅需执行一次）
```powershell
# Windows PowerShell:
.\scripts\setup-hooks.ps1

# macOS / Linux / Git Bash:
bash scripts/setup-hooks.sh
```

### 1. 目录隔离：各住各的房间
- 规格文档统一放在 `openspec/`，业务代码统一放在 `backend/` 与 `frontend/`，互不串门。
- 任何新增或修改需求均通过 **OpenSpec Delta 模式**写在 `openspec/changes/<变更名>/` 下；**严禁在普通开发分支直接修改 `openspec/specs/` 主规格**，只在验收完成后于 `archive/<变更名>` 分支归档合并。

### 2. 评审隔离：两个 PR，各审各的 + `CODEOWNERS`
- **第一阶段 Spec PR**（使用 `.github/PULL_REQUEST_TEMPLATE/spec_pr.md`）：仅改 `openspec/changes/<变更名>/`，由架构师 / PM / 测试人工评审「要做成什么样」（**AI Agent 只许提议，不许自批**），合入 `main` 后规格冻结。
- **第二阶段 Code PR**（使用 `.github/PULL_REQUEST_TEMPLATE/code_pr.md`）：基于已合入 Spec 切出 `feat/<变更名>` 分支，仅修改本轨道独占目录与测试，评审「做得对不对」；**CI 自动拦截在同一 PR 内同时修改受保护 Spec 文件与业务代码**。
- **第三阶段 Archive PR**（使用 `.github/PULL_REQUEST_TEMPLATE/archive_pr.md`）：切出 `archive/<变更名>` 分支执行 `openspec-archive-change`，将 Delta 合并回 `openspec/specs/`。
- 团队成员就位后，请将 [.github/CODEOWNERS](.github/CODEOWNERS) 中的 `@magicfairytail` 替换为对应 Spec 负责人与 4 条轨道负责人的真实 GitHub 用户名。

### 3. 提交隔离：原子提交，一事一提

| 提交前缀 | 允许修改的文件范围 | 用途说明 |
|---|---|---|
| `spec:` / `spec(<模块>):` | **仅限** `openspec/changes/<name>/**` 或 `openspec/config.yaml` | 编写/修订需求与设计规格（`openspec/specs/` 仅允许 `spec(archive):`） |
| `feat:` / `fix:` / `refactor:` / `style:` | **仅限业务代码**，严禁触碰 `openspec/**` | 功能实现、缺陷修复、重构（堵死顺手改 Spec） |
| `test:` | **仅限测试文件**（`backend/tests/**`、`*.spec.ts`/`*.test.ts`） | 独立原子测试提交，方便回滚与 TDD 追溯 |
| `chore(tasks):` | **仅限** `openspec/changes/<name>/tasks.md` | 实施过程中勾选任务复选框 |
| `ci:` / `docs:` / `chore:` | 工程配置 / 文档（严禁修改受保护 Spec 文件） | CI、Hooks、文档与杂项维护 |

### 4. GitHub 仓库 Branch Protection 推荐配置（`main` 分支）
在 GitHub 仓库 `Settings -> Branches -> Add branch protection rule` 对 `main` 开启：
- 勾选 **Require a pull request before merging** + **Require review from Code Owners**（让 `CODEOWNERS` 强制生效，Spec PR 必须负责人人工点 Approve）
- 勾选 **Require status checks to pass before merging**，必选以下 4 项 CI Check：
  - `目录/双PR/原子提交隔离守卫`
  - `OpenSpec 严格规范校验`
  - `后端与守卫自动化测试 (pytest)`
  - `前端类型检查与构建 (vue-tsc + vite build)`

### 5. 本地提交前自检命令
- 后端与守卫测试：`cd backend && pytest -v` 以及 `pytest scripts/test_sdd_guard.py -v`
- 前端类型与构建：`cd frontend && npm run build`
- OpenSpec 严格校验：`openspec validate --all --strict`

## 四、前端统一视觉风格与设计令牌规范

为避免四条并行业务线页面风格割裂，全站统一冻结以下视觉基线（已写入 `openspec/config.yaml` 与 `.github/CODEOWNERS`）：

| 规范项 | 统一标准 | 使用方式（禁止硬编码散落色值） |
|---|---|---|
| **常规业务主色调** | 政务蓝白清爽风（主色 `#1677ff`，页面灰底 `#f3f5f8`，表头/统计条淡蓝底 `#eef2ff`） | 统一使用 `frontend/src/assets/tokens.css` 中的 `var(--sc-*)`，Element Plus 主色已全局自动覆写 |
| **语义状态色彩** | 进行中/初审蓝 `#2563eb`、通过绿 `#16a34a`、待审/复审/整改橙 `#d97706`、未通过/退回红 `#dc2626` | 论文 12 态一律直接复用公共组件 `<StatusTag :status="row.status" />` |
| **页面标题与布局** | 左蓝竖条标题 + 统计条 + 筛选栏 + 淡蓝表头斑马纹表格 + 分页栏 | 顶部统一用 `<PageHeader title="..." />`，列表/表单页直接复用 `common.css` 的 `.sc-stat-strip`、`.sc-filter-bar`、`.sc-table`、`.sc-pagination-bar`、`.sc-split-workspace`、`.sc-form-container` |
| **数据大屏专属风** | 深空青蓝科技政务风（仅限评估院端 `DashboardView.vue`） | 统一使用 `--sc-screen-*` 变量及 `frontend/src/assets/echarts-theme.ts` 导出的 `SC_SCREEN_CHART_COLORS` 与 `SC_SCREEN_BASE_OPTION` |
