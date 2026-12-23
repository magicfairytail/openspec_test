# Spec Delta

## Purpose

定义学校教务处补全含标准市州编码的学校权威档案、维护学校信息，以及在本校数据范围内管理二级学院和院级账号、临时密码与强制下线的外部行为规范。

## ADDED Requirements

### Requirement: 学校档案仅对教务处开放并按本校范围读写

系统 SHALL 仅允许已完善本人登录状态的 `academic_affairs` 读取、补全和维护所属学校档案；学校档案未完善时，教务处 MUST 仍可调用档案接口，但学院、账号、校审、结果、整改接口 MUST 返回 `40301`。其他角色访问 MUST 返回 `40300`，服务端 MUST 以登录身份确定学校，不能借请求参数读写他校档案。

#### Scenario: 教务处在完成初始改密后补全学校档案并解锁业务接口

- **GIVEN** 某学校 `profile_completed = false`，本校 `academic_affairs` 已完成初始密码修改
- **WHEN** 用户读取档案并提交合法的市州、地址、校名与学生人数
- **THEN** 系统返回本校档案且更新成功；随后学院、校审等受拦截接口可正常访问

#### Scenario: 其他角色或档案未完善时越界访问被拒绝

- **GIVEN** 用户为 `college`、`institute_admin` 等其他角色，或为档案未完善的 `academic_affairs`
- **WHEN** 对学校档案或受初始化拦截的业务接口发起请求
- **THEN** 其他角色读写档案返回 HTTP `403`、`code = 40300`；档案未完善的教务处访问受拦截业务接口返回 `40301`

### Requirement: 学校档案字段校验与完善状态

系统 SHALL 要求更新学校档案时 `province`、`city_code`、`city_address`、`school_name` 去空格后非空，`city_code` 属于四川 21 市州，`student_count` 为处于 `1..2_147_483_647` 范围内的正整数；任一非法 MUST 返回 `42200` 且不修改记录。合法更新 MUST 保存全部字段并将 `profile_completed` 置为 `true`，之后的合法维护 MUST 保持该标记为 `true`。

#### Scenario: 非法市州或学生人数被拒绝且不误置完善状态

- **GIVEN** 所属学校 `profile_completed = false`
- **WHEN** 教务处提交 `city_code = "999999"`、空白校名，或 `student_count` 为 `0`、负数、超过 `2_147_483_647` 的值
- **THEN** 系统返回 HTTP `422`、`code = 42200`，原档案不变且 `profile_completed` 仍为 `false`

#### Scenario: 首次合法补全及后续日常修改均保持已完善

- **GIVEN** 所属学校档案未完善或已完善
- **WHEN** 教务处先以四川市州编码 `510700`、合法地址、校名和 `student_count = 1` 提交，随后修改地址或将 `student_count` 更新为 `2_147_483_647`
- **THEN** 两次合法更新均成功并返回更新后的档案，`profile_completed` 始终为 `true`

### Requirement: 本校学院列表与新建

系统 SHALL 允许 `academic_affairs` 分页查询本校学院并可按 `keyword`、`status` 过滤；新建时 `college_code`、`college_name` 去空格后必填，`contact_name`、`contact_phone` 可选。学院编码 MUST 在本校唯一、他校可复用；重复 MUST 返回 `40900`，字段非法 MUST 返回 `42200`，新建成功默认启用并归属登录教务处的学校。

#### Scenario: 教务处查询并新建学院，编码仅校内唯一

- **GIVEN** 甲校教务处已登录，甲校内不存在编码 `MATH`
- **WHEN** 新建 `MATH` 数学学院并查询学院列表，乙校随后也新建 `MATH`
- **THEN** 两校新建均成功，甲校列表只含甲校学院且新学院状态为启用；甲校再次新建 `MATH` 返回 `40900`

### Requirement: 本校学院编辑、启停与会话吊销级联

系统 SHALL 允许 `academic_affairs` 编辑本校学院的 `college_name`、`contact_name`、`contact_phone` 和 `status`，并启停学院；`college_code` 创建后不可编辑，`school_id` 亦不可改，更新请求携带 `college_code`、`school_id` 或其他只读/未知字段 MUST 返回 `42200`。新建时编码在本校重复 MUST 返回 `40900`；目标不存在返回 `40400`，目标属于他校返回 `40300`。停用学院 MUST 在同一事务内停用该学院全部启用中的 `college` 账号并自增其令牌版本；重新启用 MUST 只恢复学院本身，不自动恢复其账号。

