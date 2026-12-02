"""trader-entry tests on the NSE clock. The bars are SYNTHETIC (tests/nse_synth.py), not
market data: RELIANCE on Tue 2026-12-01, a 15-minute range of 1396.30 to 1410.00 and a
first close above it at 9:45 AM (the 9:40 bar, 1412.80)."""

import copy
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

entry = load("trader-entry", "entry")
DT = datetime.datetime


def ist(text):
    return entry.parse_now(text)


def chart(d=None, sym="RELIANCE"):
    return entry.parse_chart(json.dumps(d if d is not None else syn.day_chart()), sym)


def at(text, d=None, **kw):
    return entry.evaluate(chart(d), ist(text), **kw)


def flat(upto=datetime.time(15, 30)):
    return syn.day_chart(bars=syn.flat_day(upto=upto), live_tick=None)


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = entry.main(argv)
    return code, out.getvalue(), err.getvalue()


class TheDay(unittest.TestCase):
    def test_triggers_at_945_on_the_940_bar(self):
        r = at("2026-12-01 09:45")
        self.assertEqual(r["status"], "triggered")
        self.assertEqual(r["symbol"], "RELIANCE")
        self.assertEqual(r["opening_range"]["high"], 1410.00)
        self.assertEqual(r["opening_range"]["low"], 1396.30)
        self.assertEqual(r["opening_range"]["avg_volume"], 666667)
        t = r["trigger"]
        self.assertEqual((t["time"], t["close_time"], t["bar_start"], t["bar_index"], t["price"]),
                         ("9:45 AM", "09:45", "09:40", 5, 1412.80))
        self.assertEqual(t["pct_over"], 0.2)
        self.assertEqual((r["opens"], r["closes"], r["no_entries_before"], r["no_entries_after"]),
                         ("09:15", "15:30", "09:30", "14:45"))
        text = "\n".join(entry.describe(r))
        self.assertIn("RELIANCE  Tue 2026-12-01 09:45 IST", text)
        self.assertIn("Opening range 9:15-9:30: high Rs 1410.00, low Rs 1396.30 (3 of 3 bars)", text)
        self.assertIn("TRIGGERED 9:45 AM at Rs 1412.80: the 9:40 bar (bar 5) closed above the range high", text)
        self.assertIn("Nothing was placed.", text)

    def test_a_wick_above_is_not_a_trigger_and_the_940_bar_is_forming_at_943(self):
        r = at("2026-12-01 09:43")
        self.assertEqual(r["status"], "waiting")
        self.assertEqual(r["bars_closed"], 5)
        self.assertEqual(r["forming"], {"bar_start": "09:40", "closes": "9:45 AM", "price": 1412.8})
        self.assertIn("last close Rs 1409.90 (9:35 bar), Rs 0.10 under the range high Rs 1410.00", r["reason"])
        self.assertIn("still forming", "\n".join(entry.describe(r)))

    def test_before_the_open_and_while_the_range_forms(self):
        r = at("2026-12-01 09:05")
        self.assertEqual(r["phase"], "pre-open")
        self.assertEqual(r["reason"], "the NSE opens at 9:15 and the 15-minute range is set at 9:30")
        r = at("2026-12-01 09:22")
        self.assertEqual(r["phase"], "forming")
        self.assertEqual(r["reason"], "1 of 3 range bars closed; the range is set at 9:30")

    def test_the_live_tick_and_the_in_progress_bar_are_dropped(self):
        r = at("2026-12-01 10:03:20")
        self.assertEqual(r["bars_closed"], 9)                 # 9:15 ... 9:55
        self.assertEqual(r["forming"]["bar_start"], "10:00")
        self.assertEqual(r["status"], "triggered")
        self.assertEqual(r["minutes_since"], 18)
        self.assertIn("That was 18 minutes ago", "\n".join(entry.describe(r)))


