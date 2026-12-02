"""trader-scanner tests on the NSE. Everything here is SYNTHETIC test data built in code (not
market data): a small NSE equity list and band file, UDiFF-format bhavcopy files, and Yahoo-shaped
5-minute charts on the 9:15 IST grid (tests/nse_synth.py)."""

import datetime
import io
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout, redirect_stderr

import nse_synth as syn
from _load import load, ROOT

scan = load("trader-scanner", "scan")
DT = datetime.datetime
D = datetime.date

EQUITY = """SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, PAID UP VALUE, MARKET LOT, ISIN NUMBER, FACE VALUE
BAJAJ-AUTO,Bajaj Auto Limited,EQ,26-MAY-2008,10,1,INE917I01010,10
BREAKO,Breakout Test Limited,EQ,01-JAN-2010,10,1,INE000000001,10
CIRC,Circuit Test Limited,EQ,01-JAN-2010,10,1,INE000000002,10
GSMCO,Surveillance Test Limited,EQ,01-JAN-2010,10,1,INE000000003,10
JUNKBE,Trade To Trade Limited,BE,01-JAN-2010,10,1,INE000000004,10
JUNKBZ,Trade To Trade Z Limited,BZ,01-JAN-2010,10,1,INE000000005,10
M&M,Mahindra & Mahindra Limited,EQ,03-JAN-1996,5,1,INE101A01026,5
RELIANCE,Reliance  Industries Limited,EQ,29-NOV-1995,10,1,INE002A01018,10
"""
BANDS = """Symbol,Series,Security Name,Band,Remarks
BAJAJ-AUTO,EQ,BAJAJ AUTO LIMITED,No Band,"-"
BREAKO,EQ,BREAKOUT TEST LIMITED,20,"-"
CIRC,EQ,CIRCUIT TEST LIMITED,5,"-"
GSMCO,EQ,SURVEILLANCE TEST LIMITED,5,"GSM STAGE - I"
JUNKBE,BE,TRADE TO TRADE LIMITED,5,"-"
M&M,EQ,MAHINDRA & MAHINDRA LIMITED,No Band,"-"
RELIANCE,EQ,RELIANCE INDUSTRIES LIMITED,No Band,"-"
"""
BHAV_HEADER = ("TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,XpryDt,FininstrmActlXpryDt,"
               "StrkPric,OptnTp,FinInstrmNm,OpnPric,HghPric,LwPric,ClsPric,LastPric,PrvsClsgPric,UndrlygPric,"
               "SttlmPric,OpnIntrst,ChngInOpnIntrst,TtlTradgVol,TtlTrfVal,TtlNbOfTxsExctd,SsnId,NewBrdLotQty,"
               "Rmks,Rsvd1,Rsvd2,Rsvd3,Rsvd4")


def bhav_csv(day, rows):
    """rows: [(symbol, series, close, prev_close, volume)] -> a UDiFF bhavcopy CSV."""
    out = [BHAV_HEADER]
    for sym, series, c, prev, vol in rows:
        out.append("%s,%s,CM,NSE,STK,1,INE000000000,%s,%s,,,,,%s,%.2f,%.2f,%.2f,%.2f,%.2f,%.2f,,%.2f,,,%d,%.2f,10,F1,1,,,,,"
                   % (day.isoformat(), day.isoformat(), sym, series, sym, prev, max(c, prev), min(c, prev), c, c,
                      prev, c, vol, c * vol))
    return "\n".join(out) + "\n"


def bhav_zip(day, rows):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("BhavCopy_NSE_CM_0_0_0_%s_F_0000.csv" % day.strftime("%Y%m%d"), bhav_csv(day, rows))
    return buf.getvalue()


