"""trader-alerts tests on the NSE clock. Quotes are SYNTHETIC (tests/nse_synth.py), written
to a temp folder as Yahoo-shaped files; the network is a fake."""

import datetime
import gzip
import io
import json
import os
import shutil
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout, redirect_stderr

import nse_synth as syn
from _load import load, ROOT

alerts = load("trader-alerts", "alerts")
UA = alerts.UA
DT = datetime.datetime

PLAN = {"symbol": "RELIANCE", "date": "2026-12-01", "entry": 1412.8, "stop": 1403.1, "target": 1422.5,
        "flat_by": "15:10", "stop_label": "opening-range midpoint"}


def ist(text):
    return alerts.parse_now(text)


def status(text):
    return alerts.market_status(ist(text))


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = alerts.main(argv)
    return code, out.getvalue(), err.getvalue()


def write_quotes(folder, prices, source="yahoo"):
    for sym, (price, prev) in prices.items():
        suffix = ".BO" if source == "bse" else ".NS"
        doc = syn.quote_doc(sym + suffix, price, prev, DT(2026, 12, 1, 10, 52))
        with open(os.path.join(folder, "%s-%s.json" % (source, sym)), "w") as fh:
            json.dump(doc, fh)


class Clock(unittest.TestCase):
    def test_market_status_through_the_day(self):
        s = status("2026-12-01 08:30")
        self.assertEqual((s["open"], s["pre_open"], s["reason"], s["next_open"]),
                         (False, False, "before the open", "2026-12-01 09:15"))
        s = status("2026-12-01 09:05")
        self.assertEqual((s["open"], s["pre_open"]), (False, True))
        s = status("2026-12-01 10:00")
        self.assertEqual((s["open"], s["reason"], s["opens"], s["closes"], s["now_ist"]),
                         (True, "normal market", "09:15", "15:30", "2026-12-01 10:00"))
        s = status("2026-12-01 15:45")
        self.assertEqual((s["open"], s["reason"], s["next_open"]), (False, "after the close", "2026-12-02 09:15"))

    def test_holidays_weekends_and_unknown_years(self):
        s = status("2026-12-25 10:00")
        self.assertEqual((s["reason"], s["next_open"]), ("NSE holiday: Christmas", "2026-12-28 09:15"))
        self.assertEqual(status("2026-12-05 10:00")["reason"], "weekend")
        self.assertFalse(status("2027-02-01 10:00")["calendar_known"])
        code, text, _ = run(["clock", "--now", "2027-02-01 10:00"])
        self.assertEqual(code, 0)
        self.assertIn("check nseindia.com", text)
        code, text, _ = run(["clock", "--now", "2026-12-25 10:00"])
        self.assertEqual(code, 1)
        self.assertIn("Next open: 2026-12-28 09:15 IST.", text)


class Quotes(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        write_quotes(self.d, {"RELIANCE": (1416.7, 1398.5), "TCS": (3210.0, 3100.0)})
        write_quotes(self.d, {"RELIANCE": (1416.9, 1398.0)}, source="bse")

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_offline_nse_and_bse(self):
        q, errors = alerts.get_quotes(["reliance.ns", "TCS", "ZZZZ"], "yahoo", self.d)
        self.assertEqual(sorted(q), ["RELIANCE", "TCS"])
        self.assertEqual((q["RELIANCE"]["price"], q["RELIANCE"]["prev_close"], q["RELIANCE"]["currency"],
                          q["RELIANCE"]["exchange"]), (1416.7, 1398.5, "INR", "NSE"))
        self.assertEqual(len(errors), 1)
        q, _ = alerts.get_quotes(["RELIANCE"], "bse", self.d)
        self.assertEqual((q["RELIANCE"]["price"], q["RELIANCE"]["exchange"]), (1416.9, "BSE"))

    def test_offline_gz(self):
        with open(os.path.join(self.d, "yahoo-TCS.json"), "rb") as src, \
                gzip.open(os.path.join(self.d, "yahoo-INFY.json.gz"), "wb") as dst:
            dst.write(src.read())
        q, errors = alerts.get_quotes(["INFY"], "yahoo", self.d)
        self.assertEqual(q["INFY"]["price"], 3210.0)

    def test_urls(self):
        self.assertEqual(alerts.yahoo_url("M&M"),
                         "https://query2.finance.yahoo.com/v8/finance/chart/M%26M.NS?range=1d&interval=1d")
        self.assertIn("/chart/RELIANCE.BO?", alerts.yahoo_url("RELIANCE", exchange="BSE"))


class FakeNet(object):
    def __init__(self, codes):
        self.codes, self.calls, self.sleeps = list(codes), [], []
        self.body = json.dumps(syn.quote_doc("RELIANCE.NS", 1416.7, 1398.5, DT(2026, 12, 1, 10, 52)))

    def urlopen(self, req, timeout=None):
        self.calls.append((req.full_url.split("/")[2], req.get_header("User-agent")))
        code = self.codes.pop(0)
        if code != 200:
            raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO(b""))
        return io.BytesIO(self.body.encode("utf-8"))


