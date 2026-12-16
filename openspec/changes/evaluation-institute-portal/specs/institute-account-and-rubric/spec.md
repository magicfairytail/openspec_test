# Spec Delta

## Purpose

定义四川省评估院管理员在账号与权限中心对高校教务处、专家组组长、普通专家与管理员账号的创建、授权、启停和重置密码行为，以及对评审指标体系模板与学科特殊分值规则的配置规范。

## ADDED Requirements

### Requirement: 评估院账号中心全生命周期管理
系统 SHALL 仅允许 `institute_admin` 角色创建、分页查询、修改角色/状态及重置密码（教务处、专家组组长、普通评审专家、管理员账号）；创建教务处账号时 MUST 绑定所属高校记录，创建专家或组长账号时 MUST 初始化 `expert_profiles` 并标记 `is_first_login = true`。

#### Scenario: 评估院管理员创建高校教务处账号与专家账号成功
- **GIVEN** 当前登录用户为 `institute_admin`
- **WHEN** 管理员提交新高校名称/代码与教务处账号信息，或提交新普通专家的手机号/邮箱/专业领域信息
- **THEN** 系统返回 HTTP `200`，生成对应用户与组织/专家档案记录，手机号加密落库且接口仅返回脱敏值，`is_first_login` 为 `true`，并写入审计日志

#### Scenario: 非评估院角色访问账号中心被拒绝
- **GIVEN** 当前登录用户为 `academic_affairs`、`college`、`expert_leader` 或 `expert`
- **WHEN** 其尝试调用任意 `/api/v1/institute/accounts` 接口
- **THEN** 系统 MUST 返回 HTTP `403`（`code = 40300`）

#### Scenario: 管理员禁用账号或重置初始密码即时生效
- **GIVEN** 系统中存在已启用的普通专家账号 `expert_01`
- **WHEN** `institute_admin` 禁用该账号或将其密码重置为初始密码
- **THEN** 该账号状态更新生效，重置密码后 `is_first_login` 恢复为 `true` 且其原有 JWT 令牌立即失效

### Requirement: 评审指标体系模板与学科特殊分值配置
系统 SHALL 仅允许 `institute_admin` 创建、编辑、启停评审指标模板（`review_rubrics`）及其一级指标、二级评议要素与分值权重（`review_rubric_items`），支持配置学科特殊分值/等级映射规则（如临床医学、护理学类）并保证始终存在启用中的默认模板。

#### Scenario: 创建包含一二级指标的 100 分评审模板并设为默认
- **GIVEN** 当前登录用户为 `institute_admin`
- **WHEN** 管理员提交模板名称、学科类别、总分 `100`、特殊等级规则及所有二级指标分值之和等于总分的指标清单，并勾选设为默认
- **THEN** 系统保存模板与全部指标项，取消原默认模板标记，后续专家端评审可按学科或默认模板加载对应评议要素

#### Scenario: 二级指标分值总和与模板总分不匹配时被拒绝
- **GIVEN** `institute_admin` 提交评审模板总分为 `100`，但其二级评议要素满分之和为 `85`
- **WHEN** 系统校验模板配置合法性
- **THEN** 系统 MUST 拒绝保存并返回 HTTP `422`（`code = 42200`）提示分值合计与模板总分不一致
