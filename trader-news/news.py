#!/usr/bin/env python3
"""News monitor for trader-news (NSE). Standard library only.

Watches the NSE's own corporate filings and the headlines for the stocks you
watch or hold, and prints only what is new since the last check, newest
first, with how far each stock has moved today and a flag on the filings
that move stocks.

    python3 news.py                                  # watchlist + plan + portfolio symbols
    python3 news.py --symbols RELIANCE TCS M&M
    python3 news.py --symbols RELIANCE --all --hours 72
    python3 news.py --no-filings                     # headlines only
    python3 news.py --headlines google               # skip Yahoo, use Google News India
    python3 news.py --no-moves                       # skip the price line per symbol

Your symbols, when --symbols is not given: every hit in trader/watchlist.json
(trader-scanner), the symbol in trader/plan.json (trader-exit) and the
positions in trader/portfolio.json.

Sources:
  - NSE filings, three RSS feeds on NSE's archive, one request each for every
    company at once (the feed holds the latest few hundred items, so check at
    least once a day):
      announcements      https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml
      financial results  https://nsearchives.nseindia.com/content/RSS/Financial_Results.xml
      board meetings     https://nsearchives.nseindia.com/content/RSS/Board_Meetings.xml
    The feeds name the company, not the symbol: a filing is matched to your
    symbol by its company name in trader/universe.txt (trader-scanner:
    scan.py universe) or by the symbol in the filing's file name.
  - Headlines per symbol: Yahoo Finance's RSS for <SYMBOL>.NS; when Yahoo does
    not answer (some networks block it), Google News India's RSS search for the
    company. --headlines yahoo | google | none.
  - The move: Yahoo Finance's chart endpoint for <SYMBOL>.NS (unofficial, can
    lag), the last price against yesterday's close.

Times print in India time (IST). State: trader/state/news.json remembers what
you have seen (30 days), so an item shows once. Offline: --offline DIR reads
nse-announcements.xml, nse-results.xml, nse-board-meetings.xml,
yahoo-<SYMBOL>.xml, google-<SYMBOL>.xml and chart-<SYMBOL>.json from DIR.

Headlines are leads, not facts: open the filing or the story before acting,
and treat nothing here as advice.
"""

import argparse
import datetime as _dt
import email.utils
import gzip
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import market_in as mkt  # noqa: E402  the NSE clock, calendar and symbols (shared by every skill)

NSE_RSS = "https://nsearchives.nseindia.com/content/RSS/%s.xml"
FEEDS = (("announcements", "Online_announcements", "nse-announcements.xml"),
         ("results", "Financial_Results", "nse-results.xml"),
         ("board meeting", "Board_Meetings", "nse-board-meetings.xml"))
YAHOO = "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%s&region=IN&lang=en-IN"
GOOGLE = "https://news.google.com/rss/search?q=%s&hl=en-IN&gl=IN&ceid=IN:en"
CHART = "https://%s.finance.yahoo.com/v8/finance/chart/%s?range=1d&interval=5m"
NSE_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36 "
          "indian-day-trader-skill/1.0")   # NSE's archive drops requests that do not look like a browser
UA = "Mozilla/5.0 (compatible; indian-day-trader-skill/1.0; +https://github.com/JayVekariya013/indian-day-trader-skill)"
KEEP_DAYS = 30
MOVE_PCT = 3.0  # a stock this far from yesterday's close is flagged as moving

# NSE announcement subjects that move stocks: flagged "!"
IMPORTANT = [
    ("results", r"financial result|outcome of board meeting|audited|unaudited"),
    ("people", r"resignation|change in director|change in (?:key managerial|kmp)|appointment|cessation"),
    ("risk", r"insolvency|cirp|default|fraud|pledge|encumbrance|credit rating|forensic|winding up|nclt"),
    ("deal", r"acquisition|amalgamation|merger|demerger|scheme of arrangement|open offer|takeover|sale of"),
    ("exchange query", r"spurt in volume|clarification sought|price movement|clarification - "),
    ("halt", r"suspension|trading halt|delisting"),
    ("capital", r"buy ?back|bonus|split|sub-division|rights issue|qualified institutions|preferential issue|"
                r"fund raising|dividend"),
]
# Routine subjects that are almost never the news: shown, never flagged
ROUTINE = r"declaration of nav|newspaper publication|trading window|loss of share|duplicate share|" \
          r"security cover|debt service|record date updates|investor complaints|certificate under"
