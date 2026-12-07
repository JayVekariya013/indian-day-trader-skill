"""feed.py tests: bringing a data connector's bars and quotes into the pack, and the tools using them.
The candle answers are SYNTHETIC, built in code in the shape of the Groww connector's 5-minute answer
(tests/nse_synth.py prices), not market data. No network is used: Yahoo is a fake that fails."""

import datetime
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

import nse_synth as syn
from _load import load, ROOT

feed = load("trader-alerts", "feed")
entry = load("trader-entry", "entry")
exit_ = load("trader-exit", "exit")
tm = load("trader-timemachine", "timemachine")
alerts = load("trader-alerts", "alerts")
mkt = load("trader-alerts", "market_in")

DT = datetime.datetime
DAY = syn.DAY            # Tue 2026-12-01
PRIOR = datetime.date(2026, 11, 30)


def candles(day, bars, start_slot=0):
    out = []
    for k, (o, h, l, c, v) in enumerate(bars):
        t = DT.combine(day, datetime.time(9, 15)) + datetime.timedelta(minutes=5 * (k + start_slot))
        out.append({"timestamp": t.strftime("%Y-%m-%dT%H:%M:%S"), "open": o, "high": h, "low": l, "close": c,
                    "volume": float(v)})
    return out


def answer(rows, stamp="2026-12-01 Tuesday 10:03:20 AM IST"):
    return json.dumps({"result_timestamp": stamp, "result": {"coverage": {}, "summary": {}, "candles": rows}})


PREV = candles(PRIOR, [(1398.0, 1399.0, 1397.0, 1398.5, 100000)] * 3)
TODAY = candles(DAY, syn.DAY_BARS)          # 9:15 ... 10:00; the 10:00 bar is still forming at 10:03


