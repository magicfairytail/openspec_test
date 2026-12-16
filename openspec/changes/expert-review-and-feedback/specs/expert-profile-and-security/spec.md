# Spec Delta

## Purpose

定义普通评审专家与专家组组长首次登录时强制完善个人及结算档案并修改初始密码，以及在日常个人中心脱敏维护资料、换绑安全手机号（短信验证码）与邮箱的行为规范。

## ADDED Requirements

### Requirement: 专家首次登录强制完善信息与高强度改密重登
系统 SHALL 允许 `is_first_login = true` 的 `expert` 或 `expert_leader` 角色调用首次初始化提交接口；提交时 MUST 同时校验专家姓名、所属组织、职称、银行卡号、开户行、身份证号非空，以及新密码强度达到 `medium` 及以上且与确认密码一致；成功后密文存储敏感字段、标记 `profile_completed = true` 与 `is_first_login = false`，并使旧 JWT 立即失效要求重新登录。

#### Scenario: 首次登录专家提交完整档案与中及以上强度新密码成功
- **GIVEN** `expert_new` 首次登录（`is_first_login = true`），访问评审主页返回 `40301`
- **WHEN** 该专家提交完整姓名、所属组织、职称、银行卡号、开户行、身份证号与符合 `medium` 强度的新密码
- **THEN** 系统返回 HTTP `200` 且 `relogin_required = true`，身份证与银行卡密文落库、`is_first_login` 置为 `false`，旧令牌失效，使用新密码重登后可正常进入评审主页

#### Scenario: 首次初始化提交低强度密码被拒绝
- **GIVEN** `expert_new` 在首次初始化表单中填写低强度密码（如 `123456`）
- **WHEN** 用户点击确认提交
- **THEN** 系统 MUST 返回 HTTP `422`（`code = 42200`）提示提升密码强度至中及以上，且保持 `is_first_login = true`

### Requirement: 专家个人中心脱敏维护与手机邮箱安全换绑
系统 SHALL 允许已初始化的 `expert` 与 `expert_leader` 查看和更新本人档案（银行卡号、身份证号、手机号在响应中均 MUST 脱敏展示），并通过短信验证码（`purpose = bind_phone`）完成安全手机号换绑及通过邮箱验证码（`purpose = bind_email`）完成邮箱换绑。

#### Scenario: 专家通过短信验证码成功换绑安全手机号
- **GIVEN** 已登录专家 `expert_01` 请求向新手机号 `13900009999` 发送换绑短信验证码
- **WHEN** 专家提交新手机号与有效验证码确认绑定
- **THEN** 系统核销该一次性验证码，更新加密手机号 `phone_enc` 与 `phone_hash`，个人中心返回 `phone_masked = "139****9999"`

#### Scenario: 验证码错误或重复使用导致手机号换绑失败
- **GIVEN** 专家提交错误或已核销过的短信验证码
- **WHEN** 服务端执行换绑校验
- **THEN** 系统 MUST 返回 HTTP `400`（`code = 40000`），原绑定手机号保持不变
