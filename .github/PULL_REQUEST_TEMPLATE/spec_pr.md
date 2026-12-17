## [Spec PR] 需求与设计规格评审（仅评审「要做成什么样」）

> **评审隔离铁律**：本 PR **仅允许** 修改 `openspec/changes/<change-name>/` 下的规划制品（`proposal.md`、`specs/`、`design.md`、`tasks.md`），**严禁包含业务代码**，**严禁直接修改 `openspec/specs/` 主规格**。Spec PR 必须由负责人（架构师 / PM / 测试）人工审批合入后，方可拉分支提交 Code PR。

### 变更信息
- **OpenSpec Change 名称**：`<!-- 例如：college-submission -->`
- **归属轨道**：`[ ] Foundation  [ ] Track 1 评估院  [ ] Track 2 教务处  [ ] Track 3 二级学院  [ ] Track 4 专家评审`
- **提交前缀规范**：所有提交均使用 `spec:` 前缀

### 人工评审必查清单（Agent 只许提议，不许自批）
- [ ] 本 PR 不包含任何 `backend/`、`frontend/`、`deploy/` 业务代码改动
- [ ] 未直接修改 `openspec/specs/` 主规格（遵循 OpenSpec Delta 模式，归档时统一合并）
- [ ] `proposal.md` 已明确 In Scope、Out of Scope 与独占代码目录边界
- [ ] `specs/` 每个 Requirement 均明确角色与省-校-院三级数据范围，Scenario 覆盖正向与越权（403）场景
- [ ] `design.md` 已冻结 REST API 契约、状态机流转及 Alembic 迁移策略
- [ ] 本地与 CI 均已通过 `openspec validate "<change-name>" --strict`
