"""Aggregate status across all dashboard modules -> docs/data/overview.json."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any, Dict, List

from common import write_json_atomic

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "docs" / "data"
OUT_FILE = DATA_DIR / "overview.json"


def main() -> int:
    modules: List[Dict[str, Any]] = []

    liq_path = DATA_DIR / "liquidity.json"
    if liq_path.exists():
        liq = json.loads(liq_path.read_text(encoding="utf-8"))
        modules.append(
            {
                "id": "liquidity",
                "title": "美股宏观流动性",
                "status": "active",
                "latest_date": liq.get("latest_date"),
                "regime": liq.get("regime"),
                "highlights": [
                    f"净流动性 ${liq['kpis'].get('net_liq_t', 'N/A')}T",
                    f"HY OAS {liq['kpis'].get('hy_oas_bp', 'N/A')} bp",
                    f"SOFR-IORB {liq['kpis'].get('sofr_iorb_bp', 'N/A')} bp",
                ],
            }
        )

    # Planned extensible modules
    modules.extend(
        [
            {
                "id": "valuation",
                "title": "估值与股权风险溢价 (ERP)",
                "status": "planned",
                "description": "预留模块：未来可接入标普500远期PE、ERP、美债期限利差 (10Y-2Y)。",
            },
            {
                "id": "breadth",
                "title": "市场宽度与情绪指标",
                "status": "planned",
                "description": "预留模块：未来可接入 RSP/SPY、200日均线以上个股占比、Put/Call Ratio。",
            },
        ]
    )

    payload = {
        "updated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "modules": modules,
    }
    write_json_atomic(OUT_FILE, payload)
    print(f"Wrote {OUT_FILE} with {len(modules)} module entries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
