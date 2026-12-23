# Design

## Context

本变更属于 **Wave 1 Track 2（学校教务处全栈线）**，直接建立在基线 `88db1e0`（及后续集成基线，含 Wave 0 + Wave 0.5 `foundation-amendment`）冻结的 21 张表与公共能力之上。当前 `feat/academic-affairs-management` 工作树已有对应实现；本文档作为技术契约随规格与实现同步修订，独立验证、评审与门禁结论以单独证据为准，文档修订本身不表示实现已验收。实现严格隔离在：

- 后端：`backend/app/modules/academic_affairs/`（`schemas.py`、`service.py`、`router.py`）；`backend/tests/test_academic_affairs.py`
- 前端：`frontend/src/api/academicAffairs.ts`、`frontend/src/views/academic_affairs/`、`frontend/src/router/modules/academicAffairs.ts`
- 路由壳会自动从 `allDomainRoutes` 收集教务处菜单，新增路由无需改公共侧栏。

不新增表、迁移、运行时依赖或 PDF 引擎；不改公共底座语义。学校档案、学院、学院账号、校审、结果/PDF、复审、整改验收均使用既有 `schools`、`colleges`、`sys_users`、`theses`、`thesis_files`、`school_feedbacks`、`recheck_requests`、`rectification_records`、`audit_logs`、`notifications`。

## Goals / Non-Goals

**Goals**

- 教务处可补全本校档案，并在本校范围管理二级学院及院级账号，初始/重置密码一次性交付、停用和强退真实吊销旧会话。
- 校审队列、在线预览、受控 ZIP、批量匿名确认通过、退回形成可并发验证、可失败回滚的闭环。
- 全校统计口径唯一；结果列表/详情/中文 PDF 只读最新已发布快照并保留只读历史，专家字段按 8 项白名单输出。
- 复审提交即计次限一次；整改下发、学院整改后验收通过/退回重改均带状态机与版本保护。

**Non-Goals / Boundaries**

- 不实现学院端填报、上传、提交、重报或整改提交；不实现评估院抽检/派单/发布/复审审批。相关状态由对应 Track 推进，本模块只执行上述教学院端动作并读取既有结果。
- 不修改 `app/core/*` 的认证、状态机、通知、PDF、存储实现；只组合调用。若实现时发现公共能力缺字段，先停下来同步规格，不在业务模块私改表。
- 不把临时密码写入数据库明文、审计 detail、日志或通知；不新增前端持久化 token/密码逻辑。

## Decisions

### 1. 身份、校验、错误与事务约定

1. 所有路由挂 `/api/v1/academic-affairs`，返回统一 `ApiResponse`，列表用 `PageData{items,total,page,page_size}`；`page>=1`、`1<=page_size<=100`，时间统一 UTC，JSON 为 ISO 字符串。
2. 除学校档案 `GET/PUT /school-profile` 外，统一依赖 `require_roles(UserRole.ACADEMIC_AFFAIRS)`：未登录 `40100`，角色不符 `40300`，必须先改密或学校档案未补全的业务访问 `40301`。档案接口用 `require_roles(ACADEMIC_AFFAIRS, allow_first_login=True)`，服务层 **必须再检查 `current_user.must_change_password is False`**（共享 `allow_first_login=True` 只是绕过 onboarding 守卫，不能放行未改密）；允许 `profile_completed=False` 的首次读取与补全。仅启用账号会到达此处（共享 `get_current_user` 已对 `status!=1` 返回 HTTP 403/`40300`）。
3. 学校范围只取 `current_user.school_id`，请求不接受 `school_id` 授权。列表始终带本校谓词；按 ID 操作先查目标（含他校）以区分：不存在/已软删除业务对象 `40400`，存在但跨校 `40300`。
4. 请求模型 `ConfigDict(extra="forbid")`；文本 ID/枚举/布尔类型严格校验，非法 JSON、缺失、空白、超长、未知字段统一 `42200`。业务错误用 `BadRequestError/ForbiddenError/NotFoundError/ConflictError`；状态或乐观锁冲突 `40901`，唯一键冲突 `40900`，不向客户端泄露 SQL/密文。
5. 写服务显式界定事务：校验/锁/建单/状态迁移/审计/通知全部在同一个 `Session` 事务，成功末尾 `db.commit()`；任何异常 `db.rollback()` 后抛出。`transition_thesis_status`、`record_audit_log`、`notify_user(..., commit=False)` 不单独提交。`reset_user_temp_password`、`force_logout_user` 自身会提交并写审计，封装端点只做范围/角色校验后委托、映射响应，不再包外层事务。
6. 需要串行化的写先 `SELECT ... FOR UPDATE` 锁 `theses` 行，再读关联单据；多论文批准按 `id ASC` 加锁避免死锁。MySQL 为并发验收目标；SQLite 测试用顺序状态断言 + 锁调用/事务回滚测试，不假装 SQLite 验证真实行锁。
7. 审计只记操作者、动作、对象、必要业务差异/原因，不记密码、临时密码、密文、token。状态通知在全部校验和当前事务内业务写入完成后调用；失败回滚本事务的业务行与通知行。

