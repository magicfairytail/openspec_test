# Proposal

## Why

根据三级组织架构与“行政与学术分离”原则（2A），四川省评估院端作为全省本科论文抽检的顶层统筹入口，需要独立承载账号与权限中心、评审指标体系模板配置、抽检规则与抽查名单生成、高校复审审批以及系统使用数据大屏五大核心能力，为下游教务处、专家组组长与普通专家提供数据源头与全局监管视图。

- **归属开发轨道**：`Track 1 - Institute`（评估院全栈并行线）
- **涉及角色页面**：四川省评估院管理员（`institute_admin`）专属页面——`系统数据大屏`、`账号与权限中心`、`评审指标管理`、`抽取规则与名单`、`复审审批管理`
- **前置依赖 Change**：`core-project-foundation`（已归档）、`auth-rbac-and-account-center`（已归档）

## What Changes

- **In Scope**：
  - **账号与权限中心**：评估院管理员创建、查询、编辑、启停及重置密码（恢复为统一初始密码并重置 `is_first_login=true`）高校教务处账号（同步建学校记录）、专家组组长账号、普通评审专家账号与管理员账号，分配对应角色权限
  - **评审指标模板管理**：维护不同学科类别（含默认通用本科类 100 分模板、临床医学/护理学类特殊分值等级规则）的一级指标、二级评议要素与分值权重，支持启用/停用与设为默认模板
  - **抽检规则与抽查名单引擎**：配置并修改当前生效抽检规则（抽取比例必填 `1%~100%`，抽取地区、抽取院校、抽取专业可选）；基于已上报评估院（`SUBMITTED`）论文按规则执行随机抽检生成抽检批次，并将抽中论文推进至 `SAMPLED`
  - **复审申请审批**：审核高校教务处针对未通过论文提交的复审申请（`RECHECK_APPLIED`）；批准后将论文 `review_type` 置为 `recheck`、递增 `feedback_version`、重置 `feedback_pushed=false` 并流转回 `SAMPLED` 交由组长重新推送，驳回则恢复 `FAILED`
  - **系统使用数据大屏**：提供统计分析聚合接口与 ECharts 5 深色政务可视化大屏，展示小时/日/月/年访问概览、月度论文提交量与评审趋势、高校论文提交量排名、查重分析率分布、评审结果占比与抽检批次/系统运行明细表
- **Out of Scope**：
  - 高校二级学院账号维护与校级论文审核（归属 Track 2 `academic-affairs-management`）
  - 二级学院论文上传与整改响应（归属 Track 3 `college-submission`）
  - 专家组组长推送论文给具体专家、专家评审打分及反馈高校（归属 Track 4 `expert-review-and-feedback`）
  - 新增数据库表或修改 Alembic 迁移脚本（完全复用 Wave 0 冻结的 18 张基线表）

## Capabilities

### New Capabilities
- `institute-account-and-rubric`: 评估院管理员对教务处、专家组长、普通专家与管理员账号及角色的生命周期管理，以及学科评审指标体系模板（一级/二级指标与特殊分值规则）配置能力
- `sampling-engine-and-recheck`: 省级抽检规则配置（比例必填，地区/院校/专业可选）、按规则生成抽查批次名单以及高校复审申请审批与复审轮次流转能力
- `analytics-dashboard`: 面向评估院管理层的全省论文提交量、院校排名、查重分析率、评审质量分布与系统运行状态可视化大屏数据聚合与展示能力

### Modified Capabilities
<!-- 仅引入评估院专属新能力域，不修改 Wave 0 已归档主规范 -->

## Impact

- **允许修改的代码目录边界**（严禁越界修改其他轨道目录）：
  - 后端：`backend/app/modules/institute/*`、`backend/tests/test_institute.py`
  - 前端：`frontend/src/api/institute.ts`、`frontend/src/views/institute/*`、`frontend/src/router/modules/institute.ts`
- **跨轨道协作契约**：
  - 消费 Track 2 推入 `SUBMITTED` 的论文及 `RECHECK_APPLIED` 复审申请；
  - 向 Track 4 输出 `SAMPLED` 待派发论文（含 `review_type=initial/recheck`、`feedback_pushed=false`）及启用中的 `review_rubrics` 模板；
  - 严格复用 Wave 0 冻结的 `require_roles(UserRole.INSTITUTE_ADMIN)`、`assert_thesis_transition` 与 18 张基线表，**无跨轨道代码冲突**。
