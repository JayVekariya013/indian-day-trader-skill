"""trader-timemachine tests on the NSE session (75 five-minute bars, 9:15 to 15:30 IST).
The bars are SYNTHETIC (tests/nse_synth.py): 58 random-walk sessions plus one short one before
Tue 2026-12-01, then that day's opening-range breakout (entry 1412.80 at 9:45 AM, bar 5)."""

import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

import nse_synth as syn
from _load import load

tm = load("trader-timemachine", "timemachine")
mkt = load("trader-timemachine", "market_in")

TEXT = syn.sixty_days(mkt.HOLIDAYS)
NOW_UTC = tm.parse_now("2026-12-01 10:06")

PLAN = {"created_by": "trader-exit", "symbol": "RELIANCE", "side": "buy", "date": "2026-12-01", "setup": "orb",
        "entry": 1412.80, "entry_time": "9:45 AM", "entry_bar": 5, "interval": "5m",
        "opening_range": {"high": 1410.0, "low": 1396.3, "minutes": 15},
        "stop": 1403.10, "stop_rule": "or_mid", "target": 1422.50, "target_r": 1.0,
        "risk_per_share": 9.7, "reward_risk": 1.0, "flat_by": "15:10", "tick": 0.1}


def plan(**kw):
    raw = dict(PLAN)
    raw.update(kw)
    return tm.normalize_plan(raw)


def machine(p=None, text=TEXT, **kw):
    return tm.time_machine(text, p or plan(), NOW_UTC, **kw)


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = tm.main(argv)
    return code, out.getvalue(), err.getvalue()


class Sessions(unittest.TestCase):
    def test_full_nse_sessions_are_75_bars_and_short_ones_are_left_out(self):
        meta, bars, dropped = tm.parse_bars(tm.chart_result(TEXT, "RELIANCE"), NOW_UTC)
        full, short = tm.full_sessions(tm.split_sessions(bars), "2026-12-01")
        self.assertEqual(len(full), 58)
        self.assertEqual([s["bars"] for s in short], [40])
        self.assertEqual(full[0][1][0]["start"], "09:15")
        self.assertEqual(full[0][1][-1]["start"], "15:25")
        self.assertEqual(len(tm.build_pool(full)), 75)
        for d, _ in full:
            self.assertNotIn(d, mkt.HOLIDAYS)

    def test_bars_outside_the_session_are_dropped(self):
        doc = json.loads(TEXT)
        r = doc["chart"]["result"][0]
        r["timestamp"].append(syn.ts_ist(syn.DAY, __import__("datetime").time(15, 35)))
        for k in ("open", "high", "low", "close", "volume"):
            r["indicators"]["quote"][0][k].append(1400)
        meta, bars, dropped = tm.parse_bars(r, NOW_UTC)
        self.assertEqual(dropped["outside_hours"], 1)


class Plans(unittest.TestCase):
    def test_the_exit_planners_plan(self):
        p = plan()
        self.assertEqual((p["symbol"], p["entry_bar"], p["entry_time"], p["target_r"], p["tick"]),
                         ("RELIANCE", 5, "9:45 AM", 1.0, 0.1))
        self.assertEqual(plan(symbol="m&m.ns")["symbol"], "M&M")

    def test_the_entry_has_to_leave_bars(self):
        with self.assertRaises(tm.TMError) as cm:
            plan(entry_time="9:15 AM", entry_bar=None)
        self.assertIn("between 9:20 AM and 3:25 PM", str(cm.exception))
        with self.assertRaises(tm.TMError):
            plan(entry_time="9:47 AM", entry_bar=None)
        with self.assertRaises(tm.TMError):
            plan(entry_bar=6)                          # disagrees with 9:45 AM


