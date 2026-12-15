# US Macro Dashboard · 模块扩展开发指南（Agent 协作版）

> 本文档用于指导后续开发者或 AI Agent 在现有看板架构上无缝扩展新模块（如估值、市场宽度、大类资产轮动、消息推送等），保持零运维、零外部前端依赖、全自动更新的设计原则。

---

## 1. 项目基础信息

- **GitHub 仓库**：`kaiqijin2001/us-macro-dashboard`（默认分支 `main`）
- **在线看板地址**：`https://kaiqijin2001.github.io/us-macro-dashboard/`
- **发布方式**：GitHub Pages（直接托管 `main` 分支 `/docs` 目录，含 `.nojekyll`）
- **自动化调度**：GitHub Actions（`.github/workflows/update.yml`），周一至周五 `23:30 UTC`（美股收盘后 / 北京时间次日 `07:30`）自动运行，支持手动 `workflow_dispatch`。

### 核心架构约束（请其他 Agent 严格遵守）
1. **后端极简**：仅使用 Python 3.12 + `requirements.txt`（目前为 `requests`、`pandas`、`yfinance`），非必要不引入重型依赖。
2. **前端零外部 CDN 依赖**：`docs/index.html` 为自包含单页应用（内置 CSS 变量深/浅色主题 + 原生 `<canvas>` 金融图表引擎 `drawChart()`），**不要引入外部 CDN（如 unpkg/jsdelivr/gstatic）**，以保证国内与海外任意终端秒开。
3. **模块解耦**：每个投研模块独立脚本、独立 JSON 文件，单个数据源故障必须降级记录到 `warnings` 字段，不得导致整个工作流崩溃。

---

## 2. 仓库目录与数据流

```text
us-macro-dashboard/
├── requirements.txt              # Python 依赖
├── scripts/
│   ├── common.py                 # 公共工具：FRED/Yahoo 抓取、分位数、原子写 JSON
│   ├── fetch_liquidity.py        # [模块1] 美股宏观流动性 -> docs/data/liquidity.json
│   ├── fetch_<new_module>.py     # [扩展] 新增模块 -> docs/data/<new_module>.json
│   └── build_overview.py         # 汇总所有模块状态 -> docs/data/overview.json
├── docs/                         # GitHub Pages 静态根目录
│   ├── .nojekyll
│   ├── index.html                # 多模块前端（加载 ./data/*.json 渲染）
│   └── data/
│       ├── liquidity.json
│       └── overview.json
└── .github/workflows/
    └── update.yml                # 定时抓取 + 自动 commit & push docs/data/
```

**数据流向**：
`外部免费数据源 (FRED / Yahoo Finance)` → `scripts/fetch_<module>.py` → `docs/data/<module>.json` → `scripts/build_overview.py` → `docs/data/overview.json` → `docs/index.html`

---

## 3. 新模块 JSON 数据契约（Schema）

所有新增模块输出的 `docs/data/<module>.json` 建议统一遵循以下结构，以便与总览页、预警表和前端图表无缝兼容：

```json
{
  "module": "<module_id>",
  "title": "模块中文名称",
  "updated_at": "YYYY-MM-DD HH:MM UTC",
  "latest_date": "YYYY-MM-DD",
  "regime": {
    "code": "normal | tight | stress",
    "label": "状态完整描述",
    "short": "绿灯 · 正常",
    "level": "green | yellow | red",
    "summary": "一句话配置/风控建议"
  },
  "kpis": {
    "metric_a": 12.34,
    "metric_b_chg": -0.56
  },
  "alerts": [
    {
      "name": "监控指标名",
      "rule": "红线触发条件描述",
      "value": "当前格式化读数",
      "level": "green | yellow | red"
    }
  ],
  "series": {
    "dates": ["2024-01-02", "..."],
    "metric_a": [10.1, 10.2, null]
  },
  "warnings": []
}
```

> **体积控制建议**：`series` 保留最近约 **760 个交易日（约 3 年）** 即可，保证 JSON 文件轻量、手机端加载流畅。

---

## 4. 新增一个模块的标准 4 步 SOP

### Step 1：编写数据抓取与计算脚本 `scripts/fetch_<module>.py`
- 直接复用 `scripts/common.py` 提供的工具函数：
  - `fetch_fred_series(series_id, start_date)`：通过 FRED 公开 CSV 直链拉取（免 API Key，内部已按列位置 `0, 1` 解析，兼容 `DATE` / `observation_date` 表头）。
  - `fetch_yf_close(symbol, period="4y")`：使用 `yf.Ticker(symbol).history()` 获取干净的一维日频收盘价（避免 `yf.download` 的 MultiIndex 坑）。
  - `percentile_rank(series, window_days=756)`：计算近 3 年历史分位数（0-100）。
  - `write_json_atomic(path, payload)`：原子写入 JSON，防止中断损坏数据文件。
