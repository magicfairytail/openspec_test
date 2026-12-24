# Spec Delta

## Purpose

定义学校教务处在校范围内进行论文校审、查看统一口径统计与已发布评议快照、导出匿名评议 PDF、申请复审、下发整改及验收归档的外部行为规范。

## ADDED Requirements

### Requirement: 教务处可查看并补全本校学校档案

系统 SHALL 允许启用且已修改初始密码的 `academic_affairs` 读取和更新自己的学校档案；首次登录尚未补全档案时也不得阻止读取与首次补全。学校范围 MUST 取自登录身份，MUST NOT 信任请求体或查询参数中的学校标识。响应 MUST 返回 `id`、`school_code`、`school_name`、`province`、`city_code`、`city_address`、`student_count`、`profile_completed`；`school_code` 只读，其他角色访问 MUST 返回 `40300`，尚未改初始密码的访问 MUST 返回 `40301`。

#### Scenario: 首次补全只改本校档案并标记已补全

- **GIVEN** 教务处账号 A 属于甲校，学校档案尚未补全；账号 B 属于乙校，账号 C 为尚未修改初始密码的教务处账号
- **WHEN** A 读取并保存甲校档案，B 读取或更新自己的档案，C 访问档案接口
- **THEN** A 读取到甲校原档案，保存后仅甲校字段变化且 `profile_completed = true`，乙校档案不受影响；B 只能访问乙校；C 返回 `40301`

### Requirement: 学校档案更新须校验四川市州和有效字段

系统 SHALL 要求更新学校档案时提交非空且去空格后不超过 128 字的 `school_name`、位于 `SICHUAN_CITY_CODES` 中的 `city_code`、非空且去空格后不超过 255 字的 `city_address`，以及处于 `1..2_147_483_647` 范围内的正整数 `student_count`。未知字段、空值或非法市州编码 MUST 返回 `42200` 且不修改档案；成功 MUST 在同事务写更新审计并保留审计必需的更新者与时间。已补全档案再次修改时 MUST 保持学校范围隔离且不得清空 `profile_completed`。

#### Scenario: 非四川市州编码或篡改只读字段被拒绝

- **GIVEN** 甲校教务处已登录且学校档案已补全
- **WHEN** 分别提交不在四川 21 市州中的 `city_code`、空校名、`student_count = 0`、负数或 `2_147_483_648`，或附带 `school_code`、`profile_completed` 想篡改只读字段，再提交 `student_count = 1` 的合法档案
- **THEN** 非法请求均返回 `42200`，学校档案与 `profile_completed` 不变且无成功审计；合法请求更新指定字段、写一条更新审计，学校仍为本校

### Requirement: 二级学院仅在本校范围内管理且启停联动院级账号

系统 SHALL 仅允许学校档案已完善的教务处查询、新建和更新本校二级学院，范围 MUST 取自登录身份。创建 MUST 要求去空格后非空的 `college_code`、`college_name`，`college_code` 在本校唯一，重复返回 `40900`；查询支持 `keyword` 只匹配本院编码或名称及 `status` 过滤，按 `id ASC` 稳定分页。更新仅可改 `college_name`、`contact_name`、`contact_phone`、`status`；`college_code` 创建后不可编辑，`school_id` 不可改，提交 `college_code`、`school_id` 或其他只读/未知字段 MUST 返回 `42200`；他校学院访问返回 `40300`，不存在返回 `40400`，空白或超长字段返回 `42200`。停用学院 MUST 在同一事务将其所有启用 `college` 账号停用并递增 `token_version`，重新启用学院 MUST NOT 自动启用这些账号。新增、编辑或启停 MUST 写审计。

#### Scenario: 学院停用级联踢下线而重新启用不复活账号

- **GIVEN** 甲校启用学院 X 下有启用的学院账号 U1、U2 和已停用账号 U3，另有他校学院 Y；U1 已登录
- **WHEN** 甲校教务处新建学院、修改 X 名称并停用 X，随后重新启用 X，再尝试修改他校学院 Y
- **THEN** 新建与修改成功后 X 停用使 U1、U2 变为停用且各递增令牌版本，U3 不变；U1 旧令牌在停用期间访问被拒且重新启用 X 后仍不可用、U1/U2 不会自动恢复启用；访问 Y 返回 `40300`，且学院与账号变更均有审计