def run(mod, argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = mod.main(argv)
    return code, out.getvalue(), err.getvalue()


class InTempDir(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.d)
        self.saved = [(entry, "yahoo_get"), (exit_, "yahoo_get"), (tm, "fetch_chart"), (alerts, "_urlopen")]
        self.saved = [(m, n, getattr(m, n)) for m, n in self.saved]
        self.asked = []

        def no_yahoo(mod_error):
            def fail(*a, **k):
                self.asked.append(a[0] if a else None)
                raise mod_error("Yahoo is blocked here")
            return fail
        entry.yahoo_get = no_yahoo(entry.EntryError)
        exit_.yahoo_get = no_yahoo(exit_.PlanError)
        tm.fetch_chart = no_yahoo(tm.TMError)

    def tearDown(self):
        for m, n, f in self.saved:
            setattr(m, n, f)
        os.chdir(self.cwd)
        shutil.rmtree(self.d)

    def imp(self, rows=None, stamp="2026-12-01 Tuesday 10:03:20 AM IST", extra=()):
        with open("answer.json", "w") as fh:
            fh.write(answer(rows if rows is not None else PREV + TODAY, stamp))
        return run(feed, ["groww", "answer.json", "--symbol", "reliance", "--prev-close", "1398.50"] + list(extra))

    def prices(self):
        with open(os.path.join("trader", "prices.json")) as fh:
            return json.load(fh)


class Import(InTempDir):
    def test_times(self):
        self.assertEqual(feed.parse_ist("2026-12-07 Monday 12:25:10 PM IST"), DT(2026, 12, 7, 12, 25, 10))
        self.assertEqual(feed.parse_ist("2026-12-07 Monday 12:05:00 AM IST"), DT(2026, 12, 7, 0, 5))
        self.assertEqual(feed.parse_ist("2026-12-07T09:15:00"), DT(2026, 12, 7, 9, 15))
        with self.assertRaises(feed.FeedError):
            feed.parse_ist("soon")

    def test_only_finished_bars_are_kept_and_the_last_trade_is_the_price(self):
        code, text, err = self.imp()
        self.assertEqual(code, 0, err)
        self.assertIn("RELIANCE: 12 finished bars imported (1 left out", text)
        with open(os.path.join("trader", "data", "5m", "RELIANCE.json")) as fh:
            r = json.load(fh)["chart"]["result"][0]
        self.assertEqual((r["meta"]["symbol"], r["meta"]["dataSource"], r["meta"]["previousClose"]),
                         ("RELIANCE.NS", "groww", 1398.5))
        last = mkt.to_ist(DT(1970, 1, 1) + datetime.timedelta(seconds=r["timestamp"][-1]))
        self.assertEqual(last, DT(2026, 12, 1, 9, 55))                 # not the forming 10:00 bar
        p = self.prices()
        self.assertEqual((p["prices"]["RELIANCE"], p["detail"]["RELIANCE"]["source"],
                          p["detail"]["RELIANCE"]["time"]), (1416.9, "groww", "2026-12-01T04:33:20Z"))

    def test_a_second_import_merges(self):
        self.imp(PREV + TODAY[:4], "2026-12-01 Tuesday 9:35:05 AM IST")
        self.imp()
        code, text, _ = run(feed, ["status"])
        self.assertIn("RELIANCE        12 bars,   2 days, last 2026-12-01 09:55 IST", text)

    def test_the_wrong_stock_is_refused(self):
        code, _, err = self.imp(extra=["--prev-close", "3100"])
        self.assertEqual(code, 1)
        self.assertIn("is it the right stock?", err)
        self.imp()
        other = candles(DAY, [(o * 2, h * 2, l * 2, c * 2, v) for o, h, l, c, v in syn.DAY_BARS])
        code, _, err = self.imp(other)
        self.assertIn("overlapping bars differ by more than 2 %", err)

    def test_not_five_minute_candles(self):
        daily = [{"timestamp": "2026-11-%02dT00:00:00" % d, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}
                 for d in (26, 27, 30)]
        for rows in (daily, [TODAY[0], TODAY[2], TODAY[4]],
                     [dict(TODAY[0], timestamp="2026-12-01T09:16:00")]):
            code, _, err = self.imp(rows)
            self.assertIn("not 5-minute candles", err)
        code, _, err = self.imp([])
        self.assertIn("no candles", err)

    def test_a_quote(self):
        code, text, err = run(feed, ["quote", "RELIANCE", "1417.20", "--at", "2026-12-01 10:04:00",
                                     "--prev-close", "1398.50"])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.prices()["prices"]["RELIANCE"], 1417.2)
        code, text, _ = run(feed, ["quote", "RELIANCE", "1400", "--at", "2026-12-01 09:00:00"])
        self.assertIn("A newer RELIANCE price is already stored", text)
        now = mkt.parse_now("2026-12-01 10:08")
        self.assertEqual(feed.fresh_quote("RELIANCE", now)["price"], 1417.2)
        self.assertIsNone(feed.fresh_quote("RELIANCE", mkt.parse_now("2026-12-01 10:10")))      # over 5 minutes
        self.assertIsNone(feed.fresh_quote("TCS", now))


def closing_day(day, auction=None, last=156.5, low=151.5, high=157.5):
    """The end of a day: bars from 15:00, and optionally a closing-auction print stamped 15:35."""
    bars = [(152.0, 154.1, low, 153.7, 1000)] * 5 + [(154.8, high, 154.7, last, 1000)]
    rows = candles(day, bars, start_slot=69)                      # 15:00 ... 15:25
    if auction:
        rows += candles(day, [(auction, auction, auction, auction, 5000)], start_slot=76)    # 15:35
    return rows


