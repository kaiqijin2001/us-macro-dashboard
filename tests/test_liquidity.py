import unittest
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from fetch_liquidity import compute_liquidity_payload, repo_usage


class LiquidityTest(unittest.TestCase):
    def setUp(self):
        days = pd.bdate_range(end="2026-12-30", periods=45)
        self.raw = {key: pd.Series(value, index=days) for key, value in {
            "WALCL": 7000000, "WDTGAL": 800000, "RRPONTSYD": 100,
            "IORB": 4.15, "SOFR": 4.15, "DFEDTARU": 4.25, "VIX": 16,
            "VIX3M": 20, "MOVE": 90, "BAMLH0A0HYM2": 3.5,
        }.items()}

    def run_case(self, date="2026-12-31", **kwargs):
        return compute_liquidity_payload(self.raw, as_of=date, lookback_days=45, **kwargs)

    def test_same_day(self):
        self.raw["IORB"].loc[pd.Timestamp("2026-12-31")] = 4
        self.raw["RRPONTSYD"].loc[pd.Timestamp("2026-12-31")] = 200
        d = self.run_case()
        self.assertEqual(d["kpis"]["net_liq_t"], 6.1)
        self.assertEqual(d["kpis"]["sofr_iorb_bp"], 0)
        self.assertEqual(d["observations"]["sofr_iorb_bp"]["date"], "2026-12-30")

    def test_duplicate_funding(self):
        self.raw["SOFR"].iloc[-3:] = 4.30
        d = self.run_case()
        self.assertEqual(d["regime"]["level"], "yellow")
        self.assertEqual(d["kpis"]["stress_days"], 3)
        self.raw["MOVE"].iloc[-1] = 130
        self.assertEqual(self.run_case()["regime"]["level"], "red")

    def test_critical_missing(self):
        for key in list(self.raw):
            with self.subTest(key=key):
                series = self.raw.pop(key)
                self.assertEqual(self.run_case()["regime"]["level"], "unknown")
                self.raw[key] = series

    def test_stale_and_gamma(self):
        self.assertEqual(self.run_case("2027-01-05")["regime"]["level"], "unknown")
        d = self.run_case(gamma_weather={"date":"2026-12-30", "level":"red"})
        self.assertEqual(d["regime"]["level"], "green")
        self.assertEqual(d["alerts"][-1]["level"], "red")

    def test_srf(self):
        rows = [dict(auctionStatus="Results", term="Overnight", operationType="Repo",
                     operationMethod="Full Allotment", operationDate="2026-12-30",
                     totalAmtAccepted=x) for x in [0, 1000000]]
        self.assertEqual(repo_usage({"repo":{"operations":rows}})["million"], 1)


if __name__ == "__main__":
    unittest.main()
