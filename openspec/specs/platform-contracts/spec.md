# platform-contracts Specification

## Purpose

定义四川省评估院本科论文抽检系统面向全部开发轨道与前端客户端的统一 API 响应信封、分页契约、业务错误码、健康检查行为及全局论文生命周期状态机枚举规范。

## Requirements

### Requirement: 统一 API 响应信封与业务错误码契约
系统所有 `/api/v1/` JSON 接口 MUST 返回统一响应信封 `{ "code", "message", "data" }`；任何角色或未认证调用方在发生参数校验失败、未认证、权限拒绝或系统异常时，系统 SHALL 返回对应 HTTP 状态码及稳定业务错误码，禁止暴露未捕获堆栈。

#### Scenario: 正常业务请求返回统一成功信封
- **GIVEN** 客户端向任意已注册的 `/api/v1/` 业务或健康检查接口发起合法请求
- **WHEN** 服务端成功完成处理并返回响应
- **THEN** HTTP 状态码为 `200`，响应体 JSON 包含 `code = 0`、`message = "ok"` 以及 `data` 字段

#### Scenario: 参数校验失败返回统一错误信封
- **GIVEN** 任意角色客户端向 `/api/v1/` 接口提交缺失必填项或类型非法的请求体
- **WHEN** 服务端执行请求契约校验
- **THEN** HTTP 状态码为 `422`，响应体 JSON 包含非零错误码 `code = 42200`、人类可读中文错误说明 `message` 以及字段错误明细 `data`

#### Scenario: 越权或组织范围不匹配返回统一 403 错误信封
- **GIVEN** 已登录用户（如二级学院或学校教务处）请求不属于其角色或组织数据范围的资源
- **WHEN** 服务端触发权限拒绝异常处理器
- **THEN** HTTP 状态码为 `403`，响应体 JSON 包含 `code = 40300` 及权限不足提示，且不泄露目标组织或论文详情

### Requirement: 统一分页列表查询契约
系统所有列表类 `/api/v1/` 查询接口（覆盖评估院全省、教务处本校、二级学院本院及专家个人任务视图）SHALL 遵循统一分页入参（`page` 默认 1、`page_size` 默认 20 且上限 100）与统一分页响应结构 `{ "items", "total", "page", "page_size" }`。

#### Scenario: 使用默认分页参数查询列表
- **GIVEN** 合法角色调用任意分页查询接口且未传入 `page` 与 `page_size`
- **WHEN** 服务端执行分页查询
- **THEN** 系统按 `page = 1`、`page_size = 20` 返回数据，且 `data` 中包含 `items` 数组与准确总记录数 `total`

#### Scenario: 超过上限的 page_size 请求被拒绝
- **GIVEN** 任意客户端传入 `page_size = 500` 或 `page = 0`
- **WHEN** 服务端校验分页查询参数
- **THEN** 系统拒绝请求并返回 HTTP `422` 与 `code = 42200` 错误信封

### Requirement: 系统健康检查与数据库连通性探测
系统 SHALL 向运维探针及任意未认证调用方提供 `/api/v1/health` 只读健康检查端点，用于验证后端服务存活与 MySQL 数据库连通状态，且不得返回任何敏感配置或业务数据。

#### Scenario: 数据库连接正常时健康检查通过
- **GIVEN** 后端服务已启动且 MySQL 8.0 实例可正常响应连通探针
- **WHEN** 调用方发起 `GET /api/v1/health`
- **THEN** 系统返回 HTTP `200`，响应信封中 `code = 0` 且 `data.status = "healthy"`、`data.database = "up"`

#### Scenario: 数据库不可达时健康检查返回降级错误
- **GIVEN** MySQL 实例暂时中断或无法建立连接
- **WHEN** 调用方发起 `GET /api/v1/health`
- **THEN** 系统返回 HTTP `503`，响应信封中 `code = 50300` 且 `data.database = "down"`，不暴露数据库连接串或密码

### Requirement: 全局论文生命周期状态机与跨轨道合法流转约束
系统 MUST 为评估院、学校教务处、学校二级学院与专家侧冻结统一的论文状态枚举（`DRAFT`、`PENDING_SCHOOL`、`RETURNED`、`SUBMITTED`、`SAMPLED`、`REVIEWING`、`REVIEWED_PENDING`、`PASSED`、`FAILED`、`RECHECK_APPLIED`、`RECTIFYING`、`RECTIFIED`），并强制校验状态流转合法性与角色归属。

#### Scenario: 合法角色按状态机推进论文状态
- **GIVEN** 一篇处于 `PENDING_SCHOOL` 状态的论文属于某学校教务处的本校范围
- **WHEN** 教务处执行校级审核通过操作
- **THEN** 状态机允许其流转至 `SUBMITTED`，并拒绝直接跳步至 `REVIEWING` 或 `PASSED`

#### Scenario: 非法跳步状态流转被状态机拒绝
- **GIVEN** 一篇论文当前处于 `DRAFT` 状态（尚未提交教务处审核）
- **WHEN** 评估院抽检或专家派发流程尝试将其变更为 `SAMPLED` 或 `REVIEWING`
- **THEN** 系统 MUST 拒绝该流转并返回 HTTP `409` 及业务冲突错误码 `code = 40901`
