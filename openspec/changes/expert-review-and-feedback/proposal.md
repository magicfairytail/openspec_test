# Proposal

## Why

在“行政与学术分离”原则（2A）下，专家与专家组组长评审端承担本科论文抽检的核心学术评议职责：保障评审专家身份安全与结算信息合规维护，支持专家组组长将评估院抽中的论文自动/手动推送给多名普通专家盲审，并由普通专家对照评审规则（含一票否决与一二级评议要素）完成在线评议，最终由组长汇总多专家意见、撰写总结并定向反馈至高校。

- **归属开发轨道**：`Track 4 - Expert`（专家与组长评审全栈并行线）
- **涉及角色页面**：
  - 普通评审专家（`expert`）：`评审主页`、`论文评审工作台（左右分栏）`、`专家信息`（含首次登录强制填报与改密）
  - 专家组组长（`expert_leader`）：`评审结果`（含多专家明细与反馈高校弹窗）、`抽取论文推送`（含自动/手动推送弹窗）、`专家信息`
- **前置依赖 Change**：`core-project-foundation`（已归档）、`auth-rbac-and-account-center`（已归档）

## What Changes

- **In Scope**：
  - **专家首次登录强制初始化与个人中心**：首次登录强制提交专家姓名、所属组织、职称、银行卡号、开户行、身份证号及修改初始密码（密码强度必须 `medium` 及以上，改密成功后旧令牌失效强制重新登录）；日常个人中心脱敏展示银行卡/身份证/手机号，支持修改基本信息、手机短信验证码绑定、邮箱绑定与密码修改
  - **专家组组长抽取论文推送**：查看所有处于 `SAMPLED` 状态（含初审与复审）的待派发论文，按标题/专业筛选；弹窗选择推送方式（`auto` 自动推送 / `manual` 手动推送）并分配多名普通评审专家（自动/手动均校验同校回避且同轮次不重复指派），推送成功后论文流转至 `REVIEWING`
  - **普通评审专家左右分栏评审**：评审主页仅展示分配给当前专家的任务（按标题、专业、状态筛选与分页）；详情弹窗在未提交前将评审时间/分数/等级置空；进入左右分栏评审页——左侧在线预览论文与 ZIP 打包下载，右侧按评估院指标模板评议（政治方向/学术诚信一票否决判定，或一级/二级指标分项打分），支持“保存草稿”与“立即提交”；当该论文当前轮次全部指派专家提交后自动汇总平均分与等级并将论文推进至 `REVIEWED_PENDING`
  - **专家组组长结果汇总与反馈高校**：评审结果页按状态、类型（初审/复审）、名称筛选；查看详情同时呈现审批平均分、评分等级及每位普通专家的姓名、所属机构、账号、分数、等级与意见；点击“反馈高校”弹窗展示全部普通专家意见并支持下载论文，组长填写总结后确认推送，论文流转至 `PASSED`/`FAILED` 且置 `feedback_pushed=true` 禁用按钮（复审审批重置后可再次反馈）
- **Out of Scope**：
  - 省级抽检规则配置、抽查名单生成、评审指标模板后台编辑与复审申请审批（归属 Track 1 `evaluation-institute-portal`）
  - 高校教务处校审、复审申请与下发整改（归属 Track 2 `academic-affairs-management`）
  - 二级学院论文上传与整改响应（归属 Track 3 `college-submission`）
  - 新增数据库表或 Alembic 迁移脚本（完全复用 Wave 0 基线表）

## Capabilities

### New Capabilities
- `expert-profile-and-security`: 专家及专家组组长首次登录强制完善档案与改密重登、个人中心敏感字段脱敏维护、手机短信验证码换绑与邮箱换绑能力
- `leader-dispatch-and-feedback`: 专家组组长对抽检论文的自动/手动多专家派发（含同校回避）、多专家评议明细聚合查看、填写总结定向反馈高校及反馈按钮幂等禁用/复审重激活能力
- `expert-thesis-review`: 普通评审专家的本人任务筛选、未审批置空详情查看、左右分栏论文在线预览与打包下载、政治方向/学术诚信一票否决与一二级指标分项评分（草稿/正式提交）及自动汇总能力

### Modified Capabilities
<!-- 仅引入专家与组长端新能力域，不修改 Wave 0 已归档主规范 -->

## Impact

- **允许修改的代码目录边界**（严禁越界修改其他轨道目录）：
  - 后端：`backend/app/modules/expert/*`、`backend/tests/test_expert.py`
  - 前端：`frontend/src/api/expert.ts`、`frontend/src/views/expert/*`、`frontend/src/router/modules/expert.ts`
- **跨轨道协作契约**：
  - 消费 Track 1 抽中的 `SAMPLED` 论文（含初审与复审）及启用的 `review_rubrics` 模板；
  - 向 Track 2 / Track 3 回流 `PASSED`/`FAILED` 终评结果与 `school_feedbacks` 组长总结；
  - 严格复用 Wave 0 冻结的 `require_roles`、`security.py`（加密/脱敏/密码强度）、`verification.py`（短信/邮箱验证码）、`StorageBackend`（在线预览流与 ZIP 打包）及 `assert_thesis_transition`。