class Rules(unittest.TestCase):
    def test_volume_confirmation_moves_the_trigger(self):
        r = at("2026-12-01 10:00", min_volume_x=1.0)
        self.assertEqual(r["trigger"]["time"], "9:55 AM")
        self.assertEqual(r["trigger"]["price"], 1418.2)
        self.assertEqual(r["trigger"]["volume_x"], 1.35)

    def test_level_setup(self):
        r = at("2026-12-01 10:00", setup="level", level=1415.0)
        self.assertEqual(r["status"], "triggered")
        self.assertEqual(r["trigger"]["time"], "9:55 AM")
        self.assertEqual(r["level"], 1415.0)

    def test_no_breakout_waits_then_expires_at_the_1445_cutoff(self):
        self.assertEqual(at("2026-12-01 14:40", flat())["status"], "waiting")
        r = at("2026-12-01 14:50", flat())
        self.assertEqual(r["status"], "expired")
        self.assertEqual(r["phase"], "after-cutoff")
        self.assertIn("by 14:45, the last time for a new entry", r["reason"])

    def test_config_entry_window(self):
        cfg = {"no_entries_before": "09:50", "no_entries_after": "14:45"}
        r = at("2026-12-01 10:00", cfg=cfg)
        self.assertEqual(r["trigger"]["time"], "9:50 AM")
        cfg = {"no_entries_before": "09:30", "no_entries_after": "09:40"}
        self.assertEqual(at("2026-12-01 09:50", cfg=cfg)["status"], "expired")

    def test_bad_inputs(self):
        with self.assertRaises(entry.EntryError):
            at("2026-12-01 10:00", setup="level")
        with self.assertRaises(entry.EntryError):
            at("2026-12-01 10:00", or_minutes=7)
        with self.assertRaises(entry.EntryError):
            entry.parse_hhmm("25:00", "x")

    def test_or_minutes_30(self):
        r = at("2026-12-01 10:03", or_minutes=30)
        self.assertEqual(r["opening_range"]["high"], 1413.4)        # 9:15 ... 9:40 bars
        self.assertEqual(r["trigger"]["time"], "9:50 AM")           # the 9:45 bar, 1414.60


class Calendar(unittest.TestCase):
    def test_no_daylight_saving_in_india(self):
        june = datetime.date(2026, 6, 15)
        r = entry.evaluate(chart(syn.day_chart(day=june)), ist("2026-06-15 09:45"))
        self.assertEqual(r["trigger"]["time"], "9:45 AM")
        self.assertEqual(entry.to_local(entry.utc_of(syn.slot_ts(june, 0))).time(), datetime.time(9, 15))

    def test_holiday_weekend_and_next_open(self):
        r = at("2026-12-25 10:00")
        self.assertEqual((r["status"], r["phase"]), ("no-data", "closed"))
        self.assertEqual(r["reason"], "the NSE is closed today (NSE holiday: Christmas)")
        self.assertEqual(r["next_open"], "2026-12-28 09:15")
        self.assertIn("Next open: 2026-12-28 09:15 IST.", "\n".join(entry.describe(r)))
        r = at("2026-12-05 10:00")
        self.assertIn("weekend", r["reason"])
        self.assertEqual(r["next_open"], "2026-12-07 09:15")

    def test_a_year_without_a_holiday_list_says_so(self):
        day = datetime.date(2027, 1, 4)
        r = entry.evaluate(chart(syn.day_chart(day=day)), ist("2027-01-04 09:50"))
        self.assertFalse(r["calendar_known"])
        self.assertEqual(r["status"], "triggered")
        self.assertIn("check nseindia.com", "\n".join(entry.describe(r)))

    def test_empty_data(self):
        d = syn.day_chart()
        r0 = d["chart"]["result"][0]
        r0["timestamp"], r0["indicators"]["quote"][0] = [], {"open": [], "high": [], "low": [], "close": [],
                                                              "volume": []}
        r = at("2026-12-01 10:00", d)
        self.assertEqual(r["status"], "no-data")


