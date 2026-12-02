"""trader-broker tests: the local paper broker for NSE intraday orders. Prices are SYNTHETIC
(the RELIANCE plan from tests/nse_synth.py: entry 1412.80, stop 1403.10, target 1422.50), not market data."""

import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load, ROOT

ticket = load("trader-broker", "ticket")
check = load("trader-risk", "check")
CFG_PATH = os.path.join(ROOT, "trader-budget", "config.example.json")


def order(**over):
    o = {"symbol": "RELIANCE", "exchange": "NSE", "side": "buy", "qty": 44, "product": "MIS", "type": "market",
         "validity": "DAY", "stop_loss": 1403.1, "target": 1422.5, "why": "opening-range breakout on RELIANCE",
         "plan": {"entry": 1412.8, "stop": 1403.1, "target": 1422.5, "tick": 0.1, "max_loss": 492.58,
                  "flat_by": "15:10"}}
    o.update(over)
    return o


class ExplicitYes(unittest.TestCase):
    def test_only_a_plain_yes_for_this_order_counts(self):
        o = order()
        batch = ["RELIANCE", "TCS"]
        for reply in ("yes", "Yes.", "y", "yes 44", "yes, 44 RELIANCE", "yes 492.58"):
            self.assertTrue(ticket.parse_yes(reply, o, batch)[0], reply)
        for reply, why in (("sure", "starts with \"yes\""), ("ok", "starts with \"yes\""),
                           ("yes to all", "not a batch"), ("yes?", "a question"), ("yes but wait", "a doubt"),
                           ("yes TCS", "names TCS"), ("yes 50", "the reply says 50"), ("", "empty")):
            ok, msg = ticket.parse_yes(reply, o, batch)
            self.assertFalse(ok, reply)
            self.assertIn(why, msg)

    def test_the_fingerprint_is_the_risk_checks(self):
        for o in (order(), order(qty=43), order(type="limit", price=1412.0)):
            self.assertEqual(ticket.fingerprint(o), check.fingerprint(o))
        self.assertEqual(ticket.fingerprint(order()), ticket.fingerprint(order(why="x", plan={})))

    def test_the_ticket_in_plain_words(self):
        self.assertEqual(ticket.plain(order()),
                         "BUY 44 RELIANCE on NSE, MIS intraday, market, good for today / stop-loss 1403.10 / "
                         "target 1422.50 / max loss about Rs 492.58 with charges if the stop fills at 1403.10 (it "
                         "can fill worse in a fast market, or not at all at a circuit)")


