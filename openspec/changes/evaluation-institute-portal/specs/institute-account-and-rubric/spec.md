# Spec Delta

## Purpose

定义四川省评估院管理员在账号中心对教务处（含市州编码空壳建校）、专家/组长（含所属高校同校回避绑定）、重置密码与一键强制下线的管理规范，以及学科评审指标模板不可变版本化配置规范。

## ADDED Requirements

### Requirement: 评估院账号中心管理、专家高校绑定与强制下线
系统 SHALL 仅允许 `institute_admin` 管理教务处（必选 `city_code` 建空壳校）、专家/组长（必选 `school_id` 或 `is_external=true`）与管理员账号；重置密码生成 72h 随机临时密码+自增 `token_version`+解锁锁定状态且不重置档案；强制下线仅自增 `token_version` 且禁止对本人执行；变更专家 `school_id` 自动撤回在途冲突任务（保留目标评审人数待组长补派）。

#### Scenario: 创建教务处空壳学校与带所属高校的专家账号成功
- **GIVEN** 当前登录用户为 `institute_admin`
- **WHEN** 管理员指定 `city_code = "510100"` 创建新高校教务处账号，或指定所属 `school_id = 1` 创建普通评审专家账号
- **THEN** 系统返回 HTTP `200` 与一次性 10 位随机临时密码及 72 小时失效时间，手机号与邮箱加密落库并脱敏返回，`must_change_password = true`，专家档案准确记录 `school_id = 1`

#### Scenario: 创建校内专家未指定所属高校被拒绝
- **GIVEN** `institute_admin` 创建 `role = expert` 账号且 `is_external = false`，但未传 `school_id`
- **WHEN** 服务端校验同校回避必填约束
- **THEN** 系统 MUST 返回 HTTP `422`（`code = 42200`，“校内专家必须指定所属高校以保障同校回避”）

#### Scenario: 变更专家所属高校自动撤回在途冲突任务并通知组长
- **GIVEN** 专家 E 原属高校 A，且持有高校 B 某论文的在途 `pending` 或 `draft` 评审任务
- **WHEN** `institute_admin` 将专家 E 的所属高校更新为高校 B
- **THEN** 系统自动将该同校冲突在途任务置为 `cancelled`（记录撤回原因“专家所属高校变更触发同校回避”）、写审计日志并调用 `notify_user()` 通知专家组长及时改派，而专家 E 既往已提交的历史评议记录保持只读留存

#### Scenario: 强制下线仅秒级吊销旧令牌且原密码与档案保持不变
- **GIVEN** 某已完成学校信息初始化（`profile_completed = true`）的教务处账号持有有效令牌
- **WHEN** `institute_admin` 对其执行“强制下线”
- **THEN** 仅自增该账号 `token_version` 并写审计日志，其原有访问/刷新令牌立即失效（返回 `401`），但原密码、`must_change_password` 与 `schools.profile_completed` 均保持不变（不会签发临时密码）；管理员若尝试对自己执行强制下线则返回 `40000`

#### Scenario: 重置或补发临时密码重新签发72小时密码并保留已完善档案
- **GIVEN** 某已完成学校信息初始化（`profile_completed = true`）且可能被登录锁定的账号
- **WHEN** `institute_admin` 对其执行“重置/补发临时密码”
- **THEN** 系统生成新 10 位 72h 临时密码（响应一次性展示，供无手机/邮箱账号线下交付）、自增 `token_version` 踢下线、清零登录失败锁并置 `must_change_password = true`，且 `schools.profile_completed` 保持 `true` 不被误重置

#### Scenario: 非评估院角色访问账号中心被拒绝
- **GIVEN** 当前登录用户为 `academic_affairs`、`college`、`expert_leader` 或 `expert`
- **WHEN** 其尝试调用任意 `/api/v1/institute/accounts` 接口
- **THEN** 系统 MUST 返回 HTTP `403`（`code = 40300`）

### Requirement: 评审指标体系模板不可变版本化与动态及格线配置
系统 SHALL 仅允许 `institute_admin` 按标准 `discipline_category` 配置评审模板，MUST 必填 `pass_score` 与标准 JSON 对象 `grade_thresholds_json`（固定含 `"A"/"B"/"C"/"D"` 四键且严格满足 `max_score >= A > B > C == pass_score > D == 0`，杜绝既判 D 又通过），校验一二级权重一致；已被引用模板修改自动生成 `version + 1` 新版保留旧版只读；列表支持标准分页。

#### Scenario: 修改已被引用的评审模板自动生成新版本保护历史证据
- **GIVEN** 模板 v1（`id = 1, version = 1`）已被历史评审任务引用
- **WHEN** `institute_admin` 调整其中某二级指标满分或 `pass_score` 并提交更新
- **THEN** 原 v1 记录保持原分值与及格线不变并转为历史停用态，系统新建 `version = 2, parent_rubric_id = 1` 的新生效模板供后续新派发任务使用

#### Scenario: 配置临床医学特殊分制模板与不合法阈值/权重拦截
- **GIVEN** `institute_admin` 创建临床医学模板（`max_score = 9, pass_score = 7, grade_thresholds_json = {"A":9,"B":8,"C":7,"D":0}`），或提交 `C != pass_score`（如 `C=65, pass_score=60`）、`D != 0`（如 `D=5`）或一级权重与下属二级之和不等的模板
- **WHEN** 系统校验模板配置合法性
- **THEN** 临床医学模板校验通过并持久化；任何违反 `max_score >= A > B > C == pass_score > D == 0` 或权重不匹配的请求 MUST 返回 HTTP `422`（`code = 42200`）
