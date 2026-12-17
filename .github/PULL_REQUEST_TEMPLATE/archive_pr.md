## [Archive PR] 变更归档与主规格合并

> **主规格合并窗口**：仅在对应的 Spec PR 与 Code PR 均已合入 `main` 并完成验收后，通过 `openspec-archive-change` 将 Delta Spec 同步至 `openspec/specs/` 并将变更目录移动至 `openspec/changes/archive/`。

### 归档信息
- **归档变更名**：`<!-- 例如：college-submission -->`
- **关联 Spec PR / Code PR**：`#<!-- Spec PR -->` / `#<!-- Code PR -->`
- **分支命名**：`archive/<change-name>`（仅 `archive/*` 分支允许修改 `openspec/specs/` 主规格）

### 归档检查清单
- [ ] `tasks.md` 全部任务已勾选完成
- [ ] 已执行 `openspec validate --all --strict` 零错误零警告
- [ ] 本 PR 仅包含 `openspec/` 归档与主规格同步改动（提交前缀使用 `spec(archive):`）
- [ ] 归档合入后已通知其余并行轨道成员拉取最新 `main`
