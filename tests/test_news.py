"""trader-news tests on NSE filings and Indian headlines. Every feed here is SYNTHETIC, built in
code in the shape of NSE's RSS feeds and of Yahoo / Google News RSS: not real filings or stories."""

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

news = load("trader-news", "news")
UTC = datetime.timezone.utc


def rss(items, title="NSE News - Latest Announcements"):
    body = "".join("<item><title>%s</title><link>%s</link><description>%s</description><pubDate>%s</pubDate>"
                   "</item>" % (t.replace("&", "&amp;"), l, d.replace("&", "&amp;"), p) for t, l, d, p in items)
    return ('<rss version="2.0"><channel><title>%s</title>%s</channel></rss>' % (title, body)).encode("utf-8")


ANNOUNCEMENTS = rss([
    ("Reliance Industries Limited", "https://nsearchives.nseindia.com/corporate/RELIANCE_01122026103000_out.pdf",
     "Reliance Industries Limited has informed the Exchange about the outcome of the board meeting |SUBJECT: "
     "Outcome of Board Meeting", "01-Dec-2026 10:30:00"),
    ("Reliance Industries Limited", "https://nsearchives.nseindia.com/corporate/RELIANCE_01122026090000_np.pdf",
     "Copy of newspaper publication |SUBJECT: Copy of Newspaper Publication", "01-Dec-2026 09:00:00"),
    ("Mahindra & Mahindra Limited", "https://nsearchives.nseindia.com/corporate/mm_01122026110000_x.pdf",
     "Mahindra & Mahindra Limited has informed the Exchange about Resignation of Chief Financial Officer "
     "|SUBJECT: Resignation of Director/KMP/SMP", "01-Dec-2026 11:00:00"),
    ("Some Other Company Limited", "https://nsearchives.nseindia.com/corporate/SOMEOTHER_01122026110500_x.pdf",
     "Acquisition |SUBJECT: Acquisition", "01-Dec-2026 11:05:00"),
    ("Small Fund House Mutual Fund", "https://nsearchives.nseindia.com/content/mf/NAV.pdf",
     "Declaration of NAV |SUBJECT: Declaration of NAV", "01-Dec-2026 11:10:00"),
    ("Tata Consultancy Services Limited", "https://nsearchives.nseindia.com/corporate/TCS_01122026111500_c.pdf",
     "The Exchange has sought clarification from the company on the spurt in volume |SUBJECT: Clarification "
     "sought from the company", "01-Dec-2026 11:15:00"),
])
RESULTS = rss([("Tata Consultancy Services Limited", "https://www.nseindia.com/companies-listing/corporate-filings-"
                "financial-results", "RELATING TO:Second Quarter |AUDITED/UNAUDITED:Unaudited |PERIOD ENDED: "
                "30-Sep-2026", "30-Nov-2026 18:00:00")], "NSE News - Latest Financial Results")
YAHOO_REL = rss([("Reliance shares rise after Q2 profit beats estimates", "https://finance.example/rel-q2",
                  "Reliance Industries posted a higher quarterly profit", "Tue, 01 Dec 2026 05:00:00 +0000"),
                 ("Nifty ends higher as FIIs return", "https://finance.example/nifty",
                  "Markets wrap", "Tue, 01 Dec 2026 10:30:00 +0000")], "Yahoo")
GOOGLE_MM = rss([("Mahindra & Mahindra CFO steps down - Example News", "https://news.example/mm-cfo",
                  "<a href=\"x\">Mahindra & Mahindra CFO steps down</a>", "Tue, 01 Dec 2026 06:00:00 GMT")], "Google")
UNIVERSE = ("RELIANCE|Reliance Industries Limited|No Band\nM&M|Mahindra & Mahindra Limited|No Band\n"
            "TCS|Tata Consultancy Services Limited|No Band\n")


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = news.main(argv)
    return code, out.getvalue(), err.getvalue()