#### Scenario: 学院编码创建后不可编辑

- **GIVEN** 甲校已有编码为 `X` 的启用学院 X
- **WHEN** 教务处提交包含 `college_code` 或 `school_id` 的更新请求，再提交仅包含新名称的更新请求
- **THEN** 前者返回 `42200` 且学院记录不变；后者成功且 `college_code` 仍为 `X`、`school_id` 仍为甲校

### Requirement: 学院账号列表脱敏并支持一次性初始密码开户

系统 SHALL 仅允许学校档案已完善的教务处管理本校 `college` 账号：列表支持 `college_id`、`status`、`keyword`（匹配账号或姓名）分页，并仅返回标识、账号、姓名、所属学院、脱敏联系方式、状态、首次改密与临时密码到期等管理字段，MUST NOT 返回密码哈希、密文、哈希索引或令牌。新建 MUST 要求本校启用的学院、非空且不超过 64 字的唯一 `username`、非空且不超过 64 字的 `real_name`，可选手机号和邮箱按共享安全工具规范化加密与建立唯一索引，任何重复均返回 `40900`。新账号角色固定为 `college`、属于当前学校及所选学院、启用且无角色提升入口；系统 SHALL 使用共享随机工具生成 10 位高强度临时密码，仅存密码哈希、有效 72 小时的到期时间和 `must_change_password = true`，响应一次性返回 `temp_password`，不得持久化明文或邮件/日志回显。创建成功 MUST 写审计且不得接受客户端指定角色、学校、密码哈希或令牌版本。

#### Scenario: 新建院级账号只回显一次临时密码且不能跨校

- **GIVEN** 甲校教务处已完善档案，甲校启用学院 X，另有停用学院 Z 和乙校学院 Y，已有账号名 `college01`
- **WHEN** 教务处用可用账号名、学院 X 新建院级账号，再重复使用同一账号名或联系方式新建，或指定 Z、Y，或附加 `role = institute_admin`
- **THEN** 首次成功创建启用 `college` 账号并仅在本次响应返回 10 位临时密码与不晚于 72 小时的到期时间，库内只存哈希；数据库保存的密码可校验该临时密码且首次登录必须改密；重复、停用学院、跨校学院或非法角色请求均被拒，不产生第二账号

### Requirement: 学院账号启停、重置密码与强制下线副作用严格区分

系统 SHALL 允许已完善档案的教务处仅编辑本校 `college` 账号的 `real_name`、`status`；`college_id` 创建后不可编辑，`username`、`role`、`school_id`、手机号、邮箱、密码等只读/未知字段 MUST NOT 经更新接口修改，提交 MUST 返回 `42200`。停用 MUST 置 `status = 0` 并递增 `token_version`；重新启用 MUST 要求所属学院启用，清零失败计数和锁定但保留密码、改密标记与到期时间。`reset-password` 与 `force-logout` 仅限 `college` 账号：不存在或非 `college` 账号统一返回 `40400`，他校 `college` 返回 `40300`。`reset-password` MUST 换发 10 位随机临时密码并只存新哈希，刷新 72 小时有效期，强制改密、递增版本并解锁，仅本次响应返回密码。`force-logout` MUST 只递增版本。两者不改角色、学校或学院；各成功写审计，失败无副作用或成功审计。

#### Scenario: 重置密码和强制下线分别验证副作用

- **GIVEN** 甲校学院账号 U 启用，已有已知密码和旧令牌，曾登录失败被锁定；另有乙校学院账号 V 及本校教务处账号 W
- **WHEN** 教务处先对 U 强制下线，再对 U 重置临时密码，随后尝试对 V 或 W 执行重置密码与强制下线，并尝试把 U 的 `college_id`、`username` 或 `role` 改为其他值
- **THEN** 强制下线仅使 U 的 `token_version` 增一并写审计，不改密码、`must_change_password`、有效期与锁定；重置后新临时密码可校验、旧密码失效、到期时间不晚于 72 小时、必须改密、失败计数和锁定清零且再增令牌版本；旧令牌不可访问，改密后仅新令牌可用；对 V 执行重置/强退返回 `40300`，对 W 执行重置/强退返回 `40400`，更新 U 时携带 `college_id`、`username`、`role` 等只读/未知字段返回 `42200`，且以上失败请求均无副作用

