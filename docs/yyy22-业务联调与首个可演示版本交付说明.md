# YYY-22 业务联调与首个可演示版本交付说明

## 1. 交付基线

- 任务：`YYY-22 业务联调与首个可演示版本交付`
- 集成分支：`agent/integrationdev/yyy-22-business-integration-demo`
- 开工基线：`867d9b6d31913d83f3c8287a2ce4a350ad3a4a6f`（已包含公共基座及评估院、教务处、二级学院、专家与组长四端）
- 技术栈：Python 3.11 + FastAPI/SQLAlchemy/Alembic + Vue 3/TypeScript/Vite/Pinia/Element Plus + MySQL 8.0.45
- 规格边界：本分支未修改 `openspec/specs/`、`openspec/config.yaml` 或任何冻结的 Spec 定义。

## 2. 本次真实运行环境

当前主机没有 Docker，因此使用本机 MySQL 8.0.45 二进制启动了隔离实例，数据库为真实 MySQL 8：

- MySQL：`127.0.0.1:3308`，全新隔离库 `thesis_spotcheck_clean`（本次清洁重放）
- FastAPI：`http://127.0.0.1:8000`
- Vue 构建产物预览：`http://127.0.0.1:4173`
- 运行期数据目录：`data/uploads/_yyy22/`（已由 `.gitignore` 排除）

远程 Linux/容器部署仍使用仓库既有的 `deploy/docker-compose.yml`；本机由于没有 Docker，只验证了同一 MySQL 8 协议与迁移、后端和 Vue 构建产物。

## 3. 实际启动与复跑命令

以下命令按终端拆开执行；每个代码块都显式指定工作目录，不依赖上一条命令留下的当前目录。
前提：真实 MySQL 8 已运行，`DATABASE_URL` 指向本次联调库，应用账号有该库权限。

### 3.1 终端 A：迁移、种子与后端

```powershell
$env:DATABASE_URL = 'mysql+pymysql://thesis_app:thesis_dev_123456@127.0.0.1:3308/thesis_spotcheck_clean?charset=utf8mb4'
$env:PYTHONPATH = 'F:\openspec_test\backend'
$env:STORAGE_ROOT = 'F:\openspec_test\data\uploads\_yyy22\uploads-clean-rework'
Set-Location F:\openspec_test\backend
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m app.db.seed
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

`alembic.ini` 的 `script_location = alembic` 相对 `backend` 目录解析，因此迁移命令必须在上面所示的 `backend` 目录执行；`uvicorn` 启动后保持该终端运行。

### 3.2 终端 B：前端构建与生产产物预览

```powershell
Set-Location F:\openspec_test\frontend
npm run build
npm run preview -- --host 127.0.0.1 --port 4173
```

`frontend/vite.config.ts` 已为 preview 增加 `/api -> http://127.0.0.1:8000` 代理，便于直接验证生产构建产物。正式部署时也可由 Nginx/网关托管 `frontend/dist` 并把 `/api` 反代到 FastAPI。

### 3.3 终端 C：清洁库端到端重放

```powershell
$env:INTEGRATION_DATABASE_URL = 'mysql+pymysql://thesis_app:thesis_dev_123456@127.0.0.1:3308/thesis_spotcheck_clean?charset=utf8mb4'
Set-Location F:\openspec_test

# 合格论文主链路
backend\.venv\Scripts\python.exe scripts\yyy22_business_integration.py `
  --scenario main --run-tag clean-main-1225 `
  --evidence docs\yyy22-integration-evidence\main-flow.json

# 不合格论文、复审、整改与结批
backend\.venv\Scripts\python.exe scripts\yyy22_rectification_integration.py `
  --run-tag clean-fail-1225 `
  --evidence docs\yyy22-integration-evidence\rectification-flows.json

# 省/校/院统计逐字段核对
backend\.venv\Scripts\python.exe scripts\yyy22_stats_verification.py `
  --main-tag clean-main-1225 --failure-tag clean-fail-1225 `
  --evidence docs\yyy22-integration-evidence\statistics-reconciliation.json

# 构建产物与 preview 代理冒烟；--clean-database 精确核对本次 5 篇论文集合
backend\.venv\Scripts\python.exe scripts\yyy22_deployment_smoke.py `
  --clean-database `
  --evidence docs\yyy22-integration-evidence\deployment-smoke.json
```