#### Scenario: 停用学院级联停用院级账号并区分旧令牌生命周期

- **GIVEN** 本校某启用学院有 2 个启用中的院级账号（均持有停用前签发的有效令牌），另有 1 个已停用账号
- **WHEN** 教务处先停用该学院，随后仅重新启用学院，再分别重新启用这 2 个账号
- **THEN** 停用学院使学院及 2 个启用账号被停用、这 2 个账号的 `token_version` 各增 1，停用期间它们的旧令牌访问均返回 HTTP `403`、业务码 `40300`；已停用账号不被重复处理；仅重新启用学院后 2 个账号仍保持停用，同一旧令牌仍返回 HTTP `403`、业务码 `40300`；账号本身重新启用后，同一旧令牌因 `token_version` 已变化返回 HTTP `401`、业务码 `40100`，用户必须重新登录

#### Scenario: 学院编码创建后不可编辑

- **GIVEN** 甲校已存在编码为 `MATH` 的启用学院
- **WHEN** 教务处尝试通过更新请求将 `college_code` 改为 `PHY` 或修改 `school_id`，随后仅更新学院名称、联系人和联系电话
- **THEN** 携带 `college_code` 或 `school_id` 的请求均返回 `42200` 且学院记录不变；仅更新其他字段成功且 `college_code` 保持 `MATH`

### Requirement: 新建本校院级强制改密账号

系统 SHALL 仅允许 `academic_affairs` 为所属学校且启用中的学院新建账号，服务端固定其角色为 `college`、学校为登录学校、初始状态为启用。`username`、非空 `real_name`、`college_id` 必填，可选手机号或邮箱须格式合法并全局唯一；失败时非法输入返回 `42200`、重复返回 `40900`、学院停用返回 `40901`。新建 MUST 生成 10 位随机高强度临时密码并只保存哈希、置 `must_change_password = true`、有效期 72 小时。

#### Scenario: 新建账号仅一次返回临时密码且必须首登改密

- **GIVEN** 甲校教务处在本人启用的学院下新建院级账号 `math_teacher`
- **WHEN** 创建请求成功，且后续查询账号列表
- **THEN** 创建响应返回一次 10 位临时密码与过期时间，库内只存密码哈希且账号角色为 `college`、学校为甲校、`must_change_password = true`；列表不再返回该明文，用户用临时密码登录后必须改密

#### Scenario: 重复标识、停用学院或跨角色新建被拦截

- **GIVEN** 已存在相同 `username`、手机号或邮箱的账号，或目标学院已停用
- **WHEN** 教务处提交新建账号请求
- **THEN** 重复标识返回 `40900`，停用学院返回 `40901`，不产生账号且不返回任何伪造临时密码

### Requirement: 院级账号分页列表只返回脱敏信息

系统 SHALL 允许 `academic_affairs` 分页查询本校 `college` 账号，可按 `college_id`、`status`、`keyword` 过滤；必须返回账号标识、用户名、姓名、所属学院、启停状态、是否仍需首次改密及脱敏手机号、邮箱。列表和错误响应 MUST NOT 返回密码哈希、临时密码、完整手机号或完整邮箱，他校账号 MUST NOT 出现在结果中。

#### Scenario: 账号列表脱敏且严格限本校

- **GIVEN** 甲、乙两校均有绑定手机号和邮箱的院级账号
- **WHEN** 甲校教务处查询账号列表及按状态、姓名、学院筛选
- **THEN** 仅返回甲校符合条件的账号，手机号与邮箱为脱敏值，响应不含密码哈希或明文临时密码

### Requirement: 院级账号编辑、启停与凭据边界

系统 SHALL 允许 `academic_affairs` 仅编辑本校院级账号的非空 `real_name` 与 `status`；所属 `college_id` 创建后不可编辑，`username`、角色、所属学校、手机号、邮箱、密码等只读或未知字段 MUST NOT 经该接口修改，提交上述字段 MUST 返回 `42200`。账号由停用重新启用时，所属学院须仍为本校启用学院，否则停用学院返回 `40901`。账号由启用改为停用 MUST 自增 `token_version` 并写审计；重新启用 MUST 不重置密码、不改临时密码有效期、不自动清除强制改密标记。

