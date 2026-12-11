"""trader-journal tests: the replay rules, the daily limits, the no-hindsight guard, the report, and
one whole day recorded from SYNTHETIC bars (tests/nse_synth.py) through the pack's own tools."""

import csv
import datetime
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

import nse_synth as syn
from _load import ROOT, load

journal = load("trader-journal", "journal")
mkt = load("trader-journal", "market_in")


def bar(t, o, h, l, c):
    return (t, o, h, l, c, 1000)


def replay(bars, **kw):
    args = {"entry_time": "09:45", "entry": 100.0, "stop": 99.0, "target": 102.0, "tick": 0.05}
    args.update(kw)
    return journal.replay(bars, **args)


class Replay(unittest.TestCase):
    def test_target_and_stop(self):
        r = replay([bar("09:45", 100, 101, 99.5, 100.5), bar("09:50", 100.5, 102.3, 100.4, 102)])
        self.assertEqual((r["fill_in"], r["exit_reason"], r["exit_time"], r["fill_out"]), (100.05, "target", "09:50", 102.0))
        r = replay([bar("09:45", 100, 100.2, 98.9, 99.1)])
        self.assertEqual((r["exit_reason"], r["fill_out"]), ("stop", 98.95))          # one tick of slippage

    def test_one_bar_touching_both_counts_as_the_stop(self):
        self.assertEqual(replay([bar("09:45", 100, 103, 98, 101)])["exit_reason"], "stop")

    def test_a_gap_through_the_stop_fills_at_the_open(self):
        r = replay([bar("09:45", 100, 100.5, 99.5, 100), bar("09:50", 97.0, 97.5, 96, 97)])
        self.assertEqual(r["fill_out"], 96.95)

    def test_flat_by_and_the_bars_before_the_entry_are_ignored(self):
        bars = [bar("09:40", 99, 105, 90, 100), bar("09:45", 100, 100.5, 99.5, 100.2),
                bar("15:10", 101, 106, 101, 105)]
        r = replay(bars)
        self.assertEqual((r["exit_reason"], r["exit_time"], r["fill_out"]), ("flat-by", "15:10", 100.95))
        self.assertEqual((r["high_r"], r["low_r"]), (0.5, -0.5))
        self.assertEqual(replay(bars[:2])["exit_reason"], "last bar")
        self.assertIsNone(replay(bars[:1]))


def setup(sym, rank, at, value, loss=450.0, exit_time="15:10", check="PASS"):
    return {"symbol": sym, "list_rank": rank, "trigger_time": at, "value": value, "planned_max_loss": loss,
            "exit_time": exit_time, "risk_check": check}


class Limits(unittest.TestCase):
    def taken(self, trades):
        return [t["symbol"] for t in journal.apply_limits(trades, dict(journal.DEFAULTS))]

    def test_time_order_then_list_order_and_three_a_day(self):
        trades = [setup("D", 4, "11:00", 1000), setup("B", 2, "09:35", 1000), setup("A", 1, "09:35", 1000),
                  setup("C", 3, "09:40", 1000)]
        self.assertEqual(self.taken(trades), ["A", "B", "C"])
        self.assertEqual(trades[0]["not_taken_why"], "already 3 trades")

    def test_cash_held_by_open_positions_and_freed_when_they_close(self):
        trades = [setup("A", 1, "09:35", 60000, exit_time="10:00"), setup("B", 2, "09:40", 50000),
                  setup("C", 3, "10:05", 50000)]
        self.assertEqual(self.taken(trades), ["A", "C"])
        self.assertEqual(trades[1]["not_taken_why"], "not enough cash")

    def test_a_position_still_open_in_the_entry_candle_holds_its_cash(self):
        # exit_time is the start of the candle it left in: at 10:30 that position is still open
        trades = [setup("A", 1, "09:35", 60000, exit_time="10:30"), setup("B", 2, "10:30", 50000),
                  setup("C", 3, "10:35", 50000)]
        self.assertEqual(self.taken(trades), ["A", "C"])

    def test_daily_loss_and_blocked_setups(self):
        trades = [setup("A", 1, "09:35", 1000, loss=900), setup("B", 2, "09:40", 1000, loss=900),
                  setup("C", 3, "09:45", 1000, check="BLOCK")]
        self.assertEqual(self.taken(trades), ["A"])
        self.assertEqual([t["taken"] for t in trades], ["yes", "no", "no"])


class InTempDir(unittest.TestCase):
    def setUp(self):
        self.old = os.getcwd()
        self.tmp = tempfile.mkdtemp()
        os.chdir(self.tmp)
        os.makedirs(os.path.join("trader", "data", "5m"))

    def tearDown(self):
        os.chdir(self.old)
        shutil.rmtree(self.tmp)

    def save(self, path, doc):
        with open(path, "w") as fh:
            json.dump(doc, fh)

    def watchlist(self, as_of, *symbols):
        self.save(os.path.join("trader", "watchlist.json"), {
            "mode": "daily", "as_of": as_of + " close",
            "hits": [{"symbol": s, "price": 1398.5, "setups": ["breakout_20d"]} for s in symbols]})


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = journal.main(argv)
    return code, out.getvalue(), err.getvalue()


