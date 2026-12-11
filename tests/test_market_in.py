"""The shared NSE module (market_in.py): one copy per ported skill folder, all identical."""

import datetime
import filecmp
import os
import unittest
from decimal import Decimal

from _load import load, ROOT

mkt = load("trader-alerts", "market_in")

# the skills that run on the NSE clock so far (milestone M1)
PORTED = ["trader-alerts", "trader-analyst", "trader-broker", "trader-budget", "trader-entry", "trader-exit", "trader-insider", "trader-news", "trader-risk",
          "trader-scanner",
          "trader-timemachine", "trader-journal"]
D = Decimal


class Copies(unittest.TestCase):
    def test_every_ported_skill_carries_an_identical_copy(self):
        first = os.path.join(ROOT, PORTED[0], "market_in.py")
        for s in PORTED[1:]:
            other = os.path.join(ROOT, s, "market_in.py")
            self.assertTrue(os.path.exists(other), s)
            self.assertTrue(filecmp.cmp(first, other, shallow=False), "%s/market_in.py differs" % s)


class FeedCopies(unittest.TestCase):
    def test_the_data_feed_is_the_same_everywhere(self):
        users = ["trader-alerts", "trader-broker", "trader-entry", "trader-exit", "trader-timemachine"]
        first = os.path.join(ROOT, users[0], "feed.py")
        for s in users[1:]:
            self.assertTrue(filecmp.cmp(first, os.path.join(ROOT, s, "feed.py"), shallow=False),
                            "%s/feed.py differs" % s)


class Clock(unittest.TestCase):
    def test_ist_is_utc_plus_0530_all_year(self):
        for day in (datetime.date(2026, 1, 15), datetime.date(2026, 7, 15)):
            utc = datetime.datetime.combine(day, datetime.time(3, 45))
            self.assertEqual(mkt.to_ist(utc), datetime.datetime.combine(day, datetime.time(9, 15)))
            self.assertEqual(mkt.ist_to_utc(mkt.to_ist(utc)), utc)

    def test_parse_now(self):
        self.assertEqual(mkt.parse_now("2026-12-01 09:15"), datetime.datetime(2026, 12, 1, 3, 45))
        self.assertEqual(mkt.parse_now("2026-12-01T03:45:00Z"), datetime.datetime(2026, 12, 1, 3, 45))
        self.assertEqual(mkt.parse_now("2026-12-01T09:15:00+05:30"), datetime.datetime(2026, 12, 1, 3, 45))
        with self.assertRaises(ValueError):
            mkt.parse_now("tomorrow")

    def test_session_hours(self):
        self.assertEqual((mkt.PREOPEN, mkt.OPEN, mkt.CLOSE),
                         (datetime.time(9, 0), datetime.time(9, 15), datetime.time(15, 30)))
        self.assertEqual(mkt.minutes(mkt.CLOSE) - mkt.minutes(mkt.OPEN), 375)   # 75 five-minute bars


class Calendar(unittest.TestCase):
    def test_the_2026_holidays(self):
        self.assertEqual(len(mkt.HOLIDAYS), 15)
        for d in mkt.HOLIDAYS:
            self.assertLess(datetime.date.fromisoformat(d).weekday(), 5, d)
        self.assertEqual(mkt.trading_day(datetime.date(2026, 12, 25)), (False, "NSE holiday: Christmas"))
        self.assertEqual(mkt.trading_day(datetime.date(2026, 10, 20)), (False, "NSE holiday: Dussehra"))
        self.assertEqual(mkt.trading_day(datetime.date(2026, 12, 5)), (False, "weekend"))
        self.assertEqual(mkt.trading_day(datetime.date(2026, 12, 1)), (True, ""))

    def test_muhurat_is_not_a_day_trading_session(self):
        ok, why = mkt.trading_day(datetime.date(2026, 11, 8))
        self.assertFalse(ok)

    def test_next_open_skips_holidays_and_weekends(self):
        self.assertEqual(mkt.next_open(datetime.date(2026, 12, 25)), datetime.date(2026, 12, 28))
        self.assertEqual(mkt.next_open(datetime.date(2026, 12, 1), include_today=False), datetime.date(2026, 12, 2))

    def test_unknown_year(self):
        self.assertFalse(mkt.calendar_known(datetime.date(2027, 1, 4)))
        self.assertTrue(mkt.trading_day(datetime.date(2027, 1, 4))[0])
        self.assertTrue(mkt.calendar_known(datetime.date(2026, 12, 1)))


