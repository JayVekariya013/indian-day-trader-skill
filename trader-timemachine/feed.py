#!/usr/bin/env python3
"""Stored market data for the trader-* skills: bars and quotes brought in from a data
connector (Groww) that the scripts cannot call themselves. Standard library only.

Claude calls the connector; this brings its answer into the files the tools read.

    python3 feed.py groww RESULT_FILE --symbol HCLTECH --prev-close 1438.80
    python3 feed.py quote HCLTECH 1496.80 --prev-close 1438.80 --at "2026-12-07 12:25:10"
    python3 feed.py status

  groww   RESULT_FILE is the answer of the Groww connector's 5-minute candle call
          (fetch_historical_candle_data), saved as it came: {"result_timestamp": ...,
          "result": {"candles": [{"timestamp", "open", "high", "low", "close",
          "volume"}, ...]}}. Times are India time. Only FINISHED bars are kept (a bar
          still forming when the answer was made is dropped), merged into
          trader/data/5m/<SYMBOL>.json, and the last traded price goes to
          trader/prices.json. The candles carry no symbol, so --symbol says which
          stock; give --prev-close from the connector's quote (which does name the
          stock) and a price far from where the bars ended that day is refused.
          Without it, the previous close is taken only from a closing-auction print
          (a candle at 15:30 or later); it is left unknown otherwise, because the
          last ordinary 5-minute bar is not the official closing price.
  quote   one price you read from the connector's quote, with the time it was made.

How the tools use it: trader-entry, trader-exit, trader-timemachine and trader-alerts
use a stored series or quote when it is new enough, and otherwise ask Yahoo. "New
enough" for a series means it was fetched after the last finished bar the tool needs.

This module only stores data. Nothing here places, changes or cancels an order.

An identical copy sits in each skill folder that reads it (a test checks that).
"""

import argparse
import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import market_in as mkt  # noqa: E402  the NSE clock, calendar and symbols

DATA_DIR = os.path.join("trader", "data", "5m")
PRICES = os.path.join("trader", "prices.json")
SOURCE = "groww"
BAR = 300                 # five minutes, in seconds
KEEP_DAYS = 120           # calendar days of bars kept per symbol
QUOTE_MAX_AGE_MIN = 5     # a stored quote is used by the alerts only this long
MISMATCH = 0.02           # closes that differ by more than this are not the same stock (or the same basis)
EPOCH = datetime.datetime(1970, 1, 1)


class FeedError(Exception):
    pass


# ---------------------------------------------------------------- time

def _utc_of(ts):
    return EPOCH + datetime.timedelta(seconds=int(ts))


def _ts(utc):
    return int((utc - EPOCH).total_seconds())


def parse_ist(text):
    """The connector's "2026-12-07 Monday 12:25:10 PM IST", or "2026-12-07 12:25[:10]" -> naive India time."""
    t = " ".join(str(text or "").split())
    m = re.match(r"^(\d{4}-\d{2}-\d{2}) [A-Za-z]+ (\d{1,2}):(\d{2}):(\d{2}) ([AP]M) IST$", t)
    if m:
        h = int(m.group(2)) % 12 + (12 if m.group(5) == "PM" else 0)
        return datetime.datetime.strptime(m.group(1), "%Y-%m-%d").replace(
            hour=h, minute=int(m.group(3)), second=int(m.group(4)))
    t = t.replace("T", " ")
    if t.upper().endswith(" IST"):
        t = t[:-4]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.datetime.strptime(t, fmt)
        except ValueError:
            continue
    raise FeedError("not an India time like \"2026-12-07 12:25:10\": %r" % text)