### 2. REST 契约总表（`data` 字段）

| Method | Path | 权限 | Request / Query | Response `data` | 主要错误 |
|---|---|---|---|---|---|
| GET | `/school-profile` | 已改密的教务处，允许首登未补全 | 无 | `SchoolProfileOut` | `40300/40301` |
| PUT | `/school-profile` | 同上 | `SchoolProfileUpdate` | `SchoolProfileOut` | `40300/40301/42200` |
| GET | `/colleges` | 教务处、档案已完善 | `page,page_size,keyword?,status?` | `PageData[CollegeItem]` | `40300/40301/42200` |
| POST | `/colleges` | 同上 | `CollegeCreate` | `CollegeItem` | `40300/40900/42200` |
| PUT | `/colleges/{college_id}` | 同上 | `CollegeUpdate` | `CollegeItem` | `40300/40400/40901/42200` |
| GET | `/college-accounts` | 同上 | `page,page_size,college_id?,status?,keyword?` | `PageData[CollegeAccountItem]` | `40300/40301/42200` |
| POST | `/college-accounts` | 同上 | `CollegeAccountCreate` | `CollegeAccountItem + temp_password`（仅此一次） | `40300/40900/40901/42200` |
| PUT | `/college-accounts/{user_id}` | 同上 | `CollegeAccountUpdate` | `CollegeAccountItem` | `40300/40301/40400/40901/42200` |
| POST | `/college-accounts/{user_id}/reset-password` | 同上 | 无正文 | `{reset:true,user_id,temp_password,initial_password_expires_at,token_version}` | `40300/40400` |
| POST | `/college-accounts/{user_id}/force-logout` | 同上 | 无正文 | `{user_id,token_version}` | `40300/40400` |
| GET | `/theses/audit-queue` | 教务处、档案已完善 | `page,page_size,graduation_year?,college_id?,discipline_category?,keyword?` | `PageData[ThesisAuditItem]` | `40300/40301/42200` |
| GET | `/theses/{thesis_id}/preview-pdf` | 同上 | `file_role?`（默认 `main_thesis`） | `application/pdf` 流，`inline` | `40300/40400/40901/42200` |
| GET | `/theses/{thesis_id}/download-bundle` | 同上 | 无 | `application/zip` 流 | `40300/40400/40901` |
| POST | `/theses/batch-approve` | 同上 | `BatchApproveRequest` | `{approved_count,thesis_ids}` | `40300/40400/40901/42200` |
| POST | `/theses/{thesis_id}/return` | 同上 | `{reason}` | `{thesis_id,status:"RETURNED"}` | `40300/40400/40901/42200` |
| GET | `/results/summary` | 同上 | `graduation_year?,college_id?,discipline_category?` | `ResultSummary` | `40300/40301/42200` |
| GET | `/results` | 同上 | `page,page_size,graduation_year?,college_id?,discipline_category?,status?,keyword?` | `PageData[SchoolThesisResultItem]` | `40300/40301/42200` |
| GET | `/results/{thesis_id}` | 同上 | 无 | `SchoolThesisResultDetail` | `40300/40400` |
| GET | `/results/{thesis_id}/export-pdf` | 同上 | 无 | `application/pdf` 附件流 | `40300/40400/40901` |
| POST | `/theses/{thesis_id}/recheck` | 同上 | `{reason}` | `{recheck_id,thesis_status:"RECHECK_APPLIED"}` | `40300/40400/40901/42200` |
| POST | `/theses/{thesis_id}/rectify` | 同上 | `{issue_note}` | `{rectification_id,thesis_status:"RECTIFYING"}` | `40300/40400/40901/42200` |
| GET | `/rectifications` | 同上 | `page,page_size,status?,college_id?,graduation_year?` | `PageData[RectificationItem]` | `40300/40301/42200` |
| POST | `/rectifications/{rectification_id}/verify` | 同上 | `{decision:"approved"|"returned",expected_submit_version,verify_comment}` | `{rectification_id,status,thesis_status,submit_version}` | `40300/40400/40901/42200` |

