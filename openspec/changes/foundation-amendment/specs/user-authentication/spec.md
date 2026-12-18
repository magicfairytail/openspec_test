# Spec Delta

## MODIFIED Requirements

### Requirement: 密码强度分级校验与安全修改
系统 MUST 对任意角色设置或修改的新密码校验长度边界（`8 <= 字符数 <= 64` 且 UTF-8 字节数 `<= 72`，防止 bcrypt 截断）并判定强度等级（`low`/`medium`/`high`），拒绝 `low` 强度或超长密码；修改密码成功后 MUST 立即失效旧令牌并引导重新登录。

#### Scenario: 提交低强度密码被拒绝
- **GIVEN** 用户在首次改密、密码修改或忘记密码重置流程中输入纯数字或长度不足 8 位的低强度密码
- **WHEN** 用户提交新密码
- **THEN** 系统判定强度为 `low` 并拒绝保存，返回 HTTP `422` 及明确提示“密码强度为低，需包含字母、数字或符号组合且达到中及以上强度”

#### Scenario: 提交超过 72 字节密码被拒绝
- **GIVEN** 用户提交 UTF-8 编码超过 72 字节的超长新密码
- **WHEN** 服务端执行密码边界校验
- **THEN** 系统 MUST 返回 HTTP `422`（`code = 42200`）拒绝保存，避免 bcrypt 静默截断

#### Scenario: 修改密码成功后强制重新登录
- **GIVEN** 已登录用户输入正确原密码及符合 `medium` 或 `high` 强度的新密码与一致的确认密码
- **WHEN** 系统保存新密码哈希
- **THEN** 系统更新 `password_hash`、清除 `must_change_password` 标记并使旧会话失效，前端提示修改成功并跳转至登录页要求使用新密码重新登录

### Requirement: 敏感身份信息加密存储与脱敏输出
系统 MUST 统一支持最长 `254` 字符邮箱输入并将 `sys_users.email_enc` 设为 `VARCHAR(512)`（容纳实测 420 字符 Fernet 密文），对 `phone_hash`、`email_hash` 与 `expert_profiles.id_card_hash` 建立数据库唯一约束；`verification_codes.target` 对手机和邮箱均规范化后存 HMAC-SHA256 哈希，默认响应与日志全量脱敏。

#### Scenario: 查询个人信息接口返回脱敏敏感字段
- **GIVEN** 某专家账号已保存手机号、254 字节长邮箱、身份证号和银行卡号，并申请邮箱验证码
- **WHEN** 系统落库保存、查询信息及校验另一专家重复绑定相同身份证号
- **THEN** 254 字节邮箱经认证/登录/发码模型均放行且 420 字符密文无损写入 `VARCHAR(512)`，`verification_codes.target` 存 HMAC 哈希不含明文邮箱，重复身份证号被唯一约束拦截返回 `40900`

## ADDED Requirements

### Requirement: 令牌版本号、操作权限与强制下线/重置密码边界
系统 MUST 在 `sys_users` 维护 `token_version` 并写入 JWT Claim：`institute_admin` 可对全平台非本人账号、`academic_affairs` 仅可对本校 `college` 账号执行“强制下线”（仅自增 `token_version`，不改密码与档案）或“重置/补发临时密码”（刷新 72h 密码 + 自增 `token_version` + 解除登录锁 + 置 `must_change_password=true`，不改 `profile_completed`）。

#### Scenario: 管理员触发强制下线后目标用户既有令牌秒级失效且原密码不变
- **GIVEN** 某用户已登录并持有未过期的 `access_token` 与 `refresh_token`
- **WHEN** `institute_admin`（或对本校学院账号的 `academic_affairs`）对其执行“强制下线”使 `token_version` 自增
- **THEN** 该用户原有令牌访问或续期均立即返回 HTTP `401`（`code = 40100`），但密码、`must_change_password` 与 `profile_completed` 均保持不变；若管理员尝试对自己执行强制下线则被拒绝（`40000`）

### Requirement: 随机初始临时密码、72小时失效与按用途拆分的邮件/短信网关
系统创建或重置账号 MUST 生成 10 位强随机临时密码设 72h 过期（响应一次性展示供无手机/邮箱账号线下交付），过期拒登（`40300`）；提供 `SmtpEmailProvider` 与 `HttpSmsProvider`：**新手机号绑定验证严禁降级（无短信网关须拒绝并保留原号）；忘记密码仅走已绑定可用渠道（绝不走站内信）；仅普通业务通知允许短信降级至站内信+SMTP**。

#### Scenario: 初始临时密码超过 72 小时未修改被拒绝登录
- **GIVEN** 某新创建或已重置密码的账号处于 `must_change_password = true` 且 `initial_password_expires_at` 已早于当前时间
- **WHEN** 该账号尝试使用过期临时密码登录系统
- **THEN** 系统 MUST 拒绝登录并返回 HTTP `403`（`code = 40300`），提示“临时密码已失效，请联系上级管理员重新补发”

#### Scenario: 短信不可用时绑定新手机号被拒绝且普通业务通知降级至站内信与邮件
- **GIVEN** 生产环境已配置 `SmtpEmailProvider` 但未配置可用外部短信网关凭据
- **WHEN** 专家尝试换绑新手机号请求短信验证码，以及组长派发论文触发普通业务通知
- **THEN** 换绑新手机号 MUST 拒绝发码（返回 `50300`/`40000` 并保留原手机号，绝不用站内信或邮件替代证明新号持有）；普通业务通知则记录告警并自动通过站内信 + SMTP 邮件双通道送达