class Paper(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.d)
        os.mkdir("trader")
        shutil.copy(CFG_PATH, os.path.join("trader", "config.json"))
        with open(os.path.join("trader", "universe.txt"), "w") as fh:
            fh.write("RELIANCE|Reliance Industries Limited|No Band\n")
        self.write_orders([order()])

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.d)

    def write_orders(self, orders):
        with open(os.path.join("trader", "orders.json"), "w") as fh:
            json.dump({"orders": orders}, fh)

    def run_ticket(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = ticket.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def risk(self, now="2026-12-01 09:46"):
        with redirect_stdout(io.StringIO()):
            return check.main(["--now", now])

    def account(self):
        with open(os.path.join("trader", "portfolio.json")) as fh:
            return json.load(fh)

    def buy(self, price="1413.10", now="2026-12-01 09:47"):
        self.risk()
        return self.run_ticket("approve", "--index", "1", "--reply", "yes", "--price", price, "--now", now)

    def test_nothing_is_ready_before_the_risk_check(self):
        code, text, _ = self.run_ticket("show", "--now", "2026-12-01 09:46")
        self.assertEqual(code, 1)
        self.assertIn("NOT READY: trader-risk has not checked these orders", text)
        code, _, err = self.run_ticket("approve", "--index", "1", "--reply", "yes", "--price", "1413.10",
                                       "--now", "2026-12-01 09:47")
        self.assertEqual(code, 1)
        self.assertIn("not ready", err)
        self.assertFalse(os.path.exists(os.path.join("trader", "portfolio.json")))

    def test_a_yes_fills_once_on_paper_with_slippage_and_charges(self):
        self.risk()
        code, text, _ = self.run_ticket("show", "--now", "2026-12-01 09:46")
        self.assertEqual(code, 0)
        self.assertIn("READY: trader-risk PASS, waiting for your yes", text)
        code, text, _ = self.run_ticket("approve", "--index", "1", "--reply", "sure", "--price", "1413.10",
                                        "--now", "2026-12-01 09:47")
        self.assertEqual(code, 1)
        self.assertIn("Not recorded", text)
        code, text, err = self.run_ticket("approve", "--index", "1", "--reply", "yes", "--price", "1413.10",
                                          "--now", "2026-12-01 09:47")
        self.assertEqual(code, 0, err)
        self.assertIn("Filled on paper: BUY 44 RELIANCE at 1413.20 (last 1413.10, as given). Charges Rs 26.20. "
                      "Cash now Rs 37,793.00.", text)
        pf = self.account()
        self.assertEqual((pf["cash"], pf["positions"][0]["shares"], pf["positions"][0]["stop_loss"]),
                         (37793.0, 44, 1403.1))
        code, _, err = self.run_ticket("approve", "--index", "1", "--reply", "yes", "--price", "1413.10",
                                       "--now", "2026-12-01 09:48")
        self.assertIn("not ready: DONE: placed", err)
        # trader-risk sees today's entry: the same buy again is a duplicate, and its max loss is counted
        res = check.check([order()], json.load(open(os.path.join("trader", "config.json"))),
                          portfolio=self.account(), state=json.load(open(os.path.join("trader", "state", "broker.json"))),
                          now=check.parse_now("2026-12-01 09:50"), universe={"RELIANCE": None})
        r = " | ".join(res["results"][0]["reasons"])
        self.assertIn("duplicate: a buy RELIANCE was already placed today", r)
        self.assertEqual(res["today"]["loss_at_risk"], 492.58)

    def test_fills_need_an_open_market_and_a_fresh_price(self):
        self.risk()
        code, _, err = self.run_ticket("approve", "--index", "1", "--reply", "yes", "--price", "1413.10",
                                       "--now", "2026-12-01 09:05")
        self.assertIn("not filled: the NSE is not in its normal market", err)
        code, _, err = self.run_ticket("approve", "--index", "1", "--reply", "yes", "--now", "2026-12-01 09:47")
        self.assertIn("no trader/prices.json", err)
        with open(os.path.join("trader", "prices.json"), "w") as fh:
            json.dump({"prices": {"RELIANCE": 1413.1}, "detail": {"RELIANCE": {"time": "2026-12-01T04:10:00Z"}}}, fh)
        code, _, err = self.run_ticket("approve", "--index", "1", "--reply", "yes", "--now", "2026-12-01 09:47")
        self.assertIn("the RELIANCE price is 7 minutes old", err)
        code, text, err = self.run_ticket("approve", "--index", "1", "--reply", "yes", "--now", "2026-12-01 09:43")
        self.assertEqual(code, 0, err)
        self.assertIn("(last 1413.10, 3.0 min old)", text)

    def test_limit_orders_fill_at_the_limit_or_are_cancelled(self):
        self.write_orders([order(type="limit", price=1412.0)])
        self.risk()
        code, text, _ = self.run_ticket("approve", "--index", "1", "--reply", "yes", "--price", "1413.10",
                                        "--now", "2026-12-01 09:47")
        self.assertEqual(code, 1)
        self.assertIn("the limit 1412.00 was not reached (last 1413.10): cancelled", text)
        # a higher limit is a bigger risk a share (10.90): 35 shares keep it inside the Rs 500 limit
        self.write_orders([order(type="limit", price=1414.0, qty=35, target=1425.0,
                                 plan={"entry": 1414.0, "stop": 1403.1, "target": 1425.0, "tick": 0.1})])
        self.assertEqual(self.risk(), 0)
        code, text, err = self.run_ticket("approve", "--index", "1", "--reply", "yes", "--price", "1413.10",
                                          "--now", "2026-12-01 09:47")
        self.assertEqual(code, 0, err)
        self.assertIn("BUY 35 RELIANCE at 1414.00", text)

    def test_exits_stop_target_flat_by_and_after_the_close(self):
        for price, now, want in (("1401.00", "2026-12-01 10:30", "SELL 44 at 1400.90 (stop-loss 1403.10"),
                                 ("1423.40", "2026-12-01 11:05", "SELL 44 at 1422.50 (target 1422.50"),
                                 ("1416.00", "2026-12-01 15:10", "SELL 44 at 1415.90 (flat by 15:10 IST"),
                                 ("1416.00", "2026-12-01 15:45", "square-off after the close")):
            self.setUp_fresh()
            self.buy()
            code, text, _ = self.run_ticket("exits", "--price", "RELIANCE=" + price, "--now", now)
            self.assertEqual(code, 0, now)
            self.assertIn(want, text)
            self.assertEqual(self.account()["positions"], [])
        self.setUp_fresh()
        self.buy()
        code, text, _ = self.run_ticket("exits", "--price", "RELIANCE=1418.00", "--now", "2026-12-01 10:30")
        self.assertEqual(code, 1)
        self.assertIn("between the stop 1403.10 and the target 1422.50", text)
        code, text, _ = self.run_ticket("exits", "--price", "RELIANCE=1418.00", "--now", "2026-12-02 09:20")
        self.assertIn("square-off: opened on 2026-12-01 and still open", text)

    def setUp_fresh(self):
        for f in ("portfolio.json", os.path.join("state", "broker.json"), os.path.join("state", "risk.json")):
            p = os.path.join("trader", f)
            if os.path.exists(p):
                os.remove(p)
        self.write_orders([order()])

    def test_the_target_trade_nets_out_after_charges(self):
        self.buy()
        self.run_ticket("exits", "--price", "RELIANCE=1423.40", "--now", "2026-12-01 11:05")
        pf = self.account()
        c = pf["closed"][0]
        self.assertEqual((c["buy"], c["sell"], c["charges"], c["net"]), (1413.2, 1422.5, 66.35, 342.85))
        self.assertEqual(pf["cash"], 100342.85)
        code, text, _ = self.run_ticket("account", "--now", "2026-12-01 11:06")
        self.assertIn("today       1 closed trade, net Rs 342.85 after Rs 66.35 in charges", text)

    def test_flatten_goes_through_risk_and_a_yes(self):
        self.buy()
        code, text, _ = self.run_ticket("flatten", "--symbol", "reliance", "--now", "2026-12-01 14:00")
        self.assertEqual(code, 0)
        with open(os.path.join("trader", "orders.json")) as fh:
            sell = json.load(fh)["orders"][0]
        self.assertEqual((sell["side"], sell["qty"], sell["type"]), ("sell", 44, "market"))
        self.assertEqual(self.risk("2026-12-01 15:00"), 0)         # an exit: after the 14:45 cutoff, still passes
        code, text, err = self.run_ticket("approve", "--index", "1", "--reply", "yes", "--price", "1416.00",
                                          "--now", "2026-12-01 15:01")
        self.assertEqual(code, 0, err)
        self.assertIn("SELL 44 RELIANCE at 1415.90", text)
        code, _, err = self.run_ticket("flatten", "--symbol", "RELIANCE")
        self.assertIn("holds no RELIANCE", err)
        code, text, _ = self.run_ticket("log", "--now", "2026-12-01 15:05")
        self.assertIn("2 placed on paper today", text)

    def test_paper_only_and_cash(self):
        with open(os.path.join("trader", "config.json")) as fh:
            c = json.load(fh)
        c["paper"] = False
        with open(os.path.join("trader", "config.json"), "w") as fh:
            json.dump(c, fh)
        code, _, err = self.run_ticket("show")
        self.assertIn("paper only", err)
        c["paper"] = True
        c["budget"] = 50000
        with open(os.path.join("trader", "config.json"), "w") as fh:
            json.dump(c, fh)
        with open(os.path.join("trader", "state", "risk.json") if os.path.isdir(os.path.join("trader", "state"))
                  else os.devnull, "w"):
            pass
        res = check.check([order()], dict(c, budget=100000), now=check.parse_now("2026-12-01 09:46"),
                          universe={"RELIANCE": None})
        os.makedirs(os.path.join("trader", "state"), exist_ok=True)
        with open(os.path.join("trader", "state", "risk.json"), "w") as fh:
            json.dump(res, fh)
        code, _, err = self.run_ticket("approve", "--index", "1", "--reply", "yes", "--price", "1413.10",
                                       "--now", "2026-12-01 09:47")
        self.assertIn("the paper account has Rs 50,000.00 cash, short of Rs 62,180.80", err)


class SkillDoc(unittest.TestCase):
    def test_skill_md(self):
        with open(os.path.join(ROOT, "trader-broker", "SKILL.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertTrue(text.startswith("---\nname: trader-broker\n"))
        low = " ".join(text.lower().split())
        for must in ("paper", "nse", "explicit yes", "charges", "slippage", "exits", "flat by", "15:10",
                     "not financial advice"):
            self.assertIn(must, low)
        for never in ("alpaca", "place_stock_order", "tsla", "new york", "interactive brokers"):
            self.assertNotIn(never, low)
        self.assertNotRegex(text, r"\$\d", "dollar prices left in the doc")


if __name__ == "__main__":
    unittest.main()