### 3. 学校档案、学院与学院账号

#### 3.1 学校档案

- `SchoolProfileOut`: `id,school_code,school_name,province,city_code,city_address,student_count,profile_completed`；`status` 等账户安全字段不返回。
- `SchoolProfileUpdate`: `school_name` 去空格后 1..128；`province` 可省略（默认/只接受 `四川省`）；`city_code` 属于 `SICHUAN_CITY_CODES` 的键；`city_address` 去空格后 1..255；`student_count` 为正整数且范围 `1..2_147_483_647`（`0`、负数、超过上限或非整数均 `42200`）。`school_code/profile_completed/status` 为未知字段拒绝。`PUT` 锁定当前学校行，仅更新上述字段，置 `profile_completed=True`，保留 `school_code`，同事务写 `action="school.profile.update"`、`resource_type="school"`、`resource_id=str(school.id)` 的摘要审计，不写全量敏感信息。
- 补全后再次更新不清除 `profile_completed`；重复 GET 无副作用。PUT 不保存临时密码、不涉及账户表。

#### 3.2 学院管理

- `CollegeItem`: `id,school_id,college_code,college_name,contact_name,contact_phone,status`。
- `CollegeCreate`: `college_code` 去空格后 1..64、`college_name` 去空格后 1..128，均可选 `contact_name` 最长 64、`contact_phone` 最长 64（省略/null 归一为 `""`）；不接受 `status/school_id`，新院默认启用。查询 `keyword` 去空格后只做编码/名称包含匹配（转义 `%/_`），`status` 仅 0/1，排序 `id ASC`。
- `CollegeUpdate`: `college_name/contact_name/contact_phone/status` 至少一个实际提交，显式 null/空白名称等非法；`college_code` 创建后不可编辑，`school_id` 不可改，提交 `college_code/school_id` 等只读或未知字段返回 `42200`。存在性/跨校判定后，`status` 与名称等在同一事务更新。编码唯一由 `(school_id,college_code)` 保证，捕获 `IntegrityError` 回滚后 `40900`。
- 启停：`status:1→0` 时锁定本校该学院下 `role="college" AND status=1` 的账号（按 `id ASC`），逐个置 `status=0`、`token_version+=1`，不删账号、不改密码；写 `college.update` 审计，并为每个被级联停用账号写 `college_account.disable`（detail 标明 `via_college_disable`）。`0→1` 仅改学院状态，账号保持停用；重复提交原状态幂等，不重复递增版本。新建/重命名/启停写审计；无通知要求。

#### 3.3 院级账号

