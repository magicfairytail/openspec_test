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

## 三、多人并行 SDD 协作铁律

1. **先 Spec 后代码**：任何业务开发必须先在 `openspec/changes/<change-name>/` 完成 `proposal.md`、`specs/`、`design.md`、`tasks.md`，并通过 `openspec validate "<change-name>" --strict` 与团队评审。
2. **一变更一分支**：每条业务线从 `main` 拉取独立特性分支 `feat/<change-name>`，仅编辑各自独占目录。
3. **统一验收门禁**：提交 PR 与归档前必须全部通过：
   - 后端测试：`cd backend && pytest -v`
   - 前端类型与构建：`cd frontend && npm run build`
   - OpenSpec 严格校验：`openspec validate --all --strict`