### Requirement: 账号启停后令牌拒绝须符合底座认证语义

系统 SHALL 遵循共享认证：账号 `status != 1` 时即使令牌签名有效也 MUST 返回 HTTP `403`、业务码 `40300`；重新启用后原令牌因 `token_version` 已变化 MUST 返回 HTTP `401`、业务码 `40100`。因此停用学院或停用账号后旧令牌立即不可访问，不能用重新启用抵消已吊销的会话。

#### Scenario: 停用期间被拒而重新启用后旧令牌仍失效

- **GIVEN** 启用学院账号 U 持有版本为 v 的有效令牌，其账号随后被停用
- **WHEN** U 在停用期间访问受保护接口，再被重新启用后再次使用同一旧令牌访问
- **THEN** 停用期间返回 HTTP `403`、业务码 `40300`；重新启用后返回 HTTP `401`、业务码 `40100`，用户只有重新登录获取新令牌后才可访问

### Requirement: 校审队列仅返回本校待审论文

系统 SHALL 仅允许学校档案已完善的 `academic_affairs` 查询本校未删除且状态为 `PENDING_SCHOOL` 的论文，支持 `graduation_year`、`college_id`、`discipline_category`、`keyword` 组合筛选和标准分页，并按 `submitted_at ASC, id ASC` 稳定排序。响应 MUST 返回论文标识、名称、学院、届别、学科、专业、学生、导师、查重率、送审版本和提交时间；MUST NOT 包含他校、已删除或其他状态的论文，其他角色访问 MUST 返回 `40300`。

#### Scenario: 待审队列按学校、状态和筛选条件隔离

- **GIVEN** 本校存在待审、已上报、已退回和草稿论文，并有已删除论文；他校也存在待审论文
- **WHEN** 教务处查询待审队列，并按届别、学院、学科或关键词筛选
- **THEN** 结果仅含本校符合条件的未删除 `PENDING_SCHOOL` 论文，顺序稳定；其他角色访问返回 `40300`

### Requirement: 校审材料仅预览送审锚定版本且打包范围受控

系统 SHALL 仅允许 `academic_affairs` 对本校未删除论文按不可变证据预览或打包：仅 `PENDING_SCHOOL` 可按两送审锚点预览或打包 current 的 `main_thesis`、`plagiarism_report` PDF 及全部 current `attachment`；仅 `RECTIFIED` 可按最新整改单 `submit_version` 预览对应 current 的 `rectification_thesis` PDF。成功预览返回 inline `application/pdf`、打包返回 `application/zip`；状态或单据不可验收 `40901`，非本校 `40300`，锚点或版本文件缺失、非PDF、对象丢失 `40400`。MUST NOT 用退回后未送审或未验收的新稿替换证据，或混入旧版、整改、他校材料；成员名 MUST 去除路径成分并防止目录穿越。

#### Scenario: 预览和打包以送审锚点为准且不混入诱饵稿

- **GIVEN** 本校某待审论文已送审主文档 v1、查重报告 v1（两送审锚点指向 v1），存在未被送审锚定的 new current 主文档 v2、查重报告 v2、两份当前附件和一份当前整改论文
- **WHEN** 教务处预览主文档、查重报告或打包下载，再请求缺失/非PDF材料或其他学校论文
- **THEN** 预览返回锚定的 v1 PDF 而非 v2 诱饵稿；ZIP 只含 v1 主文档、v1 查重报告和两份当前附件且成员路径安全，不含 v2、历史版或整改论文；跨校 `40300`，缺失或非PDF `40400`；非待审状态 `40901`

#### Scenario: 整改预览跟随后端验收的提交版本

