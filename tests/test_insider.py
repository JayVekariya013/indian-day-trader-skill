"""trader-insider tests. Every file here is SYNTHETIC, built in code in the shape of NSE's bulk.csv,
block.csv, shareholding-pattern and insider-trading RSS feeds and their XBRL: not real deals or filings."""

import datetime
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load, ROOT

ins = load("trader-insider", "insider")

BULK = """Date,Symbol,Security Name,Client Name,Buy/Sell,Quantity Traded,Trade Price / Wght. Avg. Price,Remarks
01-DEC-2026,RELIANCE,Reliance Industries Ltd,BIG FUND LIMITED,BUY,2000000,1412.80,-
01-DEC-2026,RELIANCE,Reliance Industries Ltd,OTHER  TRADER LLP,SELL,500000,1415.00,-
01-DEC-2026,SMALLCO,Small Company Ltd,A TRADER,BUY,10000,55.20,-
"""
BLOCK = """Date,Symbol,Security Name,Client Name,Buy/Sell,Quantity Traded,Trade Price / Wght. Avg. Price
01-DEC-2026,RELIANCE,Reliance Industries Ltd,BIG FUND LIMITED,BUY,2000000,1412.80
01-DEC-2026,TCS,Tata Consultancy Services Ltd,PROMOTER HOLDCO,SELL,300000,3210.00
"""


def rss(items):
    body = "".join("<item><title>%s</title><link>%s</link><description>%s</description><pubDate>%s</pubDate></item>"
                   % (t.replace("&", "&amp;"), l, d, p) for t, l, d, p in items)
    return ('<rss version="2.0"><channel>%s</channel></rss>' % body).encode("utf-8")


XBRL_HEAD = ('<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi" '
             'xmlns:x="http://example/shp">')


def ctx(cid, member=None):
    seg = ('<xbrli:segment><xbrldi:explicitMember dimension="x:CategoryOfShareholdersAxis">x:%s</xbrldi:explicitMember>'
           '</xbrli:segment>' % member) if member else ""
    return '<xbrli:context id="%s"><xbrli:entity>%s</xbrli:entity></xbrli:context>' % (cid, seg)


def shp(symbol, company, as_of, promoter, pledged_shares, pledged_ratio):
    return (XBRL_HEAD + ctx("MainD") + ctx("P", "ShareholdingOfPromoterAndPromoterGroupMember") + ctx("Pub", "PublicMember")
            + '<x:Symbol contextRef="MainD">%s</x:Symbol><x:NameOfTheCompany contextRef="MainD">%s</x:NameOfTheCompany>'
            '<x:DateOfAllotment contextRef="MainD">%s</x:DateOfAllotment>'
            '<x:ShareholdingAsAPercentageOfTotalNumberOfShares contextRef="Pub">%.4f</x:ShareholdingAsAPercentageOfTotalNumberOfShares>'
            '<x:ShareholdingAsAPercentageOfTotalNumberOfShares contextRef="P">%.4f</x:ShareholdingAsAPercentageOfTotalNumberOfShares>'
            '<x:NumberOfSharesEncumberedUnderPledged contextRef="P">%d</x:NumberOfSharesEncumberedUnderPledged>'
            '<x:EncumberedShareUnderPledgedAsPercentageOfTotalNumberOfShares contextRef="P">%.4f'
            '</x:EncumberedShareUnderPledgedAsPercentageOfTotalNumberOfShares></xbrli:xbrl>'
            % (symbol.replace("&", "&amp;"), company.replace("&", "&amp;"), as_of, 1 - promoter, promoter,
               pledged_shares, pledged_ratio)
            ).encode("utf-8")


