# README Mac Onboarding Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把项目 README 收口成适合另一位 Mac 开发者直接启动、配置和使用的一页式指南。

**Architecture:** 保留现有功能说明和协议说明，只重排结构并补齐环境、首次启动、常用命令、数据目录和安全边界。内容以真实入口 `inventory-reverse` CLI、`FastAPI` Web 服务和 `.env.example` 为准，不引入新的运行时机制。

**Tech Stack:** Markdown, Python 3.12, `uv`, FastAPI, SQLite.

---

### Task 1: 盘点 README 需要补齐的入口信息

**Files:**
- Modify: `README.md`
- Reference: `.env.example`
- Reference: `pyproject.toml`
- Reference: `src/inventory_reverse/cli.py`
- Reference: `src/inventory_reverse/config.py`

- [ ] **Step 1: Confirm the real startup and environment surface**

Check the existing CLI and config code to confirm the only documented environment variables are:

```text
INVENTORY_DB_PATH
INVENTORY_EXPORT_DIR
RUN_REAL_SMOKE
```

Also confirm the documented CLI entry points:

```text
inventory-reverse init-db
inventory-reverse serve
inventory-reverse collect-once
inventory-reverse export-csv
inventory-reverse export-xlsx
inventory-reverse rebuild-category-counts
inventory-reverse smoke
```

- [ ] **Step 2: Record the onboarding order**

Use this order in the README:

```text
1. Install prerequisites
2. Copy and edit `.env`
3. Initialize the database
4. Start the web service
5. Open the browser UI
6. Run collection or export commands
7. Run tests
```

### Task 2: Rewrite README into a Mac onboarding guide

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Rework the top-level structure**

Replace the current long-form introduction-first layout with these sections:

```text
# Inventory Reverse
## What this project does
## Mac prerequisites
## Environment variables
## First start
## Daily usage
## Data directories
## Testing
## Troubleshooting
## Safety notes
```

- [ ] **Step 2: Add the Mac environment section**

Document the minimum environment as:

```text
- macOS
- Python 3.12
- `uv`
- Git
```

Describe the expected local workspace layout:

```text
data/         SQLite database and runtime state
exports/      CSV/XLSX output files
src/          application code
tests/        pytest suite
```

- [ ] **Step 3: Add a first-run command block**

Include the exact commands below so a new developer can bootstrap from a fresh checkout:

```bash
uv venv
uv pip install -e ".[dev]"
cp .env.example .env
uv run inventory-reverse init-db
uv run inventory-reverse serve --host 127.0.0.1 --port 18080
```

- [ ] **Step 4: Document the environment variables explicitly**

Explain the variables exactly as used by the code:

```text
INVENTORY_DB_PATH=data/app.sqlite3
INVENTORY_EXPORT_DIR=exports
RUN_REAL_SMOKE=1
```

Clarify that `RUN_REAL_SMOKE` is only for explicit real-network smoke runs and is off by default.

- [ ] **Step 5: Add a compact daily-use section**

Include the real commands for:

```bash
uv run inventory-reverse collect-once --category-re "网球拍" --page-size 100
uv run inventory-reverse export-csv
uv run inventory-reverse export-xlsx
uv run pytest -q
```

Also list the main browser pages:

```text
/
/products
/runs
/logs
/settings
```

- [ ] **Step 6: Preserve existing domain-specific notes**

Keep the current protocol, pricing, time display, metrics, and safety notes, but move them under lower-priority sections so onboarding appears first.

### Task 3: Validate the documentation update

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Search the README for broken or misleading setup text**

Verify there is no reference to unsupported scripts or missing setup steps:

```bash
rg -n "run_dev.sh|TODO|TBD|placeholder" README.md
```

- [ ] **Step 2: Run the test suite that covers CLI help and README guardrails**

Run:

```bash
uv run pytest -q
```

Expected:

```text
all tests pass
```

- [ ] **Step 3: Manually inspect the new README headings**

Confirm the onboarding sections appear in the intended order and the first-start commands match the code.

### Task 4: Commit and push

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Review the diff before committing**

Use:

```bash
git status --short
git diff --stat
git diff -- README.md
```

- [ ] **Step 2: Commit the documentation-only change**

Use a commit message in the required format:

```bash
git add README.md docs/superpowers/plans/2026-07-01-readme-mac-onboarding.md
git commit -m "docs(readme): 完善 mac 环境与启动说明"
```

- [ ] **Step 3: Push the branch**

Use the current branch name and push it to the configured GitHub remote:

```bash
git push origin feat/productized-ui-drawer-category-tree
```