- `CollegeAccountCreate`: `username` 去空格后 1..64 且全局唯一；`real_name` 去空格后 1..64；`college_id` 创建时必填且创建后不可编辑，必须属于本校且 `status=1`（不存在 `40400`、他校学院 `40300`、本校停用学院 `40901`）；可选 `phone`（去空格，仅接受 `^1[3-9]\d{9}$`）与 `email`（去空格小写，长度 ≤254 且基本 `local@domain.tld` 格式），空串视为未填。拒绝多余字段。
- `CollegeAccountItem`: `id,username,real_name,role,school_id,college_id,college_name,status,must_change_password,initial_password_expires_at,phone_masked,email_masked,last_login_at,locked_until`。手机号用 `encrypt_sensitive`、`hmac_index` 存 `phone_enc/phone_hash`；邮箱用 `normalize_email` + `encrypt_email` 存 `email_enc/email_hash`；对返回只解密后经 `mask_phone/mask_email` 脱敏，绝不返回 `*_enc/*_hash/password_hash/token_version/tokens`。`keyword` 只匹配 `username/real_name`（转义通配符），`college_id` 可选，`status` 0/1，排序 `id ASC`。
- 创建事务：查重（`username`、非空 `phone_hash`/`email_hash`；并捕获唯一键竞争 `IntegrityError→40900`）→ `generate_temp_password(72)` 得 10 位 `password` 与 UTC `expires_at` → `hash_password` → 新 `SysUser(role="college", school_id=current.school_id, college_id=payload.college_id, status=1, is_first_login=True, must_change_password=True, initial_password_expires_at=temp.expires_at, token_version=0, ...)` → flush → 写 `college_account.create`（只记 id/username/college_id）→ commit。响应在账号字段外仅追加本次 `temp_password` 与 `initial_password_expires_at`；没有第二次取回接口。新号无角色提升/附加角色参数。
- `CollegeAccountUpdate`: 更新仅允许 `real_name?`、`status?` 至少一个；所属 `college_id` 创建后不可编辑，实名字段非空 ≤64，状态仅 0/1；只读或未知字段（`college_id`、`username`、`role`、`school_id`、手机号、邮箱、password 等）`42200`。按 ID 查目标：不存在或 `role!="college"` 返回 `40400`，`role="college"` 但 `school_id` 不同 `40300`。`1→0`: 置0并 `token_version+=1`；`0→1`: 要求所属学院当前启用（否则 `40901`），置1、清 `failed_login_count=0,locked_until=None`，保留密码/改密标记/有效期，不再增版本；同状态幂等。写 `college_account.update` 审计（仅变化字段名及状态）。
- 重置/强退：仅允许对本校 `college` 账号操作；先按上一段做目标校验，目标不存在或 `role!="college"` 统一返回 `40400`，目标为 `college` 但 `school_id` 不同返回 `40300`。重置委托 `reset_user_temp_password(db,current_user,user_id,ttl_hours=72)`，仅映射其 `expires_at` 为 `initial_password_expires_at`，其余字段原样返回；强退委托 `force_logout_user`，返回既有 `{user_id,token_version}`。二者不改 `college_id/role/status`；重置可使同一旧/新密码规则由共享 security 保证旧密码哈希替换，强退绝不改密码、`must_change_password`、TTL、锁定或档案。教务处等非学院账号不能自锁。共享 helper 的审计即成功审计。
- 会话语义以共享认证为准：停用账号 `status=0` 请求被 `get_current_user` 以 HTTP403/code40300 拒；再启用时 token_version 已高于旧令牌签发值，旧令牌为 HTTP401/code40100；用户必须重登拿新令牌。停用学院对启用账号逐个同样处理。

### 4. 校审队列、预览与打包

- `ThesisAuditItem`: `thesis_id,thesis_code,title,school_id,college_id,college_name,graduation_year,discipline_category,department,major,student_name,student_no,supervisor,plagiarism_rate,submission_version,submitted_at,last_submitted_main_file_id,last_submitted_plagiarism_file_id`。查询 `Thesis.school_id=current.school_id AND is_deleted=False AND status=PENDING_SCHOOL`，可选 `graduation_year` 精确、`college_id`、`discipline_category` 精确、`keyword` 对 `thesis_code/title/student_name/student_no` 的包含（转义通配），稳定排序 `submitted_at ASC, id ASC`。其他状态/他校必须不出现；非法枚举/类型 `42200`。
- 预览 `file_role` 仅允许 `main_thesis/plagiarism_report/rectification_thesis`，默认 main。先按论文存在/非删除/同校校验。**校审对象是送审锚定版本，不是可变的 current 文件名**：`main_thesis`/`plagiarism_report` 仅 `PENDING_SCHOOL` 可预览，必须按 `theses.last_submitted_main_file_id` / `last_submitted_plagiarism_file_id` 取文件，且文件属于本论文、角色一致、`is_current=True`、名称以 `.pdf` 结尾；其余状态 `40901`，锚点缺失/失效/非 PDF/对象缺失 `40400`。`rectification_thesis` 仅 `RECTIFIED` 可预览：取该论文最新整改单，必须 `status="submitted"`、`submit_version>0`，再按 `thesis_id + file_role="rectification_thesis" + version=rect.submit_version + is_current=True` 绑定，状态/单据不可验收为 `40901`，版本文件缺失或非 PDF `40400`。不得退回后上传未验收的诱饵稿替代上次送审/上次提交证据。`get_storage().open_stream(object_key)`（对象缺失异常映射 `40400`），返回 `application/pdf`、`Content-Disposition: inline; filename*=UTF-8''<安全文件名>`。只读，不改版本。
- 打包：先论文同校/未删除校验；仅 `PENDING_SCHOOL` 可下载（其余 `40901`）。必须按两送审锚点分别取到 `is_current=True` 的主文档和查重报告（缺任一/锚点失效/非 PDF `40400`），附带全部 `role="attachment" AND is_current=True`。不得含未送审的新 current 主稿/报告、历史 `is_current=False`、`rectification_thesis`、`rectification_attachment` 或他校对象。用 `sanitize_filename`/`Path.name` 再次清成员名，重复名加角色/ID 前缀；复用 `build_thesis_zip_stream(storage, entries, blind_mode=False)`（实际 `get_storage()` 为 `LocalFileStorage`，类型窄化/断言后调用；若只需原字节上传时不混入整改稿）。流式返回 `application/zip` 带安全下载文件名；所有失败不写审计/状态。

