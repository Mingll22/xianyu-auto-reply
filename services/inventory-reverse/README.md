# Inventory Reverse

`Inventory Reverse` 是一个面向单机使用的轻量 Python 服务，用来登录指定网店后台、按分类正则分页采集商品库存，并通过网页、JSON API、CSV/XLSX 导出提供查询能力。

本项目已经整理成可持续运行、可测试、可维护的工程结构。对接手者来说，最重要的是：先把本地环境准备好，再初始化 SQLite 数据库，然后启动 Web 服务。

## Mac 快速开始

这是给另一位 Mac 开发者的最短启动路径。

### 1. 安装前置条件

需要准备：

- macOS
- Python 3.12
- `uv`
- Git

如果本机没有 `uv`，先按你习惯的方式安装它即可。项目本身不依赖额外的系统级服务。

### 2. 初始化本地环境

在仓库根目录执行：

```bash
uv venv
uv pip install -e ".[dev]"
```

### 3. 准备环境变量

项目不会自动读取 `.env`，因为代码里直接通过 `os.getenv` 读取环境变量。
推荐做法是把示例文件复制出来，然后在当前 shell 里导入：

```bash
cp .env.example .env
set -a
source .env
set +a
```

`zsh` 和 `bash` 都可以这样用。你也可以选择自己习惯的方式导出变量，只要最终进程能读到即可。

### 4. 初始化数据库

```bash
uv run inventory-reverse init-db
```

默认数据库路径是 `data/app.sqlite3`。

### 5. 启动服务

```bash
uv run inventory-reverse serve --host 127.0.0.1 --port 18080
```

开发时如需热重载：

```bash
uv run inventory-reverse serve --host 127.0.0.1 --port 18080 --reload
```

### 6. 打开页面

浏览器访问：

```text
http://127.0.0.1:18080/
```

常用页面：

- `/`
- `/products`
- `/runs`
- `/logs`
- `/settings`

## 环境变量

项目当前只使用下面三个环境变量：

- `INVENTORY_DB_PATH`：SQLite 数据库路径，默认 `data/app.sqlite3`
- `INVENTORY_EXPORT_DIR`：导出目录，默认 `exports`
- `RUN_REAL_SMOKE`：是否允许真实网络 smoke，默认不启用，只有显式设为 `1` 才会执行

`.env.example` 内容如下：

```bash
INVENTORY_DB_PATH=data/app.sqlite3
INVENTORY_EXPORT_DIR=exports
```

如果你要执行真实网络 smoke，再额外设置：

```bash
export RUN_REAL_SMOKE=1
```

## 项目做什么

- FastAPI Web 服务，提供工作台、商品库、采集、日志页面
- `requests.Session` 统一登录与会话复用
- 登录失效时自动重新登录一次并重试当前请求
- 以 `Assistant/PriceManage.gspx` 作为主分类来源，解析 `TreeView dataSource + pageId + 表头中文映射`
- 以 `CustomFields/CustomFieldsScript.gspx` 的 `CarpaLanguage` 作为字段中文映射最高优先级来源
- 商品分页采集主协议切换为 A 版 `GetPagerData`，解析 `itemList.fields + itemList.rows`
- 保留旧分类页 / B 版分页协议作为 fallback，仅在主链异常时使用并写入日志
- SQLite 落库，记录 `settings / products / collect_runs / collect_run_pages / request_logs`
- APScheduler 每小时自动采集
- JSON API 供 Agent 或其他脚本使用
- CSV / Excel 导出
- 简单文本 metrics
- `uv` 统一命令入口

## 目录结构

```text
.
├── src/inventory_reverse/
│   ├── app.py
│   ├── auth.py
│   ├── cli.py
│   ├── collector.py
│   ├── config.py
│   ├── crypto.py
│   ├── exporters.py
│   ├── http_client.py
│   ├── parsers.py
│   ├── repository.py
│   ├── scheduler.py
│   ├── schemas.py
│   ├── static/
│   └── templates/
├── tests/
├── data/
├── exports/
├── pyproject.toml
├── uv.lock
└── README.md
```

## 日常使用