- **GIVEN** 某论文最新整改单为 `submitted` 且 `submit_version=2`，对应 `rectification_thesis` version 2 为 current，另存在旧 version 1 或未验证的新稿
- **WHEN** 教务处预览整改论文，或把该单退回后再次预览
- **THEN** `RECTIFIED` 时只返回 version 2 的 PDF；退回为 `RECTIFYING` 或版本/单据不匹配时返回 `40901`，不返回未验收诱饵稿，缺失对应版本文件 `40400`

### Requirement: 批量通过须显式匿名确认并携带唯一目标版本

系统 SHALL 要求批量或单篇通过请求包含非空且论文标识不重复的 `items`，每项含 `thesis_id` 和大于 0 的 `expected_submission_version`，并必须显式传入布尔值 `anonymity_verified = true`。缺失、为 `false`、重复论文或类型非法 MUST 返回 `42200` 且不改变任何论文；本校论文版本不符或已非 `PENDING_SCHOOL` MUST 返回 `40901`。

#### Scenario: 未确认匿名或重复目标被拒绝，旧版本被识别

- **GIVEN** 本校待审论文 A 的 `submission_version = 1`，论文 B 的 `submission_version = 2`
- **WHEN** 分别提交未传或传 `anonymity_verified = false`、包含重复 A、或对 A 传 `expected_submission_version = 2`
- **THEN** 未确认或重复目标的请求返回 `42200`；版本不符的请求返回 `40901`；各失败请求均不改变论文状态、版本、审计或通知

### Requirement: 批量通过单事务生效并上报通知

系统 SHALL 在单一事务内锁定全部目标，并校验每篇均属于本校、未删除且为 `PENDING_SCHOOL`，且两条送审文件锚点均可解析为本论文、角色一致、`is_current=true` 的 PDF 记录；跨校目标返回 `40300`，目标不存在返回 `40400`，任一状态/版本/送审材料校验失败返回 `40901` 且 MUST 整批回滚，MUST NOT 出现部分通过、部分审计或部分通知。全部合法时 MUST 逐篇流转至 `SUBMITTED`、记录提交时间并同事务写状态审计；成功响应含 `approved_count` 和 `thesis_ids`，并向所有启用的评估院管理员发送站内汇总提醒。

#### Scenario: 混合合法与非法目标整批回滚

- **GIVEN** 本校待审论文 A、B，其中 B 在提交前已因学院重报变为更新的 `submission_version = 2`
- **WHEN** 教务处提交包含 A、B 的批量通过，两者均携带旧版本 `1` 与匿名确认 `true`
- **THEN** 系统返回 `40901`，A 和 B 仍为 `PENDING_SCHOOL` 且版本不变，不新增状态审计或上报通知

#### Scenario: 全部合法时原子通过并通知评估院

- **GIVEN** 本校待审论文 A、B 均未删除，请求版本与各自当前版本一致且已匿名确认
- **WHEN** 教务处提交批量通过
- **THEN** 两篇均为 `SUBMITTED` 且写提交时间、逐篇状态审计，响应返回 `approved_count = 2` 与两篇标识；每位启用评估院管理员收到一条站内汇总提醒，其他角色不收提醒

### Requirement: 退回须填写非空原因并通知上传者

系统 SHALL 仅允许教务处退回本校未删除的 `PENDING_SCHOOL` 论文，`reason` 去空格后非空否则返回 `42200`；跨校返回 `40300`，不存在返回 `40400`，状态不符返回 `40901`。成功 MUST 将原因保存为校审意见并流转至 `RETURNED`，同事务写状态审计，并向上传者发送站内信和邮件；失败或重复退回 MUST NOT 新增通知，通过与退回并发时仅一方成功。

#### Scenario: 教务处退回待审论文并通知学院上传者

- **GIVEN** 本校待审论文 A 由学院账号 U 上传，状态为 `PENDING_SCHOOL`
- **WHEN** 教务处提交原因“盲审格式不符合要求”，再次对 A 发起退回，或另一次请求并发通过 A
- **THEN** 首次退回成功后 A 为 `RETURNED`、校审意见保存该原因，有状态审计且 U 收到站内信和邮件；后续或并发失败请求返回 `40901` 且不重复通知

### Requirement: 草稿、送审与上报数量口径

