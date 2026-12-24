# Tasks

> **归属轨道**：`Track 2 - AcademicAffairs`（学校教务处全栈线，建议分支 `feat/academic-affairs-management`）
> **基线要求**：开工前拉取最新集成代码，确认 Wave 0 + Wave 0.5（`foundation-amendment`）及学籍/学位、课程成绩、学院端等已合入依赖；以实际基线实跑为准。不直接开发旧 `main`。
> **独占范围**：`backend/app/modules/academic_affairs/`、`backend/tests/test_academic_affairs.py`、`frontend/src/api/academicAffairs.ts`、`frontend/src/views/academic_affairs/`、`frontend/src/router/modules/academicAffairs.ts`。共享底座和能力缺口先回规格，不在本线改表、迁移或公共认证/状态机。
> **当前状态**：本清单随两份 delta spec、`design.md` 与当前实现同步修订；功能实现与测试已写入 `feat/academic-affairs-management` 工作树，但独立验证、门禁复核与复审尚未完成，因此所有 checkbox 保持未勾选，待独立验证通过后逐项关闭；不得将规划或文档修订等同于实现、验收完成。

## 1. 后端公共契约与事务边界

- [ ] 1.1 `[Contract/Backend]` 在 `backend/app/modules/academic_affairs/schemas.py` 定义全部严格请求/响应（`extra="forbid"`、Trim 后非空、整数范围、枚举、只读/未知字段拒绝）：学校档案、学院、学院账号（创建响应唯一带临时密码，列表/更新不带）、校审项、批量通过项、结果摘要/列表/详情、固定八键 `AllowedExpertOpinion`、PDF 数据、复审/整改/验收请求及响应；不暴露 `*_enc/*_hash/password_hash/object_key/sha256/leader_user_id`。
- [ ] 1.2 `[Backend]` 在 `backend/app/modules/academic_affairs/router.py` 建立 `/api/v1/academic-affairs` 路由、统一 `ApiResponse`/分页、依赖与异常映射；学校档案首登例外只放行已改密并在服务层校验 `must_change_password=False`，其余接口角色+改密+档案完备；按对象真实存在/本校范围区分 `40400/40300`，确认全局验证、冲突、唯一键错误码返回 `42200/40901/40900` 且不泄露内部信息。
- [ ] 1.3 `[Backend]` 在 `backend/app/modules/academic_affairs/service.py` 固化写事务边界与共用辅助：写操作显式成功提交/异常回滚，`transition_thesis_status`、审计和 `notify_user(commit=False)` 同事务；`reset_user_temp_password`/`force_logout_user` 只校验并委托一次、不双提交；审计/日志不含密码、密文、token；论文行锁与按 ID 升序的批量锁约定按设计实现。

## 2. 学校档案、学院与院级账号（后端）

- [ ] 2.1 `[Backend]` 实现 `GET/PUT /school-profile`：读取当前登录学校；补全/更新 `school_name、province、city_code（四川省21市州）、city_address、student_count`（`student_count` 必须为 `1..2_147_483_647` 的正整数，`0`、负数、超上限或非整数返回 `42200`），置 `profile_completed=True` 并写学校档案审计；不改 `school_code`、不因二次 PUT 清标志、不接受未知/只读字段；未改密返回 `40301`。
- [ ] 2.2 `[Backend]` 实现 `GET/POST /colleges`、`PUT /colleges/{id}`：本校限定分页检索（转义 keyword 通配）、编码/名称等校验、新建唯一冲突 `40900`、`college_code` 创建后不可编辑（`college_code/school_id` 等只读/未知字段返回 `42200`）；停用学院时同事务停用其全部启用院级账号并逐个 `token_version+=1`、写学院及账号审计；启用学院只恢复学院、不复活账号，重复 PUT 幂等不重复增版本。
- [ ] 2.3 `[Backend]` 实现 `GET/POST /college-accounts`：只能建到本校启用学院，角色固定 `college`；校验 username 全局唯一、可选手机/邮箱格式与唯一；复用 `generate_temp_password(72)`、`hash_password`、`encrypt_sensitive/hmac_index`、`normalize_email/encrypt_email`；响应只此一次交付 10 位密码及 `initial_password_expires_at`，列表 keyword 只匹配用户名/姓名、手机邮箱用共享工具脱敏。
- [ ] 2.4 `[Backend]` 实现 `PUT /college-accounts/{id}` 与 `reset-password`/`force-logout`：更新仅允许 `real_name/status`，`college_id` 创建后不可编辑，携带 `college_id`、`username`、`role`、`school_id`、密码等只读/未知字段返回 `42200`；停用不删号且版本+1，启用要求所属学院启用、清失败锁但保留密码/改密标记/TTL；重置/强退仅允许本校 `college` 账号，目标不存在或非 `college` 统一 `40400`，他校 `college` 返回 `40300`；重置复用共享工具、刷新 72h、强制改密、版本+1/解锁，响应映射准确；强退只版本+1不改密码/标记/TTL/锁定；验证旧会话吊销。

