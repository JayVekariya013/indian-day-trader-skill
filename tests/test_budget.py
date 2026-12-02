"""trader-budget tests: NSE intraday sizing in rupees, charges included. The plan is the
SYNTHETIC RELIANCE plan from tests/nse_synth.py (entry 1412.80, stop 1403.10, target 1422.50),
not market data."""

import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load, ROOT

size = load("trader-budget", "size")
CFG_PATH = os.path.join(ROOT, "trader-budget", "config.example.json")
PLAN = {"created_by": "trader-exit", "symbol": "RELIANCE", "side": "buy", "date": "2026-12-01", "setup": "orb",
        "entry": 1412.8, "entry_time": "9:45 AM", "entry_bar": 5, "stop": 1403.1, "stop_label": "opening-range midpoint",
        "target": 1422.5, "target_label": "1R (one times the risk)", "risk_per_share": 9.7, "reward_risk": 1.0,
        "flat_by": "15:10", "tick": 0.1, "currency": "INR", "exchange": "NSE"}
TODAY = "2026-12-01"


def cfg(**over):
    with open(CFG_PATH) as fh:
        c = json.load(fh)
    c.update(over)
    return c


def plan(**over):
    p = dict(PLAN)
    p.update(over)
    return p


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = size.main(argv)
    return code, out.getvalue(), err.getvalue()