### 配置账号

1. 打开工作台 `/`
2. 点击右上角或快捷操作里的“配置”
3. 填写 `company_name`
4. 填写 `username_plain`
5. 填写 `password_plain`
6. 设置 `category_re`，默认可用 `网球拍`
7. 设置 `interval_minutes`
8. 保存

说明：

- 页面不会回显真实密码，只显示掩码
- 密码输入框留空保存表示保留旧密码
- 保存配置后后端会立即做一次登录验证，但不会采集商品
- 当前密码保存在本地 SQLite，适合本地单机使用，不适合多用户生产部署
- `data/app.sqlite3` 里可能包含账号密码，不要提交到 Git

### 手动采集一次

页面方式：

- 打开工作台 `/`
- 点击“立即采集”

工作台可直接看到：

- 登录状态、最近登录验证时间、Session 掩码
- 当前 run 状态与阶段
- 节点进度与分页进度
- 商品总数、数据新鲜度、最近成功采集时间
- 最近异常与最近采集

CLI 方式：

```bash
uv run inventory-reverse collect-once --category-re "网球拍" --page-size 100
```

`collect-once` 会采集该正则命中的所有目标节点和所有分页；只有 `smoke` 才支持 `--limit-nodes`。

### 每小时自动采集

- 服务启动后会初始化调度器
- 如果配置完整，会按 `interval_minutes` 建立定时任务
- 默认建议值是 `60`
- 若未配置密码，则不会启动有效采集任务
- 已有采集任务运行时，新手动触发会被拒绝，避免并发踩踏

### 导出 CSV / Excel

页面上可直接点击导出按钮，也可以使用 CLI：

```bash
uv run inventory-reverse export-csv
uv run inventory-reverse export-xlsx
```

带查询条件导出示例：

```bash
uv run inventory-reverse export-csv --category-re "网球拍" --only-in-stock
uv run inventory-reverse export-xlsx --brand "Wilson"
```

导出文件默认写入 `exports/`。

导出中的时间字段默认转换为中国标准时间 `YYYY-MM-DD HH:mm:ss`。

## 查询 API

```text
GET  /api/health
GET  /api/status
GET  /api/products
GET  /api/products/{product_id}
GET  /api/categories
GET  /api/runs
GET  /api/runs/{run_id}
POST /api/collect
```

`GET /api/products` 支持：

- `q`
- `category_typeid`
- `include_children`
- `limit`
- `offset`
- `sort`
- `only_in_stock`
- `updated_after`

分页返回至少包含：

- `items`
- `total`
- `limit`
- `offset`
- `has_prev`
- `has_next`

## 商品库页面

- 分类树支持递归展开 / 折叠、搜索分类名，并显示 `direct_product_count / subtree_product_count`
- 分类树通过左侧覆盖面板展开，避免长期挤占商品表格主体宽度
- `GET /api/categories/tree?q=网球拍` 会保留祖先链，便于搜索结果仍保持层级
- 点击分类节点时只刷新右侧商品列表，不刷新整页
- 上一页 / 下一页使用局部刷新分页，不跳整页
- 默认只展示核心列；完整字段在抽屉详情、导出结果或 `/api/products/{id}` 的 `raw_json`
- 默认“分类”列只展示主路径，若商品同时命中多个分类会显示 `+N`

## 增量更新语义

商品入库采用增量更新，不再把业务源 `modifiedtime` 当本地更新时间：

- `first_seen_at`：本地第一次采集到该商品的时间
- `last_seen_at`：本地最近一次采集仍然看到该商品的时间
- `updated_at`：仅当商品关键字段发生变化时才更新
- `source_modifiedtime_ms` / `source_modifiedtime_iso`：业务系统返回的源修改时间
- `raw_hash`：基于商品业务字段计算的哈希，用于判断本次采集是新增、更新还是未变

运行记录会同步累计：

- `inserted_count`
- `updated_count`
- `unchanged_count`
- `seen_count`

因此：

