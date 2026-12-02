#!/usr/bin/env python3
"""Insider, deal and pledge tracker for trader-insider (NSE). Standard library only.

Reads what the NSE publishes openly about who is buying and selling:

    python3 insider.py deals                       # today's bulk and block deals, biggest first
    python3 insider.py deals --symbols RELIANCE TCS
    python3 insider.py pledges                     # new shareholding filings: promoter holding and pledges
    python3 insider.py insider                     # SEBI insider-trading (PIT) disclosures
    python3 insider.py new                         # all three, only what is new since the last check

  deals     https://nsearchives.nseindia.com/content/equities/bulk.csv and block.csv:
            every bulk deal (a client trading more than 0.5 % of a company's shares in a
            day) and block deal (a single trade of Rs 10 crore or more in the block
            window) from the last trading day: client, buy or sell, quantity, price.
  pledges   https://nsearchives.nseindia.com/content/RSS/Shareholding_Pattern.xml and each
            filing's XBRL: the promoter group's holding and how much of it is pledged,
            and the change since the last filing this tool saw for that symbol.
  insider   https://nsearchives.nseindia.com/content/RSS/Insider_Trading.xml and each
            disclosure's XBRL: who (promoter, director, KMP...), buy or sell, how many
            shares, the value, the mode (market, ESOP, gift...), the dates and the holding
            before and after. When the feed has nothing from the last 7 days it says it
            looks stale and gives the manual route (NSE's insider-trading page in a browser).

Your symbols: --symbols, else the watchlist, the plan and the paper portfolio. deals
shows every deal with yours marked; pledges and insider show only yours (--all for
every company). Filings name the company, not the symbol: they are matched by company
name in trader/universe.txt (trader-scanner) or by the NSE symbol inside the XBRL.

State: trader/state/insider.json remembers what was shown (60 days) and each symbol's
last promoter holding, so `new` shows each item once. --offline DIR reads bulk.csv,
block.csv, nse-shp.xml, nse-insider.xml and the XBRL files (named as in their links).

All of this is public and after the fact: a bulk deal is reported after the session, a
shareholding pattern after the quarter, an insider disclosure within days. It is a
reason to look at a chart, not a signal to trade. Not financial advice.
"""

import argparse
import csv
import datetime as _dt
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import market_in as mkt  # noqa: E402  the NSE clock, calendar and symbols (shared by every skill)

ARCHIVE = "https://nsearchives.nseindia.com/content/"
BULK_URL = ARCHIVE + "equities/bulk.csv"
BLOCK_URL = ARCHIVE + "equities/block.csv"
SHP_FEED = ARCHIVE + "RSS/Shareholding_Pattern.xml"
PIT_FEED = ARCHIVE + "RSS/Insider_Trading.xml"
PIT_PAGE = "https://www.nseindia.com/companies-listing/corporate-filings-insider-trading"
NSE_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36 "
          "indian-day-trader-skill/1.0")   # NSE's archive drops requests that do not look like a browser
KEEP_DAYS = 60
STALE_DAYS = 7
HIGH_PLEDGE = 0.25   # a quarter or more of the promoter holding pledged is flagged
SUFFIX = re.compile(r"\b(limited|ltd|private|pvt|the|india|company|co|corporation|corp|inc)\b")


class InsiderError(Exception):
    pass


# ---------------------------------------------------------------- inputs

def load_json(path):
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    return None


def watch_from_files(portfolio, watchlist, plan):
    out = set()
    for h in (load_json(watchlist) or {}).get("hits", []):
        if h.get("symbol"):
            out.add(mkt.plain_symbol(h["symbol"]))
    pl = load_json(plan) or {}
    if pl.get("symbol"):
        out.add(mkt.plain_symbol(pl["symbol"]))
    for p in (load_json(portfolio) or {}).get("positions", []):
        if p.get("symbol") or p.get("ticker"):
            out.add(mkt.plain_symbol(p.get("symbol") or p.get("ticker")))
    return out