class Parsing(unittest.TestCase):
    def test_nse_times_are_india_time(self):
        self.assertEqual(news.parse_time("01-Dec-2026 10:30:00"), datetime.datetime(2026, 12, 1, 5, 0, tzinfo=UTC))
        self.assertEqual(news.parse_time("Tue, 01 Dec 2026 05:00:00 +0000"),
                         datetime.datetime(2026, 12, 1, 5, 0, tzinfo=UTC))
        self.assertIsNone(news.parse_time("soon"))

    def test_the_nse_feed(self):
        f = news.parse_nse_feed(ANNOUNCEMENTS, "announcements")
        self.assertEqual(len(f), 6)
        self.assertEqual((f[0]["company"], f[0]["subject"], f[0]["file_symbol"]),
                         ("Reliance Industries Limited", "Outcome of Board Meeting", "RELIANCE"))
        self.assertEqual(f[0]["title"], "Reliance Industries Limited: Outcome of Board Meeting")
        with self.assertRaises(news.NewsError):
            news.parse_nse_feed(b"<rss><nope", "announcements")

    def test_company_names_match_symbols(self):
        self.assertEqual(news.name_key("Mahindra & Mahindra Limited"), "mahindra and mahindra")
        self.assertEqual(news.name_key("Reliance Industries Ltd."), "reliance industries")
        names = {"RELIANCE": "Reliance Industries Limited", "M&M": "Mahindra & Mahindra Limited"}
        f = news.match_filings(news.parse_nse_feed(ANNOUNCEMENTS, "announcements"), {"RELIANCE": None, "M&M": None,
                                                                                    "TCS": None}, names)
        self.assertEqual([x["ticker"] for x in f], ["RELIANCE", "RELIANCE", "M&M", "TCS"])   # TCS: by its file name

    def test_what_gets_flagged(self):
        f = {x["subject"]: x for x in news.parse_nse_feed(ANNOUNCEMENTS, "announcements")}
        self.assertEqual(news.classify_filing(f["Outcome of Board Meeting"]), (True, ["results"]))
        self.assertEqual(news.classify_filing(f["Resignation of Director/KMP/SMP"]), (True, ["people"]))
        self.assertEqual(news.classify_filing(f["Clarification sought from the company"]), (True, ["exchange query"]))
        self.assertEqual(news.classify_filing(f["Copy of Newspaper Publication"]), (False, []))
        self.assertEqual(news.classify_filing(f["Declaration of NAV"]), (False, []))
        r = news.parse_nse_feed(RESULTS, "results")[0]
        self.assertEqual(news.classify_filing(r), (True, ["results"]))


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.d)
        os.mkdir("feeds")
        for name, data in (("nse-announcements.xml", ANNOUNCEMENTS), ("nse-results.xml", RESULTS),
                           ("yahoo-RELIANCE.xml", YAHOO_REL), ("google-M&M.xml", GOOGLE_MM)):
            with open(os.path.join("feeds", name), "wb") as fh:
                fh.write(data)
        with open(os.path.join("feeds", "chart-RELIANCE.json"), "w") as fh:
            d = syn.day_chart()
            d["chart"]["result"][0]["meta"]["regularMarketPrice"] = 1445.0
            json.dump(d, fh)
        os.mkdir("trader")
        with open(os.path.join("trader", "universe.txt"), "w") as fh:
            fh.write(UNIVERSE)

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.d)

    def test_filings_headlines_and_moves(self):
        code, text, err = run(["--symbols", "RELIANCE", "M&M", "TCS", "--offline", "feeds",
                               "--now", "2026-12-01 17:00"])
        self.assertEqual(code, 0, err)
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("RELIANCE     Rs 1,445.00 +3.32% vs yesterday's close Rs 1,398.50"), lines[0])
        self.assertTrue(lines[0].endswith("MOVING"))
        self.assertIn("! 2026-12-01 11:15 IST  TCS          NSE           Tata Consultancy Services Limited: "
                      "Clarification sought from the company", text)
        self.assertIn("! 2026-12-01 11:00 IST  M&M          NSE           Mahindra & Mahindra Limited: "
                      "Resignation of Director/KMP/SMP", text)
        self.assertIn("  2026-12-01 09:00 IST  RELIANCE     NSE           Reliance Industries Limited: "
                      "Copy of Newspaper Publication", text)
        self.assertIn("Google News   Mahindra & Mahindra CFO steps down", text)
        self.assertIn("Yahoo Finance Reliance shares rise after Q2 profit beats estimates", text)
        self.assertIn("tags: earnings", text)
        self.assertNotIn("Some Other Company", text)
        self.assertNotIn("Declaration of NAV", text)
        self.assertIn("Checked 2026-12-01 17:00 IST", text)
        code, text, _ = run(["--symbols", "RELIANCE", "M&M", "TCS", "--offline", "feeds", "--now", "2026-12-01 17:05"])
        self.assertEqual(code, 1)
        self.assertIn("Nothing new.", text)

    def test_json_and_the_window(self):
        code, text, _ = run(["--symbols", "TCS", "--offline", "feeds", "--now", "2026-12-01 17:00", "--json",
                             "--dry-run", "--hours", "12"])
        doc = json.loads(text)
        self.assertEqual([i["title"] for i in doc["items"]],
                         ["Tata Consultancy Services Limited: Clarification sought from the company"])  # results: 23h old
        self.assertTrue(doc["items"][0]["important"])

    def test_symbols_from_the_trader_files(self):
        with open(os.path.join("trader", "watchlist.json"), "w") as fh:
            json.dump({"hits": [{"symbol": "TCS"}]}, fh)
        with open(os.path.join("trader", "portfolio.json"), "w") as fh:
            json.dump({"positions": [{"symbol": "M&M", "shares": 10}]}, fh)
        self.assertEqual(sorted(news.watch_from_files("trader/portfolio.json", "trader/watchlist.json",
                                                      "trader/none.json")), ["M&M", "TCS"])
        code, _, err = run(["--offline", "feeds", "--watchlist", "none", "--portfolio", "none", "--plan", "none"])
        self.assertEqual(code, 2)
        self.assertIn("no symbols", err)


class SkillDoc(unittest.TestCase):
    def test_skill_md(self):
        with open(os.path.join(ROOT, "trader-news", "SKILL.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertTrue(text.startswith("---\nname: trader-news\n"))
        low = " ".join(text.lower().split())
        for must in ("nse", "announcements", "board meeting", "google news", "ist", "universe.txt",
                     "headlines are leads, not facts", "not financial advice"):
            self.assertIn(must, low)
        for never in ("sec edgar", "8-k", "new york", "tsla", "user-agent with your name"):
            self.assertNotIn(never, low)


if __name__ == "__main__":
    unittest.main()