系统 SHALL 对本校未删除论文计算 `draft_total` 为 `DRAFT` 数、`submitted_to_school_total` 为非 `DRAFT` 数、`submitted_to_institute_total` 为 `SUBMITTED`、`NOT_SAMPLED`、`SAMPLED`、`REVIEWING`、`REVIEWED_PENDING`、`PASSED`、`FAILED`、`RECHECK_APPLIED`、`RECTIFYING`、`RECTIFIED`、`RECTIFIED_CLOSED` 共 11 态之和。支持 `graduation_year`、`college_id`、`discipline_category` 可选筛选并统一作用于所有指标，全校口径 MUST 等于下属学院同口径之和。

#### Scenario: 草稿不计入已提交而退回与待审不计入已上报

- **GIVEN** 本校各有一篇草稿、待审、已退回、已上报待抽检及后续各阶段的未删除论文，并有一篇已删除论文
- **WHEN** 教务处查询全校统计及同一筛选条件下的各学院统计
- **THEN** `draft_total` 仅计草稿，`submitted_to_school_total` 计全部非草稿，`submitted_to_institute_total` 不计草稿、待审、已退回与已删除；筛选一致时全校各计数等于学院之和

### Requirement: 抽检、已评审与复审进行中数量口径

系统 SHALL 以 `sampled_total` 计 `SAMPLED`、`REVIEWING`、`REVIEWED_PENDING`、`PASSED`、`FAILED`、`RECHECK_APPLIED`、`RECTIFYING`、`RECTIFIED`、`RECTIFIED_CLOSED` 九态；`not_sampled_total` 仅计 `NOT_SAMPLED`。`reviewed_total` MUST 计至少存在一条已发布 `school_feedbacks` 的未删除论文，`rechecking_total` MUST 计 `review_type = recheck` 且处于 `SAMPLED`、`REVIEWING`、`REVIEWED_PENDING` 的论文；复审获批或进行中不得使 `reviewed_total` 回退。

#### Scenario: 复审进行中已评审数不倒退

- **GIVEN** 本校某论文初审反馈已发布且 `feedback_version = 1`，评估院批准复审后状态为 `REVIEWING`、`review_type = recheck`，复审新评分尚未发布
- **WHEN** 教务处查询统计卡片
- **THEN** 该论文同时计入 `sampled_total`、`reviewed_total` 和 `rechecking_total`；其状态回到 `SAMPLED` 或 `REVIEWED_PENDING` 时 `reviewed_total` 与 `rechecking_total` 仍包含它

### Requirement: 结果主视图只读取最新已发布快照

系统 SHALL 允许教务处对本校未删除论文按届别、学院、学科、状态、关键词筛选并分页查看结果。列表的分数、等级和结论，以及详情的最新反馈、组长总结、专家组明细 MUST 仅来自 `round_no` 最大的已发布 `school_feedbacks`；从未发布时这些字段为 `null`。详情 MUST 另返回按 `round_no` 升序、只读的全部已发布轮次 `published_feedback_history`，MUST NOT 展示未发布轮次的新评分或评语。

#### Scenario: 初审已发布而复审未发布时主视图保持初审快照

- **GIVEN** 某论文初审已发布 v1（55 分、结论不合格），复审进行中已有新评分 82 分但尚未发布反馈
- **WHEN** 教务处查看结果列表和详情
- **THEN** 最新已发布结论仍为 v1 的 55 分与不合格，历史仅含 v1；82 分与未发布的复审明细不出现在列表、详情或历史中

#### Scenario: 复审反馈发布后原子切换并保留只读历史

- **GIVEN** 同一论文的复审反馈 v2 已发布且 `round_no = 2`
- **WHEN** 教务处再次查看结果详情
- **THEN** 最新反馈切换为 v2，分数、等级、总结与匿名专家明细只取 v2；`published_feedback_history` 按 v1、v2 升序只读保留两轮，不修改 v1 内容

### Requirement: 高校可见专家评价字段严格白名单