- 新商品：设置 `first_seen_at`、`last_seen_at`、`updated_at`
- 已存在且内容变化：更新业务字段、`raw_json`、`raw_hash`、`last_seen_at`、`updated_at`
- 已存在且内容未变：只更新 `last_seen_at`，不更新 `updated_at`

商品详情抽屉会同时展示：

- 首次采集
- 最近看到
- 本地更新时间
- 业务修改时间

Products 页默认“更新时间”列展示的是本地 `updated_at`。

## 价格字段说明

项目按下面顺序解析字段中文映射：

- `CustomFields/CustomFieldsScript.gspx` 的 `CarpaLanguage`
- `PriceManage.gspx` 的 `columnsParams`
- `PriceManage.gspx` 的 Grid 表头
- 内置 `FIELD_LABELS`

当前价格字段语义：

- `preprice`：批发价格
- `preprice2`：最低卖价
- `preprice4`：代理价格
- `minprice`：最低售价
- `costprice`：商品成本
- `recprice`：参考成本价
- `recpricebase`：参考成本基价
- `dprecprice`：最近折后进价
- `grossprofit`：毛利率

商品库默认展示核心价格列：

- 批发价格 `preprice`
- 最低卖价 `preprice2`
- 成本 `costprice`
- 毛利率 `grossprofit`

完整价格字段统一放在商品详情抽屉和导出中展示。

## 时间显示说明

项目内部仍以 UTC / ISO 存储时间；所有用户可见展示统一转换为中国标准时间 `Asia/Shanghai`：

- 工作台、商品库、采集、日志页面
- 详情抽屉
- CSV / Excel 导出

## 主采集协议

- 分类树主来源：`POST /Assistant/PriceManage.gspx`
- 动态提取：`pageId`、`tvCate dataSource`、Grid 表头中文映射
- 商品分页主协议：`POST /Carpa.Web/Carpa.Web.Script.DataService.ajax/GetPagerData`
- 主响应结构：`itemList.fields + itemList.rows`
- 每页固定 `count=100`
- 当主链异常时，系统会记录日志并可退回旧分类页 / B 版分页协议

## Metrics

服务提供：

```text
GET /metrics
```

当前至少包含：

- `inventory_product_count`
- `inventory_last_collect_timestamp`
- `inventory_last_collect_success`
- `inventory_collect_running`
- `inventory_last_collect_duration_seconds`
- `inventory_request_failures_total`

## 测试

运行：

```bash
uv run pytest -q
```

CLI help 验证示例：

```bash
uv run inventory-reverse --help
uv run inventory-reverse serve --help
uv run inventory-reverse smoke --help
uv run inventory-reverse collect-once --help
uv run inventory-reverse rebuild-category-counts
uv run inventory-reverse export-csv --help
uv run inventory-reverse export-xlsx --help
```

## 真实 Smoke

真实网络 smoke 默认关闭，只能显式开启：

```bash
RUN_REAL_SMOKE=1 uv run inventory-reverse smoke --category-re "网球拍" --limit-nodes 1 --page-size 100
```

说明：

- 默认只采少量节点做最小验证
- 本轮没有执行真实网络 smoke 时，结果应视为“未运行”

## 数据目录

- `data/`：SQLite 数据库和运行状态
- `exports/`：CSV / XLSX 导出文件

这些目录由程序按需创建，但不应该提交到 Git。

## 安全注意事项

- 不要把真实密码、Cookie、`ASP.NET_SessionId`、完整 `p/sign`、完整加密密码写进日志
- `.env.example` 只能放示例，不放真实值
- 不要提交 `data/app.sqlite3`
- 不要提交 `exports/*.csv` 和 `exports/*.xlsx`
- 本项目只适用于已授权账号下的数据查询，不做风控绕过、验证码绕过或权限绕过

## 前端排障说明

- 工作台用于观察当前服务是否已配置、调度是否运行、最近一次采集是否成功
- 配置抽屉里的“测试登录”只验证登录链路，不会跑分类树或商品分页
- 商品、Run、日志详情统一通过右侧抽屉查看，避免整页跳转
- Logs 中的 `response_preview` 已做脱敏处理，可用于查看阶段响应摘要，不会显示真实密码或完整 Cookie
