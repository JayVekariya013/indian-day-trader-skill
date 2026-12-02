#!/usr/bin/env python3
"""Quarterly results for trader-analyst (NSE). Standard library only.

Two sources, kept apart:

    python3 facts.py add https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_..._iXBRL_WEB.html
    python3 facts.py add saved-filing.html another.html   # files you saved from nseindia.com
    python3 facts.py yahoo RELIANCE                       # Yahoo's quarterly fundamentals (when Yahoo is reachable)
    python3 facts.py show RELIANCE                        # quarters, margins, growth, trailing twelve months
    python3 facts.py show RELIANCE --standalone --json
    python3 facts.py list                                 # what is stored

  add    reads an NSE "Integrated Filing" results page (the HTML on nsearchives.nseindia.com
         that NSE renders from the company's XBRL): symbol, company, the reporting period,
         standalone or consolidated, audited or not, the rounding (lakhs, crores...) and the
         income statement for the quarter: revenue from operations, other income, total
         expenses, finance costs, depreciation, profit before tax, tax, profit for the
         period, profit to the owners, basic and diluted EPS. Amounts are turned into
         rupees. NSE's open files do not say which filing belongs to which company and
         quarter: find it on nseindia.com (Corporate filings > Financial results) in your
         own browser and give its link, or save the page and give the file.
  yahoo  Yahoo Finance's fundamentals time series for <SYMBOL>.NS: quarterly total revenue,
         net income, pretax income and diluted EPS. Unofficial, free; coverage of Indian
         companies can be thin. Some networks block Yahoo.
  show   one table per source and basis: each quarter, the same quarter a year earlier
         when it is stored, the quarter before, net and pre-tax margins, and the trailing
         twelve months when four quarters in a row are stored.

The store is trader/state/results.json: one record per company, source, basis and
quarter, so filings you add over time build the history. A later filing for the same
quarter (a revision) replaces the earlier one.

Filed numbers, not opinions: this never says a stock is cheap, dear, a buy or a sell.
"""

import argparse
import datetime
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import market_in as mkt  # noqa: E402  the NSE calendar and symbols (shared by every skill)

NSE_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36 "
          "indian-day-trader-skill/1.0")   # NSE's archive drops requests that do not look like a browser
UA = "Mozilla/5.0 (compatible; indian-day-trader-skill/1.0; +https://github.com/JayVekariya013/indian-day-trader-skill)"
YAHOO_TS = ("https://%s.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/%s"
            "?symbol=%s&type=%s&period1=%d&period2=%d")
YAHOO_TYPES = {"quarterlyTotalRevenue": "revenue", "quarterlyNetIncome": "net_profit",
               "quarterlyPretaxIncome": "pbt", "quarterlyDilutedEPS": "eps_diluted"}
ROUNDING = {"actual": 1.0, "units": 1.0, "rupees": 1.0, "thousands": 1e3, "lakhs": 1e5, "lakh": 1e5,
            "millions": 1e6, "crores": 1e7, "crore": 1e7, "billions": 1e9}
# label (lower case, spaces squeezed) -> field. The first match in the income statement wins.
LABELS = [
    ("revenue", ("revenue from operations",)),
    ("other_income", ("other income",)),
    ("total_income", ("total income",)),
    ("finance_costs", ("finance costs",)),
    ("depreciation", ("depreciation, depletion and amortisation expense", "depreciation and amortisation expense",
                      "depreciation and amortization expense")),
    ("total_expenses", ("total expenses",)),
    ("pbt", ("total profit before tax", "profit before tax")),
    ("tax", ("total tax expenses", "total tax expense")),
    ("net_profit", ("total profit (loss) for period", "total profit (loss) for the period",
                    "net profit (loss) for the period", "profit (loss) for the period",
                    "net profit loss for the period from continuing operations")),
    ("profit_owners", ("profit or loss, attributable to owners of parent",)),
    ("eps_basic", ("basic earnings (loss) per share from continuing and discontinued operations",
                   "basic earnings (loss) per share from continuing operations")),
    ("eps_diluted", ("diluted earnings (loss) per share from continuing and discontinued operations",
                     "diluted earnings (loss) per share from continuing operations")),
]
PER_SHARE = {"eps_basic", "eps_diluted"}


class FactsError(Exception):
    pass


# ---------------------------------------------------------------- fetching