KEYWORDS = [
    ("earnings", r"\bresults?\b|\bprofit\b|\bQ[1-4]\b|\bquarter|\bEBITDA\b|\brevenue\b|\bearnings\b|\bguidance\b"),
    ("analyst", r"\bupgrade[sd]?\b|\bdowngrade[sd]?\b|target price|price target|\bbuy rating\b|\bsell rating\b"),
    ("legal", r"\bcourt\b|\bNCLT\b|\bpenalty\b|\bshow[- ]cause\b|\bprobe\b|\braid\b|\binvestigation\b|\bSEBI order\b"),
    ("deal", r"\bacqui(?:re|res|red|sition)\b|\bmerger\b|\bamalgamation\b|\bstake\b|\border(?:s)? (?:win|worth)|"
             r"\bbags?\b|\bcontract\b|\btakeover\b"),
    ("capital", r"\bdividend\b|\bbuy ?back\b|\bbonus\b|\bstock split\b|\bQIP\b|\brights issue\b|\bfund rais"),
    ("people", r"\bCEO\b|\bMD\b|\bCFO\b|\bresign|\bsteps down\b|\bappoint|\bKMP\b"),
    ("risk", r"\bdefault\b|\binsolvency\b|\bfraud\b|\bpledge\b|\brating downgrade\b|\bGSM\b|\bASM\b|\bwinding up\b"),
    ("halt", r"\bsuspen|\bhalt(?:s|ed)?\b|\bupper circuit\b|\blower circuit\b"),
    ("regulatory", r"\bSEBI\b|\bRBI\b|\bUSFDA\b|\bapproval\b|\blicen[cs]e\b|\bCCI\b"),
    ("macro", r"\brepo rate\b|\bRBI policy\b|\binflation\b|\bCPI\b|\bGDP\b|\bUnion Budget\b|\bFIIs?\b|\bFPIs?\b|"
              r"\bNifty\b|\bSensex\b|\btariffs?\b"),
]
SUFFIX = re.compile(r"\b(limited|ltd|private|pvt|the|india|company|co|corporation|corp|inc)\b")


class NewsError(Exception):
    pass


# ---------------------------------------------------------------- inputs

def load_json(path):
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    return None


def watch_from_files(portfolio="trader/portfolio.json", watchlist="trader/watchlist.json",
                     plan="trader/plan.json"):
    """{SYMBOL: None}: the scanner's hits, the planned trade and your holdings."""
    out = {}
    for h in (load_json(watchlist) or {}).get("hits", []):
        sym = h.get("symbol") or h.get("ticker")
        if sym:
            out[mkt.plain_symbol(sym)] = None
    pl = load_json(plan) or {}
    if pl.get("symbol"):
        out.setdefault(mkt.plain_symbol(pl["symbol"]), None)
    for p in (load_json(portfolio) or {}).get("positions", []):
        sym = p.get("symbol") or p.get("ticker")
        if sym:
            out.setdefault(mkt.plain_symbol(sym), None)
    return out


def read_names(path):
    """trader/universe.txt -> {SYMBOL: company name}."""
    out = {}
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            for ln in fh:
                parts = [p.strip() for p in ln.rstrip("\n").split("|")]
                if len(parts) >= 2 and parts[0] and not parts[0].startswith("#"):
                    out[parts[0].upper()] = parts[1]
    return out


def name_key(name):
    """'Reliance Industries Limited' -> 'reliance industries'; '&' -> 'and'."""
    s = (name or "").lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return " ".join(SUFFIX.sub(" ", s).split())


# ---------------------------------------------------------------- fetching

