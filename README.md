# US Macro & Liquidity Monitor

模块化美股宏观投研看板，基于 **FRED** 与 **Yahoo Finance** 公开数据，通过 **GitHub Actions** 每日美股收盘后自动更新，由 **GitHub Pages** 免费托管，任何终端打开浏览器即可访问。

## 在线访问

- **看板地址**：`https://kaiqijin2001.github.io/us-macro-dashboard/`

## 当前模块

### 模块 01：美股宏观流动性 (`scripts/fetch_liquidity.py`)
- **美联储净流动性**：`WALCL - WDTGAL - RRPONTSYD`（同一周三实测值，含 4 周变化、近 3 年周样本分位及三因子拆解）
- **信用利差**：高收益债利差 `HY OAS` (`BAMLH0A0HYM2`)
- **短端货币市场压力**：`SOFR - IORB`
- **美元流动性价格**：10年期实际利率 `10Y TIPS` (`DFII10`) 与美元指数 `DXY`
- **抵押品与去杠杆预警**：`MOVE` 指数与 `VIX / VIX3M` 期限结构
- **综合金融状况**：芝加哥联储 `NFCI`

宏观评级按净流动性、短端资金、信用、MOVE、VIX 期限结构计分。两个 SOFR 利差只取较高警报。两红及以上判红，一红或至少两黄判黄。Gamma 单独展示。核心数据缺失或过期（日频超过 5 个自然日，周频超过 12 个自然日）时暂停评级。图表按观测日延续前值，未模拟发布时滞，不能直接用于时点回测。

辅助指标包括准备金周均、SOFR − EFFR、连续超限观测期、同日标普与净流动性四周涨幅差、TGA 变化、纽约联储隔夜全额分配回购已公布成交量和 TreasuryDirect 已公告待拍卖证券的发行额。发行总额不代表净融资或 TGA 预测。

运行回归测试 `python -m unittest discover -s tests`。

## 目录结构（支持无缝扩展新模块）

```text
us-macro-dashboard/
├── scripts/
│   ├── common.py              # 公共数据抓取与统计工具
│   ├── fetch_liquidity.py     # 模块 1：美股宏观流动性 -> docs/data/liquidity.json
│   └── build_overview.py      # 汇总所有模块状态 -> docs/data/overview.json
├── docs/                      # GitHub Pages 静态发布目录
│   ├── index.html             # 零外部依赖多模块交互前端（支持深/浅色切换）
│   └── data/                  # 自动生成的 JSON 数据
└── .github/workflows/
    └── update.yml             # 每日定时更新工作流（支持手动触发）
```

## 如何扩展新模块

1. 在 `scripts/` 下新增独立的 `fetch_<module>.py`，输出到 `docs/data/<module>.json`。
2. 在 `scripts/build_overview.py` 中注册该模块摘要。
3. 在 `.github/workflows/update.yml` 中增加一步 `python scripts/fetch_<module>.py`。
4. 在 `docs/index.html` 中启用对应 Tab 并绑定图表渲染即可。