def fetch(url, nse=True, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": NSE_UA if nse else UA, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise FactsError("HTTP %d for %s" % (e.code, url.split("?")[0]))
    except (urllib.error.URLError, OSError) as e:
        raise FactsError("could not reach %s: %s" % (url.split("/")[2], getattr(e, "reason", e)))


def read_source(src):
    if re.match(r"^https?://", src):
        host = src.split("/")[2]
        if not host.endswith("nseindia.com"):
            raise FactsError("add takes an NSE filing link (nsearchives.nseindia.com) or a saved file, not %s" % host)
        return fetch(src), src
    if not os.path.isfile(src):
        raise FactsError("no file %s" % src)
    with open(src, encoding="utf-8", errors="replace") as fh:
        return fh.read(), os.path.abspath(src)


# ---------------------------------------------------------------- the NSE integrated filing

def table_rows(page):
    """HTML -> [[cell text, ...]] for every table row."""
    rows = []
    for r in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S | re.I):
        cells = [" ".join(html.unescape(re.sub(r"<[^>]+>", " ", c)).split())
                 for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, re.S | re.I)]
        if any(cells):
            rows.append(cells)
    return rows


def number(text):
    """'58,68,929.00' -> 5868929.0; '(41,871.00)' -> -41871.0; '' -> None."""
    t = (text or "").replace(",", "").strip()
    neg = t.startswith("(") and t.endswith(")")
    t = t.strip("()").strip()
    try:
        v = float(t)
    except ValueError:
        return None
    return -v if neg else v


def labelled(rows):
    """[(label lower, [values])]: leading row numbers ("3", "(a)", "A", "ii") and empty cells are dropped."""
    out = []
    for cells in rows:
        cells = list(cells)
        while len(cells) > 1 and (cells[0] == "" or re.match(r"^(?:\(?[a-z]{1,3}\)?|\d{1,2}|[A-D])$", cells[0], re.I)) \
                and not re.match(r"^[\d,().-]+$", cells[1] or "x"):
            cells = cells[1:]
        if cells:
            out.append((" ".join(cells[0].lower().split()), cells[1:]))
    return out


def ddmmyyyy(text):
    """'30-09-2025' or '30-Sep-2025' -> date, else None."""
    for fmt in ("%d-%m-%Y", "%d-%b-%Y"):
        try:
            return datetime.datetime.strptime((text or "").strip().title(), fmt).date()
        except ValueError:
            continue
    return None


def parse_filing(page, source=""):
    """An NSE integrated-filing results page -> {symbol, company, basis, audited, rounding, period: {...}}."""
    rows = labelled(table_rows(page))
    info = {}
    for label, vals in rows:
        v = vals[0] if vals else ""
        if label == "nse symbol" and v:
            info.setdefault("symbol", v.upper())
        elif label == "name of company" and v:
            info.setdefault("company", v)
        elif label == "level of rounding used in financial results" and v:
            info.setdefault("rounding", v)
        elif label == "description of presentation currency" and v:
            info.setdefault("currency", v)
    if not info.get("symbol"):
        raise FactsError("not an NSE integrated-filing results page (no NSE Symbol row)")
    currency = info.get("currency", "INR").upper()
    if not currency.startswith("INR"):
        raise FactsError("the filing is in %s, not rupees" % info["currency"])
    if "ACTUAL" in currency:
        scale, info["rounding"] = 1.0, "Actuals"          # 'INR (in Actuals)' beats the rounding row
    else:
        scale = ROUNDING.get(str(info.get("rounding", "")).strip().lower())
    if scale is None:
        raise FactsError("unknown rounding %r in the filing" % info.get("rounding"))
    # the income statement: the first block that starts with the reporting period and holds revenue
    start = None
    for k, (label, vals) in enumerate(rows):
        if label == "date of start of reporting period" and vals and \
                any(l == "revenue from operations" for l, _ in rows[k:k + 12]):
            start = k
            break
    if start is None:
        raise FactsError("no income statement (revenue from operations) in the filing")
    starts = [ddmmyyyy(v) for v in rows[start][1]]
    block = {}
    for label, vals in rows[start + 1:]:
        if label == "date of start of reporting period":
            break
        if not any(block.get(label) or []):           # keep the first row that has numbers in it
            block[label] = vals
    ends = [ddmmyyyy(v) for v in block.get("date of end of reporting period", [])]
    if not starts or not ends or not starts[0] or not ends[0]:
        raise FactsError("the filing's reporting period is unreadable")
    basis = (block.get("nature of report standalone or consolidated") or [""])[0].lower()
    audited = (block.get("whether results are audited or unaudited") or [""])[0]
    period = {"start": starts[0].isoformat(), "end": ends[0].isoformat(),
              "months": int(round((ends[0] - starts[0]).days / 30.44))}
    for field, names in LABELS:
        for n in names:
            if n in block and block[n]:
                v = number(block[n][0])
                if v is not None:
                    period[field] = v if field in PER_SHARE else round(v * scale, 2)
                break
    if "revenue" not in period:
        raise FactsError("no revenue from operations figure for the quarter")
    return {"symbol": info["symbol"], "company": info.get("company", ""),
            "basis": "consolidated" if basis.startswith("consolidated") else "standalone",
            "audited": audited, "rounding": info.get("rounding"), "source": "nse", "link": source,
            "period": period}


