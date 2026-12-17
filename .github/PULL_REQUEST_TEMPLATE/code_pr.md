## [Code PR] 代码实现与测试验收（仅评审「做得对不对」）

> **防偷改 Spec 红线**：本 PR **严禁修改** `openspec/specs/`、`openspec/config.yaml` 或当前变更的 `proposal.md` / `design.md` / `specs/` 来迁就代码！若编码中发现规格缺陷，必须先单独提交 Spec PR 经人工评审合入后再继续编码。

### 关联规格
- **对应已合入 Spec PR**：`#<!-- 填写 Spec PR 编号或 main 基线 -->`
- **对应 OpenSpec Change**：`<!-- 例如：college-submission -->`
- **归属轨道**：`[ ] Foundation  [ ] Track 1 评估院  [ ] Track 2 教务处  [ ] Track 3 二级学院  [ ] Track 4 专家评审`

### 原子提交与范围自查
- [ ] 提交历史严格按 `feat:` / `fix:` / `test:` / `refactor:` / `chore(tasks):` 原子拆分，一事一提
- [ ] **未修改**任何 `openspec/specs/`、`proposal.md`、`design.md`、`specs/*.md` 文件
- [ ] 仅修改本轨道独占目录，未越界改动其他轨道代码或冻结的公共表迁移
- [ ] 已对照 `specs/` 全部 Scenario 补齐后端 `pytest` 业务与 403 越权测试
- [ ] `cd backend && pytest -v` 全部通过
- [ ] `cd frontend && npm run build`（`vue-tsc --noEmit && vite build`）零错误通过
- [ ] 仅在对应任务完成后勾选 `openspec/changes/<change-name>/tasks.md`（独立 `chore(tasks):` 提交）
