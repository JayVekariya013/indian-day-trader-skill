"""trader-risk tests: NSE intraday orders in rupees. Orders and prices are SYNTHETIC (the
RELIANCE plan from tests/nse_synth.py: entry 1412.80, stop 1403.10, target 1422.50), not market data."""

import datetime
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load, ROOT

check = load("trader-risk", "check")
CFG_PATH = os.path.join(ROOT, "trader-budget", "config.example.json")
NOW = "2026-12-01 09:46"
UNIVERSE = {"RELIANCE": None, "RELB": None, "RELC": None, "RELD": None, "CIRC": 5.0}


def order(**over):
    o = {"symbol": "RELIANCE", "exchange": "NSE", "side": "buy", "qty": 44, "product": "MIS", "type": "market",
         "validity": "DAY", "stop_loss": 1403.1, "target": 1422.5, "why": "test",
         "plan": {"entry": 1412.8, "stop": 1403.1, "target": 1422.5, "tick": 0.1}}
    o.update(over)
    return o


def cfg(**over):
    with open(CFG_PATH) as fh:
        c = json.load(fh)
    c.update(over)
    return c


def at(text):
    return check.parse_now(text)


def one(o=None, now=NOW, c=None, **kw):
    kw.setdefault("universe", UNIVERSE)
    res = check.check([o or order()], c or cfg(), now=at(now), **kw)
    return res, res["results"][0]


def reasons(r):
    return " | ".join(r["reasons"])


class ThePlan(unittest.TestCase):
    def test_the_budget_order_passes(self):
        res, r = one()
        self.assertEqual((r["verdict"], r["kind"], r["max_loss"], r["charges_at_stop"]), ("PASS", "entry", 492.58, 65.78))
        self.assertEqual((r["reward_risk"], r["net_reward_risk"]), (1.0, 0.73))
        self.assertEqual(res["cash_after"], 37836.8)
        text = check.report(res)
        self.assertIn("max loss Rs 492.58 with Rs 65.78 charges (limit Rs 500.00), reward:risk 1.00 (min 1), "
                      "0.73 after charges", text)
        self.assertIn("1 passed, 0 blocked at 2026-12-01 09:46 IST", text)

    def test_charges_can_tip_a_trade_over_the_limit(self):
        _, r = one(order(qty=47))                 # 47 x 9.70 = 455.90, under 500 before charges
        self.assertEqual(r["verdict"], "BLOCK")
        self.assertIn("plus Rs 70.27 charges = Rs 526.17 at the stop, over your Rs 500.00", reasons(r))

    def test_a_fresh_price_above_the_plan_is_the_reference(self):
        _, r = one(prices={"RELIANCE": 1415.0}, price_times={"RELIANCE": at("2026-12-01 09:45")})
        self.assertEqual((r["entry_ref"], r["entry_ref_from"]), (1415.0, "price"))
        _, r = one(prices={"RELIANCE": 1415.0}, price_times={"RELIANCE": at("2026-12-01 09:00")})
        self.assertEqual(r["entry_ref_from"], "plan")
        self.assertIn("older than 15 minutes", " ".join(r["warnings"]))


class Window(unittest.TestCase):
    def test_ist_window_pre_open_holidays(self):
        for when, msg in (("2026-12-01 09:20", "no new entries before 09:30 IST"),
                          ("2026-12-01 09:05", "the pre-open session; the normal market is 09:15 to 15:30"),
                          ("2026-12-01 14:50", "no new entries after 14:45 IST"),
                          ("2026-12-01 15:40", "the market is closed; the session is 09:15 to 15:30"),
                          ("2026-12-25 10:00", "NSE holiday: Christmas"),
                          ("2026-12-05 10:00", "weekend")):
            _, r = one(now=when)
            self.assertEqual(r["verdict"], "BLOCK", when)
            self.assertIn(msg, reasons(r), when)
        _, r = one(c=cfg(no_entries_before=None, no_entries_after=None), now="2026-12-01 09:20")
        self.assertEqual(r["verdict"], "PASS")

    def test_an_exit_is_never_blocked_by_the_window(self):
        sell = order(side="sell", stop_loss=None, target=None, plan={})
        pf = {"cash": 40000, "positions": [{"symbol": "RELIANCE", "shares": 44, "cost": 62163.2}]}
        res, r = one(sell, now="2026-12-01 15:10", portfolio=pf, prices={"RELIANCE": 1416.0})
        self.assertEqual((r["verdict"], r["kind"]), ("PASS", "exit"))        # 15:10: after the entry cutoff