### 5. 批量通过、退回

- `BatchApproveRequest`: `items: list[{thesis_id:int>0, expected_submission_version:int>0}]`（长度≥1），`anonymity_verified: StrictBool` 且必须为 `True`。重复 `thesis_id`、空列表、非布尔、0/负版本 → `42200`，在数据库写入前拒绝。
- `batch_approve`：按 `sorted(thesis_id)` 一次性 `with_for_update()` 查询全部目标（按 id 升序），建立映射。逐项校验：不存在/软删除 `40400`；`target.school_id!=current.school_id` `40300`；`status!=PENDING_SCHOOL` 或 `submission_version!=expected_submission_version` `40901`；再要求两送审锚点都能解析为本论文、角色一致、`is_current=True` 的 PDF 文件记录，任一不可审核（包括空锚点）整批 `40901`。任何失败抛错回滚：不部分通过、不改提交时间/版本、不写审计或通知。全部合法后对每篇调用 `transition_thesis_status(db, thesis, ThesisStatus.SUBMITTED.value, current_user, reason="教务处校审通过", request=request)`，设置 `thesis.submitted_at=utcnow()`（不增 submission_version，不改 feedback 字段/文件锚点），再查全部 `role=INSTITUTE_ADMIN,status=1` 的启用评估院管理员，每个调用一次 `notify_user(db,user=admin,category="school_approval",title="学院论文已通过校审",content="本校共 N 篇论文已通过校审并上报，请安排抽检。",channels=("in_app",),commit=False)`，最后 commit。响应 `approved_count=len(items)`、`thesis_ids` 按请求顺序。通知条数为启用评估院管理员数，不向其他角色、不向论文上传者通知。
- `return_thesis`：请求 `reason` 去空格非空（否则422）。`SELECT Thesis ... FOR UPDATE`；不存在/软删除404、跨校403、非 PENDING_SCHOOL 40901。置 `thesis.school_review_comment=reason`，`transition_thesis_status(..., RETURNED, current_user, reason=reason, request=request)`，再对 `thesis.uploader_user_id` 调用一次 `notify_user(db,user=uploader,category="school_return",title="论文校审退回",content=f"论文 {thesis.thesis_code} 被退回：{reason}",related_thesis_id=thesis.id,channels=("in_app","email"),commit=False)`，commit。重复或并发后到者因状态已变 `40901`，不产生第二通知。与 approve 争同一行时只有一个先改状态提交；另一个锁定后重读到新状态失败。
- `transition_thesis_status` 负责合法迁移与逐篇状态审计；不要另写 `Thesis.status` 绕过。响应只含 `thesis_id,status`。

### 6. 结果统计、已发布快照与 PDF

#### 6.1 统计口径（`GET /results/summary`）

公共 WHERE：`Thesis.school_id=current.school_id AND is_deleted=False`；可选的 `graduation_year`、`college_id`、`discipline_category` 必须同时作用于全部指标（不因某状态过滤丢失维度）；其他学校/软删除永远排除。各计数用条件聚合一次查询（或等价一致查询），无数据为0，绝不 `None`：

