import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from build_overview import archive_closes


def signal(level):
    return [{"id":"liquidity", "regime":{"label":level,"level":level}}]


class OverviewCloses(unittest.TestCase):
    def test_first_run_and_repeat(self):
        dates = ["2026-12-29","2026-12-30"]
        rows, changes = archive_closes(signal("red"),dates,[])
        self.assertFalse(changes)
        rows, changes = archive_closes(signal("green"),dates,rows)
        self.assertEqual(len(rows),1)
        self.assertFalse(changes)
        rows, changes = archive_closes(signal("yellow"),dates+["2026-12-31"],rows)
        self.assertEqual(changes[0]["before"]["level"], "green")
        self.assertEqual(changes[0]["after"]["level"], "yellow")

    def test_missing_session_and_unknown(self):
        rows, _ = archive_closes(signal("red"),["2026-12-28"],[])
        for level, dates in [("unknown",["2026-12-28","2026-12-29"]),
                             ("green",["2026-12-28","2026-12-29","2026-12-30"])]:
            _, changes = archive_closes(signal(level),dates,rows)
            self.assertEqual(changes,[])

    def test_earnings_independent(self):
        levels = {"SPX":{"label":"下修","level":"red"},"SOX":{"label":"上修","level":"green"}}
        rows,_ = archive_closes([{"id":"earnings","regime":{"indices":levels}}],["2026-12-29"],[])
        self.assertEqual(rows[0]["signals"],levels)