def closes_for(n):
    """Synthetic closing paths, n days each, chosen so each one trips (or misses) a rule."""
    flat = [500.0 + (1 if i % 2 else -1) for i in range(n)]
    breako = [200.0 + (i % 3) for i in range(n - 1)] + [215.0]            # far above its 20-day high
    over = [800.0 - 6 * i for i in range(n)]                              # falls every day: RSI near 0
    circ = [100.0 + (i % 2) for i in range(n - 1)]
    circ.append(round(circ[-1] * 1.05, 2))                                # +5 %, a 5 % band stock: upper circuit
    return {"RELIANCE": flat, "BREAKO": breako, "M&M": over, "CIRC": circ, "BAJAJ-AUTO": flat}


VOLUME = {"RELIANCE": 5000000, "BREAKO": 2000000, "M&M": 3000000, "CIRC": 2000000, "BAJAJ-AUTO": 1000}


def bhav_files(folder, last=D(2026, 12, 1), n=35):
    days = scan.bhav_days(last, n)
    paths = closes_for(n)
    for k, d in enumerate(days):
        rows = []
        for sym, c in paths.items():
            rows.append((sym, "EQ", c[k], c[k - 1] if k else c[k], VOLUME[sym]))
        rows.append(("SOMEBOND", "GB", 100.0, 100.0, 10))
        with open(os.path.join(folder, scan.bhav_name(d)), "wb") as fh:
            fh.write(bhav_zip(d, rows))
    return days


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = scan.main(argv)
    return code, out.getvalue(), err.getvalue()


def ist_series(day, closes, highs=None, lows=None, vol=100000, prev=None):
    """A v8-like series of 5-minute bars from 9:15 IST on `day`."""
    t = [syn.slot_ts(day, k) for k in range(len(closes))]
    return {"t": t, "c": list(closes), "o": None,
            "h": list(highs or [c + 0.5 for c in closes]), "l": list(lows or [c - 0.5 for c in closes]),
            "v": [vol] * len(closes), "meta": {"chartPreviousClose": prev} if prev else {}}


class Universe(unittest.TestCase):
    def test_the_kept_list_and_why_the_rest_went(self):
        kept, counts = scan.build_universe(EQUITY, BANDS)
        self.assertEqual([k[0] for k in kept], ["BAJAJ-AUTO", "BREAKO", "CIRC", "M&M", "RELIANCE"])
        self.assertEqual(dict((k[0], k[2]) for k in kept),
                         {"BAJAJ-AUTO": "No Band", "BREAKO": "20", "CIRC": "5", "M&M": "No Band",
                          "RELIANCE": "No Band"})
        self.assertEqual(kept[-1][1], "Reliance Industries Limited")
        self.assertEqual(counts["trade-to-trade (BE/BZ, no intraday)"], 2)
        self.assertEqual(counts["under GSM surveillance"], 1)
        kept, _ = scan.build_universe(EQUITY, BANDS, keep_gsm=True)
        self.assertIn("GSMCO", [k[0] for k in kept])
        kept, _ = scan.build_universe(EQUITY)                 # no band file: no bands, no GSM check
        self.assertEqual(len(kept), 6)
        self.assertEqual(kept[0][2], "")

    def test_not_an_equity_list(self):
        with self.assertRaises(scan.ScanError):
            scan.build_universe("Symbol|Security Name\nAAPL|Apple\n")

    def test_bands_and_circuits(self):
        b = scan.parse_bands(BANDS)
        self.assertEqual(b["CIRC"], {"band": 5.0, "gsm": ""})
        self.assertEqual(b["M&M"]["band"], None)
        self.assertNotIn("JUNKBE", b)
        self.assertIn("at the upper circuit", scan.circuit_flag(105.0, 100.0, 5.0))
        self.assertIn("near the upper circuit", scan.circuit_flag(104.2, 100.0, 5.0))
        self.assertIn("at the lower circuit", scan.circuit_flag(80.0, 100.0, 20.0))
        self.assertIsNone(scan.circuit_flag(102.0, 100.0, 5.0))
        self.assertIsNone(scan.circuit_flag(150.0, 100.0, None))      # F&O stock: no fixed band