- 使用统一的 `pd.date_range(..., freq="B")` 对齐交易日并 `.ffill()` 对齐周频/月频指标。
- 所有非核心指标使用 try/except 降级，异常写入 `warnings` 数组。

### Step 2：在 `scripts/build_overview.py` 中注册模块
- 读取 `docs/data/<module>.json`，将其 `id`、`title`、`status: "active"`、`latest_date`、`regime` 和 2~3 条核心 `highlights` 写入 `docs/data/overview.json`，并移除对应的 `planned` 占位项。

### Step 3：在 `.github/workflows/update.yml` 中接入调度
- 在 `Fetch US Macro Liquidity module` 步骤后追加一步：
  ```yaml
  - name: Fetch <Module Name> module
    run: python scripts/fetch_<module>.py
  ```
- 无需修改后续 `build_overview.py` 和 `git add docs/data/` 步骤，它们会自动打包推送新 JSON。

### Step 4：在 `docs/index.html` 中接入前端展示
1. **导航栏 `<nav>`**：启用或新增 `<button data-tab="<module>">...</button>`。
2. **页面容器**：新增 `<section id="view-<module>" class="hidden stack">...</section>`，复用现有的 `.card`、`.grid-kpi`、`.grid-2`、`.canvas-box` 样式类。
3. **数据加载**：在 `boot()` 中并行 `fetch('./data/<module>.json' + bust)` 存入 `state.<module>`。
4. **图表渲染**：直接复用内置 `drawChart(canvasId, tooltipId, cfg)` 函数，支持：
   - 双轴配置（`axis: 'left' | 'right'`）
   - 面积填充（`fill: true`）
   - 红色警戒参考虚线（`refLine: <number>`）
   - `null` 缺失值自动断线跳过、鼠标悬停与移动端触摸十字准星、深浅主题自动重绘。
5. **切换与自适应**：在 `switchTab()` 和 `window.resize` / `applyTheme()` 中调用新模块的 `render<Module>()`。

---

## 5. 常见扩展方向参考

| 扩展方向 | 建议模块 ID | 推荐免费数据源（FRED / Yahoo Finance） |
| :--- | :--- | :--- |
| **估值与利率** | `valuation` | FRED: `DGS10`、`DGS2`、`T10Y2Y`、`T10Y3M`、`T10YIE`（盈亏平衡通胀）；Yahoo: `^GSPC`、`^NDX`、`TLT` |
| **市场宽度与情绪** | `breadth` | Yahoo: `RSP` vs `SPY`（等权/市值加权比）、`IWM` vs `SPY`（小盘/大盘）、`HYG` vs `IEF`（风险偏好）、`^VIX` |
| **宏观经济周期** | `macro` | FRED: `CPIAUCSL`（CPI）、`PCEPILFE`（核心PCE）、`UNRATE`（失业率）、`ICSA`（初请失业金）、`SAHMREALTIME`（萨姆规则） |
| **大类资产轮动** | `assets` | Yahoo: `SPY`、`QQQ`、`TLT`、`GLD`、`USO`、`BTC-USD`、`DX-Y.NYB`（近1M/3M/YTD 动量与相关性） |
| **自动预警推送** | `scripts/notify.py` | 扫描 `docs/data/*.json` 中 `level == "red"` 的条目，通过 GitHub Repository Secrets 配置飞书/钉钉/Telegram Webhook 发送推送 |

---

## 6. 给其他 Agent 的快捷指令模板

以后你想让其他 AI Agent 帮你加模块时，把本文档内容连同下面这段话发给它即可：

```text
请先阅读上面的《US Macro Dashboard · 模块扩展开发指南》，并拉取/检查我的 GitHub 仓库 `kaiqijin2001/us-macro-dashboard`。

本次任务：请严格按照指南中的架构约束（Python 轻量抓取 + 零外部 CDN 静态前端 + 独立 JSON 契约），为看板新增一个【填写模块名称，如：估值与利率】模块，核心指标包括：
1. 【指标 1】
2. 【指标 2】
3. 【指标 3】

完成后请：
1. 同步更新 scripts/fetch_<module>.py、scripts/build_overview.py、.github/workflows/update.yml 和 docs/index.html；
2. 推送到 main 分支后手动触发一次 GitHub Actions 工作流验证全部数据拉取成功且无报错；
3. 汇报新模块最新读数与验证结果。
```