脚本使用新的 `run-tag` 创建独立学校、账号与论文，不清理或复用旧测试数据。

## 4. 本地演示入口与演示账号

当前本地联调库已保留本次联调数据；若重建数据库，可使用上面的 `run-tag` 重跑脚本恢复。

- 评估院管理员：`admin` / `ScThesis@2026`（seed 开发账号）
- 专家组组长：`leader_01` / `ScThesis@2026`（seed 开发账号）
- 合格流程教务处：`jwc_clean_main_1225` / `Yyy22Demo@2026!`
- 合格流程学院：`col_clean_main_1225` / `Yyy22Demo@2026!`
- 合格流程专家：`exp1_clean_main_1225`、`exp2_clean_main_1225` / `Yyy22Demo@2026!`
- 整改流程教务处：`jwc_r_clean_fail_1225` / `Yyy22Demo@2026!`
- 整改流程学院：`col_r_clean_fail_1225` / `Yyy22Demo@2026!`
- 整改流程专家：`exp1_r_clean_fail_1225`、`exp2_r_clean_fail_1225` / `Yyy22Demo@2026!`

以上均为本地开发/联调账号，不可用于生产环境。

## 5. 演示路径

### 5.1 合格论文主链路

演示论文：`id=1`，编号 `SC26807360D054`，均分 `83.00`，等级 `B`，状态 `PASSED`。

1. 评估院 `admin` 登录 → `/institute/dashboard`、`/institute/rubrics`、`/institute/sampling-rules`，可看到省端统计与批次 `1`。
2. 教务处 `jwc_clean_main_1225` 登录 → `/academic-affairs/results` 查看 `SC26807360D054` 已发布匿名反馈，导出 PDF。
3. 学院 `col_clean_main_1225` 登录 → `/college/results` 查看本人结果、评审轮次与匿名意见，导出 PDF。
4. 组长 `leader_01` 登录 → `/expert/leader/results` 查看实名结果明细（敏感字段已脱敏）与论文材料包。
5. 专家 `exp1_clean_main_1225` 登录 → `/expert/reviews` 查看本人已提交的匿名任务；专家页面不包含学校、姓名、学号、导师和查重报告。

### 5.2 不合格论文与整改闭环

- 直接整改（含退回重改）：`SC26BD4563E060`，最终 `RECTIFIED_CLOSED`，整改版本 2
- 复审批准后通过：`SC26E209C681E7`，最终 `PASSED`，反馈第 2 轮
- 复审驳回后整改：`SC264D0B9ED994`，最终 `RECTIFIED_CLOSED`
- 复审仍不通过后整改（含退回重改）：`SC268CF2E43251`，最终 `RECTIFIED_CLOSED`，整改版本 2
- 抽检批次 `2`：全部抽中论文达终态后状态为 `closed`

学院 `col_r_clean_fail_1225` 可在 `/college/rectifications` 查看各轮整改与验收结果；教务处 `jwc_r_clean_fail_1225` 可在 `/academic-affairs/rectifications` 查看验收与关闭记录。

## 6. 已验证结果与证据