class Symbols(unittest.TestCase):
    def test_yahoo_paths_and_spark_mapping(self):
        self.assertIn("symbols=RELIANCE.NS,M%26M.NS,BAJAJ-AUTO.NS&", scan.spark_path(["RELIANCE", "M&M", "BAJAJ-AUTO"],
                                                                                 "1d", "5m"))
        self.assertIn("/chart/M%26M.NS?", scan.chart_path("M&M", "1d", "5m"))
        doc = {"spark": {"result": [{"symbol": "M&M.NS", "response": [syn.day_chart("M&M.NS")["chart"]["result"][0]]}],
                         "error": None}}
        self.assertEqual(list(scan.parse_spark(doc)), ["M&M"])


class Bhavcopy(unittest.TestCase):
    def test_parse_zip_and_csv_keep_eq_only(self):
        rows = [("RELIANCE", "EQ", 1412.8, 1398.5, 100), ("SGBJUN28", "GB", 12500.0, 12500.0, 3)]
        day, out = scan.parse_bhavcopy(bhav_zip(D(2026, 12, 1), rows))
        self.assertEqual((day, list(out)), (D(2026, 12, 1), ["RELIANCE"]))
        self.assertEqual((out["RELIANCE"]["c"], out["RELIANCE"]["prev"], out["RELIANCE"]["turnover"]),
                         (1412.8, 1398.5, 141280.0))
        day, out = scan.parse_bhavcopy(bhav_csv(D(2026, 12, 1), rows))
        self.assertEqual(list(out), ["RELIANCE"])
        with self.assertRaises(scan.ScanError):
            scan.parse_bhavcopy("SYMBOL,SERIES\nRELIANCE,EQ\n")

    def test_trading_days_skip_weekends_and_nse_holidays(self):
        days = scan.bhav_days(D(2026, 11, 12), 4)
        self.assertEqual(days, [D(2026, 11, 6), D(2026, 11, 9), D(2026, 11, 11), D(2026, 11, 12)])   # 10th: Diwali

    def test_download_cache_and_missing_days(self):
        d = tempfile.mkdtemp()
        saved = scan.nse_get
        calls = []

        def fake(url, timeout=30):
            calls.append(url)
            if "20261127" in url:
                return None                     # NSE has no file for that day
            day = DT.strptime(url.split("_")[-3], "%Y%m%d").date()
            return bhav_zip(day, [("RELIANCE", "EQ", 1400.0, 1399.0, 10)])
        try:
            scan.nse_get = fake
            now = scan.parse_now("2026-12-01 18:00")          # after the close: today's file counts
            data, read, missing = scan.load_bhavcopies(now, cache=d, days=5, pause=0)
            self.assertEqual(read[-1], D(2026, 12, 1))
            self.assertEqual(missing, [D(2026, 11, 27)])
            self.assertEqual(len(data["RELIANCE"]["c"]), 4)
            self.assertTrue(calls[0].startswith("https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_"))
            calls[:] = []
            scan.load_bhavcopies(now, cache=d, days=5, pause=0)
            self.assertEqual(len(calls), 1)                   # only the missing day is asked for again
            now = scan.parse_now("2026-12-01 11:00")          # during the session: up to yesterday
            _, read, _ = scan.load_bhavcopies(now, cache=d, days=3, pause=0)
            self.assertEqual(read[-1], D(2026, 11, 30))
        finally:
            scan.nse_get = saved
            shutil.rmtree(d)


