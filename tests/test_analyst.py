"""trader-analyst tests. Fixtures in tests/fixtures/trader-analyst/ are REAL public NSE "Integrated
Filing" results pages, as nsearchives.nseindia.com served them on 2026-12-02:

TATASTEEL-Q2FY26-consolidated.html   Tata Steel, quarter ended 2025-09-30, in lakhs
AEGISVOPAK-Q4FY25-consolidated.html  Aegis Vopak Terminals, quarter ended 2025-03-31, "INR (in Actuals)"
VALUE360-H2FY26-consolidated.html    Value 360 Communications, a non-Ind AS half-year filing

The growth tests use SYNTHETIC quarters built in code, and the Yahoo tests a synthetic answer in the
shape of Yahoo's fundamentals time series (not run live: Yahoo is blocked where this was built)."""

import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load, FIX, ROOT

facts = load("trader-analyst", "facts")
ADIR = os.path.join(FIX, "trader-analyst")


def page(name):
    with open(os.path.join(ADIR, name), encoding="utf-8") as fh:
        return fh.read()


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = facts.main(argv)
    return code, out.getvalue(), err.getvalue()


def quarter(end, revenue, net, eps, months=3):
    return {"end": end, "months": months, "revenue": revenue, "net_profit": net, "eps_diluted": eps}


def yahoo_doc(points, currency="INR"):
    res = []
    for typ, vals in points.items():
        res.append({"meta": {"symbol": ["RELIANCE.NS"], "type": [typ]}, "timestamp": [0] * len(vals),
                    typ: [{"asOfDate": d, "periodType": "3M", "currencyCode": currency,
                           "reportedValue": {"raw": v, "fmt": str(v)}} for d, v in vals]})
    return json.dumps({"timeseries": {"result": res, "error": None}})


class NseFilings(unittest.TestCase):
    def test_tata_steel_in_lakhs(self):
        f = facts.parse_filing(page("TATASTEEL-Q2FY26-consolidated.html"))
        p = f["period"]
        self.assertEqual((f["symbol"], f["company"], f["basis"], f["audited"], f["rounding"]),
                         ("TATASTEEL", "TATA STEEL LIMITED", "consolidated", "Unaudited", "Lakhs"))
        self.assertEqual((p["start"], p["end"], p["months"]), ("2025-07-01", "2025-09-30", 3))
        self.assertEqual((p["revenue"], p["net_profit"], p["profit_owners"], p["pbt"]),
                         (586892900000.0, 31830900000.0, 31017500000.0, 41717200000.0))
        self.assertEqual((p["finance_costs"], p["depreciation"], p["other_income"]),
                         (17749600000.0, 28930000000.0, 3635500000.0))
        self.assertEqual((p["eps_basic"], p["eps_diluted"]), (2.49, 2.49))

    def test_actual_rupees_and_month_names(self):
        f = facts.parse_filing(page("AEGISVOPAK-Q4FY25-consolidated.html"))
        p = f["period"]
        self.assertEqual((f["symbol"], f["rounding"], p["start"], p["end"], p["months"]),
                         ("AEGISVOPAK", "Actuals", "2025-01-01", "2025-03-31", 3))
        self.assertEqual((p["revenue"], p["net_profit"]), (1569012000.0, 413388000.0))

    def test_a_non_ind_as_half_year(self):
        f = facts.parse_filing(page("VALUE360-H2FY26-consolidated.html"))
        p = f["period"]
        self.assertEqual((f["symbol"], p["months"], p["revenue"], p["net_profit"]),
                         ("VALUE360", 6, 358385000.0, 50249000.0))

    def test_numbers_and_refusals(self):
        self.assertEqual(facts.number("58,68,929.00"), 5868929.0)
        self.assertEqual(facts.number("(41,871.00)"), -41871.0)
        self.assertIsNone(facts.number(""))
        with self.assertRaises(facts.FactsError):
            facts.parse_filing("<html><table><tr><td>hello</td></tr></table></html>")
        with self.assertRaises(facts.FactsError) as cm:
            facts.read_source("https://example.com/results.html")
        self.assertIn("NSE filing link", str(cm.exception))


