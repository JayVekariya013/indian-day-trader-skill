"""trader-exit tests on the NSE: rupees, NSE ticks, IST and the 15:10 flat-by.
Prices are SYNTHETIC (tests/nse_synth.py): RELIANCE, range 1396.30 to 1410.00, entry 1412.80 at 9:45 AM."""

import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from decimal import Decimal

import nse_synth as syn
from _load import load, ROOT

ex = load("trader-exit", "exit")
D = Decimal


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = ex.main(argv)
    return code, out.getvalue(), err.getvalue()


def orb(stop="or-mid", target="2R", **kw):
    sr, sp = ex.parse_stop(stop)
    tr, tp = ex.parse_target(target)
    return ex.compute(kw.pop("entry", "1412.80"), sr, sp, tr, tp, kw.pop("or_high", "1410.00"),
                      kw.pop("or_low", "1396.30"), **kw)


class Compute(unittest.TestCase):
    def test_midpoint_stop_rounds_down_to_the_010_tick(self):
        c = orb()
        self.assertEqual((c["stop"], c["risk"], c["target"], c["reward_risk"], c["tick"]),
                         (D("1403.10"), D("9.70"), D("1432.20"), D("2.00"), D("0.10")))
        self.assertIn("Rs 1403.15, rounded down to the Rs 0.10 tick", c["stop_detail"])
        self.assertEqual(orb(target="1R")["target"], D("1422.50"))

    def test_range_low_is_already_on_the_tick(self):
        c = orb(stop="or-low")
        self.assertEqual(c["stop"], D("1396.30"))
        self.assertNotIn("rounded", c["stop_detail"])

    def test_ticks_by_price_band(self):
        c = ex.compute("168.42", "pct", D(1), "r", D(2))              # under Rs 250: Rs 0.01
        self.assertEqual((c["stop"], c["target"], c["tick"]), (D("166.73"), D("171.80"), D("0.01")))
        c = ex.compute("1004.00", "pct", D(1), "r", D(2))             # the band's tick comes from the entry
        self.assertEqual((c["stop"], c["tick"]), (D("993.90"), D("0.10")))
        c = ex.compute("6123.50", "pct", D(1), "r", D(2))             # Rs 5,000 to 10,000: Rs 0.50
        self.assertEqual((c["stop"], c["risk"], c["target"]), (D("6062.00"), D("61.50"), D("6246.50")))

    def test_tick_override(self):
        c = orb(tick=D("0.05"))
        self.assertEqual(c["stop"], D("1403.15"))
        self.assertNotIn("rounded", c["stop_detail"])

    def test_refusals(self):
        with self.assertRaises(ex.PlanError) as cm:
            orb(stop="price:1415")
        self.assertIn("at or above the entry Rs 1,412.80", str(cm.exception))
        with self.assertRaises(ex.PlanError) as cm:
            orb(stop="price:1412.50")
        self.assertIn("too tight", str(cm.exception))
        with self.assertRaises(ex.PlanError) as cm:
            orb(target="price:1430.25")
        self.assertIn("not on the Rs 0.10 tick: use Rs 1,430.20 or Rs 1,430.30", str(cm.exception))
        with self.assertRaises(ex.PlanError):
            orb(target="price:1400")
        with self.assertRaises(ex.PlanError):
            orb(or_high="1390", or_low="1396.30")

    def test_rupee_input(self):
        self.assertEqual(ex.D("Rs 1,412.80"), D("1412.80"))
        self.assertEqual(ex.D("₹1412.8"), D("1412.8"))
        self.assertEqual(ex.parse_stop("price:Rs 1400"), ("price", D("1400")))
        self.assertEqual(ex.money(D("123456.5")), "Rs 1,23,456.50")


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.d)

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.d)

    FLAGS = ["plan", "--symbol", "reliance", "--entry", "1412.80", "--or-high", "1410", "--or-low", "1396.30",
             "--date", "2026-12-01", "--time", "9:45 AM", "--now", "2026-12-01 09:46", "--config", "none.json"]

    def test_plan_from_flags_writes_the_contract(self):
        code, text, _ = run(self.FLAGS + ["--write"])
        self.assertEqual(code, 0)
        self.assertIn("Exit plan: RELIANCE long, Tue 2026-12-01", text)
        self.assertIn("Stop          Rs 1,403.10  opening-range midpoint", text)
        self.assertIn("Flat by       15:10 IST", text)
        with open(os.path.join("trader", "plan.json")) as fh:
            p = json.load(fh)
        want = {"symbol": "RELIANCE", "date": "2026-12-01", "entry": 1412.8, "entry_time": "9:45 AM",
                "stop": 1403.1, "target": 1432.2, "target_r": 2.0, "risk_per_share": 9.7, "reward_risk": 2.0,
                "flat_by": "15:10", "tick": 0.1, "currency": "INR", "exchange": "NSE",
                "opening_range": {"high": 1410.0, "low": 1396.3, "minutes": 15}}
        for k, v in want.items():
            self.assertEqual(p[k], v, k)
        code, text, _ = run(["show", "--now", "2026-12-01 10:00"])
        self.assertEqual(code, 0)
        self.assertIn("Target        Rs 1,432.20", text)

    def test_plan_from_the_entry_timer(self):
        os.mkdir("trader")
        with open(os.path.join("trader", "entry.json"), "w") as fh:
            json.dump({"created_by": "trader-entry", "symbol": "RELIANCE", "setup": "orb", "side": "buy",
                       "date": "2026-12-01", "status": "triggered", "time": "9:45 AM", "bar_index": 5,
                       "price": 1412.8, "interval": "5m",
                       "opening_range": {"high": 1410.0, "low": 1396.3, "minutes": 15}}, fh)
        code, text, _ = run(["plan", "--target", "1R", "--now", "2026-12-01 09:46", "--json"])
        self.assertEqual(code, 0)
        p = json.loads(text)
        self.assertEqual((p["stop"], p["target"], p["entry_bar"]), (1403.1, 1422.5, 5))

    def test_config_tick_and_flat_by(self):
        with open("cfg.json", "w") as fh:
            json.dump({"tick_size": {"RELIANCE": 0.05}, "flat_by": "15:00"}, fh)
        flags = [x if x != "none.json" else "cfg.json" for x in self.FLAGS]
        code, text, _ = run(flags + ["--json"])
        p = json.loads(text)
        self.assertEqual((p["stop"], p["tick"], p["flat_by"]), (1403.15, 0.05, "15:00"))
        code, text, _ = run(self.FLAGS + ["--tick", "0.05", "--json"])
        self.assertEqual(json.loads(text)["stop"], 1403.15)

    def test_an_entry_after_the_flat_by_time_is_refused(self):
        flags = [x if x != "9:45 AM" else "3:15 PM" for x in self.FLAGS]
        code, _, err = run(flags)
        self.assertEqual(code, 1)
        self.assertIn("at or after your flat-by 15:10", err)
        code, _, err = run(self.FLAGS + ["--flat-by", "15:30"])
        self.assertIn("at or after the 3:30 PM close", err)

    def test_atr_stop_on_synthetic_bars(self):
        with open("RELIANCE.json", "w") as fh:
            json.dump(syn.day_chart(), fh)
        code, text, err = run(self.FLAGS + ["--stop", "atr:1.5", "--entry-bar", "5", "--offline", "RELIANCE.json",
                                            "--json"])
        self.assertEqual(code, 0, err)
        p = json.loads(text)
        self.assertEqual(p["atr_bars"], 6)
        self.assertLess(p["stop"], 1412.8)
        self.assertAlmostEqual(p["stop"] * 10, round(p["stop"] * 10), places=6)    # on the Rs 0.10 tick

    def test_longs_only(self):
        code, _, err = run(self.FLAGS + ["--side", "short"])
        self.assertIn("longs only", err)


class SkillDoc(unittest.TestCase):
    def test_skill_md(self):
        with open(os.path.join(ROOT, "trader-exit", "SKILL.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertTrue(text.startswith("---\nname: trader-exit\n"))
        low = " ".join(text.lower().split())
        for must in ("nse", "tick", "15:10", "ist", "a stop is a plan, not a guarantee", "longs only",
                     "not financial advice", "mis"):
            self.assertIn(must, low)
        for never in ("new york", "nyse", "tsla"):
            self.assertNotIn(never, low)
        self.assertNotRegex(text, r"\$\d", "dollar prices left in the doc")


if __name__ == "__main__":
    unittest.main()
