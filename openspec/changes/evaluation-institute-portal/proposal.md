# Proposal

## Why

根据三级组织架构与两轮全链路评审闭环结论（v2.1 + v2.2），四川省评估院端作为全省本科论文抽检的顶层统筹入口，需承载账号与权限中心（含 72 小时随机临时密码补发、专家所属高校绑定、变更高校时在途冲突任务自动撤回及一键强制下线）、评审指标体系不可变版本化与动态及格线管理（全面兼容临床医学/护理学 `9/8/7/5` 分制）、绑定届别的市州抽检/补抽/正常结批与未派发批次作废、高校复审审批（提交即计次）以及基于独立访问日志的系统使用数据大屏五大核心能力。

- **归属开发轨道**：`Track 1 - Institute`（评估院全栈并行线）
- **涉及角色页面**：四川省评估院管理员（`institute_admin`）专属页面——`系统数据大屏`、`账号与权限中心`、`评审指标管理`、`抽取规则与名单`、`复审审批管理`
- **前置依赖 Change**：`core-project-foundation`（已归档）、`auth-rbac-and-account-center`（已归档）、`foundation-amendment`（Wave 0.5）

## What Changes

- **In Scope**：
  - **账号与权限中心**：创建、查询、编辑、启停高校教务处账号（绑定四川 21 市州 `city_code` 并自动建学校空壳 `profile_completed=false`）、专家组长/普通专家账号（**必选所属高校 `school_id` 或标记校外专家 `is_external=true`**）与管理员账号；创建/重置自动生成 10 位强随机临时密码并设 72 小时有效期（`initial_password_expires_at`，支持过期补发，仅置 `must_change_password=true` 不重置已完善档案）；**变更专家所属高校时自动扫描该专家在途 `pending`/`draft` 评审任务，对新产生同校回避冲突的任务自动撤回（`cancelled`）并通知组长改派**；支持**一键强制下线**（自增 `token_version`）
  - **评审指标体系版本化与动态及格线管理**：按标准学科门类（`discipline_category`）维护一二级指标、模板 `pass_score` 及格线与 `grade_thresholds_json` 等级阈值（通用百分制 `pass_score=60`，临床医学/护理学 `9/8/7/5` 设 `pass_score=7`）；强制校验一级权重等于下属二级满分之和且总和等于模板 `max_score`；**已被引用的模板禁止原地改分值，修改自动生成 `version + 1` 新版本保留历史只读**
  - **抽检规则、绑定届别抽检/补抽、正常结批与未派发批次作废**：支持抽取比例必填（`1~100%`）及市州编码 `city_code` / 院校 / 专业可选过滤；生成批次**必须绑定 `graduation_year` 届别**，采用主键集合 + `SystemRandom` 抽取 `SUBMITTED` 论文（支持同届逾期补报论文发起独立补抽批次），命中置 `SAMPLED`、未命中置 `NOT_SAMPLED`，全量写入 `sampling_batch_items`；未派发批次允许作废（`voided`）回退 `SUBMITTED`；**当批次内全部 `SAMPLED` 论文均已到达终态（`PASSED` / `RECTIFIED_CLOSED`）时允许正常结批（`closed`）**
  - **复审申请审批**：审批 `pending` 复审单（每篇论文限 1 次的额度在教务处提交申请时即已扣减，驳回不退还，杜绝无限重申）；批准后保持已发布轮次 `feedback_version` 不变（供复审沿用 `round_no = feedback_version + 1`）、置 `review_type='recheck'` 与 `feedback_pushed=false` 并流转回 `SAMPLED`（同步通知全体启用组长与教务处），驳回则恢复 `FAILED`；全程走 `transition_thesis_status()` 记审计并调用 `notify_user()` 通知
  - **系统使用数据大屏**：基于独立 `access_logs` 统计真实小时/日/月/年访问 PV 与日活 UV，按届别/年份聚合月度提交与评审趋势、高校 Top 10、查重率分布、等级占比与最近抽检批次明细
- **Out of Scope**：
  - 高校二级学院账号维护、校级论文审核与整改验收（归属 Track 2 `academic-affairs-management`）
  - 二级学院论文上传与整改响应（归属 Track 3 `college-submission`）
  - 专家组组长推送/改派、专家评审打分及反馈高校（归属 Track 4 `expert-review-and-feedback`）
  - 新增数据库表或 Alembic 迁移（完全复用 Wave 0 + Wave 0.5 冻结的 21 张表）

## Capabilities

### New Capabilities
- `institute-account-and-rubric`: 评估院管理员对教务处（市州空壳建校）、专家/组长（高校绑定/校外标记）、重置改密与强制下线的账号管理，以及学科评审指标模板不可变版本化配置能力
- `sampling-engine-and-recheck`: 按标准市州编码与比例配置抽检规则、生成含 `SAMPLED`/`NOT_SAMPLED` 明细的抽查批次、作废未派发批次以及审批高校复审申请能力
- `analytics-dashboard`: 基于独立访问日志表与 21 表业务数据的省级 ECharts 系统使用数据大屏统计与展示能力

### Modified Capabilities
<!-- 仅引入评估院端新能力域，不修改已归档主规范 -->

## Impact

- **允许修改的代码目录边界**（严禁越界修改其他轨道目录）：
  - 后端：`backend/app/modules/institute/*`、`backend/tests/test_institute.py`
  - 前端：`frontend/src/api/institute.ts`、`frontend/src/views/institute/*`、`frontend/src/router/modules/institute.ts`
- **跨轨道协作契约**：复用 Wave 0.5 冻结的 21 张表、`transition_thesis_status()`、`notify_user()` 与前端统一设计令牌。