def pit(symbol, company):
    row = ('<x:NameOfThePerson contextRef="C1">A. Director</x:NameOfThePerson><x:CategoryOfPerson contextRef="C1">Director'
           '</x:CategoryOfPerson><x:TypeOfInstrument contextRef="C1">Equity Shares</x:TypeOfInstrument>'
           '<x:SecuritiesAcquiredOrDisposedTransactionType contextRef="C1">Sell</x:SecuritiesAcquiredOrDisposedTransactionType>'
           '<x:SecuritiesAcquiredOrDisposedNumberOfSecurity contextRef="C1">250000</x:SecuritiesAcquiredOrDisposedNumberOfSecurity>'
           '<x:SecuritiesAcquiredOrDisposedValueOfSecurity contextRef="C1">352500000</x:SecuritiesAcquiredOrDisposedValueOfSecurity>'
           '<x:SecuritiesHeldPriorToAcquisitionOrDisposalPercentageOfShareholding contextRef="C1">1.2'
           '</x:SecuritiesHeldPriorToAcquisitionOrDisposalPercentageOfShareholding>'
           '<x:SecuritiesHeldPostAcquistionOrDisposalPercentageOfShareholding contextRef="C1">1.0'
           '</x:SecuritiesHeldPostAcquistionOrDisposalPercentageOfShareholding>'
           '<x:DateOfAllotmentAdviceOrAcquisitionOfSharesOrSaleOfSharesSpecifyFromDate contextRef="C1">2026-11-27'
           '</x:DateOfAllotmentAdviceOrAcquisitionOfSharesOrSaleOfSharesSpecifyFromDate>'
           '<x:DateOfAllotmentAdviceOrAcquisitionOfSharesOrSaleOfSharesSpecifyToDate contextRef="C1">2026-11-27'
           '</x:DateOfAllotmentAdviceOrAcquisitionOfSharesOrSaleOfSharesSpecifyToDate>'
           '<x:ModeOfAcquisitionOrDisposal contextRef="C1">Market Sale</x:ModeOfAcquisitionOrDisposal>')
    return (XBRL_HEAD + ctx("O") + ctx("C1") + '<x:NSESymbol contextRef="O">%s</x:NSESymbol><x:NameOfTheCompany '
            'contextRef="O">%s</x:NameOfTheCompany><x:RegulationOfInsiderTrading contextRef="O">7(2)'
            '</x:RegulationOfInsiderTrading>' % (symbol, company) + row + '</xbrli:xbrl>').encode("utf-8")


SHP_FEED = rss([("Reliance Industries Limited", "https://nsearchives.nseindia.com/corporate/xbrl/SHP_1_REL.xml",
                 "AS ON DATE : 30-Nov-2026 | PR_AND_PRGRP: 50.10 | NDS_REVISED_STATUS: -", "01-Dec-2026 18:00:00"),
                ("Mahindra & Mahindra Limited", "https://nsearchives.nseindia.com/corporate/xbrl/SHP_2_MM.xml",
                 "AS ON DATE : 30-Nov-2026 | NDS_REVISED_STATUS: Revised", "01-Dec-2026 17:00:00"),
                ("Unwatched Limited", "https://nsearchives.nseindia.com/corporate/xbrl/SHP_3_UN.xml",
                 "AS ON DATE : 30-Nov-2026", "01-Dec-2026 16:00:00")])
PIT_FEED = rss([("Reliance Industries Limited", "https://nsearchives.nseindia.com/corporate/xbrl/IT_1_REL.xml",
                 "TYPE OF SECURITY : Equity Shares", "01-Dec-2026 16:46")])
UNIVERSE = "RELIANCE|Reliance Industries Limited|No Band\nM&M|Mahindra & Mahindra Limited|No Band\n"


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = ins.main(argv)
    return code, out.getvalue(), err.getvalue()


