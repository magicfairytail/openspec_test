# rbac-and-org-scope Specification

## Purpose

定义四川省评估院本科论文抽检系统面向 5 类核心角色（评估院管理员、学校教务处、学校二级学院、专家组组长、普通评审专家）的 RBAC 角色访问控制、三级组织数据范围隔离校验以及首次登录强制初始化守卫规范。

## Requirements

### Requirement: 五类核心角色 RBAC 权限隔离
系统 MUST 在所有受保护后端接口及前端路由上强制执行基于角色的访问控制（`institute_admin`、`academic_affairs`、`college`、`expert_leader`、`expert`），确保任何角色只能调用明确授权给本角色的功能接口。

#### Scenario: 合法角色访问授权端点成功
- **GIVEN** 某用户以 `academic_affairs`（学校教务处）角色持有有效 JWT 访问令牌
- **WHEN** 该用户请求仅允许 `academic_affairs` 访问的端点或 `/api/v1/auth/me`
- **THEN** 系统校验角色通过并正常处理业务请求

#### Scenario: 非授权角色越权调用其他轨道接口被拒绝
- **GIVEN** 某用户以 `college`（学校二级学院）角色持有有效 JWT 访问令牌
- **WHEN** 该用户直接调用仅限 `institute_admin`（评估院）或 `expert_leader`（专家组组长）访问的后端 API
- **THEN** 系统 MUST 返回 HTTP `403`（`code = 40300`），且不执行任何数据读取或写入

### Requirement: 省-校-院三级组织数据范围强制隔离
系统数据范围守卫 MUST 根据当前登录用户的角色与组织绑定关系强制校验目标资源归属：`institute_admin` 可访问全省数据；`academic_affairs` 仅可访问所属 `school_id` 下数据；`college` 仅可访问所属 `school_id` 且 `college_id` 下数据；`expert` 与 `expert_leader` 仅可访问其获授权/被指派范围数据。

#### Scenario: 二级学院尝试越权访问同校其他学院数据被拒绝
- **GIVEN** A 学院用户（`school_id = 1, college_id = 10`）请求读取或修改属于 B 学院（`school_id = 1, college_id = 11`）的论文或业务资源
- **WHEN** 服务端执行 `college` 组织数据范围守卫校验
- **THEN** 系统 MUST 拒绝请求并返回 HTTP `403`（`code = 40300`）

#### Scenario: 学校教务处尝试越权访问其他高校数据被拒绝
- **GIVEN** 甲校教务处用户（`school_id = 1`）尝试查询、审核或导出乙校（`school_id = 2`）的学院或论文资源
- **WHEN** 服务端执行 `school` 组织数据范围守卫校验
- **THEN** 系统 MUST 拒绝请求并返回 HTTP `403`（`code = 40300`）

#### Scenario: 评估院管理员合法查看跨高校全局数据
- **GIVEN** 四川省评估院管理员（`role = institute_admin`）请求访问任意高校或学院范围的抽检监管资源
- **WHEN** 服务端执行组织数据范围守卫校验
- **THEN** 系统判定其具备全省范围权限并允许访问

### Requirement: 教务处与专家首次登录强制初始化守卫
对于 `is_first_login = true` 的学校教务处账号（未填写学校基本信息）及专家/专家组组长账号（未完善个人档案或未修改初始密码），系统 MUST 拦截其对常规业务接口与常规工作台页面的访问，仅放行身份查询、退出登录及对应的首次初始化提交接口，直至初始化完成。

#### Scenario: 首次登录的教务处用户访问常规业务接口被拦截
- **GIVEN** 某 `academic_affairs` 账号首次登录，其 `is_first_login = true`（尚未提交学校基本信息）
- **WHEN** 该用户直接调用论文审核或学院管理等常规业务接口
- **THEN** 系统 MUST 返回 HTTP `403`（`code = 40301`，“请先完善学校基本信息”），前端路由守卫将其锁定在首次学校信息填写流程

#### Scenario: 首次登录的专家账号访问评审主页接口被拦截
- **GIVEN** 某 `expert` 或 `expert_leader` 账号首次登录，`is_first_login = true`
- **WHEN** 该用户尝试直接访问论文评审列表接口
- **THEN** 系统 MUST 返回 HTTP `403`（`code = 40301`，“请先完善专家基本信息并修改初始密码”），前端将其锁定在首次信息完善与改密页面

#### Scenario: 完成首次初始化后自动解除拦截
- **GIVEN** 某首次登录用户已通过对应初始化流程提交完备信息（且专家完成改密并重新登录），数据库标记 `is_first_login = false`
- **WHEN** 该用户再次登录并访问本角色常规工作台与业务接口
- **THEN** 系统不再弹出首次引导拦截，正常放行所有已授权业务操作
