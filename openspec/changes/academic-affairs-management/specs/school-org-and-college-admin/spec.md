# Spec Delta

## Purpose

定义学校教务处补全含标准市州编码的学校权威档案、日常维护学校信息，以及在本校数据范围内管理二级学院和院级账号（含强制首登改密触发）的行为规范。

## ADDED Requirements

### Requirement: 教务处学校档案补全（含市州编码）与日常维护
系统 SHALL 允许已完成初始密码修改的 `academic_affairs` 用户补全评估院预建的学校空壳档案（必填省份、四川省 21 市州编码 `city_code`、市区详细地址、学校名称、大于 0 的学生人数）；提交后 MUST 将 `schools.profile_completed` 置为 `true` 解除学校信息初始化拦截，且后续重置密码仅置 `must_change_password = true` 不清空已完善的学校档案。

#### Scenario: 教务处补全含市州编码的学校信息后解除档案拦截
- **GIVEN** 某新建 `academic_affairs` 账号已完成初始密码修改，所属学校 `profile_completed = false`
- **WHEN** 用户提交 `city_code = "510700"`（绵阳市）、详细地址、学校名称与学生人数 `26000`
- **THEN** 系统更新 `schools` 记录并将 `profile_completed` 置为 `true`，后续访问本校审核与学院管理接口全部正常放行

### Requirement: 本校二级学院与院级强制改密账号管理
系统 SHALL 仅允许 `academic_affairs` 在所属 `school_id` 范围内增改启停二级学院，并管理本校 `college` 院级账号（新建/重置生成 10 位强随机 72h 临时密码并置 `must_change_password = true`+解锁登录锁；支持对本校院级账号执行“强制下线”仅自增 `token_version`）；手机号与邮箱加密落库并脱敏返回。

#### Scenario: 教务处为本校新建院级账号并支持对本校院级账号强制下线
- **GIVEN** 四川示例大学教务处用户（`school_id = 1`）已登录
- **WHEN** 用户创建“数学学院”及院级账号 `math_scu`，后续对该院级账号执行“强制下线”
- **THEN** 新建返回一次性 72h 随机临时密码（`must_change_password = true`）；强制下线仅自增 `token_version` 使该院级账号旧令牌秒级返回 `401`，不重置密码也不影响他校账号

#### Scenario: 教务处跨校操作其他高校学院或账号被拒绝
- **GIVEN** 甲校教务处（`school_id = 1`）尝试修改乙校（`school_id = 2`）的学院或账号
- **WHEN** 服务端执行 `assert_school_scope` 校验
- **THEN** 系统 MUST 返回 HTTP `403`（`code = 40300`）