# ---------------------------------------------------------------- Yahoo fundamentals

def parse_yahoo(text, symbol):
    """Yahoo's fundamentals time series JSON -> [{end, months: 3, revenue, net_profit, pbt, eps_diluted}]."""
    try:
        doc = json.loads(text)
        results = doc["timeseries"]["result"] or []
    except (ValueError, KeyError, TypeError):
        raise FactsError("Yahoo's fundamentals answer for %s is not the shape this tool knows" % symbol)
    by_end = {}
    for r in results:
        typ = ((r.get("meta") or {}).get("type") or [None])[0]
        field = YAHOO_TYPES.get(typ)
        for pt in (r.get(typ) or []) if field else []:
            if not pt or not pt.get("asOfDate"):
                continue
            raw = ((pt.get("reportedValue") or {}).get("raw"))
            if raw is None:
                continue
            if pt.get("currencyCode") not in (None, "INR"):
                raise FactsError("Yahoo reports %s in %s, not rupees" % (symbol, pt.get("currencyCode")))
            by_end.setdefault(pt["asOfDate"], {"end": pt["asOfDate"], "months": 3})[field] = float(raw)
    if not by_end:
        raise FactsError("Yahoo has no quarterly figures for %s" % symbol)
    return [by_end[k] for k in sorted(by_end)]


def fetch_yahoo(symbol, now=None):
    now = now or time.time()
    path = mkt.yahoo_path(symbol)
    types = ",".join(YAHOO_TYPES)
    last = None
    for host in ("query2", "query1"):
        try:
            return fetch(YAHOO_TS % (host, path, path, types, int(now) - 3 * 366 * 86400, int(now)), nse=False)
        except FactsError as e:
            last = e
            if "could not reach" in str(e):
                break
    raise last


# ---------------------------------------------------------------- the store

def load_store(path):
    if path and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)
        except ValueError as e:
            raise FactsError("%s is not valid JSON: %s" % (path, e))
    return {"companies": {}}