class Daily(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()
        bhav_files(cls.d)
        cls.data, _, _ = scan.load_bhavcopies(None, offline=cls.d)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d)

    def scan(self, **kw):
        now = scan.parse_now(kw.pop("now", "2026-12-02 08:30"))
        return scan.scan_daily(self.data, sorted(self.data), now, kw.pop("min_price", 20),
                               kw.pop("min_turnover", 10 * scan.CRORE), kw.pop("bands", None))

    def test_setups_turnover_order_and_the_illiquid(self):
        hits, counts, last = self.scan(bands={"CIRC": 5.0, "BREAKO": 20.0})
        self.assertEqual(last, D(2026, 12, 1))
        got = {h["symbol"]: h for h in hits}
        self.assertIn("breakout_20d", got["BREAKO"]["setups"])
        self.assertIn("oversold", got["M&M"]["setups"])
        self.assertNotIn("RELIANCE", got)
        self.assertEqual(counts["illiquid"], 1)                     # BAJAJ-AUTO: 1,000 shares a day
        self.assertEqual(got["CIRC"]["flags"][0][:26], "at the upper circuit (5% b")
        self.assertEqual(got["BREAKO"]["band"], "20")
        self.assertNotIn("flags", got["BREAKO"])
        turnovers = [h["turnover"] for h in hits]
        self.assertEqual(turnovers, sorted(turnovers, reverse=True))

    def test_todays_bar_waits_for_the_close(self):
        _, _, last = self.scan(now="2026-12-01 15:00")
        self.assertEqual(last, D(2026, 11, 30))
        _, _, last = self.scan(now="2026-12-01 15:31")
        self.assertEqual(last, D(2026, 12, 1))