class PreviousClose(InTempDir):
    STAMP = "2026-12-02 Wednesday 9:00:00 AM IST"

    def meta(self):
        with open(os.path.join("trader", "data", "5m", "RELIANCE.json")) as fh:
            return json.load(fh)["chart"]["result"][0]["meta"]

    def go(self, rows, *extra):
        with open("answer.json", "w") as fh:
            fh.write(answer(rows, self.STAMP))
        return run(feed, ["groww", "answer.json", "--symbol", "RELIANCE"] + list(extra))

    def test_the_auction_print_is_the_closing_price(self):
        code, text, err = self.go(closing_day(DAY, auction=154.32))
        self.assertEqual(code, 0, err)
        self.assertIn("previous close Rs 154.32", text)
        self.assertEqual(self.meta()["previousClose"], 154.32)
        self.assertEqual(self.prices()["prices"]["RELIANCE"], 154.32)          # the latest trade
        self.assertEqual(self.meta()["regularMarketPrice"], 156.5)             # the last ordinary bar

    def test_without_one_it_is_left_unknown(self):
        code, text, err = self.go(closing_day(DAY))
        self.assertEqual(code, 0, err)
        self.assertIn("previous close unknown", text)
        self.assertIsNone(self.meta()["previousClose"])
        self.assertIsNone(self.prices()["detail"]["RELIANCE"]["prev_close"])

    def test_the_quotes_close_is_checked_against_the_closing_half_hour(self):
        # an official close 1.4 % under the last bar (as a stock without F&O can have) is right
        code, _, err = self.go(closing_day(DAY), "--prev-close", "154.32")
        self.assertEqual(code, 0, err)
        # further from the last bar than 2 %, but inside the half hour's range: still the same stock
        code, _, err = self.go(closing_day(DAY), "--prev-close", "151.60")
        self.assertEqual(code, 0, err)
        code, _, err = self.go(closing_day(DAY), "--prev-close", "141.27")
        self.assertIn("ended 2026-12-01 between 151.50 and 157.50", err)

    def test_yesterdays_previous_close_is_not_carried_into_today(self):
        run(feed, ["quote", "RELIANCE", "150", "--at", "2026-12-01 10:00:00", "--prev-close", "149"])
        run(feed, ["quote", "RELIANCE", "151", "--at", "2026-12-01 11:00:00"])
        self.assertEqual(self.prices()["detail"]["RELIANCE"]["prev_close"], 149.0)
        run(feed, ["quote", "RELIANCE", "152", "--at", "2026-12-02 10:00:00"])
        self.assertIsNone(self.prices()["detail"]["RELIANCE"]["prev_close"])


class Freshness(InTempDir):
    def test_what_a_snapshot_must_reach(self):
        need = lambda t, day=DAY: mkt.to_ist(feed.need_live(day, mkt.parse_now(t)))   # noqa: E731
        self.assertEqual(need("2026-12-01 10:03:20"), DT(2026, 12, 1, 10, 0))
        self.assertEqual(need("2026-12-01 10:05:00"), DT(2026, 12, 1, 10, 5))
        self.assertEqual(need("2026-12-01 09:17"), DT(2026, 12, 1, 0, 0))
        self.assertEqual(need("2026-12-01 18:00"), DT(2026, 12, 1, 15, 30))
        self.assertEqual(need("2026-12-02 10:00"), DT(2026, 12, 1, 15, 30))        # a finished day
        self.assertIsNone(feed.need_live(datetime.date(2026, 12, 25), mkt.parse_now("2026-12-25 10:00")))

    def test_stored(self):
        self.assertEqual(feed.stored("RELIANCE"), (None, None))
        self.imp()
        text, why = feed.stored("RELIANCE", DAY, feed.need_live(DAY, mkt.parse_now("2026-12-01 10:04")))
        self.assertIsNone(why)
        self.assertIn('"dataSource": "groww"', text)
        text, why = feed.stored("RELIANCE", DAY, feed.need_live(DAY, mkt.parse_now("2026-12-01 10:06")))
        self.assertIsNone(text)
        self.assertIn("fetched at 2026-12-01 10:03 IST, before the 2026-12-01 10:05 IST", why)