#### Scenario: 停用账号立即失效而重新启用不绕过首登改密

- **GIVEN** 本校某已启用院级账号持有停用前签发的有效令牌，且 `must_change_password = true`
- **WHEN** 教务处停用该账号，随后重新启用
- **THEN** 停用期间账号不能登录，同一旧令牌访问返回 HTTP `403`、业务码 `40300`；账号本身重新启用后仍须完成首次改密，原密码哈希不变，且同一旧令牌因 `token_version` 已自增返回 HTTP `401`、业务码 `40100`，用户必须重新登录获取新令牌

#### Scenario: 院级账号所属学院创建后不可编辑

- **GIVEN** 甲校启用学院 X、Y 及 X 下属启用院级账号 U
- **WHEN** 教务处尝试通过更新接口将 U 的 `college_id` 改为 Y，或修改 `username`、`role`，随后仅更新 U 的 `real_name`
- **THEN** 携带 `college_id`、`username`、`role` 的更新请求均返回 `42200` 且 U 的所属学院、用户名与角色不变；仅更新 `real_name` 成功且 `college_id` 仍为 X

### Requirement: 重置临时密码的凭据与副作用

系统 SHALL 仅允许 `academic_affairs` 对本校 `college` 账号重置或补发临时密码；目标不存在或为非 `college` 账号统一返回 `40400`，目标为 `college` 但属于他校返回 `40300`。成功 MUST 生成并仅返回一次新的 10 位 72 小时临时密码，存其哈希，自增 `token_version`，清零失败次数与锁定，并置 `must_change_password = true`；不得改变账号状态、所属关系、角色或学校完善标记。

#### Scenario: 重置临时密码解锁账号并使旧密码和旧令牌失效

- **GIVEN** 本校某院级账号处于登录失败锁定，持有旧令牌且旧密码已知，学校 `profile_completed = true`
- **WHEN** 教务处调用重置密码接口
- **THEN** 响应仅本次包含新临时密码及过期时间；旧令牌与旧密码均失效，新临时密码登录后要求改密，失败计数与锁定已清，学校档案完善标记仍为 `true`；再次查询列表不返回新密码

#### Scenario: 非 college 账号被统一拒绝且他校账号不可越权操作

- **GIVEN** 甲校存在非 `college` 的教务处账号 W，乙校存在 `college` 账号 V
- **WHEN** 甲校教务处对 W、V 及一个不存在的账号 ID 分别调用重置密码和强制下线
- **THEN** 对 W 与不存在账号 ID 的请求均返回 `40400`，对 V 的请求返回 `40300`；所有失败请求均不改变密码、`token_version`、锁定状态或学校档案，也不写成功审计

### Requirement: 强制下线只吊销会话

系统 SHALL 仅允许 `academic_affairs` 对本校 `college` 账号执行强制下线；目标不存在或为非 `college` 账号统一返回 `40400`，目标为 `college` 但属于他校返回 `40300`。成功 MUST 仅自增目标账号 `token_version` 并写审计；不得更换密码、改变 `must_change_password`、临时密码有效期、账号状态、锁定状态或学校档案，也不得影响其他账号的会话。

#### Scenario: 强制下线后原密码可重新登录且密码标记未变

- **GIVEN** 本校某启用院级账号已正常改密、无强制改密标记，持有有效访问和刷新令牌
- **WHEN** 教务处对其执行强制下线并查询账号
- **THEN** 旧访问与刷新令牌均失效返回 `401`，密码哈希、`must_change_password` 与其他账号令牌均未改变，原密码可重新登录

### Requirement: 组织与账号变更留下无敏感信息的审计记录

系统 SHALL 对成功的学校档案更新、学院新建/编辑/启停、院级账号新建/编辑/启停、临时密码重置、强制下线写入审计记录，包含操作人、动作、目标类型与标识、结果及时间；成功业务变更与审计 MUST 同事务提交。审计 MUST NOT 保存临时密码明文、密码哈希或完整手机号、邮箱；失败请求 MUST NOT 留下成功审计。

#### Scenario: 变更成功可追溯且审计不泄露凭据

- **GIVEN** 教务处依次完成一次学院启停、一次创建账号和一次重置密码
- **WHEN** 审计日志被查询用于追溯
- **THEN** 每项成功操作均有对应操作人、目标和动作，审计中不含临时密码、密码哈希或完整联系方式；被拒绝的重复创建没有成功审计