def need_live(day, now_utc):
    """The oldest fetch time (naive UTC) that still holds every finished bar of `day` as seen at now_utc."""
    local = mkt.to_ist(now_utc)
    s = mkt.session(day)
    if not s:
        return None
    open_dt = datetime.datetime.combine(day, s[0])
    close_dt = datetime.datetime.combine(day, s[1])
    if day < local.date():
        return mkt.ist_to_utc(close_dt)                              # a finished day: fetched after its close
    if local < open_dt + datetime.timedelta(seconds=BAR):
        return mkt.ist_to_utc(datetime.datetime.combine(day, datetime.time(0, 0)))  # nothing finished yet
    end = min(local, close_dt)
    slots = int((end - open_dt).total_seconds()) // BAR
    return mkt.ist_to_utc(open_dt + datetime.timedelta(seconds=slots * BAR))


# ---------------------------------------------------------------- files

def store_path(symbol, data_dir=None):
    return os.path.join(data_dir or DATA_DIR, "%s.json" % mkt.plain_symbol(symbol))


def _read_json(path):
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except ValueError as e:
        raise FeedError("%s is not valid JSON: %s" % (path, e))


def _write_json(path, doc):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
        fh.write("\n")
    os.replace(tmp, path)


def _rows_of(doc):
    """A stored chart -> {timestamp: [o, h, l, c, v]}."""
    r = doc["chart"]["result"][0]
    q = r["indicators"]["quote"][0]
    return {t: [q[k][i] for k in ("open", "high", "low", "close", "volume")] for i, t in enumerate(r["timestamp"])}


# ---------------------------------------------------------------- the connector's answer

def parse_groww(text):
    """The candle answer -> (fetched in India time or None, [(start India time, o, h, l, c, v)] oldest first)."""
    try:
        doc = json.loads(text)
    except ValueError as e:
        raise FeedError("not the connector's JSON answer: %s" % e)
    body = doc.get("result", doc) if isinstance(doc, dict) else {}
    candles = body.get("candles") if isinstance(body, dict) else None
    if not candles:
        raise FeedError("no candles in the answer")
    rows = []
    for c in candles:
        try:
            if isinstance(c, dict):
                vals = [c["timestamp"], c["open"], c["high"], c["low"], c["close"], c.get("volume")]
            else:
                vals = list(c[:6])
            if None in vals[1:5]:
                continue
            start = parse_ist(vals[0])
            rows.append((start, float(vals[1]), float(vals[2]), float(vals[3]), float(vals[4]),
                         int(vals[5] or 0)))
        except (KeyError, IndexError, TypeError, ValueError):
            raise FeedError("a candle is not in the expected shape: %r" % (c,))
    rows.sort()
    if not rows:
        raise FeedError("every candle in the answer is empty")
    gaps = [(b[0] - a[0]).total_seconds() for a, b in zip(rows, rows[1:]) if a[0].date() == b[0].date()]
    off_grid = sum(1 for r in rows if r[0].second or r[0].minute % 5)
    if off_grid or (len(rows) > 1 and (not gaps or min(gaps) != BAR)):
        raise FeedError("these are not 5-minute candles: ask the connector for interval_in_minutes 5")
    fetched = None
    if isinstance(doc, dict) and doc.get("result_timestamp"):
        fetched = parse_ist(doc["result_timestamp"])
    return fetched, rows


def _closing(rows, stored, day):
    """How the last trading day before `day` ended: (that date, low, high, auction price or None).

    Low and high are over its last half hour and any auction print. rows are the answer's candles
    (prints after 15:30 included); stored is {timestamp: row}, used when the answer has no earlier day."""
    ends = [(r[0], r[2], r[3], r[4]) for r in rows if r[0].date() < day and mkt.session(r[0].date())]
    if not ends:
        for t, r in stored.items():
            start = mkt.to_ist(_utc_of(t))
            if start.date() < day:
                ends.append((start, r[1], r[2], r[3]))
    if not ends:
        return None
    ends.sort()
    last_day = ends[-1][0].date()
    of_day = [e for e in ends if e[0].date() == last_day]
    tail = [e for e in of_day if e[0].time() >= datetime.time(15, 0)] or of_day[-1:]
    auction = tail[-1][3] if tail[-1][0].time() >= mkt.CLOSE else None
    return last_day, min(e[2] for e in tail), max(e[1] for e in tail), auction