## 3. 校审队列、受控文件与审核流转（后端）

- [ ] 3.1 `[Backend]` 实现 `GET /theses/audit-queue` 与 `GET /theses/{id}/preview-pdf`：只列本校未删除 `PENDING_SCHOOL`，支持届别/学院/学科/四字段 keyword 与稳定排序；主文档/查重报告仅 `PENDING_SCHOOL` 可按送审锚点预览、整改稿仅 `RECTIFIED` 可按最新整改单 `submit_version` 绑定 `rectification_thesis.version` 预览，均要求角色一致、`is_current=True` 的 PDF；不可审状态 `40901`，缺锚点/版本文件/对象/非PDF `40400`，跨校 `40300`；`open_stream` inline 返回安全文件名，不提供任意文件键/路径。
- [ ] 3.2 `[Backend]` 实现 `GET /theses/{id}/download-bundle`：仅本校未删除且 `PENDING_SCHOOL`（其余 `40901`）；必须按送审锚点取到当前主文档与查重报告各一份（缺失/失效/非PDF `40400`），附全部当前普通附件；排除未送审新稿、历史、整改稿/附件及他校内容；成员名安全清洗/重名区分，复用共享 `build_thesis_zip_stream(..., blind_mode=False)` 流式 ZIP；成功/失败不改变论文状态或版本。
- [ ] 3.3 `[Backend]` 实现 `POST /theses/batch-approve`：严格校验非空去重 items、`anonymity_verified is True`、正 expected version；按 ID 升序一次锁定，逐项校验存在/本校/状态/版本及两送审锚点可解析且为当前 PDF 文件记录（任一缺失/失效整批 `40901`），任一失败整批无副作用；成功同事务逐篇 `PENDING_SCHOOL→SUBMITTED`、保留 `submission_version`、刷新 `submitted_at=now`、写逐篇 transition 审计，只给全部启用评估院管理员发站内汇总通知；响应 `approved_count/thesis_ids`。
- [ ] 3.4 `[Backend]` 实现 `POST /theses/{id}/return`：锁论文行并校验本校 `PENDING_SCHOOL`，必填去空格原因存 `school_review_comment`，同事务 `→RETURNED`、状态审计、给上传者一条站内+邮件通知；重复/与批通过并发后到者 `40901` 且不产生第二次通知；通知调用后失败回滚业务/审计/通知行。

## 4. 全校统计、已发布结果与 PDF（后端）