class Symbols(unittest.TestCase):
    def test_nse_symbols_and_yahoo_paths(self):
        self.assertEqual(chart()["symbol"], "RELIANCE")
        self.assertEqual(chart()["yahoo_symbol"], "RELIANCE.NS")
        self.assertIn("/chart/M%26M.NS?range=1d", entry.chart_path("M&M", "1d", "5m"))
        self.assertIn("/chart/BAJAJ-AUTO.NS?", entry.chart_path("bajaj-auto", "1d", "5m"))


class Network(unittest.TestCase):
    """Yahoo is never called: _open_url and _sleep are swapped for fakes."""

    def setUp(self):
        self.calls, self.sleeps = [], []
        self._open, self._sleep = entry._open_url, entry._sleep
        entry._sleep = lambda s: self.sleeps.append(s)
        self.body = json.dumps(syn.day_chart())

    def tearDown(self):
        entry._open_url, entry._sleep = self._open, self._sleep

    def answers(self, *codes):
        seq = list(codes)

        def fake(url, timeout=20):
            self.calls.append(url)
            code = seq.pop(0)
            if code == 200:
                return self.body
            raise urllib.error.HTTPError(url, code, "x", {}, io.BytesIO(b'{"chart":{"result":null,'
                                                                           b'"error":{"description":"No data found"}}}'))
        entry._open_url = fake

    def test_url_and_429_retry_once_after_a_pause(self):
        self.answers(429, 200)
        c = entry.get_chart("RELIANCE", "5m", syn.DAY, today=syn.DAY)
        self.assertEqual(len(c["bars"]), 11)
        self.assertEqual(self.calls, ["https://query2.finance.yahoo.com/v8/finance/chart/RELIANCE.NS"
                                      "?range=1d&interval=5m"] * 2)
        self.assertEqual(self.sleeps, [entry.BACKOFF])

    def test_429_twice_falls_back_to_query1_and_5xx_does_not_wait(self):
        self.answers(429, 429, 200)
        entry.get_chart("RELIANCE", "5m", syn.DAY, today=syn.DAY)
        self.assertEqual([u.split("/")[2] for u in self.calls],
                         ["query2.finance.yahoo.com", "query2.finance.yahoo.com", "query1.finance.yahoo.com"])
        self.calls, self.sleeps = [], []
        self.answers(503, 200)
        entry.get_chart("RELIANCE", "5m", syn.DAY, today=syn.DAY)
        self.assertEqual(self.sleeps, [])

    def test_unknown_ticker_404(self):
        self.answers(404)
        with self.assertRaises(entry.EntryError) as cm:
            entry.get_chart("ZZZZ", "5m", syn.DAY, today=syn.DAY)
        self.assertIn("No data found", str(cm.exception))

    def test_still_busy_is_one_plain_error(self):
        self.answers(429, 429, 429, 429)
        code, out, err = run(["check", "RELIANCE", "--now", "2026-12-01 09:45"])
        self.assertEqual(code, 1)
        self.assertIn("HTTP 429", err)
        self.assertNotIn("Traceback", err)


def live_provider(d, lag_until=None, calls=None):
    """Bars the way Yahoo serves them at `now`: closed bars final, the in-progress bar
    spiking to 1411.00 (above the 1410.00 high, then it closes under), plus a live tick."""
    base = chart(d)

    def provider(now):
        if calls is not None:
            calls.append(now)
        nts = entry.ts_of(now)
        data_ts = nts - 30 if (lag_until is not None and now < lag_until) else nts
        bars = []
        for b in base["bars"]:
            if b["t"] % 300 or b["t"] > data_ts:
                continue
            b = dict(b)
            if b["t"] + 300 > data_ts:
                b["c"], b["h"] = 1411.00, max(b["h"], 1411.00)
            bars.append(b)
        if data_ts % 300:
            bars.append({"t": data_ts, "o": 1411.0, "h": 1411.0, "l": 1411.0, "c": 1411.0, "v": 0})
        return {"symbol": "RELIANCE", "meta": {}, "bars": bars, "prev_close": 1398.5, "data_time": data_ts}
    return provider


