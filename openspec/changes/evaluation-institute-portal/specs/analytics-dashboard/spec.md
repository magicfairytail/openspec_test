# Spec Delta

## Purpose

定义面向四川省评估院管理端的全省本科论文抽检数据聚合分析与系统使用数据大屏规范，确保系统访问 PV/UV 取自独立 `access_logs` 表且各项业务统计在多届别与空库下均精确可靠。

## ADDED Requirements

### Requirement: 基于独立访问日志与业务数据的评估院大屏实时聚合
系统 SHALL 仅向 `institute_admin` 提供大屏统计接口（按 `graduation_year` 或自然年筛选），PV/UV 聚合自 `access_logs`；所有业务指标 MUST 排除 `is_deleted = true` 与 `DRAFT` 草稿并按唯一 `thesis_id` 去重（通过率分母为至少发布一轮结果的唯一抽检论文数、分子为最新已发布结论合格数；查重率分布按已提交校审非草稿论文去重聚合）。

#### Scenario: 评估院管理员加载数据大屏获取真实 PV/UV 与抽检质量指标
- **GIVEN** `access_logs` 中存在多条登录与工作台访问记录，且 `theses` 中存在多高校论文与评议数据
- **WHEN** `institute_admin` 打开系统使用数据大屏（自动上报一次 `dashboard_open` 访问）并加载统计概览
- **THEN** 接口返回 HTTP `200`，`traffic_stats` 准确反映 `access_logs` 时间窗口计数，业务图表数据与数据库一致，空库下所有数值与比率安全返回 `0` / `0.0`

#### Scenario: 非评估院角色访问省级数据大屏被拒绝
- **GIVEN** 当前登录用户为 `academic_affairs`、`college`、`expert_leader` 或 `expert`
- **WHEN** 其尝试调用 `/api/v1/institute/dashboard/overview`
- **THEN** 系统 MUST 返回 HTTP `403`（`code = 40300`）
