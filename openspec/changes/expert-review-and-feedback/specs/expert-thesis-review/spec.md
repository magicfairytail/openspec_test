# Spec Delta

## Purpose

定义普通评审专家有效任务隔离、未审批置空详情、左右分栏原生 PDF 预览与流式打包下载，以及提交时二次同校回避校验、二级要素防漏填、满分快照、文件版本绑定与服务端权威重算汇总（含一票否决平均分归零）的规范。

## ADDED Requirements

### Requirement: 专家有效任务隔离、真双盲脱敏与严禁查重报告泄露
系统 SHALL 仅向 `expert` 展示本人当前有效（非 `cancelled`）任务，在列表、详情、工作台与下载中严格隐藏 `school_name`/`college_name`/`student_name`/`student_no`/`supervisor`，**严禁向普通专家开放 `plagiarism_report` 查重报告下载/预览**，主文档剥离 PDF 元数据；未提交任务时间/分数/等级返回 `null`；越权或已收回任务返回 `40300`。

#### Scenario: 普通专家列表、详情与下载严格双盲且彻底剔除查重报告
- **GIVEN** 论文已上传 `main_thesis`、`plagiarism_report` 与 `attachment`，任务 A 指派给专家 1，任务 B 已被收回（`cancelled`）
- **WHEN** 专家 1 查询列表、查看任务 A 详情、下载打包 ZIP 及尝试访问任务 B
- **THEN** 列表/详情无任何高校/学院/学生/导师信息且时间/分数/等级为 `null`；打包 ZIP 仅含去元数据主文档与盲审附件（**不含 `plagiarism_report`**）且条目名已匿名；访问任务 B 返回 `40300`

### Requirement: 专家草稿恢复、事前匿名检查、否决互斥校验与达标人数精确舍入汇总
系统 SHALL 支持 `save-draft` 暂存恢复；正式提交 MUST 二次校验同校回避、写 `thesis_file_id`、必填评语（≥20字）并**执行事前匿名检查（拦截 `comment`/`veto_reason` 含专家本人实名或机构返回 `42200`）**：触发否决必填 `veto_reason` 且 `item_scores` 允许空 `[]` 直记 `0.00`/`D`；未否决强制全分项无漏填/负分/重复/跨模板项；达标全员交卷先 Decimal `ROUND_HALF_UP` 舍入 2 位小数再判定。提交事务 MUST 对对应 `theses` 行加排他锁，并在获锁后重新统计当前轮 `submitted` 数量、否决票与有效目标人数；达到目标时必须在同一事务内完成论文汇总字段（`avg_score`、`final_grade`、状态 `REVIEWED_PENDING`）与组长通知，不得因并发提交丢失汇总或在阈值边缘重复结算。

#### Scenario: 专家暂存评议草稿后恢复且正式提交拦截不足20字或含本人署名的评语
- **GIVEN** 专家 1 打开任务 A，填入了部分二级指标分数与草稿评语
- **WHEN** 专家 1 点击“保存草稿”后退出并重新请求任务 A 详情；随后提交评语不足 20 字或评语中写有本人姓名/所属机构名
- **THEN** 保存草稿置为 `draft` 并在重开时完整恢复；评语不足 20 字或包含本人实名/所属机构名时正式提交均返回 HTTP `422`（`code = 42200`）提示修改，将误署名拦截在提交前

#### Scenario: 勾选一票否决时无需填写任何二级要素即可直接提交并记零分判 D
- **GIVEN** 专家 1 在工作台勾选 `veto_academic = true` 并填写 `veto_reason` 及不少于 20 字评语，未填写任何二级指标分项（`item_scores = []`）
- **WHEN** 专家 1 点击“立即提交”
- **THEN** 系统 MUST 允许提交通过，服务端直接记 `total_score = 0.00, grade = "D", is_passed = false`，绝不因 `item_scores` 为空返回 `42200`

#### Scenario: 未否决时漏填、负分、重复项或跨模板指标均被拒绝且服务端权威重算
- **GIVEN** 锁定模板含 5 个二级评议要素，专家未勾选一票否决
- **WHEN** 专家提交漏填项、负分、重复 `rubric_item_id`、其他模板指标 ID，或填写全部 5 个要素（合计 78 分）但伪造 `total_score = 99`
- **THEN** 任何非法分项请求均被拒绝返回 HTTP `422`（`code = 42200`）；合规请求严格按服务端重算记 `total_score = 78.00, grade = "B"` 并存 `max_score_snapshot` 与 `thesis_file_id`

#### Scenario: 临床医学特殊模板与 59.995 边界按先舍入再判定规则准确汇总
- **GIVEN** 临床医学论文锁定 `pass_score = 7.00`、`grade_thresholds_json = {"A":9,"B":8,"C":7,"D":0}` 模板获 `8.00` 与 `7.00` 分；通用百分制论文锁定 `pass_score = 60.00`、`{"A":90,"B":75,"C":60,"D":0}` 模板获 `59.99` 与 `60.00` 分（原始均分 `59.995`）
- **WHEN** 两篇论文第二位专家均提交触发当轮自动汇总
- **THEN** 临床论文均值 `7.50` 判合格 `C`；通用论文先 `ROUND_HALF_UP` 舍入为 `60.00` 再统一判合格 `C`（页面、快照与 PDF 结论完全一致），均推进至 `REVIEWED_PENDING` 并通知组长

#### Scenario: 目标 2 人中 1 人被撤销后仅剩 1 人提交不触发提前汇总，且双人评审中任一人否决即归零
- **GIVEN** 论文 A 目标 2 人但专家 2 已被系统自动撤单（`cancelled`），仅剩专家 1 提交；论文 B 目标 2 人且专家 1 否决、专家 2 提交 `86.00` 分
- **WHEN** 两篇论文分别完成各自专家提交
- **THEN** 论文 A 因 `已提交 1 < 目标 2` MUST 保持 `REVIEWING` 等待组长补派（不提前进入 `REVIEWED_PENDING`）；论文 B 达标汇总强制写入 `avg_score = 0.00, final_grade = "D"` 并推进至 `REVIEWED_PENDING` 通知组长

#### Scenario: 两位专家并发提交达到目标人数后必须只结算一次并推进状态
- **GIVEN** 论文目标人数为 2 人，专家 1 与专家 2 均已打开工作台且尚未提交
- **WHEN** 两位专家在同一时刻分别提交合规评分，两个事务均进入最终提交阶段
- **THEN** 提交事务通过 `theses` 行锁串行化；后获得锁的事务必须看到前一事务已提交的记录并重新汇总。最终两条任务均为 `submitted`，论文 MUST 变为 `REVIEWED_PENDING`，`avg_score`、`final_grade` 与两票的权威计算结果一致且非空，组长完成通知只发送一次；任何一次原子提交成功后都不得停留在 `REVIEWING` 或保留空汇总
