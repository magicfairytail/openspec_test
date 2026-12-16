# Spec Delta

## Purpose

定义面向四川省评估院管理端的全省本科论文抽检数据聚合分析接口与 ECharts 系统使用数据大屏展示规范，确保大屏各指标真实反映数据库实时统计结果且严格限评估院角色访问。

## ADDED Requirements

### Requirement: 评估院数据大屏核心指标实时聚合
系统 SHALL 仅向 `institute_admin` 提供数据大屏聚合接口，返回：全省论文总量/已抽检数/已评审数/通过率、近 12 个月月度论文提交量与评审完成量趋势、高校论文提交量 Top 10 排名、查重分析率区间分布、系统访问/操作频次统计（小时/日/月/年）以及最新抽检批次运行明细列表。

#### Scenario: 评估院管理员加载数据大屏获取一致统计指标
- **GIVEN** 数据库中已录入多所高校不同月份上报、抽检、评审及带查重率的论文记录与审计日志
- **WHEN** `institute_admin` 请求大屏统计接口并打开系统使用数据大屏页面
- **THEN** 接口返回 HTTP `200`，各维度统计数值与数据库实际记录一致，前端 ECharts 正常渲染月度折柱混合图、高校排名柱状图、查重率/通过率环形图及运行明细表

#### Scenario: 空数据环境下大屏安全返回零值结构不报错
- **GIVEN** 数据库中尚无任何论文或抽检批次记录
- **WHEN** `institute_admin` 请求大屏统计接口
- **THEN** 接口返回 HTTP `200` 且所有计数为 `0`、比率为 `0.0`、列表为空数组，无除零异常

#### Scenario: 非评估院角色访问省级数据大屏被拒绝
- **GIVEN** 当前登录用户为 `academic_affairs`、`college`、`expert_leader` 或 `expert`
- **WHEN** 其尝试调用 `/api/v1/institute/dashboard/overview`
- **THEN** 系统 MUST 返回 HTTP `403`（`code = 40300`）
