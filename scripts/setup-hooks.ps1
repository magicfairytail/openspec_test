# Windows PowerShell 一键启用项目级 OpenSpec SDD Git Hooks
$ErrorActionPreference = "Stop"

git config core.hooksPath .githooks
if ($LASTEXITCODE -ne 0) {
    Write-Error "设置 git core.hooksPath 失败，请检查 .git/config 写入权限。"
    exit $LASTEXITCODE
}

Write-Host "已启用项目级 Git Hooks (.githooks)：" -ForegroundColor Green
Write-Host "  - pre-commit : 拦截暂存区混改 Spec 与代码、拦截四轨道越界"
Write-Host "  - commit-msg : 强制 spec:/feat:/fix:/test:/chore(tasks): 原子提交与主规格保护"