- [ ] 4.1 `[Backend]` 实现 `GET /results/summary`：本校未删除+统一可选筛选，一次/等价一致口径输出七个字段 `draft_total、submitted_to_school_total、submitted_to_institute_total、sampled_total、not_sampled_total、reviewed_total、rechecking_total`；非草稿/已提交评估院11态/被抽中9态/NOT_SAMPLED/已评审有反馈/复审进行中按设计公式，无数据为0，不增旧稿无规格指标。
- [ ] 4.2 `[Backend]` 实现 `GET /results` 与 `GET /results/{id}`：只读 `school_feedbacks` 最大 `round_no` 及全部已发布历史；摘要/最新反馈分数等级结论等只用 `*_snapshot/status_snapshot`，禁止回退读 Thesis 当前分数字段；坏 JSON/非 list warning→空明细不回显原文、非 dict 项跳过；八键白名单按显式类型投影（字符串/有限非布尔数值/严格布尔，超长或类型不符的单字段→null），不把嵌套结构放行；详情返回文件元数据、历史轮次、复审与整改只读摘要，不泄露内部键；本校/软删、分页筛选正确且无 N+1。
- [ ] 4.3 `[Backend]` 实现 `GET /results/{id}/export-pdf`：校验本校未删除后必须有最新已发布快照，无快照 `40901` 且无文件/状态副作用；以最新快照字段+匿名八键专家意见构造 `EvaluationPdfPayload`，调用共享 `generate_evaluation_pdf` 返回有效中文 `%PDF-` 附件；不混入旧轮/当前未发布/内部专家标识，不生成或上传新文件。

## 5. 限次复审、整改下发与验收（后端）

- [ ] 5.1 `[Backend]` 实现 `POST /theses/{id}/recheck`：锁论文后仅本校未删除 FAILED 且全部 `recheck_requests` 历史计数为0才建 `pending` 申请，否则/并发后到 `40901`；同事务迁移 `RECHECK_APPLIED`、审计、通知全部启用评估院管理员站内+邮件；响应 `recheck_id/thesis_status`，失败无申请/状态/通知副作用。
- [ ] 5.2 `[Backend]` 实现 `POST /theses/{id}/rectify`：锁论文后仅本校未删除 FAILED，与历史复审次数无关；必填整改要求，创建 `pending` 记录、`→RECTIFYING`、审计、通知上传者站内+邮件；同论文与 recheck 争用同一失败状态时只允许一个成功，失败者 `40901` 且不残留单据或通知。
- [ ] 5.3 `[Backend]` 实现 `GET /rectifications` 与 `POST /rectifications/{id}/verify`：列表只本校未删除论文、支持状态/学院/届别；验收按设计锁顺序锁论文后重读最新整改单，严格检查 `submitted + RECTIFIED + expected_submit_version`；approved 置 closed/by/at/comment、`→RECTIFIED_CLOSED` 不动主文档及历史文件；returned 置 pending、写 verify_comment、保 submit_version/提交证据、`→RECTIFYING`；同事务通知上传者；旧 version/旧状态/并发后到409无副作用，学院须重提新版本后可再验。

## 6. 教务处前端与 API 集成

- [ ] 6.1 `[Frontend]` 在 `frontend/src/api/academicAffairs.ts` 封装全部接口类型（与后端十档/状态及七项统计一致），覆盖 PDF inline 预览、PDF 附件导出、ZIP 下载、文件流错误处理；首登档案接口允许首登，其余错误码 `40301` 等处理与共享 store/路由一致；不在浏览器持久化密码或 token。
- [ ] 6.2 `[Frontend]` 实现 `SchoolInfoView.vue`：显示/编辑本校档案、四川省21市州下拉、校验和保存（`student_count` 仅接受 `1..2_147_483_647` 的正整数，`0` 等非法值前端拦截并提示），成功后刷新 `/auth/me` 解锁；区分首登补全与后续修改；不展示只读/越权字段。保留/确认路由壳 `school-info` 首登例外。
- [ ] 6.3 `[Frontend]` 实现 `CollegesView.vue`（或同模块管理组件）：学院分页/筛选/启停/弹窗编辑（`college_code` 创建后只读展示、不可编辑）；学院账号按学院/状态筛选、创建、改名/启停、重置密码、强退（所属 `college_id` 创建后只读不可编辑，编辑仅允许 `real_name/status`）；停用/级联影响提示准确；创建或重置后仅以一次性对话框展示临时密码与有效期，不写 localStorage/sessionStorage/URL/日志、刷新不可恢复，提示用户安全交付；状态错误与为空处理。
- [ ] 6.4 `[Frontend]` 实现 `ReviewQueueView.vue`：校审队列筛选分页、当前主文档/查重报告/整改稿 PDF inline 预览（非PDF明确提示）、附件 ZIP 下载、勾选批量通过；批量通过必须逐项传正确 expected_submission_version、`anonymity_verified` 仅在用户明确勾选匿名确认后为 true；退回原因必填；处理部分/整体409后刷新真实状态，防重复提交、不假成功。
- [ ] 6.5 `[Frontend]` 实现 `ResultsView.vue`：七项统计/多维筛选分页、最新已发布与历史只读提示、最新分数等级结论（null显示“未发布/暂无”）、组长总结+八键匿名专家明细、中文 PDF 导出下载、未发布禁用/解释导出；复审按钮仅 FAILED 且历史申请数0可用，提交后刷新/以服务端为准，409不重试成重复申请；整改下发原因必填，仅在允许状态操作。
- [ ] 6.6 `[Frontend]` 实现 `RectificationsView.vue`：状态/学院/届别筛选分页、查看整改要求/学院回复/版本/验收意见，预览学院当前整改论文（缺文件时明确提示）及必要材料；通过/退回需意见必填并传 expected_submit_version，冲突409后刷新到最新 submitted/pending 并禁止自动重试；对已关闭只读，不把展示的整改稿当主文档替换。
- [ ] 6.7 `[Frontend]` 更新 `frontend/src/router/modules/academicAffairs.ts` 注册学校信息、学院账号、校审队列、结果查询、整改验收页面元信息/权限，兼容共享布局动态菜单与首登跳转；统一复用既有设计令牌/公共组件，不引入新持久化/运行时依赖，不修改其他端菜单或路由逻辑。