- `draft_total`: `status=DRAFT`
- `submitted_to_school_total`: `status!=DRAFT`（含待审/退回及后续所有非草稿状态）
- `submitted_to_institute_total`: `status IN {SUBMITTED,NOT_SAMPLED,SAMPLED,REVIEWING,REVIEWED_PENDING,PASSED,FAILED,RECHECK_APPLIED,RECTIFYING,RECTIFIED,RECTIFIED_CLOSED}`（11态，不含 DRAFT/PENDING_SCHOOL/RETURNED）
- `sampled_total`: `status IN {SAMPLED,REVIEWING,REVIEWED_PENDING,PASSED,FAILED,RECHECK_APPLIED,RECTIFYING,RECTIFIED,RECTIFIED_CLOSED}`（9态；不含 NOT_SAMPLED）
- `not_sampled_total`: `status=NOT_SAMPLED`
- `reviewed_total`: `EXISTS(SELECT 1 FROM school_feedbacks sf WHERE sf.thesis_id=Thesis.id)`，与论文当前 `review_type/status/feedback_pushed` 无关；因此复审获批/进行中不回退，软删除论文不计
- `rechecking_total`: `review_type=recheck AND status IN {SAMPLED,REVIEWING,REVIEWED_PENDING}`
- 响应仅上述 7 个字段。旧设计额外 `passed_total/failed_total/returned_total/rectifying_total` 未在本次规格定义，不新增。学校筛选口径等于其各学院同筛选口径之和，由同一 WHERE 保证。

#### 6.2 列表、详情、历史

- 不变量：列表摘要、详情最新反馈/组长总结/专家明细、PDF 只读 `school_feedbacks`；**唯一最新来源**是 `WHERE thesis_id=:id ORDER BY round_no DESC LIMIT 1`（表只保存已发布快照，`pushed_at` 仅供展示）。不得用 `theses.avg_score/final_grade/school_review_comment/feedback_pushed` 或未发布的 review/assignment/score 数据补值。从未发布的字段为 `null` / 空表。
- `AllowedExpertOpinion` 固定且仅含八个键及显式类型：`expert_alias:str|None`、`total_score:int|float|None`、`grade:str|None`、`grade_label:str|None`、`is_passed:bool|None`、`veto_triggered:bool|None`、`veto_reason:str|None`、`comment:str|None`。解析 `expert_opinions_snapshot_json`：null/空→`[]`，非法 JSON/非 list→服务端 warning 后 `[]`（不泄露原串；列表内非 dict 跳过）。每项按类型投影：文本只收 `str`（`expert_alias` 最长32、`grade`32、`grade_label`64、`veto_reason`2000、`comment`5000，与专家端发布入参上界一致），分数只收有限非布尔 `int/float`（拒绝 `NaN/Infinity`），三个布尔只收严格 JSON bool；缺失或类型不符的字段→`None`，绝不把字典/列表等原样放入允许键，单个坏项不让详情/PDF 500。丢弃额外任何键。列表摘要不带专家明细；详情和 PDF 明细都必须经过同一投影函数，PDF 还经共享引擎二次白名单。永远不选 `leader_user_id` 到对外模型。
- `FeedbackSummary`: `round_no,avg_score,grade,grade_label,is_passed,published_at`。`avg_score=avg_score_snapshot`、`grade=grade_snapshot`、`grade_label=REVIEW_GRADE_LABELS.get(grade)`、`is_passed`：`status_snapshot=="PASSED"→True`，`"FAILED"→False`，其他→null。不得回退到当前 `Thesis`。
- `SchoolThesisResultItem`: `thesis_id,thesis_code,title,school_id,college_id,college_name,graduation_year,discipline_category,major,student_name,student_no,supervisor,status,review_type,submission_version,submitted_at,latest_feedback:FeedbackSummary|null`。可选筛 `graduation_year,college_id,discipline_category,status,keyword`（keyword 同校审队列四字段）；始终本校未删除。用 `max(round_no)` 派生表左连接快照避免 N+1，分页 `COUNT(*)` 与列表同过滤；稳定 `updated_at DESC, thesis.id DESC`。`status` 非14态→422。
- `SchoolThesisResultDetail`: 基本信息（同上不加 latest 嵌套）＋`files:[{id,file_role,original_name,mime_type,file_size,version,is_current,created_at}]`（按角色/version/id，绝不输出 object_key/sha256）＋`latest_feedback:PublishedFeedback|null`＋`published_feedback_history:[PublishedFeedback]`（全部已发布轮次 `round_no ASC`，只读，含最新）＋`recheck_requests:[{id,reason,status,decision_comment,decided_at,created_at}]`＋`rectifications:[{id,status,issue_note,response_note,submitted_at,submit_version,closed_at,verify_comment,created_at}]`。`PublishedFeedback={round_no,summary_comment,avg_score,grade,grade_label,is_passed,published_at,expert_opinions:[AllowedExpertOpinion]}`。同校未删除校验失败按404/403；不改任何数据。
- 导出 PDF：按论文 ID 先校验存在/未删除/同校，然后取最新已发布快照；无快照→`40901`，不创建文件/对象、不写状态。存在则构造 `EvaluationPdfPayload`：论文编号/题目/校院名/专业/学生信息/导师/届别/论文类型/学科来自论文，`round_no,avg_score=avg_score_snapshot,grade=grade_snapshot,grade_label,is_passed,summary_comment` 和过滤后的匿名明细来自最新快照；调用 `generate_evaluation_pdf(payload)` 返回 `application/pdf`（`%PDF-` 中文），文件名按安全论文编号，Content-Disposition attachment。不含旧轮结论、未发布数据或专家内部字段。

