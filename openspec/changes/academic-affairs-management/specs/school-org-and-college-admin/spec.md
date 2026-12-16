# Spec Delta

## Purpose

定义学校教务处用户在首次登录时强制完善学校基本信息、日常维护学校档案，以及在本校数据范围内管理二级学院和院级填报账号的行为与隔离规范。

## ADDED Requirements

### Requirement: 教务处首次登录学校信息强制完善与日常维护
系统 SHALL 允许处于首次登录状态（`is_first_login = true`）的 `academic_affairs` 用户访问学校信息查询与保存接口；提交完整学校信息（省份、市区地址、学校名称、大于 0 的学生人数）后，系统 MUST 持久化至所属 `schools` 记录并将 `profile_completed` 置为 `true`、将用户 `is_first_login` 置为 `false` 解除后续页面与接口拦截。

#### Scenario: 首次登录教务处提交学校基本信息成功解除拦截
- **GIVEN** 某 `academic_affairs` 账号首次登录，`is_first_login = true`，访问常规业务接口返回 `40301`
- **WHEN** 用户在首次引导弹窗/学校信息页填写省份“四川省”、市区地址“成都市成华区”、学校名称“成都理工示例大学”、学生人数 `26000` 并点击确认保存
- **THEN** 系统返回 HTTP `200`，更新 `schools` 记录且 `is_first_login` 变为 `false`，后续访问校级审核与学院管理接口全部正常放行

#### Scenario: 教务处日常修改本校学校信息成功
- **GIVEN** 已完成初始化的 `academic_affairs` 用户进入“学校信息”页面
- **WHEN** 用户修改市区地址或学生人数并点击保存
- **THEN** 系统更新该用户所属 `school_id` 的学校记录并返回最新信息，不改变其他高校数据

### Requirement: 本校二级学院与院级填报账号管理
系统 SHALL 仅允许 `academic_affairs` 在所属 `school_id` 范围内创建、查询、编辑、启停二级学院（`colleges`），并为本校下属二级学院创建、启停及重置密码院级账号（`role = college`，强制绑定 `school_id` 与对应 `college_id`）；严禁操作或查看其他高校的学院与账号。

#### Scenario: 教务处为本校新建二级学院并分配院级账号成功
- **GIVEN** 四川示例大学教务处用户（`school_id = 1`）已登录
- **WHEN** 用户创建学院代码 `MATH01`、“数学学院”并为其创建账号 `math_scu`
- **THEN** 系统创建归属于 `school_id = 1` 的学院与 `role = college` 账号（密码 bcrypt 哈希存储），返回账号列表时手机号保持脱敏

#### Scenario: 教务处尝试修改或跨校操作其他高校学院被拒绝
- **GIVEN** 甲校教务处用户（`school_id = 1`）尝试编辑乙校（`school_id = 2`）的二级学院或为其创建账号
- **WHEN** 服务端执行 `assert_school_scope` 校验
- **THEN** 系统 MUST 返回 HTTP `403`（`code = 40300`），且不修改任何数据库记录
