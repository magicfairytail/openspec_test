# Spec Delta

## MODIFIED Requirements

### Requirement: 教务处与专家首次登录强制初始化守卫
系统 MUST 将首次登录守卫解耦为两级独立检查：① 对任意 `must_change_password = true` 的账号（含评估院、教务处、**二级学院**、专家组长、普通专家新建或重置密码后）强制拦截并要求先修改初始密码；② 改密完成后，对学校未完善（`!school.profile_completed`）的教务处账号及档案未完善（`!expert_profile.profile_completed`）的专家/组长账号继续拦截常规业务接口（返回 `40301`），直至对应档案完善。

#### Scenario: 首次登录的教务处用户访问常规业务接口被拦截
- **GIVEN** 某新建 `academic_affairs` 账号首次登录（或已完成改密但 `school.profile_completed = false`）
- **WHEN** 该用户直接调用论文审核或学院管理等常规业务接口
- **THEN** 系统 MUST 返回 HTTP `403`（`code = 40301`），前端路由守卫按 `onboarding_required_type` 依次引导其完成改密与学校基本信息填写

#### Scenario: 首次登录的专家账号访问评审主页接口被拦截
- **GIVEN** 某 `expert` 或 `expert_leader` 账号首次登录，尚未改密或 `expert_profile.profile_completed = false`
- **WHEN** 该用户尝试直接访问论文评审列表接口
- **THEN** 系统 MUST 返回 HTTP `403`（`code = 40301`），前端将其锁定在首次信息完善与改密流程

#### Scenario: 二级学院新建或重置密码后强制改密，教务处重置密码不重填学校信息
- **GIVEN** 二级学院账号 `cs_new` 处于初始密码态（`must_change_password = true`），或已完成学校信息初始化的教务处账号被管理员重置密码
- **WHEN** 用户登录后尝试访问业务接口
- **THEN** 二级学院与教务处账号均被 `40301`（`onboarding_required_type = "change_password"`）拦截要求改密；教务处改密重登后因 `school.profile_completed = true` 直接放行进入工作台，无需重复填写学校信息

#### Scenario: 完成首次初始化后自动解除拦截
- **GIVEN** 某首次登录用户已完成初始密码修改及角色所需的组织/专家档案初始化
- **WHEN** 该用户登录并访问本角色常规工作台与业务接口
- **THEN** 系统不再弹出首次引导拦截，正常放行所有已授权业务操作