class Tools(InTempDir):
    def test_entry_uses_the_stored_bars_and_says_where_they_came_from(self):
        self.imp()
        code, text, err = run(entry, ["check", "RELIANCE", "--now", "2026-12-01 10:04", "--write"])
        self.assertEqual(code, 0, err)
        self.assertIn("on 5-minute bars (Groww connector, fetched 10:03 IST)", text)
        self.assertNotIn("Yahoo", text)
        self.assertIn("TRIGGERED 9:45 AM at Rs 1412.80", text)
        with open(os.path.join("trader", "entry.json")) as fh:
            self.assertEqual(json.load(fh)["source"], "groww")
        self.assertEqual(self.asked, [])

    def test_a_stale_snapshot_is_not_used(self):
        self.imp(PREV + TODAY[:5], "2026-12-01 Tuesday 9:42:00 AM IST")     # the 9:40 bar was still forming
        code, text, err = run(entry, ["check", "RELIANCE", "--now", "2026-12-01 09:46"])
        self.assertEqual(code, 1)
        self.assertEqual(len(self.asked), 1)                                  # it asked Yahoo instead
        self.assertIn("fetched at 2026-12-01 09:42 IST", err)
        self.assertIn("Yahoo is blocked here", err)
        self.assertNotIn("TRIGGERED", text)

    def test_exit_atr_stop_from_stored_bars(self):
        self.imp()
        code, text, err = run(exit_, ["plan", "--symbol", "RELIANCE", "--entry", "1412.80", "--setup", "level",
                                      "--stop", "atr:1.5", "--date", "2026-12-01", "--entry-bar", "5",
                                      "--now", "2026-12-01 10:04", "--config", "none", "--json"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(text)["atr_bars"], 6)
        self.assertEqual(self.asked, [])

    def test_time_machine_from_stored_bars(self):
        doc = json.loads(syn.sixty_days(mkt.HOLIDAYS))["chart"]["result"][0]
        q = doc["indicators"]["quote"][0]
        rows = [{"timestamp": mkt.to_ist(DT(1970, 1, 1) + datetime.timedelta(seconds=t)).strftime("%Y-%m-%dT%H:%M:%S"),
                 "open": q["open"][i], "high": q["high"][i], "low": q["low"][i], "close": q["close"][i],
                 "volume": q["volume"][i]} for i, t in enumerate(doc["timestamp"])]
        with open("answer.json", "w") as fh:
            fh.write(answer(rows, "2026-12-01 Tuesday 10:06:00 AM IST"))
        code, _, err = run(feed, ["groww", "answer.json", "--symbol", "RELIANCE"])
        self.assertEqual(code, 0, err)
        code, text, err = run(tm, ["run", "--symbol", "RELIANCE", "--date", "2026-12-01", "--entry", "1412.80",
                                   "--stop", "1403.10", "--target", "1422.50", "--entry-time", "9:45 AM",
                                   "--replays", "300", "--now", "2026-12-01 10:06"])
        self.assertEqual(code, 0, err)
        self.assertIn("Bars from the Groww connector, fetched 10:06 IST.", text)
        self.assertIn("58 full sessions", text)
        self.assertEqual(self.asked, [])

    def test_time_machine_with_too_little_history_says_what_to_import(self):
        self.imp()
        code, _, err = run(tm, ["run", "--symbol", "RELIANCE", "--date", "2026-12-01", "--entry", "1412.80",
                                "--stop", "1403.10", "--target", "1422.50", "--entry-time", "9:45 AM",
                                "--until", "10:00", "--replays", "10", "--now", "2026-12-01 10:04"])
        self.assertEqual(code, 1)
        self.assertIn("import about 90 days of 5-minute candles", err)

    def test_alerts_use_a_fresh_connector_quote(self):
        def no_net(*a, **k):
            raise AssertionError("Yahoo must not be asked")
        alerts._urlopen = no_net
        run(feed, ["quote", "RELIANCE", "1423.00", "--at", "2026-12-01 11:00:00", "--prev-close", "1398.50"])
        run(alerts, ["add", "--symbol", "RELIANCE", "--target", "1422.50"])
        code, text, err = run(alerts, ["check", "--now", "2026-12-01 11:01"])
        self.assertEqual(code, 0, err)
        self.assertIn("ALERT RELIANCE is Rs 1423.00: at or above your target", text)
        self.assertEqual(self.prices()["detail"]["RELIANCE"]["time"], "2026-12-01T05:30:00Z")   # its own time kept


class Docs(unittest.TestCase):
    def test_the_skills_say_how_to_use_the_connector(self):
        for s in ("trader-entry", "trader-exit", "trader-timemachine", "trader-alerts", "trader-broker"):
            with open(os.path.join(ROOT, s, "SKILL.md"), encoding="utf-8") as fh:
                low = " ".join(fh.read().lower().split())
            self.assertIn("feed.py", low, s)
            self.assertIn("groww", low, s)
            self.assertIn("never use a connector to place", low, s)


if __name__ == "__main__":
    unittest.main()
