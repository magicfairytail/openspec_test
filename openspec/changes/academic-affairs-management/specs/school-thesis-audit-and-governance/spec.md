# Spec Delta

## Purpose

定义学校教务处带 PDF 正文/查重报告在线预览的校级论文审核、精确口径全校结果统计与中文 PDF 导出、限 1 次复审申请以及问题论文整改下发与整改验收归档闭环规范。

## ADDED Requirements

### Requirement: 带 PDF 预览、匿名核验与跨版本乐观锁的校级论文审核
系统 SHALL 仅允许 `academic_affairs` 查看本校 `PENDING_SCHOOL` 待审论文并在线预览主文档/查重报告 PDF；批量通过 MUST 传入 `anonymity_verified = true` 及每篇的 `expected_submission_version`（任一篇与库中版本不匹配则整批回滚返回 `40901` 要求重览），未通过则填写非空原因退回 `RETURNED` 并通知学院。

#### Scenario: 教务处预览盲审主文档并携带送审版本批量通过或检测旧页版本过期回滚
- **GIVEN** 本校学院提交论文 A（`submission_version = 1`），甲预览 v1 期间，乙退回且学院重报产生了 v2（`submission_version = 2`）
- **WHEN** 教务处以最新 `expected_submission_version = 2` 且 `anonymity_verified = true` 批量通过；或甲仍持旧页 `expected_submission_version = 1` 提交
- **THEN** 最新版本批量通过成功推进至 `SUBMITTED` 并写 `audit_logs`；旧页版本不匹配触发整批回滚返回 HTTP `409`（`code = 40901`），未传 `anonymity_verified = true` 返回 `42200`

#### Scenario: 教务处越权预览或审核他校论文被拒绝
- **GIVEN** 目标论文属于其他高校
- **WHEN** `academic_affairs` 请求其预览、打包下载、审核通过或退回接口
- **THEN** 系统 MUST 返回 HTTP `403`（`code = 40300`）

### Requirement: 统一口径全校结果查询、发布快照读写隔离与含匿名专家评语 PDF 导出
系统 SHALL 向 `academic_affairs` 展示与院级一致的统计指标（`draft_total`、`submitted_to_school_total`、`sampled_total` 完整 9 态、`rechecking_total`；`reviewed_total` 按 `EXISTS(school_feedbacks)` 统计复审不倒退）；主视图与 PDF 导出仅读最新已发布快照（首次反馈前导出返回 `40901`，历史轮次单列 `published_feedback_history`），对外匿名专家明细统一为 `{expert_alias, total_score, grade, grade_label, is_passed, veto_triggered, veto_reason, comment}`。

#### Scenario: 复审获批后已评审总数不倒退且未发布复审分严格隔离不混用
- **GIVEN** 某论文初审已发布 `school_feedbacks` v1（得分 55、组长初审总结），评估院批准复审后状态回到 `SAMPLED`/`REVIEWING`，专家已提交新评分 82 但组长尚未点击“反馈高校”
- **WHEN** 本校 `academic_affairs` 查询统计卡片、查看结果详情或导出中文 PDF 报告
- **THEN** `reviewed_total` 保持包含该论文不减少且 `rechecking_total` 计入该论文；详情主视图与 PDF 仍完整展示 v1 已发布快照，待组长发布 v2 后原子切换为 v2 并在 `published_feedback_history` 只读保留 v1；尚未发布任何反馈的论文请求导出 PDF 返回 `40901`

#### Scenario: 教务处按学院与届别筛选结果并导出含匿名专家评语的中文 PDF 报告
- **GIVEN** 本校存在已发布 `school_feedbacks` 快照的论文
- **WHEN** 本校 `academic_affairs` 查询统计卡片与结果列表并导出单篇 PDF
- **THEN** `submitted_to_school_total` 与下属学院加总严格一致，导出接口返回包含组长总结与统一脱敏字段匿名专家明细的 `%PDF-` 合法中文报告流

### Requirement: 并发互斥复审申请与跨版本整改验收闭环
系统 SHALL 在单事务内锁 `theses` 行互斥处理本校 `FAILED` 论文的复审申请（校验 `COUNT(recheck_requests) < 1` 提交即计次并通知评估院）与下发整改（并发冲突返回 `40901`）；进入 `RECTIFIED` 后教务处预览必交 `rectification_thesis` PDF 并携带 `expected_submit_version` 验收关闭（`RECTIFIED_CLOSED`）或退回重改（版本过期返回 `40901`）。

#### Scenario: 复审被驳回后二次申请或与下发整改并发提交均被拦截
- **GIVEN** 本校论文 A 初审 `FAILED` 后已申请过 1 次复审被驳回；论文 B 初审 `FAILED` 且两个窗口同时并发提交复审申请与下发整改
- **WHEN** 分别执行上述请求
- **THEN** 论文 A 二次复审返回 `40901`；论文 B 在行锁保护下仅先到者生效，后到者返回 `40901` 且不产生多余单据或通知

#### Scenario: 教务处携带整改提交版本号验收归档或拦截过期旧页
- **GIVEN** 本校某论文整改单被退回后由学院重提产生 `submit_version = 2`，处于 `RECTIFIED` 状态
- **WHEN** 教务处持旧页 `expected_submit_version = 1` 提交验收，或预览新版 `rectification_thesis` 后持 `expected_submit_version = 2` 提交验收通过
- **THEN** 旧版本号请求返回 `40901` 拒绝；版本号匹配验收通过置整改单 `closed`（写入 `closed_by/closed_at`）并推进论文至终态 `RECTIFIED_CLOSED`
