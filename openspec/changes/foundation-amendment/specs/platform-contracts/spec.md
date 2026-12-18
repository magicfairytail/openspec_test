# Spec Delta

## MODIFIED Requirements

### Requirement: 全局论文生命周期状态机与跨轨道合法流转约束
系统 MUST 为全轨道冻结统一的 14 态论文状态枚举（`DRAFT`、`PENDING_SCHOOL`、`RETURNED`、`SUBMITTED`、`NOT_SAMPLED`、`SAMPLED`、`REVIEWING`、`REVIEWED_PENDING`、`PASSED`、`FAILED`、`RECHECK_APPLIED`、`RECTIFYING`、`RECTIFIED`、`RECTIFIED_CLOSED`），取消 `RETURNED -> DRAFT` 歧义双路径，并强制校验流转合法性与触发主体。

#### Scenario: 合法角色按状态机推进论文状态
- **GIVEN** 一篇处于 `PENDING_SCHOOL` 状态的论文属于某学校教务处的本校范围
- **WHEN** 教务处执行校级审核通过操作
- **THEN** 状态机允许其流转至 `SUBMITTED`，并拒绝直接跳步至 `REVIEWING` 或 `PASSED`

#### Scenario: 非法跳步状态流转被状态机拒绝
- **GIVEN** 一篇论文当前处于 `DRAFT` 状态（尚未提交教务处审核）
- **WHEN** 评估院抽检或专家派发流程尝试将其变更为 `SAMPLED` 或 `REVIEWING`
- **THEN** 系统 MUST 拒绝该流转并返回 HTTP `409` 及业务冲突错误码 `code = 40901`

#### Scenario: 抽检落选进入未抽中终态且支持未派发批次作废回退
- **GIVEN** 一批处于 `SUBMITTED` 状态的论文参与省级抽检，部分命中 `SAMPLED`、其余未命中落入 `NOT_SAMPLED`
- **WHEN** 该批次内所有抽中论文在 `review_assignments` 中均无任何历史派发记录且仍处于 `SAMPLED`，评估院管理员执行作废批次操作
- **THEN** 状态机允许将该批次的 `SAMPLED` 与 `NOT_SAMPLED` 论文统一回退至 `SUBMITTED`；一旦任一论文曾被派发过（即使初审失败复审回到 `SAMPLED`）则拒绝回退并返回 `40901`

#### Scenario: 退回论文禁止回退草稿且整改须经教务处验收归档
- **GIVEN** 论文 A 处于 `RETURNED` 状态，论文 B 处于二级学院提交整改后的 `RECTIFIED` 状态
- **WHEN** 学院尝试将论文 A 流转回 `DRAFT`，或教务处对论文 B 执行整改验收通过/退回重改
- **THEN** `RETURNED -> DRAFT` MUST 被拒绝（`40901`），而教务处可将 `RECTIFIED` 验收推进至终态 `RECTIFIED_CLOSED` 或退回至 `RECTIFYING`

## ADDED Requirements

### Requirement: 统一状态流转服务与强制审计日志写入
系统所有论文状态变更 MUST 统一经由公共状态流转服务在同一数据库事务内完成，自动将 `actor_user_id`、`actor_role`、`from_status`、`to_status`、变更原因、请求路径与客户端 IP 写入 `audit_logs`（带独立 `created_at` 时间索引）。

#### Scenario: 论文状态合法变更自动生成审计记录
- **GIVEN** 教务处用户对本校一篇 `PENDING_SCHOOL` 论文执行退回操作并附上退回原因
- **WHEN** 公共状态流转服务将论文状态更新为 `RETURNED` 并提交事务
- **THEN** `audit_logs` 表同步新增一条包含原状态 `PENDING_SCHOOL`、目标状态 `RETURNED`、操作人标识与退回原因的审计记录

### Requirement: 评价等级标准枚举与中英文展示映射契约
系统 MUST 依据模板 `pass_score` 与标准 JSON 对象 `grade_thresholds_json`（固定 `"A"/"B"/"C"/"D"` 四键且严格满足 `max_score >= A > B > C == pass_score > D == 0`，杜绝既判 D 又通过或低分无兜底）动态判定合格与等级；多专家均值先按 Decimal `ROUND_HALF_UP` 舍入至 2 位小数后再统一判定，一票否决固定判 `D` 且归零。

#### Scenario: 通用百分制模板按动态阈值映射等级与中文标签
- **GIVEN** 某论文绑定通用百分制评审模板（`pass_score = 60`、`{"A":90,"B":75,"C":60,"D":0}`），两专家分别打 `59.99` 与 `60.00`（原始均值 `59.995`），或另一篇触发一票否决
- **WHEN** 调用公共等级映射契约执行 `ROUND_HALF_UP` 舍入并判定
- **THEN** `59.995` 先舍入为 `60.00` 并统一映射为合格、代码 `C`（一般）供页面/快照/PDF 一致输出；一票否决固定映射为不合格、代码 `D` 且归零；若模板配置 `C != pass_score` 或 `D != 0` 则被拒绝（`42200`）

#### Scenario: 临床医学与护理学 9/8/7/5 特殊分制按模板阈值准确判定合格与不合格
- **GIVEN** 某临床医学论文绑定 `pass_score = 7.00`、`grade_thresholds_json = {"A": 9, "B": 8, "C": 7, "D": 0}` 的特殊分制模板
- **WHEN** 专家评议总分分别为 `7.00` 与 `5.00`
- **THEN** `7.00` 判定为合格且映射为等级 `C`（一般），`5.00` 判定为不合格且映射为等级 `D`（不合格），绝不因小于 `60` 被误判为不合格