class Fetcher(object):
    def __init__(self, offline=None, pause=0.3):
        self.offline = offline
        self.pause = pause
        self._last = 0.0

    def get(self, url, name, nse=False):
        if self.offline:
            path = os.path.join(self.offline, name)
            if not os.path.isfile(path):
                raise NewsError("offline: no file %s" % path)
            with open(path, "rb") as fh:
                return fh.read()
        gap = time.time() - self._last
        if gap < self.pause:
            time.sleep(self.pause - gap)
        self._last = time.time()
        req = urllib.request.Request(url, headers={"User-Agent": NSE_UA if nse else UA, "Accept": "*/*",
                                                   "Accept-Encoding": "gzip"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    data = gzip.decompress(data)
                return data
        except urllib.error.HTTPError as exc:
            raise NewsError("HTTP %s for %s" % (exc.code, url.split("?")[0]))
        except (urllib.error.URLError, OSError) as exc:
            raise NewsError("could not reach %s: %s" % (url.split("/")[2], getattr(exc, "reason", exc)))


# ---------------------------------------------------------------- parsing

def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _text(el, name):
    for c in el.iter():
        if _local(c.tag) == name:
            return (c.text or "").strip()
    return ""


def parse_time(value):
    """RFC 822 (RSS), ISO 8601, or NSE's '02-Dec-2026 14:51:38' (IST) -> aware UTC datetime, or None."""
    value = " ".join((value or "").split())
    if not value:
        return None
    m = re.match(r"^(\d{1,2})-([A-Za-z]{3})-(\d{4})(?: (\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?$", value)
    if m:
        try:
            d = _dt.datetime.strptime("%s-%s-%s %s:%s:%s" % (m.group(1), m.group(2).title(), m.group(3),
                                                            m.group(4) or "0", m.group(5) or "0", m.group(6) or "0"),
                                      "%d-%b-%Y %H:%M:%S")
        except ValueError:
            return None
        return mkt.ist_to_utc(d).replace(tzinfo=_dt.timezone.utc)
    try:
        d = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        d = None
    if d is None:
        try:
            d = _dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=_dt.timezone.utc)
    return d.astimezone(_dt.timezone.utc)


def _xml(data, what):
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise NewsError("%s is not valid XML: %s" % (what, exc))


def subject_of(description):
    m = re.search(r"\|\s*SUBJECT:\s*(.*)$", description or "", re.S)
    return " ".join((m.group(1) if m else "").split())


def parse_nse_feed(data, feed):
    """An NSE RSS feed -> filings (not yet matched to a symbol)."""
    root = _xml(data, "NSE %s feed" % feed)
    out = []
    for it in root.iter("item"):
        company = " ".join(_text(it, "title").split())
        link = _text(it, "link")
        desc = " ".join(_text(it, "description").split())
        when = parse_time(_text(it, "pubDate"))
        subject = subject_of(desc) or ("Financial results" if feed == "results" else
                                       "Board meeting" if feed == "board meeting" else "")
        body = re.sub(r"\s*\|\s*SUBJECT:.*$", "", desc).strip()
        title = "%s: %s" % (company, subject or body[:120])
        fid = "nse:%s|%s|%s|%s" % (feed, company, link, when.isoformat() if when else desc[:80])
        file_sym = None
        m = re.search(r"/corporate/([A-Z0-9&\-]+?)_\d{8}", link)
        if m:
            file_sym = m.group(1).upper()
        out.append({"id": fid, "source": "NSE", "kind": "filing", "feed": feed, "company": company,
                    "subject": subject, "title": title, "summary": body, "link": link, "time": when,
                    "file_symbol": file_sym})
    return out


def classify_filing(it):
    """(important, tags) for an NSE filing from its subject and text."""
    hay = "%s %s" % (it.get("subject") or "", it.get("summary") or "")
    if it["feed"] == "results":
        return True, ["results"]
    if it["feed"] == "board meeting":
        return True, ["board meeting"]
    if re.search(ROUTINE, hay, re.I):
        return False, []
    tags = [label for label, rx in IMPORTANT if re.search(rx, hay, re.I)]
    return bool(tags), tags


def match_filings(filings, watch, names):
    """Keep the filings about your symbols: by company name (trader/universe.txt), or by the symbol in the
    filing's file name. Each kept filing gets its "ticker"."""
    by_name = {}
    for sym in watch:
        k = name_key(names.get(sym))
        if k:
            by_name[k] = sym
    out = []
    for f in filings:
        sym = by_name.get(name_key(f["company"]))
        if sym is None and f.get("file_symbol") in watch:
            sym = f["file_symbol"]
        if sym:
            out.append(dict(f, ticker=sym))
    return out


def parse_rss(data, ticker, source):
    """A headline RSS feed (Yahoo or Google News) -> items."""
    root = _xml(data, "%s RSS for %s" % (source, ticker))
    out = []
    for it in root.iter("item"):
        title = " ".join(_text(it, "title").split())
        link = _text(it, "link")
        guid = _text(it, "guid") or link
        summary = re.sub(r"<[^>]+>", " ", _text(it, "description"))
        out.append({"id": "rss:" + guid, "source": source, "kind": "headline", "ticker": ticker,
                    "title": title, "summary": " ".join(summary.split()), "link": link,
                    "time": parse_time(_text(it, "pubDate"))})
    return out


def parse_chart(data, ticker):
    """Yahoo chart JSON -> {"ticker", "price", "prev_close", "pct", "time"} or raise."""
    try:
        doc = json.loads(data.decode("utf-8") if isinstance(data, bytes) else data)
        meta = doc["chart"]["result"][0]["meta"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise NewsError("chart for %s is not usable" % ticker)
    price = meta.get("regularMarketPrice")
    prev = meta.get("chartPreviousClose") or meta.get("previousClose")
    if not price or not prev:
        raise NewsError("chart for %s has no price" % ticker)
    when = meta.get("regularMarketTime")
    return {"ticker": ticker, "price": round(float(price), 2), "prev_close": round(float(prev), 2),
            "pct": round((float(price) / float(prev) - 1) * 100, 2),
            "time": _dt.datetime.fromtimestamp(when, _dt.timezone.utc) if when else None}


# ---------------------------------------------------------------- collecting

def collect_filings(fetcher, watch, names, errors):
    filings = []
    for feed, stem, offline_name in FEEDS:
        try:
            filings += parse_nse_feed(fetcher.get(NSE_RSS % stem, offline_name, nse=True), feed)
        except NewsError as exc:
            if not (fetcher.offline and "no file" in str(exc)):
                errors.append("NSE %s feed: %s" % (feed, exc))
    kept = match_filings(filings, watch, names)
    for f in kept:
        f["important"], f["tags"] = classify_filing(f)
    return kept


def collect_headlines(fetcher, watch, names, mode, errors):
    items = []
    yahoo_down = False
    for t in sorted(watch):
        got = None
        if mode in ("auto", "yahoo") and not yahoo_down:
            try:
                got = parse_rss(fetcher.get(YAHOO % mkt.yahoo_path(t), "yahoo-%s.xml" % t), t, "Yahoo Finance")
            except NewsError as exc:
                if mode == "yahoo" or (fetcher.offline and "no file" not in str(exc)):
                    errors.append("headlines for %s: %s" % (t, exc))
                elif not fetcher.offline:
                    yahoo_down = True
                    errors.append("Yahoo headlines did not answer (%s): using Google News India instead" % exc)
        if got is None and mode in ("auto", "google"):
            q = '"%s"' % (names.get(t) or t) if names.get(t) else "%s NSE" % t
            try:
                got = parse_rss(fetcher.get(GOOGLE % urllib.parse.quote(q), "google-%s.xml" % t), t,
                                "Google News")
            except NewsError as exc:
                if not (fetcher.offline and "no file" in str(exc)):
                    errors.append("headlines for %s: %s" % (t, exc))
        items += got or []
    return items


def collect_moves(fetcher, watch, errors):
    out = []
    for t in sorted(watch):
        name = "chart-%s.json" % t
        try:
            try:
                data = fetcher.get(CHART % ("query2", mkt.yahoo_path(t)), name)
            except NewsError as exc:
                if fetcher.offline or not re.search(r"HTTP (429|5\d\d)", str(exc)):
                    raise
                data = fetcher.get(CHART % ("query1", mkt.yahoo_path(t)), name)
            out.append(parse_chart(data, t))
        except NewsError as exc:
            if not (fetcher.offline and "no file" in str(exc)):
                errors.append("price for %s: %s" % (t, exc))
                if "could not reach" in str(exc):
                    errors.append("Yahoo is not reachable from this network: no price moves this time")
                    break
    return out


def mention_patterns(watch, names):
    pats = {}
    for t in watch:
        alts = [r"\(%s\)" % re.escape(t), r"\b(?:NSE|BSE)\s*:\s*%s\b" % re.escape(t)]
        k = name_key(names.get(t))
        if k and len(k) >= 4:
            alts.append(r"\b%s\b" % re.escape(k).replace(r"\ ", r"[\s-]+"))
        pats[t] = re.compile("|".join(alts), re.I)
    return pats


def tag(items, watch, names):
    """Which of your symbols each item touches, and why it matters."""
    pats = mention_patterns(watch, names)
    for it in items:
        hay = "%s %s" % (it["title"], it.get("summary") or "")
        touches = {it["ticker"]} if it["ticker"] in watch else set()
        for t, rx in pats.items():
            if rx.search(hay.replace("&", " and ")) or rx.search(hay):
                touches.add(t)
        it["touches"] = sorted(touches)
        kw = [label for label, rx in KEYWORDS if re.search(rx, hay, re.I)]
        it["tags"] = list(dict.fromkeys((it.get("tags") or []) + kw))
        it.setdefault("important", False)
    return items


def dedupe(items):
    """One item per story: same id, or same link, or same title the same day."""
    seen, out = {}, []
    for it in items:
        keys = [it["id"], it["link"],
                "%s|%s" % (re.sub(r"\W+", " ", it["title"].lower()).strip(),
                           it["time"].date() if it["time"] else "")]
        hit = next((seen[k] for k in keys if k and k in seen), None)
        if hit is not None:
            for t in it.get("touches", []):
                if t not in hit["touches"]:
                    hit["touches"].append(t)
            hit["touches"].sort()
            continue
        for k in keys:
            if k:
                seen[k] = it
        out.append(it)
    return out


def fingerprint(it):
    return hashlib.sha1(it["id"].encode("utf-8")).hexdigest()[:16]


def select(items, state, now, hours=48, show_all=False):
    """Items within the window; only unseen ones unless show_all."""
    seen = state.setdefault("seen", {})
    cutoff = now - _dt.timedelta(hours=hours)
    ahead = now + _dt.timedelta(minutes=10)  # a pinned --now: nothing from after it
    out = []
    for it in items:
        if it["time"] is not None and (it["time"] < cutoff or it["time"] > ahead):
            continue
        it["new"] = fingerprint(it) not in seen
        if it["new"] or show_all:
            out.append(it)
    out.sort(key=lambda i: (i["time"] or now), reverse=True)
    return out


def remember(items, state, now):
    seen = state.setdefault("seen", {})
    stamp = now.isoformat()
    for it in items:
        seen.setdefault(fingerprint(it), stamp)
    cutoff = (now - _dt.timedelta(days=KEEP_DAYS)).isoformat()
    state["seen"] = {k: v for k, v in seen.items() if v >= cutoff}
    state["last_check"] = stamp


def ist(when):
    return mkt.to_ist(when)


def render_moves(moves, move_pct=MOVE_PCT):
    out = []
    for m in moves:
        flag = "MOVING" if abs(m["pct"]) >= move_pct else ""
        when = (" at %s IST" % ist(m["time"]).strftime("%H:%M")) if m.get("time") else ""
        out.append("%-12s Rs %s %+.2f%% vs yesterday's close Rs %s%s  %s" % (
            m["ticker"], "{:,.2f}".format(m["price"]), m["pct"], "{:,.2f}".format(m["prev_close"]), when, flag))
    return out


def render(items, errors, now, moves=None, move_pct=MOVE_PCT):
    out = render_moves(moves or [], move_pct)
    if out:
        out.append("")
    if not items:
        out.append("Nothing new.")
    for it in items:
        when = ist(it["time"]).strftime("%Y-%m-%d %H:%M IST") if it["time"] else "time unknown"
        mark = "!" if it.get("important") else " "
        who = ",".join(it["touches"]) or it["ticker"]
        out.append("%s %s  %-12s %-13s %s" % (mark, when, who, it["source"], it["title"]))
        extra = []
        if it["tags"]:
            extra.append("tags: " + ", ".join(it["tags"]))
        extra.append(it["link"])
        out.append("      " + "  ".join(extra))
    for e in errors:
        out.append("note: %s" % e)
    out.append("Checked %s. Headlines are leads, not facts; open the filing or the story before acting. "
               "Not financial advice." % ist(now).strftime("%Y-%m-%d %H:%M IST"))
    return "\n".join(out) + "\n"


def _json_ready(items):
    out = []
    for it in items:
        d = dict(it)
        d["time"] = it["time"].isoformat() if it["time"] else None
        out.append(d)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--symbols", "--tickers", nargs="*", dest="symbols",
                    help="NSE symbols; default: watchlist + plan + portfolio")
    ap.add_argument("--portfolio", default="trader/portfolio.json")
    ap.add_argument("--watchlist", default="trader/watchlist.json")
    ap.add_argument("--plan", default="trader/plan.json")
    ap.add_argument("--universe", default="trader/universe.txt", help="company names, from trader-scanner")
    ap.add_argument("--state", default="trader/state/news.json")
    ap.add_argument("--hours", type=float, default=48, help="ignore items older than this")
    ap.add_argument("--all", action="store_true", help="show seen items too")
    ap.add_argument("--no-filings", action="store_true", help="headlines only")
    ap.add_argument("--headlines", choices=["auto", "yahoo", "google", "none"], default="auto",
                    help="auto (Yahoo, then Google News India if Yahoo does not answer)")
    ap.add_argument("--no-moves", action="store_true", help="skip the price line per symbol")
    ap.add_argument("--move-pct", type=float, default=MOVE_PCT, help="flag a move this big (percent)")
    ap.add_argument("--offline", metavar="DIR")
    ap.add_argument("--now", help="ISO time, for reproducible runs (no offset = India time)")
    ap.add_argument("--dry-run", action="store_true", help="do not update the state file")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if args.symbols:
        watch = {mkt.plain_symbol(t): None for t in args.symbols}
    else:
        watch = watch_from_files(args.portfolio, args.watchlist, args.plan)
    if not watch:
        print("news: no symbols. Pass --symbols, or run /trader-scanner first (it writes "
              "trader/watchlist.json).", file=sys.stderr)
        return 2
    try:
        now = mkt.parse_now(args.now, NewsError).replace(tzinfo=_dt.timezone.utc)
    except NewsError as e:
        print("news: %s" % e, file=sys.stderr)
        return 2
    names = read_names(args.universe)
    state = load_json(args.state) or {}
    errors = []
    fetcher = Fetcher(offline=args.offline)
    items = []
    if not args.no_filings:
        missing = [t for t in watch if t not in names]
        if missing and not args.offline:
            errors.append("no company name for %s in %s: NSE filings are matched by name (run trader-scanner's "
                          "scan.py universe), so some may be missed" % (", ".join(sorted(missing)), args.universe))
        items += collect_filings(fetcher, watch, names, errors)
    if args.headlines != "none":
        items += collect_headlines(fetcher, watch, names, args.headlines, errors)
    items = dedupe(tag(items, watch, names))
    shown = select(items, state, now, hours=args.hours, show_all=args.all)
    moves = [] if args.no_moves else collect_moves(fetcher, watch, errors)
    if args.json:
        mv = [dict(m, time=m["time"].isoformat() if m.get("time") else None,
                   moving=abs(m["pct"]) >= args.move_pct) for m in moves]
        print(json.dumps({"checked": now.isoformat(), "moves": mv, "items": _json_ready(shown),
                          "notes": errors}, indent=2))
    else:
        sys.stdout.write(render(shown, errors, now, moves, args.move_pct))
    if not args.dry_run:
        remember(items, state, now)
        folder = os.path.dirname(args.state)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(args.state, "w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=2)
            fh.write("\n")
    return 0 if any(i["new"] for i in shown) else 1


if __name__ == "__main__":
    sys.exit(main())