class Run(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = machine(replays=4000)

    def test_odds_add_up_and_the_replay_ends_at_the_flat_by(self):
        mc = self.doc["mc"]
        self.assertAlmostEqual(mc["p_target"] + mc["p_stop"] + mc["p_neither"], 1.0, places=3)
        self.assertEqual((mc["until"], mc["bars_left"], mc["pool_sessions"]), ("15:10", 65, 58))
        self.assertEqual(mc["band_times"][0], "09:45")          # the fan starts at the entry
        self.assertEqual(mc["band_times"][-1], "15:10")
        self.assertTrue(self.doc["data"]["last_bar"].endswith("IST"))

    def test_same_seed_same_numbers(self):
        again = machine(replays=4000)
        self.assertEqual(again["mc"]["p_target"], self.doc["mc"]["p_target"])
        self.assertEqual(again["mc"]["sample_paths"], self.doc["mc"]["sample_paths"])
        other = machine(replays=4000, seed=7)
        self.assertNotEqual(other["mc"]["sample_paths"], self.doc["mc"]["sample_paths"])

    def test_history_uses_the_plans_rule_and_nse_ticks(self):
        h = self.doc["history"]
        self.assertEqual(h["rule"]["stop_rule"], "or_mid")
        self.assertEqual(h["sessions"], 58)
        self.assertGreater(h["triggered"], 0)
        for t in h["trades"]:
            self.assertTrue(mkt.on_tick("%.2f" % t["stop"], tick="0.1"), t)
            self.assertTrue(mkt.on_tick("%.2f" % t["target"], tick="0.1"), t)
            self.assertLess(t["stop"], t["entry"])

    def test_report(self):
        text = "\n".join(tm.report(self.doc))
        self.assertIn("RELIANCE buy, Tuesday 2026-12-01: entry 1412.80 at 9:45 AM (bar 5)", text)
        self.assertIn("9:45 AM to 3:10 PM (65 five-minute bars), seed 19", text)
        self.assertNotIn("Groww", text)


class Limits(unittest.TestCase):
    def test_until_flat_by(self):
        mc = machine(replays=500, until="15:10")["mc"]
        self.assertEqual((mc["until"], mc["bars_left"]), ("15:10", 65))
        for bad in ("15:12", "15:35"):
            with self.assertRaises(tm.TMError):
                machine(replays=10, until=bad)

    def test_refusals(self):
        with self.assertRaises(tm.TMError) as cm:
            machine(text=syn.sixty_days(mkt.HOLIDAYS, sessions=10, short_day=False), replays=10)
        self.assertIn("only 10 full session(s)", str(cm.exception))
        with self.assertRaises(tm.TMError) as cm:
            machine(plan(date="2026-12-02"), replays=10)
        self.assertIn("the entry is not in the data", str(cm.exception))
        with self.assertRaises(tm.TMError) as cm:
            machine(plan(symbol="TCS"), replays=10)
        self.assertIn("the data is for RELIANCE.NS but the plan is for TCS", str(cm.exception))


def auction_days(text):
    """The same history shaped like a stock with F&O had it from 3 August to 4 December 2026: continuous
    trading to 15:15, no 15:20 bar, one auction print at 15:25 (74 bars a day)."""
    doc = json.loads(text)
    r = doc["chart"]["result"][0]
    q = r["indicators"]["quote"][0]
    keep = []
    for i, t in enumerate(r["timestamp"]):
        local = mkt.to_ist(tm.utc_of(t))
        if local.date() != syn.DAY and (local.hour, local.minute) == (15, 20):
            continue
        keep.append(i)
    r["timestamp"] = [r["timestamp"][i] for i in keep]
    for k in q:
        q[k] = [q[k][i] for i in keep]
    return json.dumps(doc)


class ClosingAuction(unittest.TestCase):
    def test_those_days_count_when_the_replay_ends_at_the_flat_by(self):
        doc = machine(text=auction_days(TEXT), replays=500)
        self.assertEqual((doc["mc"]["until"], doc["mc"]["pool_sessions"]), ("15:10", 58))
        # the same pool as the full history up to 15:10, so the same numbers
        self.assertEqual(doc["mc"]["p_target"], machine(replays=500)["mc"]["p_target"])

    def test_a_replay_past_1515_refuses_and_says_why(self):
        with self.assertRaises(tm.TMError) as cm:
            machine(text=auction_days(TEXT), replays=10, until="15:30")
        self.assertIn("only 0 full session(s)", str(cm.exception))
        self.assertIn("stopped continuous trading at 15:15", str(cm.exception))

    def test_the_whole_day_can_still_be_asked_for(self):
        mc = machine(replays=500, until="15:30")["mc"]
        self.assertEqual((mc["until"], mc["bars_left"], mc["pool_sessions"]), ("15:30", 69, 58))

    def test_a_plan_without_a_flat_by_uses_1510(self):
        self.assertEqual(machine(plan(flat_by=None), replays=100)["mc"]["until"], "15:10")
        self.assertEqual(machine(plan(flat_by="14:57"), replays=100)["mc"]["until"], "14:55")


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.d)
        os.mkdir("trader")
        with open(os.path.join("trader", "plan.json"), "w") as fh:
            json.dump(PLAN, fh)
        with open("RELIANCE-60d5m.json", "w") as fh:
            fh.write(TEXT)

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.d)

    def test_run_write_and_chart(self):
        code, text, err = run(["run", "--offline", ".", "--now", "2026-12-01 10:06", "--replays", "500",
                               "--until", "15:10", "--write"])
        self.assertEqual(code, 0, err)
        self.assertIn("still open at 3:10 PM", text)
        with open(os.path.join("trader", "timemachine.json")) as fh:
            self.assertEqual(json.load(fh)["plan"]["symbol"], "RELIANCE")
        code, text, err = run(["chart", "--from", os.path.join("trader", "timemachine.json")])
        self.assertEqual(code, 0, err)


if __name__ == "__main__":
    unittest.main()