class Format(unittest.TestCase):
    def test_bad_orders(self):
        cases = [(order(qty=8.5), "whole number of shares"), (order(qty=0), "whole number of shares"),
                 (dict(order(), notional=50000), "no rupee-amount (notional) orders"),
                 (order(exchange="BSE"), "the NSE only"), (order(product="NRML"), "product must be MIS"),
                 (order(type="bracket"), "unknown order type"), (order(validity="GTC"), "validity must be DAY"),
                 (order(type="limit"), "a LIMIT order needs a price"),
                 (order(type="sl-m"), "a SL-M order needs a trigger_price"),
                 (order(symbol="NIFTY26DECFUT"), "looks like an F&O contract"),
                 (order(symbol="BRK.B"), "not a plain NSE equity symbol"),
                 (order(stop_loss=1403.15), "stop_loss 1403.15 is not on RELIANCE's Rs 0.10 tick"),
                 (order(type="limit", price=1412.85), "price 1412.85 is not on RELIANCE's Rs 0.10 tick")]
        for o, msg in cases:
            _, r = one(o)
            self.assertEqual(r["verdict"], "BLOCK", msg)
            self.assertIn(msg, reasons(r))

    def test_old_us_config_keys_are_refused(self):
        with self.assertRaises(check.RiskError) as cm:
            check.check([order()], dict(cfg(), pdt_guard=False), now=at(NOW))
        self.assertIn("US-pack keys (pdt_guard)", str(cm.exception))

    def test_the_fingerprint_covers_the_order_not_the_notes(self):
        a, b = order(), order(why="something else", plan={})
        self.assertEqual(check.fingerprint(a), check.fingerprint(b))
        self.assertNotEqual(check.fingerprint(a), check.fingerprint(order(qty=43)))


class Lists(unittest.TestCase):
    def test_the_nse_list_blocked_list_and_product(self):
        _, r = one(order(symbol="JUNKBE"))
        self.assertIn("not in trader/universe.txt", reasons(r))
        res, r = one(universe=None)
        self.assertEqual(r["verdict"], "PASS")
        self.assertIn("no trader/universe.txt", " ".join(res["warnings"]))
        _, r = one(c=cfg(blocked=["reliance"]))
        self.assertIn("blocked list", reasons(r))
        _, r = one(order(product="CNC"))
        self.assertIn("product: CNC, but your config trades MIS", reasons(r))

    def test_circuits(self):
        circ = order(symbol="CIRC", qty=10, stop_loss=1403.1, target=1422.5)
        _, r = one(circ, prev_close={"CIRC": 1340.0})            # upper circuit 1407.00
        self.assertIn("above today's upper circuit, about 1407.00 (5% band", reasons(r))
        _, r = one(circ, prev_close={"CIRC": 1350.0})            # upper 1417.50: entry near it, target past it
        self.assertEqual(r["verdict"], "PASS")
        w = " ".join(r["warnings"])
        self.assertIn("near the upper circuit (about 1417.50)", w)
        self.assertIn("the target 1422.50 is above today's upper circuit", w)