### 7. 复审申请与整改下发

- `recheck`：`reason` 去空格非空；锁定 `Theses` 目标行并做404/403/状态检查。必须在持有论文行锁后统计 **全部** `recheck_requests WHERE thesis_id=:id`（不筛状态）；`count>=1` 或 `status!=FAILED` → `40901`，不建单不审计不通知。合法：insert `RecheckRequest(thesis_id=thesis.id,school_id=thesis.school_id,applicant_user_id=current.id,reason=reason,status="pending")`，flush 得 id；可同步 `thesis.recheck_count=count+1` 作为兼容镜像，但唯一额度始终以实际 COUNT 为准；`transition_thesis_status(..., RECHECK_APPLIED, current_user, reason=reason, request=request)`，对全部启用 `institute_admin`（`status=1`）各调用一次 `notify_user(...,category="recheck_applied", title="教务处复审申请", content="某校提交1篇复审申请，请及时审批。", channels=("in_app","email"), commit=False)`；commit。审批驳回由他轨恢复 FAILED 后旧记录仍计次。返回 `recheck_id,thesis_status`。
- `rectify`：`issue_note` 去空格非空；锁定 `Theses` 行做404/403；仅 `FAILED` 可下发，状态不符40901，历史复审次数完全不参与判断。合法：insert `RectificationRecord(thesis_id=thesis.id,school_id=thesis.school_id,college_id=thesis.college_id,issued_by=current.id,issue_note=issue_note,status="pending",submit_version=0)`；`transition_thesis_status(..., RECTIFYING, current_user, reason=issue_note, request=request)`；对 `thesis.uploader_user_id` 一次 `notify_user(category="rectification_issued", title="论文整改通知", content=f"论文 {thesis_code} 被要求整改：{issue_note}", related_thesis_id=thesis.id, channels=("in_app","email"), commit=False)`；commit。返回 `rectification_id,thesis_status`。
- 同论文 `recheck` 与 `rectify` 都先锁同一行，故串行：先提交者从 FAILED 迁移到自己的目标；后到者取得锁后读新状态非 FAILED→40901，不建单/通知。必须使用事务隔离并避免先写后锁；通知只在全部校验/写入之后。

### 8. 整改列表与验收