class Orb(unittest.TestCase):
    DAY = D(2026, 12, 1)

    def cutoff(self, hhmm):
        return DT.combine(self.DAY, datetime.time(*map(int, hhmm.split(":"))))

    def test_a_breakout_on_the_nse_grid(self):
        closes = [100, 101, 100.5, 100.8, 102.0, 102.5]
        s = {"UP": ist_series(self.DAY, closes, prev=98.0),
             "CIRC": ist_series(self.DAY, [100, 101, 100.5, 101, 104.0, 104.3], prev=100.0)}   # limit 105
        hits, counts, failed = scan.scan_orb(s, ["UP", "CIRC"], self.DAY, self.cutoff("09:45"), 15,
                                             bands={"CIRC": 5.0})
        got = {h["symbol"]: h for h in hits}
        self.assertEqual((got["UP"]["at"], got["UP"]["bar_start"], got["UP"]["or_high"]), ("9:40 AM", "09:35", 101.5))
        self.assertIn("near the upper circuit", got["CIRC"]["flags"][0])
        self.assertEqual(counts["scanned"], 2)

    def test_a_chart_missing_the_915_bar_is_unusable(self):
        s = ist_series(self.DAY, [100, 101, 100.5, 100.8, 102.0, 102.5])
        s = {k: (v[1:] if isinstance(v, list) else v) for k, v in s.items()}
        hits, counts, _ = scan.scan_orb({"X": s}, ["X"], self.DAY, self.cutoff("09:45"), 15)
        self.assertEqual(counts["unusable"], 1)

    def test_turnover_floor(self):
        s = {"THIN": ist_series(self.DAY, [100, 101, 100.5, 100.8, 102.0, 102.5], vol=10)}
        hits, counts, _ = scan.scan_orb(s, ["THIN"], self.DAY, self.cutoff("09:45"), 15, min_turnover=scan.CRORE)
        self.assertEqual(counts["illiquid"], 1)

    def test_window_messages(self):
        with self.assertRaises(scan.ScanError) as cm:
            scan.orb_window(scan.parse_now("2026-12-01 09:33"), None, 15, datetime.time(14, 45))
        self.assertIn("opening range runs 9:15 AM to 9:30 AM", str(cm.exception))
        with self.assertRaises(scan.ScanError) as cm:
            scan.orb_window(scan.parse_now("2026-12-25 10:00"), None, 15, None)
        self.assertIn("NSE holiday: Christmas", str(cm.exception))
        with self.assertRaises(scan.ScanError) as cm:
            scan.orb_window(scan.parse_now("2026-12-01 14:50"), None, 15, datetime.time(14, 45))
        self.assertIn("after 14:45", str(cm.exception))
        with self.assertRaises(scan.ScanError) as cm:
            scan.orb_window(scan.parse_now("2026-12-01 15:40"), None, 15, None)
        self.assertIn("The market closed at 3:30 PM IST", str(cm.exception))
        day, cut = scan.orb_window(scan.parse_now("2026-12-01 09:45"), None, 15, datetime.time(14, 45))
        self.assertEqual(cut, self.cutoff("09:45"))


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.d)
        os.mkdir("nse")
        with open(os.path.join("nse", "EQUITY_L.csv"), "w") as fh:
            fh.write(EQUITY)
        with open(os.path.join("nse", "sec_list.csv"), "w") as fh:
            fh.write(BANDS)

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.d)

    def test_universe_then_a_bhavcopy_daily_scan(self):
        code, text, _ = run(["universe", "--offline", "nse"])
        self.assertEqual(code, 0)
        self.assertIn("Kept 5 EQ-series stocks you can trade intraday.", text)
        self.assertIn("2 trade-to-trade (BE/BZ, no intraday), 1 under GSM surveillance", text)
        with open(os.path.join("trader", "universe.txt")) as fh:
            self.assertIn("CIRC|Circuit Test Limited|5\n", fh.read())
        os.mkdir("bhav")
        bhav_files("bhav")
        code, text, err = run(["daily", "--source", "bhavcopy", "--offline", "bhav", "--universe",
                               os.path.join("trader", "universe.txt"), "--now", "2026-12-02 08:30"])
        self.assertEqual(code, 0, err)
        self.assertIn("closes through 2026-12-01 (NSE bhavcopy", text)
        self.assertIn("Rs 10.0 crore+ turnover", text)
        self.assertIn("[at the upper circuit (5% band", text)
        with open(os.path.join("trader", "watchlist.json")) as fh:
            w = json.load(fh)
        self.assertEqual((w["source"], w["exchange"], w["mode"]), ("bhavcopy", "NSE", "daily"))
        self.assertEqual({h["symbol"] for h in w["hits"]}, {"BREAKO", "CIRC", "M&M"})

    def test_orb_replay_from_offline_charts(self):
        os.mkdir("charts")
        with open(os.path.join("charts", "RELIANCE.json"), "w") as fh:
            json.dump(syn.day_chart(), fh)
        code, text, err = run(["orb", "--offline", "charts", "--now", "2026-12-01 09:45", "--max-confirm", "0"])
        self.assertEqual(code, 0, err)
        self.assertIn("Opening-range breakout scan, Tue 2026-12-01 9:45 AM IST: 15-minute range (9:15 AM to 9:30 AM)",
                      text)
        self.assertIn("9:45 AM  RELIANCE        Rs 1,412.80  range 1,396.30 to 1,410.00  +0.20% over", text)
        with open(os.path.join("trader", "watchlist.json")) as fh:
            self.assertEqual(json.load(fh)["hits"][0]["bar_start"], "09:40")

    def test_plain_messages(self):
        code, _, err = run(["daily", "--now", "2026-12-02 08:30"])
        self.assertEqual(code, 1)
        self.assertIn("run `scan.py universe` first", err)
        code, _, err = run(["universe", "--offline", "empty"])
        self.assertIn("no EQUITY_L.csv in empty", err)
        code, _, err = run(["daily", "--source", "bhavcopy", "--offline", "nse"])
        self.assertIn("no BhavCopy files in nse", err)


class SkillDoc(unittest.TestCase):
    def test_skill_md(self):
        with open(os.path.join(ROOT, "trader-scanner", "SKILL.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertTrue(text.startswith("---\nname: trader-scanner\n"))
        low = " ".join(text.lower().split())
        for must in ("nse", "bhavcopy", "equity_l.csv", "gsm", "circuit", "9:15", "ist", "crore",
                     "not a list of stocks to buy", "not financial advice"):
            self.assertIn(must, low)
        for never in ("new york", "nyse", "nasdaq", "tsla"):
            self.assertNotIn(never, low)
        self.assertNotRegex(text, r"\$\d", "dollar prices left in the doc")


if __name__ == "__main__":
    unittest.main()