class Watch(unittest.TestCase):
    OPTS = {"setup": "orb", "or_minutes": 15, "interval": "5m", "level": None, "min_volume_x": None, "cfg": None}

    def loop(self, provider, start, **kw):
        clock = entry.SimClock(ist(start))
        lines, fired = [], []
        code, res = entry.watch_loop(provider, clock.now, clock.sleep, lines.append, dict(self.OPTS),
                                     on_trigger=lambda r, now: fired.append((r, now)), **kw)
        return code, res, lines, fired, clock

    def test_fires_on_the_first_closed_bar_not_the_spike_in_progress(self):
        calls = []
        code, res, lines, fired, clock = self.loop(live_provider(syn.day_chart(), calls=calls),
                                                   "2026-12-01 09:37", every=60)
        self.assertEqual(code, 0)
        self.assertEqual(fired[0][0]["trigger"]["time"], "9:45 AM")
        self.assertEqual([entry.to_local(c).strftime("%H:%M:%S") for c in calls],
                         ["09:37:00", "09:40:02", "09:45:02"])
        text = "\n".join(lines)
        self.assertIn(" 9:35 bar  closed Rs 1409.90  Rs 0.10 under Rs 1410.00", text)
        self.assertIn(" 9:40 bar  closed Rs 1412.80  TRIGGERED", text)
        self.assertEqual(text.count("TRIGGERED"), 1)

    def test_waits_for_yahoo_to_catch_up(self):
        calls = []
        code, res, lines, fired, clock = self.loop(
            live_provider(syn.day_chart(), lag_until=ist("2026-12-01 09:45:30"), calls=calls),
            "2026-12-01 09:42", every=30)
        self.assertEqual(code, 0)
        self.assertEqual([entry.to_local(c).strftime("%H:%M:%S") for c in calls],
                         ["09:42:00", "09:45:02", "09:45:32"])

    def test_from_before_the_open_prints_the_range_bar_by_bar(self):
        code, res, lines, fired, clock = self.loop(live_provider(syn.day_chart()), "2026-12-01 09:00", every=30)
        self.assertEqual(code, 0)
        self.assertIn("IST  not open yet: watching from the first bar's close at 9:20", lines[0])
        text = "\n".join(lines)
        self.assertIn(" 9:25 bar  closed Rs 1403.00  opening range set: high Rs 1410.00, low Rs 1396.30", text)
        self.assertEqual(sum(1 for x in lines if " bar  closed " in x), 6)     # 9:15 ... 9:40

    def test_expires_at_the_cutoff_and_until(self):
        code, res, lines, fired, clock = self.loop(live_provider(flat()), "2026-12-01 14:00", every=300)
        self.assertEqual((code, res["status"], fired), (1, "expired", []))
        self.assertEqual(entry.to_local(clock.now()).strftime("%H:%M"), "14:45")
        code, res, lines, fired, clock = self.loop(live_provider(flat()), "2026-12-01 10:30", every=300,
                                                   until=DT(2026, 12, 1, 11, 0))
        self.assertEqual(code, 1)
        self.assertIn("--until 11:00", lines[-1])

    def test_closed_day_and_repeated_errors(self):
        code, _, lines, _, _ = self.loop(live_provider(syn.day_chart()), "2026-12-25 10:00")
        self.assertEqual(code, 1)
        self.assertIn("NSE holiday: Christmas", lines[0])

        def broken(now):
            raise entry.EntryError("Yahoo did not answer")
        code, _, lines, _, _ = self.loop(broken, "2026-12-01 10:00", every=30)
        self.assertEqual(code, 1)
        self.assertIn("Stopping after 5 failed reads", lines[-1])


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.d)
        self.file = os.path.join(self.d, "RELIANCE.json")
        with open(self.file, "w") as fh:
            json.dump(syn.day_chart(), fh)

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.d)

    def test_check_write_is_the_contract_shape(self):
        code, text, _ = run(["check", "RELIANCE", "--offline", self.file, "--now", "2026-12-01 09:45", "--write"])
        self.assertEqual(code, 0)
        self.assertIn("TRIGGERED 9:45 AM at Rs 1412.80", text)
        self.assertIn("/trader-exit", text)
        with open(os.path.join("trader", "entry.json")) as fh:
            e = json.load(fh)
        want = {"created_by": "trader-entry", "symbol": "RELIANCE", "setup": "orb", "side": "buy",
                "date": "2026-12-01", "status": "triggered", "time": "9:45 AM", "bar_start": "09:40",
                "bar_index": 5, "price": 1412.8, "level": 1410.0, "interval": "5m",
                "opening_range": {"high": 1410.0, "low": 1396.3, "minutes": 15},
                "source": "yahoo", "checked_at": "2026-12-01T04:15:00Z"}
        for k, v in want.items():
            self.assertEqual(e[k], v, k)

    def test_waiting_json_offline_gz_folder_and_mismatch(self):
        code, text, _ = run(["check", "RELIANCE", "--offline", self.file, "--now", "2026-12-01 09:43", "--json"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(text)["status"], "waiting")
        os.mkdir("charts")
        with open(self.file, "rb") as src, gzip.open(os.path.join("charts", "RELIANCE.json.gz"), "wb") as dst:
            dst.write(src.read())
        code, _, _ = run(["check", "reliance.ns", "--offline", "charts", "--now", "2026-12-01 09:45"])
        self.assertEqual(code, 0)
        code, _, err = run(["check", "TCS", "--offline", self.file])
        self.assertEqual(code, 1)
        self.assertIn("holds RELIANCE.NS, not TCS.NS", err)

    def test_longs_only_and_flag_errors(self):
        code, _, err = run(["check", "RELIANCE", "--offline", self.file, "--side", "short"])
        self.assertIn("v2 plans longs only", err)
        code, _, err = run(["check", "RELIANCE", "--offline", self.file, "--setup", "level"])
        self.assertIn("needs --level", err)

    def test_config_is_read(self):
        os.mkdir("trader")
        with open(os.path.join("trader", "config.json"), "w") as fh:
            json.dump({"no_entries_after": "09:40"}, fh)
        code, text, _ = run(["check", "RELIANCE", "--offline", self.file, "--now", "2026-12-01 09:50"])
        self.assertEqual(code, 1)
        self.assertIn("EXPIRED", text)

    def test_watch_replays_the_file_and_writes_the_entry(self):
        code, text, _ = run(["watch", "RELIANCE", "--offline", self.file, "--now", "2026-12-01 09:20"])
        self.assertEqual(code, 0)
        self.assertIn(" 9:40 bar  closed Rs 1412.80  TRIGGERED", text)
        with open(os.path.join("trader", "entry.json")) as fh:
            self.assertEqual(json.load(fh)["bar_index"], 5)

    def test_watchlist(self):
        os.mkdir("charts")
        shutil.copy(self.file, os.path.join("charts", "RELIANCE.json"))
        os.mkdir("trader")
        with open(os.path.join("trader", "watchlist.json"), "w") as fh:
            json.dump({"hits": [{"symbol": "RELIANCE"}, {"symbol": "ZZZZ"}]}, fh)
        code, text, _ = run(["watchlist", "--offline", "charts", "--now", "2026-12-01 09:45"])
        self.assertEqual(code, 0)
        rows = text.splitlines()
        self.assertTrue(rows[1].startswith("RELIANCE    triggered  9:45 AM   Rs 1412.80"), rows[1])
        self.assertIn("ZZZZ        error: no offline file", rows[2])
        self.assertIn("1 of 2 triggered", text)


class SkillDoc(unittest.TestCase):
    def test_skill_md(self):
        with open(os.path.join(ROOT, "trader-entry", "SKILL.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertTrue(text.startswith("---\nname: trader-entry\n"))
        low = " ".join(text.lower().split())
        for must in ("nse", "ist", "9:15", "bar by bar", "can lag", "/trader-exit", "longs only",
                     "nothing was placed", "not financial advice"):
            self.assertIn(must, low)
        for never in ("new york", "nyse", "tsla"):
            self.assertNotIn(never, low)
        self.assertNotRegex(text, r"\$\d", "dollar prices left in the doc")


if __name__ == "__main__":
    unittest.main()