class Ticks(unittest.TestCase):
    def test_bands_and_their_edges(self):
        cases = [("0.50", "0.01"), ("249.99", "0.01"), ("250", "0.05"), ("1000", "0.05"),
                 ("1000.05", "0.10"), ("5000", "0.10"), ("5000.10", "0.50"), ("10000", "0.50"),
                 ("10001", "1"), ("20000", "1"), ("20005", "5")]
        for price, tick in cases:
            self.assertEqual(mkt.tick_size(D(price)), D(tick), price)
        self.assertEqual(mkt.tick_size(1412.8, override="0.05"), D("0.05"))

    def test_round_tick(self):
        self.assertEqual(mkt.round_tick("1403.15", "down"), D("1403.10"))
        self.assertEqual(mkt.round_tick("1403.15", "up"), D("1403.20"))
        self.assertEqual(mkt.round_tick("1403.15", "nearest"), D("1403.20"))
        self.assertEqual(mkt.round_tick("166.7358", "down"), D("166.73"))
        self.assertEqual(mkt.round_tick("6123.30", "down"), D("6123.00"))
        self.assertEqual(mkt.round_tick("999.97", "nearest"), D("999.95"))
        # the tick from the stock's own price (ref), not the stop's: a stop under 1,000 on a 1,000+ stock
        self.assertEqual(mkt.round_tick("998.07", "down", ref="1004.00"), D("998.00"))
        self.assertTrue(mkt.on_tick("1403.10"))
        self.assertFalse(mkt.on_tick("1403.15"))

    def test_rupees_in_indian_grouping(self):
        self.assertEqual(mkt.inr(1412.8), "Rs 1,412.80")
        self.assertEqual(mkt.inr(123456.785), "Rs 1,23,456.79")
        self.assertEqual(mkt.inr(12345678), "Rs 1,23,45,678.00")
        self.assertEqual(mkt.inr(-50), "-Rs 50.00")
        self.assertEqual(mkt.inr(99.5, 0), "Rs 100")


class Charges(unittest.TestCase):
    def test_an_intraday_round_trip(self):
        c = mkt.charges(100000, 100500)
        self.assertEqual(c, {"brokerage": 40.0, "stt": 25.12, "exchange": 6.16, "sebi": 0.2, "ipft": 0.0,
                             "stamp": 3.0, "gst": 8.34, "total": 82.82})

    def test_brokerage_is_the_lower_of_the_percent_and_rs_20(self):
        small = mkt.charges(10000, 10000)
        self.assertEqual(small["brokerage"], 6.0)          # 0.03 % of 10,000 = 3.00 a side
        self.assertEqual(mkt.charges(10000, 0)["stt"], 0.0)  # STT is sell side only
        self.assertEqual(mkt.charges(0, 10000)["stamp"], 0.0)  # stamp duty is buy side only

    def test_overrides(self):
        c = mkt.charges(100000, 100500, {"brokerage_max": 0})
        self.assertEqual(c["brokerage"], 0.0)
        self.assertEqual(c["total"], round(c["stt"] + c["exchange"] + c["sebi"] + c["ipft"] + c["stamp"] + c["gst"], 2))


class Symbols(unittest.TestCase):
    def test_yahoo_symbols(self):
        self.assertEqual(mkt.yahoo_symbol("reliance"), "RELIANCE.NS")
        self.assertEqual(mkt.yahoo_symbol("RELIANCE", "BSE"), "RELIANCE.BO")
        self.assertEqual(mkt.yahoo_symbol("TCS.NS"), "TCS.NS")
        self.assertEqual(mkt.yahoo_symbol("^NSEI"), "^NSEI")
        self.assertEqual(mkt.yahoo_symbol("BAJAJ-AUTO"), "BAJAJ-AUTO.NS")
        self.assertEqual(mkt.yahoo_path("M&M"), "M%26M.NS")
        self.assertEqual(mkt.plain_symbol("m&m.ns"), "M&M")
        self.assertEqual(mkt.plain_symbol("RELIANCE.BO"), "RELIANCE")


if __name__ == "__main__":
    unittest.main()