class Account(unittest.TestCase):
    def test_cash_without_leverage_and_shorts(self):
        _, r = one(c=cfg(budget=30000))
        self.assertIn("cash: needs Rs 62,163.20 but only Rs 30,000.00 cash; that would be the broker's intraday "
                      "leverage", reasons(r))
        _, r = one(order(side="sell"))
        self.assertIn("short: selling more RELIANCE than you hold", reasons(r))

    def test_daily_loss_trades_and_duplicates_across_a_batch(self):
        orders = [order(symbol=s) for s in ("RELIANCE", "RELB", "RELC", "RELD")] + [order()]
        res = check.check(orders, cfg(budget=1000000, max_position_pct=100, cash_buffer_pct=0),
                          now=at(NOW), universe=UNIVERSE)
        v = [r["verdict"] for r in res["results"]]
        self.assertEqual(v, ["PASS", "PASS", "PASS", "BLOCK", "BLOCK"])
        fourth = reasons(res["results"][3])
        self.assertIn("daily loss: Rs 1,477.74 already at risk today plus Rs 492.58", fourth)
        self.assertIn("trades: 0 entries placed today plus 3 passed earlier in this batch", fourth)
        self.assertIn("duplicate: a second buy RELIANCE in this batch", reasons(res["results"][4]))
        state = {"orders": [{"symbol": "RELB", "side": "buy", "status": "placed", "date": "2026-12-01",
                             "kind": "entry", "max_loss": 1200.0}]}
        _, r = one(state=state)
        self.assertIn("daily loss: Rs 1,200.00 already at risk today", reasons(r))


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.d)
        os.mkdir("trader")
        with open(os.path.join("trader", "orders.json"), "w") as fh:
            json.dump({"orders": [order()]}, fh)
        shutil.copy(CFG_PATH, os.path.join("trader", "config.json"))
        with open(os.path.join("trader", "universe.txt"), "w") as fh:
            fh.write("RELIANCE|Reliance Industries Limited|No Band\nCIRC|Circuit Test Limited|5\n")

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.d)

    def run_check(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = check.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_pass_writes_the_verdicts(self):
        code, text, err = self.run_check("--now", NOW)
        self.assertEqual(code, 0, err)
        with open(os.path.join("trader", "state", "risk.json")) as fh:
            rec = json.load(fh)
        self.assertEqual((rec["pass"], rec["exchange"], rec["results"][0]["fingerprint"]),
                         (1, "NSE", check.fingerprint(order())))

    def test_prev_close_comes_from_the_prices_file(self):
        with open(os.path.join("trader", "orders.json"), "w") as fh:
            json.dump({"orders": [order(symbol="CIRC", qty=10)]}, fh)
        with open(os.path.join("trader", "prices.json"), "w") as fh:
            json.dump({"as_of": "2026-12-01T04:15:00Z", "prices": {"CIRC": 1412.8},
                       "detail": {"CIRC": {"prev_close": 1340.0, "time": "2026-12-01T04:15:00Z"}}}, fh)
        code, text, _ = self.run_check("--now", NOW, "--no-write")
        self.assertEqual(code, 1)
        self.assertIn("circuit: the entry 1412.80 is above today's upper circuit", text)

    def test_plain_errors(self):
        code, _, err = self.run_check("--orders", "none.json")
        self.assertIn("run trader-budget first", err)
        code, _, err = self.run_check("--today", "1 Dec")
        self.assertIn("--today wants a date like 2026-12-01", err)


class SkillDoc(unittest.TestCase):
    def test_skill_md(self):
        with open(os.path.join(ROOT, "trader-risk", "SKILL.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertTrue(text.startswith("---\nname: trader-risk\n"))
        low = " ".join(text.lower().split())
        for must in ("nse", "ist", "charges", "tick", "circuit", "be/bz", "gsm", "leverage", "not financial advice"):
            self.assertIn(must, low)
        for never in ("alpaca", "finra", "pattern-day", "tsla", "new york"):
            self.assertNotIn(never, low)
        self.assertNotRegex(text, r"\$\d", "dollar prices left in the doc")


if __name__ == "__main__":
    unittest.main()
