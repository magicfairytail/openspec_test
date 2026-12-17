# 四川省评估院本科论文抽检系统

> **技术栈**：Vue 3 (TypeScript + Vite + Pinia + Element Plus + ECharts 5) + Python (FastAPI + SQLAlchemy 2.0 + Alembic + Pydantic v2) + MySQL 8.0  
> **工程规范**：严格遵循 **OpenSpec（Spec-Driven Development）** 流程，支持 **评估院 / 学校教务处 / 学校二级学院 / 专家评审** 四条全栈业务线零冲突并行开发。

## 一、目录与四轨道所有权隔离

```text
├── openspec/                       # OpenSpec 规范单一事实来源
│   ├── config.yaml                 # 全局项目约束与 SDD 门禁规则
│   ├── specs/                      # 已落地并归档的正式系统规范
│   └── changes/                    # 进行中与已归档的增量变更包
├── deploy/                         # 本地 MySQL 8.0 Docker Compose 与初始化脚本
├── backend/                        # FastAPI 后端服务
│   ├── alembic/                    # MySQL 8.0 基线迁移（0001_initial_schema，18 张核心表）
│   └── app/
│       ├── core/                   # 冻结底座：config/enums/state_machine/exceptions/storage/security/deps/verification
│       ├── models/                 # 冻结基线：18 张 SQLAlchemy 2.0 ORM 模型
│       └── modules/
│           ├── auth/               # Wave 0 公共认证模块（/api/v1/auth/*）
│           ├── institute/          # Track 1（评估院全栈线独占）
│           ├── academic_affairs/   # Track 2（学校教务处全栈线独占）
│           ├── college/            # Track 3（学校二级学院全栈线独占）
│           └── expert/             # Track 4（专家与组长评审全栈线独占）
└── frontend/                       # Vue 3 + TypeScript 前端工程
    └── src/
        ├── components/             # LayoutShell 统一工作台外壳
        ├── router/modules/         # 四轨道独立路由模块（互不冲突）
        └── views/                  # auth / common / 各轨道业务视图
```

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