class NoHindsight(InTempDir):
    DAY = datetime.date(2026, 12, 1)

    def load(self, as_of):
        self.watchlist(as_of, "RELIANCE")
        return journal.load_list(os.path.join("trader", "watchlist.json"), self.DAY, 20)

    def test_the_list_must_end_the_trading_day_before(self):
        self.assertEqual(self.load("2026-11-30")[0], "2026-11-30")
        for as_of, words in (("2026-12-01", "hindsight"), ("2026-11-27", "was a trading day too")):
            with self.assertRaises(journal.JournalError) as cm:
                self.load(as_of)
            self.assertIn(words, str(cm.exception))


class WholeDay(InTempDir):
    """The synthetic plan day: the range breaks at 9:45, then the price drifts at 1416 to the close."""

    def setUp(self):
        super().setUp()
        doc = json.loads(syn.sixty_days(mkt.HOLIDAYS))
        r = doc["chart"]["result"][0]
        q = r["indicators"]["quote"][0]
        for k in range(10, 75):
            r["timestamp"].append(syn.slot_ts(syn.DAY, k))
            for key, v in zip(("open", "high", "low", "close", "volume"), (1416.0, 1417.5, 1414.5, 1416.0, 200000)):
                q[key].append(v)
        r["meta"].update({"regularMarketTime": syn.ts_ist(syn.DAY, datetime.time(15, 35)), "dataSource": "groww"})
        self.save(os.path.join("trader", "data", "5m", "RELIANCE.json"), doc)
        shutil.copy(os.path.join(ROOT, "trader-budget", "config.example.json"), os.path.join("trader", "config.json"))
        with open(os.path.join("trader", "universe.txt"), "w") as fh:
            fh.write("RELIANCE|Reliance Industries Limited|No Band\n")
        self.watchlist("2026-11-30", "RELIANCE")

    def rows(self, name):
        with open(os.path.join("trader", "journal", name)) as fh:
            return list(csv.DictReader(fh))

    def test_a_day_is_recorded_once_with_its_report_and_bars(self):
        code, out, err = run(["day", "2026-12-01"])
        self.assertEqual(code, 0, err)
        code, out, err = run(["day", "2026-12-01"])                      # again: replaced, not added
        self.assertEqual(code, 0, err)
        trades, days = self.rows("trades.csv"), self.rows("days.csv")
        self.assertEqual((len(trades), len(days)), (1, 1))
        t = trades[0]
        self.assertEqual((t["symbol"], t["trigger_time"], float(t["entry"]), float(t["stop"]), float(t["target"])),
                         ("RELIANCE", "09:45", 1412.8, 1403.1, 1432.2))
        self.assertEqual((t["risk_check"], t["taken"], t["exit_reason"], t["exit_time"]),
                         ("PASS", "yes", "flat-by", "15:10"))
        self.assertEqual((float(t["fill_in"]), float(t["fill_out"])), (1412.9, 1415.9))
        qty = int(t["qty"])
        self.assertGreater(qty, 0)
        self.assertAlmostEqual(float(t["net"]), 3.0 * qty - float(t["charges"]), places=2)
        self.assertNotEqual(t["tm_avg_r"], "")
        self.assertIn("position cap 75%", t["rules"])        # a changed size limit must show in the rows
        self.assertEqual((days[0]["tested"], days[0]["triggered"], days[0]["taken"]), ("1", "1", "1"))
        self.assertTrue(os.path.exists(os.path.join("trader", "journal", "bars", "2026-12-01.json.gz")))
        code, out, err = run(["report"])
        self.assertIn("1 trading days recorded", out)
        self.assertIn("too few", out)
        code, out, err = run(["show", "2026-12-01"])
        self.assertIn("RELIANCE", out)

    def test_a_setting_to_compare_is_recorded_beside_the_current_one(self):
        os.makedirs(os.path.join("trader", "compare", "cap30"))
        self.save(os.path.join("trader", "compare", "cap30", "override.json"),
                  {"max_position_pct": 30, "tested_from": "2026-12-02"})
        code, out, err = run(["day", "2026-12-01"])
        self.assertEqual(code, 0, err)
        self.assertIn("Also with cap30", out)
        main = self.rows("trades.csv")[0]
        other = self.rows(os.path.join(os.pardir, "compare", "cap30", "journal", "trades.csv"))[0]
        self.assertIn("position cap 75%", main["rules"])
        self.assertIn("position cap 30%", other["rules"])
        self.assertIn("budget 100000", other["rules"])                  # everything else from the main config
        self.assertLess(int(other["qty"]), int(main["qty"]))
        self.assertLessEqual(float(other["value"]), 30000)
        code, out, err = run(["report"])
        self.assertIn("## Comparison: cap30 (max_position_pct 30)", out)
        self.assertIn("No new day yet", out)                            # tested_from is after the only day

    def test_missing_bars_stop_the_day_unless_allowed(self):
        self.watchlist("2026-11-30", "RELIANCE", "TCS")
        code, out, err = run(["day", "2026-12-01"])
        self.assertEqual(code, 1)
        self.assertIn("TCS", err)
        self.assertFalse(os.path.exists(os.path.join("trader", "journal", "days.csv")))
        code, out, err = run(["day", "2026-12-01", "--allow-missing"])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.rows("days.csv")[0]["missing"], "TCS")


if __name__ == "__main__":
    unittest.main()