def read_names(path):
    out = {}
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            for ln in fh:
                parts = [p.strip() for p in ln.rstrip("\n").split("|")]
                if len(parts) >= 2 and parts[0] and not parts[0].startswith("#"):
                    out[parts[0].upper()] = parts[1]
    return out


def name_key(name):
    s = (name or "").lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return " ".join(SUFFIX.sub(" ", s).split())


class Fetcher(object):
    def __init__(self, offline=None, pause=0.3):
        self.offline = offline
        self.pause = pause
        self._last = 0.0

    def get(self, url, name=None):
        name = name or url.rsplit("/", 1)[-1]
        if self.offline:
            path = os.path.join(self.offline, name)
            if not os.path.isfile(path):
                raise InsiderError("offline: no file %s" % path)
            with open(path, "rb") as fh:
                return fh.read()
        gap = time.time() - self._last
        if gap < self.pause:
            time.sleep(self.pause - gap)
        self._last = time.time()
        req = urllib.request.Request(url, headers={"User-Agent": NSE_UA, "Accept": "*/*"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            raise InsiderError("HTTP %s for %s" % (exc.code, url.rsplit("/", 1)[-1]))
        except (urllib.error.URLError, OSError) as exc:
            raise InsiderError("could not reach nsearchives.nseindia.com: %s" % getattr(exc, "reason", exc))


def _f(x):
    try:
        return float(str(x).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def crore(x):
    """Rupees in crore for big amounts, plain rupees under a crore."""
    if x < mkt.CRORE:
        return mkt.inr(x, 0)
    return "Rs %s crore" % ("{:,.2f}".format(x / mkt.CRORE) if x < 100 * mkt.CRORE else "{:,.0f}".format(x / mkt.CRORE))


def fid(*parts):
    return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------- bulk and block deals

def parse_deals(data, kind):
    """bulk.csv / block.csv -> [{date, symbol, name, client, side, qty, price, value, kind}]."""
    text = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
    rows = list(csv.DictReader(io.StringIO(text.lstrip("﻿"))))
    if rows and "Symbol" not in [k.strip() for k in rows[0].keys() if k]:
        raise InsiderError("%s.csv is not NSE's deals file (no Symbol column)" % kind)
    out = []
    for r in rows:
        r = {(k or "").strip(): (v or "").strip() for k, v in r.items()}
        qty, price = _f(r.get("Quantity Traded")), _f(r.get("Trade Price / Wght. Avg. Price"))
        if not r.get("Symbol") or qty is None or price is None:
            continue
        try:
            day = _dt.datetime.strptime(r.get("Date", "").title(), "%d-%b-%Y").date().isoformat()
        except ValueError:
            day = r.get("Date", "")
        out.append({"date": day, "symbol": r["Symbol"].upper(), "name": r.get("Security Name", ""),
                    "client": " ".join(r.get("Client Name", "").split()), "side": r.get("Buy/Sell", "").lower(),
                    "qty": int(qty), "price": price, "value": round(qty * price, 2), "kind": kind,
                    "remarks": r.get("Remarks", "") if r.get("Remarks", "-") != "-" else ""})
    return out


def collect_deals(fetcher, errors):
    deals = []
    for kind, url in (("bulk", BULK_URL), ("block", BLOCK_URL)):
        try:
            deals += parse_deals(fetcher.get(url), kind)
        except InsiderError as exc:
            errors.append("%s deals: %s" % (kind, exc))
    # a block deal is also a bulk deal when it is big enough: NSE lists it in both files. Keep one.
    merged = {}
    for d in deals:
        key = (d["date"], d["symbol"], d["client"], d["side"], d["qty"], d["price"])
        if key in merged:
            merged[key]["kind"] = "block+bulk"
        else:
            merged[key] = d
    deals = sorted(merged.values(), key=lambda d: -d["value"])
    for d in deals:
        d["id"] = fid("deal", d["date"], d["symbol"], d["client"], d["side"], d["qty"], d["price"])
    return deals


def net_by_symbol(deals):
    """{symbol: (bought value, sold value)} over the deals."""
    out = {}
    for d in deals:
        b, s = out.get(d["symbol"], (0.0, 0.0))
        out[d["symbol"]] = (b + d["value"], s) if d["side"] == "buy" else (b, s + d["value"])
    return out


# ---------------------------------------------------------------- RSS feeds and XBRL

def _local(tag):
    return tag.rsplit("}", 1)[-1]


def parse_time(value):
    m = re.match(r"^(\d{1,2})-([A-Za-z]{3})-(\d{4})(?: (\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?$", " ".join((value or "").split()))
    if not m:
        return None
    try:
        d = _dt.datetime.strptime("%s-%s-%s %s:%s:%s" % (m.group(1), m.group(2).title(), m.group(3), m.group(4) or "0",
                                                        m.group(5) or "0", m.group(6) or "0"), "%d-%b-%Y %H:%M:%S")
    except ValueError:
        return None
    return mkt.ist_to_utc(d)


def parse_feed(data, what):
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise InsiderError("the %s feed is not valid XML: %s" % (what, exc))
    out = []
    for it in root.iter("item"):
        get = lambda n: " ".join(((it.find(n).text if it.find(n) is not None else "") or "").split())  # noqa: E731
        out.append({"company": get("title"), "link": get("link"), "description": get("description"),
                    "time": parse_time(get("pubDate"))})
    return out


def xbrl_facts(data):
    """XBRL -> ({context id: {fact: text}}, {context id: [members]})."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise InsiderError("an XBRL filing is not valid XML: %s" % exc)
    members, facts = {}, {}
    for el in root:
        name = _local(el.tag)
        if name == "context":
            members[el.get("id")] = [(m.text or "").strip() for m in el.iter() if _local(m.tag) == "explicitMember"]
        elif el.get("contextRef"):
            facts.setdefault(el.get("contextRef"), {})[name] = (el.text or "").strip()
    return facts, members


def first(facts, key):
    for ctx in facts.values():
        if ctx.get(key):
            return ctx[key]
    return ""


def parse_shp(data):
    """A shareholding-pattern XBRL -> {symbol, company, as_of, promoter_pct, pledged_shares, pledged_pct_of_promoter}."""
    facts, members = xbrl_facts(data)
    out = {"symbol": first(facts, "Symbol").upper(), "company": first(facts, "NameOfTheCompany"),
           "as_of": first(facts, "DateOfAllotment") or first(facts, "DateOfReport")}
    for ctx, mem in members.items():
        if any(m.endswith("ShareholdingOfPromoterAndPromoterGroupMember") for m in mem) and ctx in facts:
            f = facts[ctx]
            pct = _f(f.get("ShareholdingAsAPercentageOfTotalNumberOfShares"))
            pledged = _f(f.get("NumberOfSharesEncumberedUnderPledged"))
            ppct = _f(f.get("EncumberedShareUnderPledgedAsPercentageOfTotalNumberOfShares"))
            if pct is not None:
                out["promoter_pct"] = round(pct * 100, 2)
                out["pledged_shares"] = int(pledged or 0)
                out["pledged_pct_of_promoter"] = round((ppct or 0) * 100, 2)
                break
    if "promoter_pct" not in out:
        raise InsiderError("no promoter-group figures in the shareholding filing for %s"
                           % (out["company"] or "a company"))
    return out


def parse_pit(data):
    """An insider-trading XBRL -> {symbol, company, regulation, rows: [...]}, one row per transaction."""
    facts, members = xbrl_facts(data)
    rows = []
    for ctx in sorted(facts):
        f = facts[ctx]
        if "NameOfThePerson" not in f:
            continue
        rows.append({"person": f.get("NameOfThePerson", ""), "category": f.get("CategoryOfPerson", ""),
                     "instrument": f.get("TypeOfInstrument", ""),
                     "side": (f.get("SecuritiesAcquiredOrDisposedTransactionType") or "").lower(),
                     "qty": int(_f(f.get("SecuritiesAcquiredOrDisposedNumberOfSecurity")) or 0),
                     "value": _f(f.get("SecuritiesAcquiredOrDisposedValueOfSecurity")),
                     "before_pct": _f(f.get("SecuritiesHeldPriorToAcquisitionOrDisposalPercentageOfShareholding")),
                     "after_pct": _f(f.get("SecuritiesHeldPostAcquistionOrDisposalPercentageOfShareholding")),
                     "from": f.get("DateOfAllotmentAdviceOrAcquisitionOfSharesOrSaleOfSharesSpecifyFromDate", ""),
                     "to": f.get("DateOfAllotmentAdviceOrAcquisitionOfSharesOrSaleOfSharesSpecifyToDate", ""),
                     "intimated": f.get("DateOfIntimationToCompany", ""),
                     "mode": f.get("ModeOfAcquisitionOrDisposal", "")})
    return {"symbol": first(facts, "NSESymbol").upper(), "company": first(facts, "NameOfTheCompany"),
            "regulation": first(facts, "RegulationOfInsiderTrading"), "rows": rows}


def match(items, watch, names, show_all):
    """Keep the feed items for your symbols (all with show_all), each with its "symbol" when known."""
    by_name = {name_key(n): s for s, n in names.items() if name_key(n)}
    out = []
    for it in items:
        sym = by_name.get(name_key(it["company"]))
        if show_all or (sym and sym in watch):
            out.append(dict(it, symbol=sym))
    return out


def collect_pledges(fetcher, watch, names, state, errors, show_all=False, limit=40):
    try:
        items = match(parse_feed(fetcher.get(SHP_FEED, "nse-shp.xml"), "shareholding"), watch, names, show_all)
    except InsiderError as exc:
        errors.append("shareholding feed: %s" % exc)
        return []
    last = state.setdefault("promoters", {})
    out = []
    for it in items[:limit]:
        try:
            s = parse_shp(fetcher.get(it["link"]))
        except InsiderError as exc:
            errors.append("%s: %s" % (it["company"], exc))
            continue
        sym = it["symbol"] or s["symbol"] or it["company"]      # the NSE list's symbol wins over the filing's
        prev = last.get(sym)
        s.update(symbol=sym, filed=it["time"], link=it["link"], revised="Revised" in it["description"],
                 id=fid("shp", it["link"]))
        if prev and prev.get("as_of") != s["as_of"]:
            s["promoter_change"] = round(s["promoter_pct"] - prev["promoter_pct"], 2)
            s["pledge_change"] = round(s["pledged_pct_of_promoter"] - prev["pledged_pct_of_promoter"], 2)
            s["prev_as_of"] = prev.get("as_of")
        s["flag"] = s["pledged_pct_of_promoter"] >= HIGH_PLEDGE * 100 or (s.get("pledge_change") or 0) > 0
        out.append(s)
    return out


def collect_insider(fetcher, watch, names, now_utc, errors, show_all=False, limit=40):
    try:
        feed = parse_feed(fetcher.get(PIT_FEED, "nse-insider.xml"), "insider-trading")
    except InsiderError as exc:
        errors.append("insider-trading feed: %s" % exc)
        return [], None
    newest = max((i["time"] for i in feed if i["time"]), default=None)
    stale = newest is None or (now_utc - newest).days >= STALE_DAYS
    out = []
    for it in match(feed, watch, names, show_all)[:limit]:
        try:
            d = parse_pit(fetcher.get(it["link"]))
        except InsiderError as exc:
            errors.append("%s: %s" % (it["company"], exc))
            continue
        d.update(symbol=it["symbol"] or d["symbol"] or it["company"], filed=it["time"], link=it["link"],
                 id=fid("pit", it["link"]))
        out.append(d)
    return out, {"newest": newest, "stale": stale, "items": len(feed)}


# ---------------------------------------------------------------- state and words

def seen_filter(items, state, show_all):
    seen = state.setdefault("seen", {})
    out = []
    for it in items:
        it["new"] = it["id"] not in seen
        if it["new"] or show_all:
            out.append(it)
    return out


def remember(state, items, now_utc):
    seen = state.setdefault("seen", {})
    stamp = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    for it in items:
        seen.setdefault(it["id"], stamp)
    cutoff = (now_utc - _dt.timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    state["seen"] = {k: v for k, v in seen.items() if v >= cutoff}
    state["last_check"] = stamp


def ist(utc):
    return mkt.to_ist(utc).strftime("%Y-%m-%d %H:%M IST") if utc else "time unknown"


def deal_lines(deals, watch, show=25):
    out = []
    if not deals:
        return ["No bulk or block deals in NSE's files."]
    days = sorted({d["date"] for d in deals})
    out.append("%d bulk and block deals on %s (NSE), biggest first%s:"
               % (len(deals), ", ".join(days), "; * = one of your symbols" if watch else ""))
    for d in deals[:show]:
        out.append("%s %-10s %-12s %-4s %12s sh at %10s = %-18s %s"
                   % ("*" if d["symbol"] in watch else " ", d["kind"], d["symbol"], d["side"].upper(),
                      "{:,}".format(d["qty"]), "{:,.2f}".format(d["price"]), crore(d["value"]), d["client"]))
    if len(deals) > show:
        out.append("  ... and %d more (--show N, or --json)." % (len(deals) - show))
    mine = [s for s in sorted({d["symbol"] for d in deals}) if s in watch]
    for s, (b, sold) in sorted(net_by_symbol([d for d in deals if d["symbol"] in mine]).items()):
        out.append("Your %s: bought %s, sold %s in these deals." % (s, crore(b), crore(sold)))
    return out


def pledge_lines(rows):
    out = []
    for s in rows:
        change = ""
        if s.get("prev_as_of"):
            change = " (promoter %+.2f pts, pledged %+.2f pts since %s)" % (s["promoter_change"], s["pledge_change"],
                                                                         s["prev_as_of"])
        out.append("%s %-12s promoters hold %.2f %%, %.2f %% of that pledged (%s shares), as on %s%s%s"
                   % ("!" if s["flag"] else " ", s["symbol"], s["promoter_pct"], s["pledged_pct_of_promoter"],
                      "{:,}".format(s["pledged_shares"]), s["as_of"], change, " [revised filing]" if s["revised"] else ""))
        out.append("      filed %s  %s" % (ist(s["filed"]), s["link"]))
    return out


def pit_lines(rows, feed):
    out = []
    for d in rows:
        out.append("  %s %-12s insider disclosure (PIT reg %s), filed %s" % ("!", d["symbol"], d["regulation"] or "?",
                                                                            ist(d["filed"])))
        for r in d["rows"]:
            out.append("      %s (%s) %s %s %s%s, %s to %s, mode %s, holding %s %% -> %s %%"
                       % (r["person"], r["category"], r["side"].upper() or "?", "{:,}".format(r["qty"]), r["instrument"],
                          (" worth " + crore(r["value"])) if r["value"] else "", r["from"], r["to"], r["mode"] or "?",
                          r["before_pct"] if r["before_pct"] is not None else "?",
                          r["after_pct"] if r["after_pct"] is not None else "?"))
        out.append("      " + d["link"])
    if feed and feed["stale"]:
        out.append("note: NSE's insider-trading feed looks stale: %d item%s, the newest from %s. Insider disclosures "
                   "may be missing. The manual route: open %s in a browser, search the symbol, and paste the table "
                   "here." % (feed["items"], "" if feed["items"] == 1 else "s",
                              ist(feed["newest"]) if feed["newest"] else "never", PIT_PAGE))
    return out


# ---------------------------------------------------------------- main

def main(argv=None):
    ap = argparse.ArgumentParser(description="Bulk and block deals, promoter pledges and insider disclosures (NSE).")
    sub = ap.add_subparsers(dest="cmd")
    for name, help_ in (("deals", "today's bulk and block deals"), ("pledges", "promoter holding and pledges"),
                        ("insider", "SEBI insider-trading disclosures"), ("new", "all three, only what is new")):
        p = sub.add_parser(name, help=help_)
        p.add_argument("--symbols", nargs="*", help="NSE symbols; default: watchlist + plan + portfolio")
        p.add_argument("--all", action="store_true", help="every company, and items already seen")
        p.add_argument("--show", type=int, default=25, help="deals to print")
        p.add_argument("--universe", default="trader/universe.txt")
        p.add_argument("--watchlist", default="trader/watchlist.json")
        p.add_argument("--plan", default="trader/plan.json")
        p.add_argument("--portfolio", default="trader/portfolio.json")
        p.add_argument("--state", default="trader/state/insider.json")
        p.add_argument("--offline", metavar="DIR")
        p.add_argument("--now", help="pin the clock (India time)")
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 2
    try:
        now = mkt.parse_now(a.now, InsiderError)
    except InsiderError as e:
        print("insider.py: %s" % e, file=sys.stderr)
        return 2
    watch = {mkt.plain_symbol(s) for s in a.symbols} if a.symbols else \
        watch_from_files(a.portfolio, a.watchlist, a.plan)
    names = read_names(a.universe)
    if a.cmd in ("pledges", "insider", "new") and not watch and not a.all:
        print("insider.py: no symbols. Pass --symbols, run /trader-scanner first, or use --all.", file=sys.stderr)
        return 2
    state = load_json(a.state) or {}
    fetcher = Fetcher(offline=a.offline)
    errors, shown, lines, doc = [], [], [], {}
    if a.cmd in ("deals", "new"):
        deals = collect_deals(fetcher, errors)
        if a.cmd == "new":
            deals = [d for d in deals if d["symbol"] in watch]
        deals = seen_filter(deals, state, a.all or a.cmd == "deals")
        shown += deals
        doc["deals"] = deals
        lines += deal_lines(deals, watch, a.show) if (deals or a.cmd == "deals") else []
    if a.cmd in ("pledges", "new"):
        rows = seen_filter(collect_pledges(fetcher, watch, names, state, errors, a.all), state, a.all)
        shown += rows
        doc["pledges"] = rows
        if rows or a.cmd == "pledges":
            lines += [""] if lines else []
            lines += pledge_lines(rows) or ["No new shareholding filings for your symbols in NSE's feed."]
    if a.cmd in ("insider", "new"):
        rows, feed = collect_insider(fetcher, watch, names, now, errors, a.all)
        rows = seen_filter(rows, state, a.all)
        shown += rows
        doc["insider"], doc["insider_feed"] = rows, feed
        if rows or a.cmd == "insider" or (feed and feed["stale"]):
            lines += [""] if lines else []
            lines += pit_lines(rows, feed) if (rows or (feed and feed["stale"])) else \
                ["No new insider disclosures for your symbols in NSE's feed."]
    missing = sorted(s for s in watch if s not in names)
    if missing and a.cmd != "deals" and not a.offline:
        errors.append("no company name for %s in %s: filings are matched by name (run trader-scanner's scan.py "
                      "universe)" % (", ".join(missing), a.universe))
    if a.json:
        for k in ("pledges", "insider"):
            for r in doc.get(k, []):
                r["filed"] = r["filed"].isoformat() + "Z" if r.get("filed") else None
        if doc.get("insider_feed") and doc["insider_feed"]["newest"]:
            doc["insider_feed"]["newest"] = doc["insider_feed"]["newest"].isoformat() + "Z"
        print(json.dumps(dict(doc, notes=errors), indent=2, default=str))
    else:
        if not lines:
            lines = ["Nothing new for %s." % ", ".join(sorted(watch))]
        for e in errors:
            lines.append("note: " + e)
        lines.append("Public, after-the-fact disclosures: a reason to look at a chart, not a signal. Checked %s. "
                     "Not financial advice." % ist(now))
        print("\n".join(lines))
    if not a.dry_run:
        remember(state, shown, now)
        for s in doc.get("pledges", []):
            state.setdefault("promoters", {})[s["symbol"]] = {k: s[k] for k in ("as_of", "promoter_pct",
                                                                                "pledged_pct_of_promoter")}
        d = os.path.dirname(a.state)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(a.state, "w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=2, default=str)
            fh.write("\n")
    return 0 if any(i.get("new") for i in shown) else 1


if __name__ == "__main__":
    sys.exit(main())