class Deals(unittest.TestCase):
    def test_parse_and_merge_the_bulk_and_block_files(self):
        b = ins.parse_deals(BULK, "bulk")
        self.assertEqual(b[0], {"date": "2026-12-01", "symbol": "RELIANCE", "name": "Reliance Industries Ltd",
                                "client": "BIG FUND LIMITED", "side": "buy", "qty": 2000000, "price": 1412.8,
                                "value": 2825600000.0, "kind": "bulk", "remarks": ""})
        self.assertEqual(b[1]["client"], "OTHER TRADER LLP")

        class F(object):
            def get(self, url, name=None):
                return (BULK if url.endswith("bulk.csv") else BLOCK).encode("utf-8")
        deals = ins.collect_deals(F(), [])
        self.assertEqual(len(deals), 4)                             # the big RELIANCE buy is in both files
        self.assertEqual((deals[0]["symbol"], deals[0]["kind"]), ("RELIANCE", "block+bulk"))
        self.assertEqual(ins.net_by_symbol(deals)["RELIANCE"], (2825600000.0, 707500000.0))
        with self.assertRaises(ins.InsiderError):
            ins.parse_deals("a,b\n1,2\n", "bulk")

    def test_money_words(self):
        self.assertEqual(ins.crore(2825600000.0), "Rs 283 crore")
        self.assertEqual(ins.crore(52500000.0), "Rs 5.25 crore")
        self.assertEqual(ins.crore(552000.0), "Rs 5,52,000")