- `RectificationItem`: `rectification_id,thesis_id,thesis_code,title,college_id,college_name,graduation_year,student_name,student_no,status,issue_note,response_note,submitted_at,submit_version,verify_comment,closed_at,created_at`。查询 `RectificationRecord` 以论文 join 取学院/届别/学生，必须 `rectification_records.school_id=current.school_id AND theses.is_deleted=False`；可选 `status∈{pending,submitted,closed}`、`college_id`、`graduation_year`；稳定 `rectification_records.id DESC`；不得出现他校。
- `verify` 请求严格：`decision∈{"approved","returned"}`，`verify_comment` 去空格非空，`expected_submit_version` 整数>0；非法42200。
- 锁顺序（与学院端提交集成约定）：先非锁定取 rectification 的 `thesis_id/school_id`（不存在404），再 `SELECT Thesis ... FOR UPDATE`（不存在/软删除404，跨校403），随后以 `with_for_update(populate_existing=True)` 重读 rectification 最新行。这样学院并发提交新版本时，本请求在取得锁后看到新的 `submit_version/status`；若版本不匹配/状态不再符合返回40901，不写闭环。学院端实现整改提交也必须先锁论文行再更新整改单并版本自增（依赖合同，写入开发交接）。
- 校验：`rectification.status=="submitted"`、`thesis.status=="RECTIFIED"`、`rectification.submit_version==expected_submit_version`，否则40901；版本先过期也40901。失败不写验收/状态/审计通知。
- `approved`：同一事务 `rect.status="closed"`、`closed_by=current.id`、`closed_at=utcnow()`、`verify_comment=comment`，`transition_thesis_status(..., RECTIFIED_CLOSED, current_user, reason=comment, request=request)`；原 `main_thesis`/所有文件不变（整改稿为独立 `rectification_thesis` 槽，不替换主文档）。最后通知上传者站内信+邮件；commit。响应 `status:"closed",thesis_status:"RECTIFIED_CLOSED",submit_version`。
- `returned`：同一事务 `rect.status="pending"`、`verify_comment=comment`（供学院看退回原因），保持 `submit_version` 原值，不写 `closed_by/closed_at`（保持 null），保留上次提交响应/附件作为证据；`transition_thesis_status(..., RECTIFYING, current_user, reason=comment, request=request)`；通知上传者站内信+邮件；commit。响应 `status:"pending",thesis_status:"RECTIFYING",submit_version`。之后同一 submitted 已不存在，持旧版本再次通过 40901；必须等学院重提使版本至少+1并改回 submitted/RECTIFIED 才可再验。
- 通知文案包含 `thesis_code` 与验收意见，category 分别 `rectification_closed`/`rectification_returned`，`related_thesis_id=thesis.id`，只通知上传者；同事务 DB 通知行随回滚撤销。所有验收/状态审计由 transition/record 完成，不重复写状态通知。

### 9. 状态流（本线动作）

```text
PENDING_SCHOOL --批量通过(SUB−>SUBMITTED; submitted_at=now)--> SUBMITTED
PENDING_SCHOOL --退回(required reason; 保存校审意见)--> RETURNED
                  退回/通过争同一论文行 → 后到者40901

FAILED --recheck(COUNT(recheck_requests)==0; insert pending)--> RECHECK_APPLIED
   └── --rectify(不受复审次数限制; insert pending rectification)--> RECTIFYING
两动作争同一论文行；只允许一个从FAILED生效

RECTIFIED --verify approved (locked submitted + expected_submit_version)
             --> rectification closed + Thesis RECTIFIED_CLOSED (主文档槽位不动)
RECTIFIED --verify returned --> rectification pending + Thesis RECTIFYING
             (submit_version不变；必须学院重提产生新version再验收)
```

不属于本模块的迁移：`RECTIFYING -> RECTIFIED` 与版本递增由学院端提交整改完成；复审审批/新轮评审发布由评估院及专家组完成；本模块只读结果与按规则推进本线状态，不绕过共享状态机。

## Risks / Trade-offs

- **并发通知/外部邮件**：邮件发送发生在数据库提交前是共享 notifier 的既有语义；缓解是先做完全部 DB 校验并调用通知（`commit=False`），任何异常回滚。测试用 mock provider，不把 mock 日志当真实外发。
- **跨 Track 锁顺序**：验收的乐观锁只有在学院端按“锁论文再改整改单”实现时才能在全并发下成立；实现时需把此约定交接给 Track 3 并做集成测试。模块内复审/整改/通过/退回同锁论文可证明互斥。
- **SQLite 与 MySQL 差异**：SQLite 不执行行锁，CI 可在其上测状态与事务原子性（monkeypatch/顺序），真实并发与 `FOR UPDATE` 需在 MySQL 集成环境复验；不通过直接写 SQL 绕过 ORM 造成方言差异。
- **最近发布快照的字段缺失**：历史/种子快照可能 `grade_snapshot`、分数或 JSON 为空；对外 `grade_label/is_passed` 需容错 null，不能回退读 `Theses` 当前值（会泄露未发布结果）。快照损坏只记录服务端 warning，不向高校返回原 JSON。
- **账号敏感字段**：手机/邮箱密文与哈希绝不出现在 schema；审计/日志临时密码脱敏；新号密码仅响应一次，如果用户关闭弹窗只能走重置补发，不在服务端重显。密码过期/锁定仍由共享 auth 判断，不在本模块重实现。
- **无新迁移**：若实现发现模型缺列，先停下报规约/设计；不能修改 migration 或绕开既有字段。