def import_groww(text, symbol, fetched=None, prev_close=None, data_dir=None, prices=None, replace=False):
    """Merge the finished bars of a candle answer into the store. Returns a summary dict."""
    sym = mkt.plain_symbol(symbol)
    if not sym:
        raise FeedError("--symbol says which stock these candles are for")
    stamp, rows = parse_groww(text)
    stamp = parse_ist(fetched) if fetched else stamp
    if stamp is None:
        raise FeedError("the answer has no result_timestamp: pass --fetched with the time it was made")
    if rows[-1][0] > stamp:
        raise FeedError("a candle starts after the answer was made (%s): check --fetched" % stamp)
    new, dropped = {}, 0
    for start, o, h, l, c, v in rows:
        s = mkt.session(start.date())
        if start + datetime.timedelta(seconds=BAR) > stamp:
            dropped += 1                      # still forming when the answer was made
            continue
        if s is None or not (s[0] <= start.time() < s[1]):
            dropped += 1                      # outside the normal market
            continue
        new[_ts(mkt.ist_to_utc(start))] = [o, h, l, c, v]
    if not new:
        raise FeedError("no finished 5-minute bar of a normal session in the answer")
    path = store_path(sym, data_dir)
    old_doc = None if replace else _read_json(path)
    old = _rows_of(old_doc) if old_doc else {}
    both = [t for t in new if t in old]
    off = [t for t in both if old[t][3] and abs(new[t][3] / old[t][3] - 1) > MISMATCH]
    if len(off) > max(3, len(both) // 20):
        raise FeedError("%d of %d overlapping bars differ by more than 2 %% from what is stored for %s: the wrong "
                        "stock, or a split or bonus restated the history. Check, then pass --replace" %
                        (len(off), len(both), sym))
    merged = dict(old)
    merged.update(new)
    cutoff = _ts(mkt.ist_to_utc(stamp - datetime.timedelta(days=KEEP_DAYS)))
    merged = {t: r for t, r in merged.items() if t >= cutoff}
    closing = _closing(rows, merged, stamp.date())
    if prev_close and closing:
        day, low, high, _ = closing
        if not low * (1 - MISMATCH) <= float(prev_close) <= high * (1 + MISMATCH):
            raise FeedError("these bars ended %s between %.2f and %.2f, but you gave %.2f as the previous close "
                            "of %s: is it the right stock?" % (day, low, high, float(prev_close), sym))
    pc = float(prev_close) if prev_close else (closing[3] if closing else None)
    stamps = sorted(merged)
    newest_fetch = max(_ts(mkt.ist_to_utc(stamp)),
                       old_doc["chart"]["result"][0]["meta"]["regularMarketTime"] if old_doc else 0)
    meta = {"currency": "INR", "symbol": mkt.yahoo_symbol(sym), "exchangeName": "NSI", "dataGranularity": "5m",
            "dataSource": SOURCE, "regularMarketTime": newest_fetch, "regularMarketPrice": merged[stamps[-1]][3],
            "previousClose": pc, "chartPreviousClose": pc}
    _write_json(path, {"chart": {"result": [{"meta": meta, "timestamp": stamps, "indicators": {"quote": [{
        k: [merged[t][i] for t in stamps] for i, k in enumerate(("open", "high", "low", "close", "volume"))}]}}],
        "error": None}})
    # the last trade in the answer (its newest candle, finished or not) is the latest price
    last = rows[-1]
    price_time = min(stamp, last[0] + datetime.timedelta(seconds=BAR))
    wrote_price = set_quote(sym, last[4], price_time, pc, prices)
    days = sorted({mkt.to_ist(_utc_of(t)).date() for t in stamps})
    return {"symbol": sym, "path": path, "added": len(new), "dropped": dropped, "stored": len(stamps),
            "days": len(days), "from": days[0].isoformat(), "to": days[-1].isoformat(),
            "last_bar": mkt.to_ist(_utc_of(stamps[-1])).strftime("%Y-%m-%d %H:%M"),
            "fetched": stamp.strftime("%Y-%m-%d %H:%M:%S"), "price": last[4], "price_written": wrote_price,
            "prev_close": pc}


# ---------------------------------------------------------------- quotes

def set_quote(symbol, price, at_ist, prev_close=None, prices=None):
    """Write one price into trader/prices.json unless a newer one is already there."""
    sym = mkt.plain_symbol(symbol)
    path = prices or PRICES
    price = float(price)
    if price <= 0:
        raise FeedError("the price must be above 0")
    doc = _read_json(path) or {}
    utc = mkt.ist_to_utc(at_ist)
    stamp = utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    detail = doc.setdefault("detail", {})
    if str((detail.get(sym) or {}).get("time") or "") > stamp:
        return False
    old = detail.get(sym) or {}
    if not prev_close:
        try:                  # yesterday's "previous close" is not today's: carry it only within a day
            was = datetime.datetime.strptime(str(old.get("time")), "%Y-%m-%dT%H:%M:%SZ")
            prev_close = old.get("prev_close") if mkt.to_ist(was).date() == at_ist.date() else None
        except ValueError:
            prev_close = None
    doc.setdefault("prices", {})[sym] = price
    detail[sym] = {"prev_close": float(prev_close) if prev_close else None, "time": stamp, "source": SOURCE,
                   "fetched": stamp}
    doc["as_of"] = max(str(doc.get("as_of") or ""), stamp)
    doc.setdefault("note", "Delayed quotes for alerts and sizing checks. Your broker's price is the one that fills.")
    _write_json(path, doc)
    return True


def fresh_quote(symbol, now_utc, prices=None, max_age_min=QUOTE_MAX_AGE_MIN):
    """A connector quote young enough to use instead of asking Yahoo, in the alerts' quote shape, or None."""
    sym = mkt.plain_symbol(symbol)
    doc = _read_json(prices or PRICES) or {}
    d = (doc.get("detail") or {}).get(sym) or {}
    price = (doc.get("prices") or {}).get(sym)
    if d.get("source") != SOURCE or not price:
        return None
    try:
        t = datetime.datetime.strptime(str(d.get("time")), "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    if not -60 <= (now_utc - t).total_seconds() <= max_age_min * 60:
        return None
    return {"symbol": sym, "price": float(price), "open": None, "high": None, "low": None,
            "prev_close": d.get("prev_close"), "time": d.get("time"), "currency": "INR", "exchange": "NSE",
            "source": SOURCE}


# ---------------------------------------------------------------- reading the store

def stored(symbol, day=None, need_utc=None, data_dir=None):
    """(chart JSON text, None) when a stored series is usable; (None, why) when one is there but is not;
    (None, None) when nothing is stored. Usable: fetched at or after need_utc, and holding bars of `day`
    (unless nothing of that day had finished by need_utc)."""
    sym = mkt.plain_symbol(symbol)
    path = store_path(sym, data_dir)
    doc = _read_json(path)
    if not doc:
        return None, None
    meta = doc["chart"]["result"][0]["meta"]
    fetched = _utc_of(meta.get("regularMarketTime") or 0)
    when = mkt.to_ist(fetched).strftime("%Y-%m-%d %H:%M")
    if need_utc is not None and fetched < need_utc:
        return None, ("the stored Groww bars for %s were fetched at %s IST, before the %s IST they need to reach: "
                      "fetch them again with the connector and run feed.py groww"
                      % (sym, when, mkt.to_ist(need_utc).strftime("%Y-%m-%d %H:%M")))
    if day is not None:
        bars = doc["chart"]["result"][0]["timestamp"]
        s = mkt.session(day)
        first_end = mkt.ist_to_utc(datetime.datetime.combine(day, s[0])) + datetime.timedelta(seconds=BAR) \
            if s else None
        has_day = any(mkt.to_ist(_utc_of(t)).date() == day for t in bars)
        if not has_day and first_end is not None and fetched >= first_end:
            return None, "the stored Groww bars for %s (fetched %s IST) have no bar of %s" % (sym, when, day)
    return json.dumps(doc), None


def label(source, fetched_ist=None):
    """The words for a data source: where the bars came from."""
    if source == SOURCE:
        return "Groww connector%s" % ((", fetched %s IST" % fetched_ist) if fetched_ist else "")
    return "Yahoo, free, can lag"


# ---------------------------------------------------------------- command line

def cmd_status(a):
    names = sorted(f for f in os.listdir(a.data_dir) if f.endswith(".json")) if os.path.isdir(a.data_dir) else []
    for f in names:
        doc = _read_json(os.path.join(a.data_dir, f))
        r = doc["chart"]["result"][0]
        days = {mkt.to_ist(_utc_of(t)).date() for t in r["timestamp"]}
        print("%-12s %5d bars, %3d days, last %s IST, fetched %s IST" % (
            f[:-5], len(r["timestamp"]), len(days),
            mkt.to_ist(_utc_of(r["timestamp"][-1])).strftime("%Y-%m-%d %H:%M"),
            mkt.to_ist(_utc_of(r["meta"]["regularMarketTime"])).strftime("%Y-%m-%d %H:%M")))
    quotes = _read_json(a.prices) or {}
    for sym, d in sorted((quotes.get("detail") or {}).items()):
        if d.get("source") == SOURCE:
            print("%-12s quote Rs %.2f at %s" % (sym, quotes["prices"][sym], d.get("time")))
    if not names and not any(d.get("source") == SOURCE for d in (quotes.get("detail") or {}).values()):
        print("Nothing imported yet.")
        return 1
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Bring a data connector's bars and quotes into the pack.")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("groww", help="import the Groww connector's 5-minute candle answer")
    p.add_argument("file")
    p.add_argument("--symbol", required=True)
    p.add_argument("--prev-close", type=float, help="yesterday's close from the connector's quote (checked)")
    p.add_argument("--fetched", help="India time the answer was made, if it has no result_timestamp")
    p.add_argument("--replace", action="store_true", help="drop what is stored for this symbol first")
    p = sub.add_parser("quote", help="store one price read from the connector")
    p.add_argument("symbol")
    p.add_argument("price", type=float)
    p.add_argument("--at", required=True, help="when the quote was made (its result_timestamp)")
    p.add_argument("--prev-close", type=float)
    p = sub.add_parser("status", help="what is stored")
    for sp in sub.choices.values():
        sp.add_argument("--data-dir", default=DATA_DIR)
        sp.add_argument("--prices", default=PRICES)
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        if a.cmd == "status":
            return cmd_status(a)
        if a.cmd == "quote":
            if set_quote(a.symbol, a.price, parse_ist(a.at), a.prev_close, a.prices):
                print("Stored %s Rs %.2f as of %s IST (Groww)." % (mkt.plain_symbol(a.symbol), a.price,
                                                                  parse_ist(a.at).strftime("%H:%M:%S")))
                return 0
            print("A newer %s price is already stored: kept that one." % mkt.plain_symbol(a.symbol))
            return 1
        if not os.path.isfile(a.file):
            raise FeedError("no file %s" % a.file)
        with open(a.file, encoding="utf-8") as fh:
            text = fh.read()
        r = import_groww(text, a.symbol, a.fetched, a.prev_close, a.data_dir, a.prices, a.replace)
        print("%s: %d finished bars imported (%d left out: forming or outside the session). Stored %d bars over %d "
              "days, %s to %s, last bar %s IST." % (r["symbol"], r["added"], r["dropped"], r["stored"], r["days"],
                                                   r["from"], r["to"], r["last_bar"]))
        print("Latest price Rs %.2f%s, previous close %s. Fetched %s IST (Groww)." % (
            r["price"], "" if r["price_written"] else " (a newer quote is already stored)",
            ("Rs %.2f" % r["prev_close"]) if r["prev_close"] else "unknown", r["fetched"]))
        return 0
    except FeedError as e:
        print("feed.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