def save_store(path, store):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(store, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def put(store, symbol, company, source, basis, period, meta=None):
    """Store one period; a later one for the same end date and length replaces it. Returns 'added' or 'replaced'."""
    c = store.setdefault("companies", {}).setdefault(symbol, {"company": company, "series": {}})
    if company:
        c["company"] = company
    key = "%s/%s" % (source, basis)
    rows = c["series"].setdefault(key, [])
    rec = dict(period, **(meta or {}))
    for i, r in enumerate(rows):
        if r["end"] == rec["end"] and r.get("months") == rec.get("months"):
            rows[i] = rec
            return "replaced"
    rows.append(rec)
    rows.sort(key=lambda r: r["end"])
    return "added"


# ---------------------------------------------------------------- the analysis

def fiscal_label(end):
    """2025-09-30 -> 'Q2 FY26' (the Indian fiscal year runs April to March)."""
    d = datetime.date.fromisoformat(end)
    fy = d.year + 1 if d.month >= 4 else d.year
    q = {6: 1, 9: 2, 12: 3, 3: 4}.get(d.month)
    return ("Q%d FY%02d" % (q, fy % 100)) if q else "to %s" % end


def pct(a, b):
    """Growth from b to a in percent; from a loss, the change measured against the loss's size."""
    if a is None or b in (None, 0):
        return None
    return round((a - b) / abs(b) * 100, 1)


def margin(part, whole):
    if part is None or not whole:
        return None
    return round(part / whole * 100, 1)


def year_before(end):
    d = datetime.date.fromisoformat(end)
    try:
        return d.replace(year=d.year - 1).isoformat()
    except ValueError:                      # 29 February
        return d.replace(year=d.year - 1, day=28).isoformat()


def analyse(rows):
    """3-month rows (oldest first) -> the same rows with margins and growth, and the trailing twelve months."""
    q = [r for r in rows if r.get("months") == 3]
    by_end = {r["end"]: r for r in q}
    out = []
    for i, r in enumerate(q):
        year_ago = by_end.get(year_before(r["end"]))
        prev = q[i - 1] if i and (datetime.date.fromisoformat(r["end"]) -
                                  datetime.date.fromisoformat(q[i - 1]["end"])).days < 100 else None
        a = dict(r, quarter=fiscal_label(r["end"]), net_margin=margin(r.get("net_profit"), r.get("revenue")),
                 pbt_margin=margin(r.get("pbt"), r.get("revenue")))
        if r.get("revenue") and r.get("pbt") is not None and r.get("finance_costs") is not None \
                and r.get("depreciation") is not None:
            ebitda = r["pbt"] + r["finance_costs"] + r["depreciation"] - (r.get("other_income") or 0)
            a["ebitda"] = round(ebitda, 2)
            a["ebitda_margin"] = margin(ebitda, r["revenue"])
        for k in ("revenue", "net_profit", "eps_diluted"):
            a[k + "_yoy"] = pct(r.get(k), (year_ago or {}).get(k))
            a[k + "_qoq"] = pct(r.get(k), (prev or {}).get(k))
        out.append(a)
    ttm = None
    if len(q) >= 4:
        last4 = q[-4:]
        span = (datetime.date.fromisoformat(last4[-1]["end"]) - datetime.date.fromisoformat(last4[0]["end"])).days
        if span < 300:
            ttm = {"to": last4[-1]["end"]}
            for k in ("revenue", "net_profit", "eps_diluted"):
                vals = [r.get(k) for r in last4]
                ttm[k] = round(sum(vals), 2) if all(v is not None for v in vals) else None
    return out, ttm


def crore(x):
    if x is None:
        return "n/a"
    if abs(x) >= 100 * mkt.CRORE:
        return "Rs %s cr" % "{:,.0f}".format(x / mkt.CRORE)
    return "Rs %s cr" % "{:,.2f}".format(x / mkt.CRORE)


def signed(x):
    return "n/a" if x is None else "%+.1f%%" % x


def plain_pct(x):
    return "n/a" if x is None else "%.1f%%" % x


def report(symbol, company, key, rows, ttm, quarters=8):
    source, basis = key.split("/")
    lines = ["%s (%s), %s, %s: quarter by quarter" % (symbol, company or "?", basis,
                                                    "NSE filings" if source == "nse" else "Yahoo fundamentals")]
    head = "  %-8s %-11s %17s %8s %8s %15s %8s %7s %7s %8s"
    lines.append(head % ("quarter", "ended", "revenue", "YoY", "QoQ", "net profit", "YoY", "net m", "PBT m", "EPS"))
    for r in rows[-quarters:]:
        lines.append(head % (r["quarter"], r["end"], crore(r.get("revenue")), signed(r.get("revenue_yoy")),
                             signed(r.get("revenue_qoq")), crore(r.get("net_profit")), signed(r.get("net_profit_yoy")),
                             plain_pct(r.get("net_margin")), plain_pct(r.get("pbt_margin")),
                             ("%.2f" % r["eps_diluted"]) if r.get("eps_diluted") is not None else "n/a"))
    last = rows[-1] if rows else None
    if last and last.get("ebitda_margin") is not None:
        lines.append("  EBITDA %s (%.1f %% of revenue): profit before tax + finance costs + depreciation - other income"
                     % (crore(last["ebitda"]), last["ebitda_margin"]))
    if ttm:
        lines.append("  Last four quarters to %s: revenue %s, net profit %s, diluted EPS %s."
                     % (ttm["to"], crore(ttm["revenue"]), crore(ttm["net_profit"]),
                        "%.2f" % ttm["eps_diluted"] if ttm.get("eps_diluted") is not None else "n/a"))
    notes = []
    if last and last.get("revenue_yoy") is None:
        notes.append("no year-ago quarter stored: add that filing to see growth")
    if last and last.get("net_profit") is not None and last.get("pbt") is not None and last["net_profit"] > last["pbt"]:
        notes.append("profit after tax is above profit before tax: a tax credit or a one-off is inside it")
    if last and last.get("audited"):
        notes.append("latest quarter %s" % last["audited"].lower())
    for n in notes:
        lines.append("  note: " + n)
    return lines


# ---------------------------------------------------------------- commands

def cmd_add(a):
    store = load_store(a.store)
    for src in a.sources:
        page, where = read_source(src)
        f = parse_filing(page, where)
        p = f["period"]
        if p["months"] != 3:
            print("%s: the filing's first column covers %d months (%s to %s), not a quarter: stored, not in the "
                  "quarter table." % (f["symbol"], p["months"], p["start"], p["end"]))
        how = put(store, f["symbol"], f["company"], "nse", f["basis"], p,
                  {"audited": f["audited"], "rounding": f["rounding"], "link": f["link"]})
        span = "quarter ended %s (%s)" % (p["end"], fiscal_label(p["end"])) if p["months"] == 3 else \
            "%d months ended %s" % (p["months"], p["end"])
        print("%s %s: %s, %s, %s: revenue %s, net profit %s, diluted EPS %s."
              % (how.capitalize(), f["symbol"], f["company"], f["basis"], span,
                 crore(p.get("revenue")), crore(p.get("net_profit")),
                 "%.2f" % p["eps_diluted"] if p.get("eps_diluted") is not None else "n/a"))
    save_store(a.store, store)
    return 0


def cmd_yahoo(a):
    store = load_store(a.store)
    code = 0
    for sym in [mkt.plain_symbol(s) for s in a.symbols]:
        try:
            if a.offline:
                with open(os.path.join(a.offline, "yahoo-fundamentals-%s.json" % sym), encoding="utf-8") as fh:
                    text = fh.read()
            else:
                text = fetch_yahoo(sym)
            rows = parse_yahoo(text, sym)
        except (FactsError, OSError) as e:
            print("facts.py: %s: %s" % (sym, e), file=sys.stderr)
            code = 1
            continue
        for r in rows:
            put(store, sym, None, "yahoo", "as reported", r)
        print("%s: %d quarter%s from Yahoo (%s to %s)." % (sym, len(rows), "" if len(rows) == 1 else "s",
                                                           rows[0]["end"], rows[-1]["end"]))
    save_store(a.store, store)
    return code


def cmd_show(a):
    store = load_store(a.store)
    sym = mkt.plain_symbol(a.symbol)
    c = (store.get("companies") or {}).get(sym)
    if not c:
        raise FactsError("no results stored for %s: add an NSE filing (facts.py add LINK) or try facts.py yahoo %s"
                         % (sym, sym))
    want = "standalone" if a.standalone else "consolidated"
    keys = [k for k in sorted(c["series"]) if k == "nse/" + want or k.startswith("yahoo/")]
    if not keys:
        raise FactsError("no %s results stored for %s (stored: %s)" % (want, sym, ", ".join(sorted(c["series"]))))
    out, lines = {}, []
    for key in keys:
        rows, ttm = analyse(c["series"][key])
        if not rows:
            continue
        out[key] = {"quarters": rows, "ttm": ttm}
        lines += report(sym, c.get("company"), key, rows, ttm, a.quarters) + [""]
    if a.json:
        print(json.dumps({"symbol": sym, "company": c.get("company"), "series": out}, indent=2))
    else:
        print("\n".join(lines + ["Figures as filed (NSE) or as Yahoo reports them; growth needs the same quarter a "
                                 "year earlier stored. Not financial advice."]))
    return 0


def cmd_list(a):
    store = load_store(a.store)
    comps = store.get("companies") or {}
    if not comps:
        print("Nothing stored yet. facts.py add <NSE filing link or file>, or facts.py yahoo SYMBOL.")
        return 1
    for sym in sorted(comps):
        for key, rows in sorted(comps[sym]["series"].items()):
            print("%-12s %-24s %2d period%s, %s to %s" % (sym, key, len(rows), "" if len(rows) == 1 else "s",
                                                          rows[0]["end"], rows[-1]["end"]))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Quarterly results from NSE filings and Yahoo (trader-analyst).")
    ap.add_argument("--store", default="trader/state/results.json")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("add", help="add NSE integrated-filing results (links or saved files)")
    p.add_argument("sources", nargs="+")
    p = sub.add_parser("yahoo", help="add Yahoo's quarterly fundamentals")
    p.add_argument("symbols", nargs="+")
    p.add_argument("--offline", metavar="DIR", help="read yahoo-fundamentals-<SYMBOL>.json from DIR")
    p = sub.add_parser("show", help="the quarter table for a symbol")
    p.add_argument("symbol")
    p.add_argument("--standalone", action="store_true", help="standalone instead of consolidated")
    p.add_argument("--quarters", type=int, default=8)
    p.add_argument("--json", action="store_true")
    sub.add_parser("list", help="what is stored")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        return {"add": cmd_add, "yahoo": cmd_yahoo, "show": cmd_show, "list": cmd_list}[a.cmd](a)
    except FactsError as e:
        print("facts.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