class Sizing(unittest.TestCase):
    def test_the_max_loss_binds_with_charges_inside_it(self):
        s = size.size_trade(plan(), cfg(), today=TODAY)
        self.assertEqual((s["qty"], s["bound_by"], s["entry_from"]), (44, "max loss", "plan"))
        self.assertEqual((s["price_loss"], s["charges_at_stop"], s["max_loss"]), (426.8, 65.78, 492.58))
        self.assertEqual((s["charges_at_target"], s["net_reward"], s["net_reward_risk"]), (66.34, 360.46, 0.73))
        self.assertLessEqual(s["max_loss"], 500)
        # one more share would break the limit once charges are counted (45 x 9.70 alone is 436.50)
        self.assertGreater(size.loss_with_charges(45, 141280, 140310, {})[0], 50000)
        limits = {l["name"]: l["shares"] for l in s["limits"]}
        self.assertEqual(limits, {"max loss": 44, "position cap": 53, "max order": 53, "cash": 63})

    def test_the_order_shape(self):
        o = size.nse_order(size.size_trade(plan(), cfg(), today=TODAY))
        self.assertEqual({k: o[k] for k in ("symbol", "exchange", "side", "qty", "product", "type", "validity",
                                            "stop_loss", "target")},
                         {"symbol": "RELIANCE", "exchange": "NSE", "side": "buy", "qty": 44, "product": "MIS",
                          "type": "market", "validity": "DAY", "stop_loss": 1403.1, "target": 1422.5})
        self.assertNotIn("price", o)
        self.assertIn("44 shares, bound by your Rs 500.00 max loss per trade", o["why"])
        self.assertEqual(o["plan"]["charges_at_stop"], 65.78)

    def test_cash_binds_on_a_small_budget(self):
        s = size.size_trade(plan(), cfg(budget=30000), today=TODAY)
        self.assertEqual((s["qty"], s["bound_by"]), (15, "position cap"))  # 75% of 30,000 = 22,500 / 1412.80
        s = size.size_trade(plan(), cfg(budget=30000, max_position_pct=100), today=TODAY)
        self.assertEqual((s["qty"], s["bound_by"]), (19, "cash"))          # 27,000 after the buffer / 1412.80

    def test_cheaper_brokerage_fits_more_shares(self):
        s = size.size_trade(plan(), cfg(charges={"brokerage_max": 0}), today=TODAY)
        self.assertGreater(s["qty"], 44)

    def test_a_fresh_price_above_the_entry_shrinks_the_size_and_can_refuse(self):
        s = size.size_trade(plan(), cfg(), price=1415.0, today=TODAY)
        self.assertEqual((s["entry"], s["entry_from"]), (1415.0, "price"))
        self.assertLess(s["qty"], 44)
        s = size.size_trade(plan(), cfg(), price=1420.0, today=TODAY)
        self.assertIn("reward:risk 0.15", s["refusal"])
        self.assertIsNone(size.nse_order(s))
        s = size.size_trade(plan(), cfg(), price=1410.0, today=TODAY)     # a lower price never shrinks the risk
        self.assertEqual(s["entry"], 1412.8)

    def test_refusals(self):
        s = size.size_trade(plan(), cfg(max_loss_per_trade_inr=10), today=TODAY)
        self.assertEqual(s["qty"], 0)
        self.assertIn("one share risks", s["refusal"])
        s = size.size_trade(plan(), cfg(min_order_inr=100000), today=TODAY)
        self.assertIn("under your Rs 1,00,000.00 minimum order", s["refusal"])
        for bad, msg in ((plan(date="2026-11-30"), "the plan is for 2026-11-30"),
                         (plan(side="sell"), "long (buy) day trades only"),
                         (plan(stop=1403.15), "not on RELIANCE's Rs 0.10 tick"),
                         (plan(stop=1415.0), "not below the entry"),
                         (plan(target=1410.0), "the move has already happened")):
            with self.assertRaises(size.SizeError) as cm:
                size.size_trade(bad, cfg(), today=TODAY)
            self.assertIn(msg, str(cm.exception))
        with self.assertRaises(size.SizeError) as cm:
            size.size_trade(plan(), cfg(blocked=["reliance"]), today=TODAY)
        self.assertIn("blocked list", str(cm.exception))
        with self.assertRaises(size.SizeError) as cm:
            size.size_trade(plan(), dict(cfg(), max_loss_per_trade_usd=50), today=TODAY)
        self.assertIn("dollar keys (max_loss_per_trade_usd)", str(cm.exception))
        with self.assertRaises(size.SizeError) as cm:
            size.size_trade(plan(), cfg(), limit=1412.85, today=TODAY)
        self.assertIn("limit price 1412.85 is not on RELIANCE's Rs 0.10 tick", str(cm.exception))

    def test_a_limit_order(self):
        o = size.nse_order(size.size_trade(plan(), cfg(), limit=1412.0, today=TODAY))
        self.assertEqual((o["type"], o["price"]), ("limit", 1412.0))

    def test_the_tick_comes_from_the_plan_then_the_config_then_the_band(self):
        p = plan()
        del p["tick"]
        self.assertEqual(float(size.tick_for(p, cfg(), "RELIANCE", 1412.8)), 0.1)
        self.assertEqual(float(size.tick_for(p, cfg(tick_size={"RELIANCE": 0.05}), "RELIANCE", 1412.8)), 0.05)
        self.assertEqual(float(size.tick_for(plan(), cfg(tick_size=0.05), "RELIANCE", 1412.8)), 0.1)


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.d)
        os.mkdir("trader")
        with open(os.path.join("trader", "plan.json"), "w") as fh:
            json.dump(PLAN, fh)
        shutil.copy(CFG_PATH, os.path.join("trader", "config.json"))

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.d)

    def test_write_and_report(self):
        code, text, err = run(["--now", "2026-12-01 09:46", "--write"])
        self.assertEqual(code, 0, err)
        self.assertIn("RELIANCE buy (NSE MIS), opening-range breakout, entry 1412.80 at 9:45 AM", text)
        self.assertIn("Max loss at the stop: 44 x 9.70 = Rs 426.80, plus Rs 65.78 in charges = Rs 492.58.", text)
        self.assertIn("reward:risk after charges 0.73", text)
        self.assertIn("BUY 44 RELIANCE on NSE, MIS, market, day; stop-loss 1403.10, target 1422.50", text)
        self.assertIn("Flat by 15:10 IST", text)
        with open(os.path.join("trader", "orders.json")) as fh:
            doc = json.load(fh)
        self.assertEqual((doc["exchange"], doc["currency"], doc["paper"], len(doc["orders"])), ("NSE", "INR", True, 1))

    def test_prices_fresh_and_stale(self):
        with open(os.path.join("trader", "prices.json"), "w") as fh:
            json.dump({"as_of": "2026-12-01T04:15:00Z", "prices": {"RELIANCE": 1415.0},
                       "detail": {"RELIANCE": {"time": "2026-12-01T04:15:00Z"}}}, fh)
        code, text, _ = run(["--now", "2026-12-01 09:50", "--json"])
        self.assertEqual(json.loads(text)["sizing"]["entry_from"], "price")
        code, text, _ = run(["--now", "2026-12-01 10:30"])
        self.assertIn("not used (older than 15 minutes)", text)

    def test_another_day_and_no_plan(self):
        code, _, err = run(["--now", "2026-12-02 09:46"])
        self.assertEqual(code, 1)
        self.assertIn("today is 2026-12-02 in India", err)
        code, _, err = run(["--plan", "none.json"])
        self.assertIn("no plan (run trader-exit first)", err)


class Files(unittest.TestCase):
    def test_example_config_is_rupees(self):
        c = cfg()
        self.assertFalse([k for k in c if k.endswith("_usd")])
        for k in ("max_loss_per_trade_inr", "max_daily_loss_inr", "max_order_inr", "min_order_inr"):
            self.assertIn(k, c)
        self.assertEqual((c["exchange"], c["product"], c["paper"], c["allow_leverage"]), ("NSE", "MIS", True, False))
        self.assertEqual(c["charges"]["stt_sell_pct"], 0.025)

    def test_skill_md(self):
        with open(os.path.join(ROOT, "trader-budget", "SKILL.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertTrue(text.startswith("---\nname: trader-budget\n"))
        low = " ".join(text.lower().split())
        for must in ("nse", "rupee", "charges", "stt", "mis", "no leverage", "tick", "not financial advice"):
            self.assertIn(must, low)
        for never in ("alpaca", "tsla", "new york"):
            self.assertNotIn(never, low)
        self.assertNotRegex(text, r"\$\d", "dollar prices left in the doc")


if __name__ == "__main__":
    unittest.main()