系统 SHALL 在结果列表摘要、详情和评议 PDF 中仅展示已发布快照允许的专家字段：`expert_alias`、`total_score`、`grade`、`grade_label`、`is_passed`、`veto_triggered`、`veto_reason`、`comment`。即使已发布快照 JSON 含有额外键，对外输出与导出 MUST 按该白名单过滤；每个允许字段 MUST 再做显式类型投影：别名/等级/理由/评语仅非超长字符串，总分仅有限非布尔数值，通过/否决仅严格布尔，缺失或类型不符的单字段为 `null`，不得透出嵌套任意结构或因坏类型返回500。任何教务处可见响应及 PDF MUST NOT 包含专家用户标识、真实姓名、账号、手机号、邮箱或所属单位。

#### Scenario: 快照混入内部字段仍按白名单输出

- **GIVEN** 某已发布 `school_feedbacks` 快照的专家明细被写入白名单八个字段以及 `expert_user_id`、`expert_name`、`expert_phone`、`expert_school`
- **WHEN** 教务处查看结果详情或导出该论文评价 PDF
- **THEN** 返回和导出内容仅含八个白名单字段及对应值，不出现额外内部字段及其值；列表摘要同样不泄露专家身份

### Requirement: 中文评议 PDF 仅基于最新已发布快照导出

系统 SHALL 仅允许教务处导出本校未删除论文的评议 PDF，跨校返回 `40300`，不存在返回 `40400`。无任何已发布 `school_feedbacks` 时 MUST 返回 `40901` 且不生成文件；存在快照时 MUST 返回 `application/pdf` 合法 `%PDF-` 中文报告，包含论文基本信息、最新轮次组长综合总结、等级与合格结论、白名单匿名专家明细，不得拼接未发布轮次、历史旧结论或专家实名信息。

#### Scenario: 首次反馈前拒绝导出且发布后仅导出最新轮次

- **GIVEN** 论文 A 从无已发布反馈到初审 v1 已发布，随后复审 v2 已发布；论文 B 只有专家提交草稿反馈但未发布
- **WHEN** 教务处分别对 A 的三个阶段及 B 请求导出 PDF
- **THEN** A 首次发布前与 B 均返回 `40901` 且无文件；A 的 v1 导出为合法中文 PDF，含 v1 总结、结论及匿名明细；v2 发布后导出切换为 v2 内容，不混入 v1 旧结论或专家真实身份

### Requirement: 复审申请提交即计次并限一次

系统 SHALL 仅允许对本校未删除 `FAILED` 论文提交复审，`reason` 去空格后非空否则返回 `42200`；跨校返回 `40300`，不存在返回 `40400`。处理 MUST 锁定论文并统计全部 `recheck_requests`（不按审批状态过滤），已有至少一条或状态不是 `FAILED` 返回 `40901` 且不建单、不通知、不审计。成功 MUST 新建 `pending` 申请并保存原因与申请人，立即流转到 `RECHECK_APPLIED`，同事务写状态审计并向全部启用评估院管理员发站内信和邮件。

#### Scenario: 第一次复审提交占用唯一额度且驳回不退还

- **GIVEN** 本校论文 A 初审结论为 `FAILED`，从未申请过复审
- **WHEN** 教务处首次提交非空原因，随后该申请被评估院驳回且论文恢复为 `FAILED`，教务处再次提交复审
- **THEN** 首次成功生成一条 `pending` 申请并将论文置为 `RECHECK_APPLIED`，评估院启用管理员各收到站内信和邮件；驳回后申请仍保留并计次，第二次返回 `40901`，不新增单据或通知

### Requirement: 下发整改不占复审额度并与复审互斥

系统 SHALL 仅允许对本校未删除 `FAILED` 论文下发整改，`issue_note` 去空格后非空否则返回 `42200`；跨校返回 `40300`，不存在返回 `40400`，状态不符返回 `40901`。历史复审次数 MUST NOT 限制整改；处理 MUST 锁定论文，与同论文复审申请并发时仅先到者成功。成功 MUST 新建 `pending` 整改单保存问题与下发人，流转至 `RECTIFYING`，同事务写状态审计，并向论文上传者发送站内信和邮件。

#### Scenario: 复审驳回或额度已用尽后仍可下发整改