## 7. 测试、静态交接与验收证据

- [ ] 7.1 `[Contract/Test]` 编写/扩充 `backend/tests/test_academic_affairs.py`：学校档案 `student_count` 边界（`0`/负数/`2_147_483_648` 拒绝，`1`/`2_147_483_647` 接受）、`college_code` 创建后不可编辑、院级账号 `college_id` 创建后不可编辑且更新仅允许 `real_name/status`（只读/未知字段 `42200`）、非 `college` 目标重置密码/强退统一 `40400` 且他校 `college` `40300`；组织账号首登/鉴权、脱敏、唯一性、启停级联、版本吊销、重置/强退委托与审计脱敏；校审筛选、PDF/ ZIP 成员与隔离、批通过/退回的状态/审计/通知/缺参数/整批回滚、并发后到无副作用。
- [ ] 7.2 `[Contract/Test]` 覆盖统计七项公式与综合筛选、快照最新/历史/跨校/软删、未发布与草稿隔离、损坏JSON/非list/坏字段类型八键白名单与缺失容错、中文 PDF 内容与无快照409；复审限一次（含驳回后仍占额度）、与整改同论文互斥、失败回滚；预览/打包锚点防诱饵稿、整改版本与状态、缺存储对象、批通过缺材料整批回滚；整改列表与验收通过/退回、旧版本/旧状态/并发重提409且无状态审计通知残留。SQLite 顺序/回滚外，真实行锁并发须在可用 MySQL 集成环境实跑；不把 SQLite 结果当 MySQL 锁证据。
- [ ] 7.3 `[Frontend/Test]` 为前端关键纯逻辑或页面补最小自动测试（临时密码仅一次性内存态、状态/错误码映射、版本透传、匿名确认未勾选不请求、无快照不导出、409刷新不重试）；在当前基线支持的实际浏览器/启动环境走查首登→管理→校审→结果→整改，记录真实命令、输出和未执行边界，若缺框架/环境按门禁说明，不假称已跑。
- [ ] 7.4 `[Gate/Test]` 在最新依赖集成后的隔离分支上执行后端全量 pytest、相关测试/静态检查，前端 `npm run build`（含类型检查）、适用自动测试与关键路径验收；如实记录退出码、通过/失败数量、警告和跨线契约需 MySQL 复验项，全部作为绿后才交付用户签收，git 提交/推送另等用户明确指令。
- [ ] 7.5 `[Gate/Spec]` 执行 `openspec validate "academic-affairs-management" --strict`（实际 CLI 路径）、差异/空白/越界检查；核对两份 delta spec、design、tasks 与实现/证据一致；验收通过前关闭对应 checkbox，不将规划更新等同于实现或验收完成。
