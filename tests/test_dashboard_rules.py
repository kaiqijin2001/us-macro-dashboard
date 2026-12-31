import datetime as dt
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from dashboard_rules import cds_snapshot, earnings_rating, guard_turnover, historical_metrics
from fetch_ai_capex import align_history, ENTITIES


class DashboardRules(unittest.TestCase):
    def test_earnings(self):
        rows = [dict(name=f"{index} {y}", rev_1m=change, signal_level=level)
                for index, change, level in [("SPX", -1, "red"), ("SOX", 2, "green")]
                for y in (2027, 2028)]
        r = earnings_rating(rows)
        self.assertEqual(r["code"], "divergence")
        self.assertEqual(r["indices"]["SPX"]["level"], "red")
        self.assertEqual(r["indices"]["SOX"]["level"], "green")
        self.assertEqual(earnings_rating(rows[:-1])["level"], "unknown")
        for row in rows:
            row.update(rev_1m=-2, signal_level="red")
        self.assertEqual(earnings_rating(rows)["level"], "red")

    def test_cds_age_estimates_and_coverage(self):
        today = dt.date(2026,12,31)
        def quote(age, approx=False, bp=30, change=0):
            return dict(ticker="TEST", latest_date=(today-dt.timedelta(days=age)).isoformat(),
                        latest_bp=bp, is_approx=approx, chg_30d=change)
        rows = [quote(8, bp=500), quote(1, True, change=200), quote(7)]
        result = cds_snapshot(rows, today)
        self.assertEqual(result["active_count"], 1)
        self.assertEqual(result["regime"]["level"], "unknown")
        for q, level in [(quote(1), "green"), (quote(1,bp=351), "yellow"),
                         (quote(1,change=150), "red")]:
            self.assertEqual(cds_snapshot(rows+[q], today)["regime"]["level"], level)
        self.assertEqual(cds_snapshot([], today)["regime"]["level"], "unknown")

    def test_china_sessions(self):
        for t, expected in [("01:00", "pending"), ("01:30", "intraday"),
                            ("03:52","intraday"), ("07:29","intraday"), ("07:30","closed")]:
            data = dict(latest_date="2026-12-31", kpis=dict(total_turnover_t=0.79,
                        turnover_chg_1d_pct=-37, turnover_pct_rank=0),
                        turnover={key:[1.0,0.79] for key in ("total","ma5","ma20")},
                        regime=dict(level="warning"))
            guard_turnover(data, dt.datetime.fromisoformat("2026-12-31T"+t+"+00:00"))
            self.assertEqual(data["session"],expected)
            if expected != "closed":
                self.assertIsNone(data["kpis"]["turnover_chg_1d_pct"])
                self.assertIsNone(data["kpis"]["turnover_pct_rank"])
                self.assertIsNone(data["turnover"]["total"][-1])
                self.assertEqual(data["regime"]["level"], "unknown")
            else:
                self.assertEqual(data["regime"]["level"], "warning")
            if expected == "intraday":
                self.assertEqual(data["kpis"]["total_turnover_t"],0.79)

    def test_missing_quarter_and_yoy(self):
        d = dict(quarters=["2025Q3","2025Q4","2026Q1","2026Q3"],series={"TOTAL":[10,20,30,40]})
        self.assertEqual(historical_metrics(d), (40,300,None))
        d["quarters"].insert(3,"2026Q2")
        d["series"]["TOTAL"].insert(3,35)
        self.assertEqual(historical_metrics(d), (40,300,125))
        d["series"]["TOTAL"][3] = None
        self.assertIsNone(historical_metrics(d)[2])

    def test_source_priority_and_gap(self):
        values = {t:{"2026Q1":1,"2026Q3":2} for t in ENTITIES}
        sources = {t:{q:"SEC EDGAR" for q in values[t]} for t in ENTITIES}
        d = align_history(values,sources,{})
        self.assertEqual(d["series"]["AMZN"][1],54.208)
        self.assertIsNone(d["series"]["TOTAL"][1])
        self.assertEqual(d["series"]["TOTAL"][-1],10)
        # A later official revision supersedes the fixed filing fallback.
        values["AMZN"]["2026Q2"] = 55
        sources["AMZN"]["2026Q2"] = "SEC EDGAR"
        d = align_history(values,sources,d)
        self.assertEqual(d["series"]["AMZN"][1],55)
        self.assertIsNone(d["filing"])
