#!/usr/bin/env bash
# macOS / Linux / Git Bash 一键启用项目级 OpenSpec SDD Git Hooks
set -euo pipefail

chmod +x .githooks/pre-commit .githooks/commit-msg scripts/sdd_guard.py
git config core.hooksPath .githooks
echo "已启用项目级 Git Hooks (.githooks)。"