| 验证项 | 结果 | 证据 |
|---|---|---|
| MySQL 8 Alembic `0001 -> 0002` 与种子 | 通过；21 张业务表、8 个五角色账号、2 套模板、`utf8mb4_unicode_ci` | 真实 MySQL 输出及 `main-flow.json` |
| 合格论文主链路 | 通过；73 个真实 HTTP 步骤、4 项权限拒绝、双专家真实并发提交、自动汇总 `83.00/B`、消息送达、校院查看与 PDF 导出 | `docs/yyy22-integration-evidence/main-flow.json` |
| 不合格论文/复审/整改/结批 | 通过；129 个真实 HTTP 步骤，4 条分支全部正确终态，未终结批次先 `409/40901` 拦截，最终 `closed` | `docs/yyy22-integration-evidence/rectification-flows.json` |
| 省/校/院统计 | 通过；清洁库 5 篇论文（2 通过、3 整改关闭、通过率 40%），省端 KPI、等级分布、高校排行、最近批次、月度趋势及两所学校校/院摘要逐字段一致 | `docs/yyy22-integration-evidence/statistics-reconciliation.json` |
| 真实 MySQL 权限与并发回归 | `27 passed, 32 deselected, 1 warning in 72.56s` | `pytest -v` 针对 `thesis_spotcheck_test` 运行 |
| Vue 类型检查与生产构建 | 通过；2349 模块产出，存在非阻断大包体积提示 | `npm run build` |
| 生产产物 preview 与代理冒烟 | 通过；13 个 SPA 路由、7 组真实登录账号会话、关键懒加载页面及 `/api` 代理正常；清洁库预期/实际/实库论文集合均为 5，账号已与数据库核对 | `docs/yyy22-integration-evidence/deployment-smoke.json` |

## 7. 已验证的业务与安全边界

- 五角色账号创建、首次改密、角色引导、学校建档与权限守卫。
- 学院上传主稿/查重/附件、上传主稿后重新确认盲审合规、提交校审。
- 教务处校审上报，评估院模板、抽检规则、批次生成与结批。
- 组长同校回避过滤、手动派发、双专家并发评分、权威重算与自动结算。
- 专家双盲详情、PDF 预览和匿名材料包；不暴露查重报告及学生身份。
- 组长结果明细与反馈发布的敏感信息检查；自动脱敏反馈快照仅含匿名字段。
- 教务处/院级结果详情与 PDF 导出。
- 直接整改、整改退回重改、复审批准、复审驳回、复审仍不通过后的整改归档。
- 站内消息送达覆盖：`college_submission`、`new_batch`、`expert_dispatch`、`review_completed`、`review_feedback_published`、`recheck_applied`、`recheck_approved`、`recheck_rejected`、`rectification_issued`、`rectification_submitted`、`rectification_returned`、`rectification_closed`。
- MySQL 并发回归覆盖：两位专家并发结算、补派/改派互斥、跨论文并发、草稿/提交竞争，以及教务处和评估院关键行锁。

## 8. 已知限制与未验证项

1. 当前主机没有 Docker，`deploy/docker-compose.yml` 未在本机实际拉起；已使用本机真实 MySQL 8.0.45 完成同栈验证。
2. 没有远程测试/生产部署地址，未执行公网域名、TLS、Nginx/网关或容器编排实部署。
3. 浏览器访问宿主不可用，未完成截图式人工点击复验；已用生产构建预览验证 13 个 SPA 路由、静态资源和 `/api` 代理，并验证 7 组角色会话与代表接口。
4. 外发邮件/短信未连接真实 SMTP/短信网关；本次只验证站内消息 API 与数据库送达记录。
5. `dashboard` 与入口构建包超过 500 kB，当前不影响功能，但建议后续按图表模块拆分以优化首屏。
6. 未做移动端/窄屏逐页视觉验收，也未做超大数据量性能压测。

## 9. 跨端问题与契约澄清

本次联调未发现需要阻断交付或交回其他轨道修复的业务缺陷。过程中确认并沉淀了以下既有契约，均不是放宽验收：

1. 学校档案未完善时，教务处业务接口返回 `403/40301` 与 `onboarding_required_type=school_profile`，不是普通 `40300`。
2. 上传/替换 `main_thesis` 后，服务端主动重置 `blind_confirmed=false`，学院必须在最终提交前重新确认。
3. 教务处结果列表主键字段为 `thesis_id`，学院结果列表主键字段为 `id`。
4. 批次级 `new_batch` 通知不以单篇论文为 `related_thesis_id`，需用消息正文中的 `batch_code` 核对。
5. 评估院 `recheck_applied` 通知收件人是评估院管理员，教务处在审批后通过 `recheck_approved/recheck_rejected` 接收结果。