- **GIVEN** 本校某论文曾申请复审并被驳回，现状态为 `FAILED` 且有一条历史复审记录
- **WHEN** 教务处提交非空整改问题并下发
- **THEN** 创建一条 `pending` 整改单且论文变为 `RECTIFYING`，通知上传者站内信和邮件，不因历史复审次数被拒绝

#### Scenario: 同篇论文复审与整改并发仅先到者生效

- **GIVEN** 本校某 `FAILED` 论文尚未申请复审，亦无活动整改单
- **WHEN** 两个请求同时分别提交复审申请与下发整改
- **THEN** 仅一个事务成功并产生对应单据、状态流转、审计和通知；后到者返回 `40901`，不得同时存在新的复审申请与整改单或产生多余通知

### Requirement: 整改单列表供本校验收使用

系统 SHALL 允许教务处分页查询本校整改单，可按 `status`、`college_id`、`graduation_year` 过滤。响应 MUST 返回整改单标识、所属学院、论文标识与题目、学生信息、整改单状态、整改问题、整改说明、提交时间、`submit_version` 及验收意见等验收所需信息；MUST NOT 返回他校整改单，其他角色访问 MUST 返回 `40300`。

#### Scenario: 整改列表只含本校并按状态筛选

- **GIVEN** 甲校有 `pending`、`submitted`、`closed` 整改单，他校也有 `submitted` 整改单
- **WHEN** 甲校教务处查询列表并筛选 `submitted` 或某学院、届别
- **THEN** 仅返回甲校符合条件整改单，每条含验收所需字段及当前 `submit_version`，不出现他校记录；非教务处访问返回 `40300`

### Requirement: 整改验收通过须匹配提交版本并关闭归档

系统 SHALL 仅允许教务处验收本校已提交的整改单，要求 `decision` 为 `approved` 或 `returned`、`verify_comment` 去空格后非空、`expected_submit_version` 匹配整改单当前版本，且整改单为 `submitted`、论文为 `RECTIFIED`。决策或意见非法返回 `42200`，跨校返回 `40300`，目标不存在返回 `40400`，版本过期或状态不符返回 `40901`。通过 MUST 在同一事务置整改单 `closed`、写验收人/时间/意见并将论文流转至终态 `RECTIFIED_CLOSED`；原 `main_thesis` 仍保持当前版本，通知上传者站内信和邮件。

#### Scenario: 旧版本验收被拒而当前版本通过归档

- **GIVEN** 本校某论文整改单经退回重提后 `submit_version = 2`、整改单为 `submitted`、论文为 `RECTIFIED`
- **WHEN** 教务处先持 `expected_submit_version = 1` 提交通过，再持版本 `2`、非空验收意见和 `decision = approved` 提交
- **THEN** 版本 1 返回 `40901`，整改单与论文不变；版本 2 成功后整改单为 `closed` 且写入 `closed_by`、`closed_at`、`verify_comment`，论文为 `RECTIFIED_CLOSED`，原主文档槽不变且上传者收到站内信和邮件

### Requirement: 整改验收退回重改并保留再次验收约束

系统 SHALL 在教务处对本校 `RECTIFIED` 论文的已提交整改单提交 `decision = returned`、非空 `verify_comment` 和匹配的 `expected_submit_version` 时，于同一事务将整改单置回 `pending`、保留原 `submit_version`、不写 `closed_by/closed_at`，并流转论文至 `RECTIFYING`，向上传者发送站内信和邮件。退回后不得凭原提交再次通过，必须等待学院重新提交产生新版本；旧版本验收仍返回 `40901`。

#### Scenario: 验收退回后需重新提交并重新校验版本

- **GIVEN** 本校某整改单为 `submitted`、`submit_version = 1`，论文为 `RECTIFIED`
- **WHEN** 教务处带版本 1 和明确意见提交 `returned`，随后尝试再次以版本 1 通过；学院重提后整改单变为 `submitted`、`submit_version = 2`，教务处再以版本 2 通过
- **THEN** 退回成功后整改单为 `pending`、论文为 `RECTIFYING`、`closed_by/closed_at` 为空且上传者收到站内信和邮件；退回后立即以原版本通过返回 `40901`；学院以版本 2 重提后版本 1 验收返回 `40901`，版本 2 通过才归档关闭