class Analysis(unittest.TestCase):
    def test_fiscal_quarters(self):
        self.assertEqual([facts.fiscal_label(d) for d in ("2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31")],
                         ["Q1 FY26", "Q2 FY26", "Q3 FY26", "Q4 FY26"])

    def test_growth_margins_and_ttm(self):
        cr = 1e7
        rows = [quarter("2024-09-30", 1000 * cr, 80 * cr, 2.0), quarter("2024-12-31", 1050 * cr, 90 * cr, 2.2),
                quarter("2025-03-31", 1100 * cr, -20 * cr, -0.5), quarter("2025-06-30", 1150 * cr, 100 * cr, 2.5),
                quarter("2025-09-30", 1200 * cr, 96 * cr, 2.4)]
        out, ttm = facts.analyse(rows)
        last = out[-1]
        self.assertEqual((last["quarter"], last["revenue_yoy"], last["revenue_qoq"], last["net_profit_yoy"],
                          last["net_margin"]), ("Q2 FY26", 20.0, 4.3, 20.0, 8.0))
        self.assertEqual(out[3]["net_profit_qoq"], 600.0)              # from a loss of 20 to a profit of 100
        self.assertEqual(ttm, {"to": "2025-09-30", "revenue": 4500 * cr, "net_profit": 266 * cr, "eps_diluted": 6.6})
        out, ttm = facts.analyse(rows[:3])
        self.assertIsNone(ttm)
        self.assertIsNone(out[-1]["revenue_yoy"])

    def test_the_store_replaces_a_revised_quarter(self):
        store = {"companies": {}}
        self.assertEqual(facts.put(store, "X", "X Ltd", "nse", "consolidated", quarter("2025-09-30", 1, 1, 1)), "added")
        self.assertEqual(facts.put(store, "X", None, "nse", "consolidated", quarter("2025-09-30", 2, 1, 1)), "replaced")
        self.assertEqual(store["companies"]["X"]["series"]["nse/consolidated"][0]["revenue"], 2)
        self.assertEqual(store["companies"]["X"]["company"], "X Ltd")


class Yahoo(unittest.TestCase):
    def test_parse(self):
        doc = yahoo_doc({"quarterlyTotalRevenue": [("2025-06-30", 2.5e12), ("2025-09-30", 2.6e12)],
                         "quarterlyNetIncome": [("2025-09-30", 1.9e11)], "quarterlyDilutedEPS": [("2025-09-30", 14.1)]})
        rows = facts.parse_yahoo(doc, "RELIANCE")
        self.assertEqual(rows, [{"end": "2025-06-30", "months": 3, "revenue": 2.5e12},
                                {"end": "2025-09-30", "months": 3, "revenue": 2.6e12, "net_profit": 1.9e11,
                                 "eps_diluted": 14.1}])
        with self.assertRaises(facts.FactsError):
            facts.parse_yahoo(yahoo_doc({"quarterlyTotalRevenue": [("2025-06-30", 1.0)]}, "USD"), "RELIANCE")
        with self.assertRaises(facts.FactsError):
            facts.parse_yahoo('{"timeseries": {"result": []}}', "RELIANCE")


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.d)

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.d)

    def test_add_show_list(self):
        code, text, err = run(["add", os.path.join(ADIR, "TATASTEEL-Q2FY26-consolidated.html")])
        self.assertEqual(code, 0, err)
        self.assertIn("Added TATASTEEL: TATA STEEL LIMITED, consolidated, quarter ended 2025-09-30 (Q2 FY26): revenue "
                      "Rs 58,689 cr, net profit Rs 3,183 cr, diluted EPS 2.49.", text)
        code, text, _ = run(["show", "tatasteel"])
        self.assertEqual(code, 0)
        self.assertIn("TATASTEEL (TATA STEEL LIMITED), consolidated, NSE filings: quarter by quarter", text)
        self.assertIn("EBITDA Rs 8,476 cr (14.4 % of revenue)", text)
        self.assertIn("note: no year-ago quarter stored", text)
        code, _, err = run(["show", "TATASTEEL", "--standalone"])
        self.assertIn("no standalone results stored for TATASTEEL", err)
        code, text, _ = run(["add", os.path.join(ADIR, "VALUE360-H2FY26-consolidated.html")])
        self.assertIn("covers 6 months", text)
        self.assertIn("6 months ended 2026-03-31", text)
        code, text, _ = run(["list"])
        self.assertIn("TATASTEEL    nse/consolidated", text)
        code, _, err = run(["show", "NOPE"])
        self.assertIn("no results stored for NOPE", err)

    def test_yahoo_offline(self):
        os.mkdir("y")
        with open(os.path.join("y", "yahoo-fundamentals-RELIANCE.json"), "w") as fh:
            fh.write(yahoo_doc({"quarterlyTotalRevenue": [("2024-09-30", 2.3e12), ("2025-09-30", 2.6e12)],
                                "quarterlyNetIncome": [("2024-09-30", 1.6e11), ("2025-09-30", 1.9e11)]}))
        code, text, err = run(["yahoo", "RELIANCE", "--offline", "y"])
        self.assertEqual(code, 0, err)
        self.assertIn("RELIANCE: 2 quarters from Yahoo (2024-09-30 to 2025-09-30).", text)
        code, text, _ = run(["show", "RELIANCE", "--json"])
        q = json.loads(text)["series"]["yahoo/as reported"]["quarters"][-1]
        self.assertEqual((q["revenue_yoy"], q["net_profit_yoy"]), (13.0, 18.8))


class SkillDoc(unittest.TestCase):
    def test_skill_md(self):
        with open(os.path.join(ROOT, "trader-analyst", "SKILL.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertTrue(text.startswith("---\nname: trader-analyst\n"))
        low = " ".join(text.lower().split())
        for must in ("nse", "integrated filing", "consolidated", "standalone", "lakh", "crore", "yahoo", "fy",
                     "not financial advice"):
            self.assertIn(must, low)
        for never in ("sec edgar", "10-q", "8-k", "tsla", "user-agent with your name"):
            self.assertNotIn(never, low)


if __name__ == "__main__":
    unittest.main()