class Network(unittest.TestCase):
    def setUp(self):
        self.saved = (alerts._urlopen, alerts._sleep)

    def tearDown(self):
        alerts._urlopen, alerts._sleep = self.saved

    def net(self, codes):
        f = FakeNet(codes)
        alerts._urlopen, alerts._sleep = f.urlopen, f.sleeps.append
        return f

    def test_query2_first_then_retry_then_query1(self):
        f = self.net([200])
        q, errors = alerts.get_quotes(["RELIANCE"])
        self.assertEqual((q["RELIANCE"]["price"], errors), (1416.7, []))
        self.assertEqual(f.calls, [("query2.finance.yahoo.com", UA)])
        f = self.net([429, 200])
        alerts.get_quotes(["RELIANCE"])
        self.assertEqual(f.sleeps, [alerts.BACKOFF])
        f = self.net([429, 503, 200])
        q, _ = alerts.get_quotes(["RELIANCE"])
        self.assertEqual([h.split(".")[0] for h, _ in f.calls], ["query2", "query2", "query1"])


class Rules(unittest.TestCase):
    def check(self, rules, text, prices=None, state=None):
        quotes = {s: {"price": p, "prev_close": 1398.5} for s, p in (prices or {}).items()}
        return alerts.evaluate(rules, quotes, status(text), state or {}, ist(text))

    def test_the_plan_gives_a_stop_a_target_and_flat_by_close(self):
        rules = alerts.rules_from_plan(PLAN)
        self.assertEqual([r["id"] for r in rules], ["reliance-plan-stop", "reliance-plan-target", "reliance-flat-by"])
        self.assertEqual(rules[2]["at"], "15:10")
        self.assertTrue(all(r["date"] == "2026-12-01" for r in rules))
        no_flat = dict(PLAN)
        del no_flat["flat_by"]
        self.assertEqual(alerts.rules_from_plan(no_flat)[2]["at"], "15:10")

    def test_a_target_rings_once_and_a_stop_rearms(self):
        rules = alerts.rules_from_plan(PLAN)
        rings, state = self.check(rules, "2026-12-01 11:00", {"RELIANCE": 1422.6})
        self.assertEqual(len(rings), 1)
        self.assertEqual(rings[0]["message"], "RELIANCE is Rs 1422.60: at or above your target Rs 1422.50 "
                                              "(plan target).")
        rings, state = self.check(rules, "2026-12-01 11:05", {"RELIANCE": 1425.0}, state)
        self.assertEqual(rings, [])
        rule = [{"id": "s", "symbol": "TCS", "type": "stop", "price": 3100, "rearm": True}]
        rings, state = self.check(rule, "2026-12-01 11:00", {"TCS": 3099})
        self.assertEqual(len(rings), 1)
        rings, state = self.check(rule, "2026-12-01 11:05", {"TCS": 3150}, state)
        rings, state = self.check(rule, "2026-12-01 11:10", {"TCS": 3090}, state)
        self.assertEqual(len(rings), 1)

    def test_pct_move(self):
        rule = [{"id": "m", "symbol": "RELIANCE", "type": "pct_move", "pct": 1, "direction": "up"}]
        rings, _ = self.check(rule, "2026-12-01 11:00", {"RELIANCE": 1416.7})
        self.assertEqual(rings[0]["message"], "RELIANCE moved +1.30% to Rs 1416.70 (from Rs 1398.50).")

    def test_pre_open_and_opening_bell_once_per_day(self):
        rules = [{"id": "pre", "type": "pre_open"}, {"id": "bell", "type": "opening_bell"}]
        rings, state = self.check(rules, "2026-12-01 08:55")
        self.assertEqual(rings, [])
        rings, state = self.check(rules, "2026-12-01 09:01", state=state)
        self.assertEqual([r["id"] for r in rings], ["pre"])
        self.assertIn("Orders are collected until 09:08", rings[0]["message"])
        rings, state = self.check(rules, "2026-12-01 09:16", state=state)
        self.assertEqual([r["id"] for r in rings], ["bell"])
        self.assertIn("the NSE is open (2026-12-01 09:16 IST)", rings[0]["message"])
        rings, state = self.check(rules, "2026-12-01 10:00", state=state)
        self.assertEqual(rings, [])
        rings, state = self.check(rules, "2026-12-02 09:20", state=state)
        self.assertEqual(sorted(r["id"] for r in rings), ["bell", "pre"])
        rings, state = self.check(rules, "2026-12-25 10:00", state={})
        self.assertEqual(rings, [])

    def test_flat_by_close_rings_at_1510(self):
        rules = alerts.rules_from_plan(PLAN)
        rings, state = self.check(rules, "2026-12-01 15:09", {"RELIANCE": 1415})
        self.assertEqual(rings, [])
        rings, state = self.check(rules, "2026-12-01 15:10", {"RELIANCE": 1415}, state)
        self.assertEqual(len(rings), 1)
        self.assertIn("Flat by close: it is 15:10 IST (set for 15:10), the market closes at 15:30.",
                      rings[0]["message"])
        self.assertIn("trader-broker flatten --symbol RELIANCE", rings[0]["message"])
        rings, state = self.check(rules, "2026-12-01 15:20", {"RELIANCE": 1415}, state)
        self.assertEqual(rings, [])

    def test_a_time_alert_moves_up_on_a_short_session(self):
        alerts.mkt.SHORT_SESSIONS["2026-12-01"] = (datetime.time(13, 0), "a test short session")
        try:
            st = status("2026-12-01 12:45")
            self.assertEqual((st["closes"], st["early_close"]), ("13:00", "a test short session"))
            rule = {"id": "f", "type": "time", "at": "15:10", "before_close": True}
            self.assertEqual(alerts.ring_time(rule, st), datetime.time(12, 40))
        finally:
            del alerts.mkt.SHORT_SESSIONS["2026-12-01"]

    def test_the_example_rules_are_valid(self):
        with open(os.path.join(ROOT, "trader-alerts", "alerts.example.json")) as fh:
            for r in json.load(fh)["rules"]:
                alerts.validate(r)

    def test_bad_rules(self):
        for bad in ({"id": "x", "type": "sometime"}, {"id": "x", "type": "stop", "symbol": "TCS"},
                    {"id": "x", "type": "time", "at": "25:00"}):
            with self.assertRaises(alerts.AlertError):
                alerts.validate(bad)


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.d)
        os.mkdir("trader")
        with open(os.path.join("trader", "plan.json"), "w") as fh:
            json.dump(PLAN, fh)
        os.mkdir("q")
        write_quotes("q", {"RELIANCE": (1416.7, 1398.5), "TCS": (3210.0, 3100.0)})

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.d)

    def test_the_plan_from_add_to_flat_by(self):
        code, text, _ = run(["add", "--from-plan", "--config", "none.json"])
        self.assertEqual(code, 0)
        self.assertIn("reliance-flat-by", text)
        code, text, _ = run(["check", "--offline", "q", "--now", "2026-12-01 10:53"])
        self.assertEqual(code, 1)
        self.assertIn("NSE OPEN (2026-12-01 10:53 IST, normal market).", text)
        self.assertIn("Nothing hit. 3 rule(s) watched today, RELIANCE Rs 1416.70.", text)
        code, text, _ = run(["check", "--offline", "q", "--now", "2026-12-01 15:10"])
        self.assertEqual(code, 0)
        self.assertIn("ALERT Flat by close: it is 15:10 IST", text)
        with open(os.path.join("trader", "prices.json")) as fh:
            self.assertEqual(json.load(fh)["prices"]["RELIANCE"], 1416.7)

    def test_add_pre_open_time_and_target(self):
        self.assertEqual(run(["add", "--pre-open"])[0], 0)
        self.assertEqual(run(["add", "--at", "15:10", "--label", "flat by close", "--before-close"])[0], 0)
        self.assertEqual(run(["add", "--symbol", "tcs", "--target", "3300"])[0], 0)
        code, _, err = run(["add", "--at", "3pm"])
        self.assertIn("India time like 15:10", err)
        with open(os.path.join("trader", "alerts.json")) as fh:
            ids = [r["id"] for r in json.load(fh)["rules"]]
        self.assertEqual(ids, ["pre-open", "time-1510", "tcs-target-3300"])

    def test_quote_holdings_and_write(self):
        with open(os.path.join("trader", "portfolio.json"), "w") as fh:
            json.dump({"positions": [{"ticker": "TCS.NS", "shares": 2}]}, fh)
        code, text, _ = run(["quote", "--holdings", "--offline", "q", "--write", "--now", "2026-12-01 10:53"])
        self.assertEqual(code, 0)
        self.assertIn("TCS        Rs 3210.00 (+3.55% vs prev close Rs 3100.00)", text)
        with open(os.path.join("trader", "prices.json")) as fh:
            self.assertEqual(sorted(json.load(fh)["prices"]), ["RELIANCE", "TCS"])


class SkillDoc(unittest.TestCase):
    def test_skill_md(self):
        with open(os.path.join(ROOT, "trader-alerts", "SKILL.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertTrue(text.startswith("---\nname: trader-alerts\n"))
        low = " ".join(text.lower().split())
        for must in ("nse", "ist", "09:15", "pre-open", "15:10", "delayed", "not financial advice", "mis"):
            self.assertIn(must, low)
        for never in ("new york", "nyse", "tsla", "stooq"):
            self.assertNotIn(never, low)
        self.assertNotRegex(text, r"\$\d", "dollar prices left in the doc")


if __name__ == "__main__":
    unittest.main()