class Filings(unittest.TestCase):
    def test_promoter_pledges_from_the_xbrl(self):
        s = ins.parse_shp(shp("RELIANCE", "Reliance Industries Limited", "2026-11-30", 0.501, 1000000, 0.004))
        self.assertEqual((s["symbol"], s["as_of"], s["promoter_pct"], s["pledged_pct_of_promoter"], s["pledged_shares"]),
                         ("RELIANCE", "2026-11-30", 50.1, 0.4, 1000000))
        with self.assertRaises(ins.InsiderError):
            ins.parse_shp(XBRL_HEAD.encode() + b"</xbrli:xbrl>")

    def test_insider_rows_from_the_xbrl(self):
        d = ins.parse_pit(pit("RELIANCE", "Reliance Industries Limited"))
        self.assertEqual((d["symbol"], d["regulation"], len(d["rows"])), ("RELIANCE", "7(2)", 1))
        r = d["rows"][0]
        self.assertEqual((r["person"], r["category"], r["side"], r["qty"], r["value"], r["mode"], r["before_pct"],
                          r["after_pct"]), ("A. Director", "Director", "sell", 250000, 352500000.0, "Market Sale", 1.2, 1.0))

    def test_names_match_symbols(self):
        items = ins.parse_feed(SHP_FEED, "shareholding")
        names = {"RELIANCE": "Reliance Industries Limited", "M&M": "Mahindra & Mahindra Limited"}
        self.assertEqual([i["symbol"] for i in ins.match(items, {"M&M"}, names, False)], ["M&M"])
        self.assertEqual([i["symbol"] for i in ins.match(items, set(), names, True)], ["RELIANCE", "M&M", None])
        self.assertEqual(items[0]["time"], datetime.datetime(2026, 12, 1, 12, 30))       # 18:00 IST in UTC


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.d)
        os.mkdir("nse")
        files = {"bulk.csv": BULK.encode(), "block.csv": BLOCK.encode(), "nse-shp.xml": SHP_FEED,
                 "nse-insider.xml": PIT_FEED, "IT_1_REL.xml": pit("RELIANCE", "Reliance Industries Limited"),
                 "SHP_1_REL.xml": shp("RELIANCE", "Reliance Industries Limited", "2026-11-30", 0.501, 0, 0),
                 "SHP_2_MM.xml": shp("M&M", "Mahindra & Mahindra Limited", "2026-11-30", 0.18, 9000000, 0.30),
                 "SHP_3_UN.xml": shp("UNW", "Unwatched Limited", "2026-11-30", 0.6, 0, 0)}
        for name, data in files.items():
            with open(os.path.join("nse", name), "wb") as fh:
                fh.write(data)
        os.mkdir("trader")
        with open(os.path.join("trader", "universe.txt"), "w") as fh:
            fh.write(UNIVERSE)

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.d)

    def test_deals(self):
        code, text, err = run(["deals", "--symbols", "RELIANCE", "--offline", "nse", "--now", "2026-12-02 08:30"])
        self.assertEqual(code, 0, err)
        self.assertIn("4 bulk and block deals on 2026-12-01 (NSE), biggest first; * = one of your symbols:", text)
        self.assertIn("* block+bulk RELIANCE     BUY     2,000,000 sh at   1,412.80 = Rs 283 crore", text)
        self.assertIn("Your RELIANCE: bought Rs 283 crore, sold Rs 70.75 crore in these deals.", text)

    def test_pledges_flag_and_change(self):
        code, text, err = run(["pledges", "--symbols", "RELIANCE", "M&M", "--offline", "nse", "--now", "2026-12-02 08:30"])
        self.assertEqual(code, 0, err)
        self.assertIn("! M&M          promoters hold 18.00 %, 30.00 % of that pledged (9,000,000 shares), as on "
                      "2026-11-30 [revised filing]", text)
        self.assertIn("  RELIANCE     promoters hold 50.10 %, 0.00 % of that pledged", text)
        self.assertNotIn("UNW", text)
        # the next quarter: a new filing for M&M with more pledged
        with open(os.path.join("nse", "SHP_2_MM.xml"), "wb") as fh:
            fh.write(shp("M&M", "Mahindra & Mahindra Limited", "2027-02-28", 0.17, 12000000, 0.40))
        with open(os.path.join("nse", "nse-shp.xml"), "wb") as fh:
            fh.write(SHP_FEED.replace(b"SHP_2_MM.xml", b"SHP_2_MM.xml?q4"))
        shutil.copy(os.path.join("nse", "SHP_2_MM.xml"), os.path.join("nse", "SHP_2_MM.xml?q4"))
        code, text, _ = run(["pledges", "--symbols", "M&M", "--offline", "nse", "--now", "2027-03-02 08:30"])
        self.assertIn("(promoter -1.00 pts, pledged +10.00 pts since 2026-11-30)", text)

    def test_insider_and_the_stale_note(self):
        code, text, err = run(["insider", "--symbols", "RELIANCE", "--offline", "nse", "--now", "2026-12-02 08:30"])
        self.assertEqual(code, 0, err)
        self.assertIn("RELIANCE     insider disclosure (PIT reg 7(2)), filed 2026-12-01 16:46 IST", text)
        self.assertIn("A. Director (Director) SELL 250,000 Equity Shares worth Rs 35.25 crore, 2026-11-27 to 2026-11-27, "
                      "mode Market Sale, holding 1.2 % -> 1.0 %", text)
        self.assertNotIn("stale", text)
        code, text, _ = run(["insider", "--symbols", "RELIANCE", "--offline", "nse", "--now", "2026-12-20 08:30",
                             "--dry-run"])
        self.assertIn("NSE's insider-trading feed looks stale", text)
        self.assertIn("corporate-filings-insider-trading in a browser", text)

    def test_new_shows_each_item_once(self):
        code, text, _ = run(["new", "--symbols", "RELIANCE", "--offline", "nse", "--now", "2026-12-02 08:30"])
        self.assertEqual(code, 0)
        self.assertIn("RELIANCE", text)
        code, text, _ = run(["new", "--symbols", "RELIANCE", "--offline", "nse", "--now", "2026-12-02 09:00"])
        self.assertEqual(code, 1)
        self.assertIn("Nothing new for RELIANCE.", text)
        code, _, err = run(["pledges", "--offline", "nse", "--watchlist", "none", "--plan", "none", "--portfolio", "none"])
        self.assertEqual(code, 2)
        self.assertIn("no symbols", err)


class SkillDoc(unittest.TestCase):
    def test_skill_md(self):
        with open(os.path.join(ROOT, "trader-insider", "SKILL.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertTrue(text.startswith("---\nname: trader-insider\n"))
        low = " ".join(text.lower().split())
        for must in ("bulk", "block", "pledge", "promoter", "insider", "sebi", "pit", "stale", "not financial advice",
                     "public"):
            self.assertIn(must, low)
        for never in ("pelosi", "congress", "house clerk", "tsla"):
            self.assertNotIn(never, low)


if __name__ == "__main__":
    unittest.main()
