#!/usr/bin/env python3
"""Chart Scanner for trader-scanner (NSE): scan thousands of charts for setups. Standard library only.

    python3 scan.py universe                          # NSE equity list -> trader/universe.txt
    python3 scan.py daily                             # before the open: daily setups -> trader/watchlist.json
    python3 scan.py daily --source bhavcopy           # the same from NSE's own end-of-day files
    python3 scan.py daily --symbols RELIANCE,TCS,M&M  # or --watchlist FILE, or --limit 200
    python3 scan.py orb                               # after 9:35 AM IST: opening-range breakouts so far
    python3 scan.py orb --at 09:45 --or-minutes 15    # cut the clock at 9:45 AM IST
    python3 scan.py orb --offline charts/ --now "2026-12-01 09:45"

universe  Downloads NSE's list of listed equities (EQUITY_L.csv) and its
          price-band file (sec_list.csv) from nsearchives.nseindia.com and
          keeps a stock when:
            1. its series is EQ (BE and BZ are trade-to-trade: delivery only,
               no intraday; other series are not plain equity)
            2. it is a plain NSE symbol (A-Z, 0-9, & and -, up to 20 long)
            3. it is not under GSM surveillance (the band file's remarks);
               --keep-gsm keeps those too
          Each kept line is SYMBOL|Name|band: the price band in percent (2, 5,
          10, 20) or "No Band" (F&O stocks, which have a wider dynamic band).

daily     Pre-market scan of daily CLOSES. --source yahoo (the default): Yahoo
          spark, 20 symbols a request, 3 months of 1-day bars. --source
          bhavcopy: NSE's daily bhavcopy files for the last 40 trading days
          (one file a day for every stock, cached in trader/cache/bhavcopy).
          Liquidity: last close >= --min-price (Rs 20) and the last session's
          turnover >= --min-turnover (Rs 10 crore). Setups, from closes only:
            breakout_20d     the last close is above every close of the 20 before it
            bull_flag        up more than 10 % over the 10 sessions before the
                             last 5, then the last 5 closes inside a 5 % range
            reclaim_ma20     closed under the 20-day average, then closed above it
            oversold         RSI 14 (Wilder) under 30
            oversold_bounce  RSI 14 was under 30 yesterday and today closed up
          Today's daily bar is dropped until the session's close.

orb       Opening-range breakouts, 5-minute bars (Yahoo; NSE's files have no
          intraday bars). The range is the first --or-minutes (15) of the
          session from 9:15 IST. Stage 1: spark closes for every symbol (1 day of
          5-minute bars, 20 a request); a chart goes on only if a completed bar
          after the range closed at or above the highest close of the range (a
          necessary condition). Stage 2: each candidate's v8 chart (real highs
          and lows): range high = the highest high of the range bars, a hit =
          the first completed bar to CLOSE above it, at that bar's close time.
          Stage 2 fetches at most --max-confirm (200) charts, the most traded
          candidates first (rupee turnover so far). A chart is usable only when
          every 5-minute bar from 9:15 to the cutoff is there (a missing bar is a
          halt or no trades). Floors: --min-price 20, --min-turnover 0.

Circuits: a hit whose price is at or near its upper or lower circuit (the
previous close plus or minus its price band) is flagged. A stock locked at a
circuit can have no sellers (upper) or no buyers (lower): an order may not
fill, and a stop may not either.

Bars: null closes are dropped, a bar off the 5-minute grid (the live tick,
like 10:03:20) is dropped, and a bar counts only once it is complete
(start + 5 minutes <= the clock). Times are India time (IST, UTC+05:30).
--now pins the clock ("2026-12-01 09:45", India time; ...Z for UTC).

Yahoo's endpoints are free, unofficial and can lag. query2 first, query1 on
a 429 or 5xx, one retry after a pause on a 429. NSE's archive files are
official but only answer browser-style requests. A polite pause between
requests (--pause). Partial results are reported as partial.

--offline PATH reads files instead of the network: universe wants a folder
with EQUITY_L.csv (and sec_list.csv); daily --source bhavcopy wants a folder
of BhavCopy_NSE_CM_*.csv(.zip) files; daily and orb with Yahoo take a folder
of <SYMBOL>.json v8 chart files or spark responses, or one file that is a
spark response, a v8 chart, or a bundle {"RELIANCE": <v8 json>, ...}.

A scan is a list of charts that match a rule, not a list of stocks to buy.
Exit code 0 when the scan found something, 1 when it did not or could not run.
"""

import argparse
import csv
import datetime
import gzip
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile

UA = "Mozilla/5.0 (compatible; indian-day-trader-skill/1.0; +https://github.com/JayVekariya013/indian-day-trader-skill)"
YAHOO_HOSTS = ("https://query2.finance.yahoo.com", "https://query1.finance.yahoo.com")
NSE_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36 "
          "indian-day-trader-skill/1.0")   # NSE's archive drops requests that do not look like a browser
NSE_ARCHIVE = "https://nsearchives.nseindia.com/content/"
EQUITY_FILE = "EQUITY_L.csv"       # every NSE-listed equity: symbol, name, series
BANDS_FILE = "sec_list.csv"        # each security's price band and GSM surveillance stage
BHAV_URL = NSE_ARCHIVE + "cm/BhavCopy_NSE_CM_0_0_0_%s_F_0000.csv.zip"
BHAV_DAYS = 40                     # trading days of bhavcopy for the daily scan (it needs 30 closes)
BHAV_CACHE = "trader/cache/bhavcopy"
CRORE = 10000000.0
SPARK_MAX = 20      # Yahoo's spark answers 400 above 20 symbols
PAUSE = 0.3         # seconds between requests: be polite to free endpoints
BACKOFF = 5.0       # seconds to wait before the one retry after a 429
SLEEP = time.sleep  # tests swap this out
BAR_MIN = 5
MAX_CONFIRM = 200   # stage-2 v8 charts per orb scan, most traded first
MIN_DAILY_BARS = 30
DEFAULT_UNIVERSE = "trader/universe.txt"
NOTE = "A scan is a list of charts that match a rule, not a list of stocks to buy."

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import market_in as mkt  # noqa: E402  the NSE clock, calendar, ticks and symbols (shared by every skill)

CALENDAR_YEARS = mkt.CALENDAR_YEARS
OPEN = mkt.OPEN      # 09:15 IST
CLOSE = mkt.CLOSE    # 15:30 IST


def to_local(utc):
    """Naive UTC -> naive India time (IST, UTC+05:30, no daylight saving)."""
    return mkt.to_ist(utc)


def local_to_utc(local):
    return mkt.ist_to_utc(local)

SETUPS = [
    ("breakout_20d", "20-day closing-high breakout"),
    ("bull_flag", "bull flag"),
    ("reclaim_ma20", "reclaimed the 20-day average"),
    ("oversold", "oversold (RSI under 30)"),
    ("oversold_bounce", "oversold bounce"),
]
LABEL = dict(SETUPS)


class ScanError(Exception):
    pass


# ---------------------------------------------------------------- time


def ts_to_local(ts):
    """Unix seconds -> naive India time. Never uses the machine's time zone."""
    return to_local(datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=int(ts)))


def parse_now(text):
    """ISO time -> naive UTC. A time without an offset is taken as India time (IST)."""
    if not text:
        return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0, tzinfo=None)
    t = text.strip().replace("Z", "+00:00")
    try:
        dt = datetime.datetime.fromisoformat(t)
    except ValueError:
        raise ScanError('--now wants a time like "2026-12-01 09:45" (India time) or ...Z (UTC)')
    if dt.tzinfo is None:
        return local_to_utc(dt)
    return (dt - dt.utcoffset()).replace(tzinfo=None)


def parse_hhmm(text, flag="--at"):
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", text or "")
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ScanError("%s wants an India time like 09:45" % flag)
    return datetime.time(int(m.group(1)), int(m.group(2)))


trading_day = mkt.trading_day     # (is_trading_day, reason): weekends, NSE holidays
session = mkt.session             # (open, close) India time, or None if closed all day


def clock_label(t):
    """datetime or time -> '10:15 AM'."""
    h = t.hour % 12 or 12
    return "%d:%02d %s" % (h, t.minute, "AM" if t.hour < 12 else "PM")


def day_label(d):
    return "%s %s" % (d.strftime("%a"), d.isoformat())


# ---------------------------------------------------------------- network

def http_get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def yahoo_get(path):
    """GET a Yahoo Finance path. query2 first, query1 on a 429 or 5xx, and one
    more round after BACKOFF seconds if a 429 was seen. 4xx other than 429 is final."""
    last = "no answer"
    for attempt in (0, 1):
        saw_429 = False
        for host in YAHOO_HOSTS:
            try:
                return http_get(host + path)
            except urllib.error.HTTPError as e:
                last = "HTTP %d" % e.code
                try:
                    body = e.read().decode("utf-8", "replace") if 400 <= e.code < 500 and e.code != 429 else ""
                except Exception:
                    body = ""
                finally:
                    e.close()
                if e.code == 429:
                    saw_429 = True
                    continue
                if e.code >= 500:
                    continue
                if body.strip().startswith("{"):
                    return body  # Yahoo's JSON error ("No data found"), parsed by the caller
                raise ScanError("Yahoo answered %s for %s" % (last, path.split("?")[0]))
            except (urllib.error.URLError, OSError) as e:
                last = str(getattr(e, "reason", e))
                continue
        if attempt == 0 and saw_429:
            SLEEP(BACKOFF)
            continue
        break
    raise ScanError("Yahoo answered %s for %s" % (last, path.split("?")[0]))


def nse_get(url, timeout=30):
    """Bytes of an NSE archive file, or None when NSE has no such file (404: a holiday,
    or today's file is not out yet)."""
    req = urllib.request.Request(url, headers={"User-Agent": NSE_UA, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        e.close()
        if e.code == 404:
            return None
        raise ScanError("nsearchives.nseindia.com answered HTTP %d for %s" % (e.code, url.rsplit("/", 1)[-1]))
    except (urllib.error.URLError, OSError) as e:
        raise ScanError("could not reach nsearchives.nseindia.com: %s" % getattr(e, "reason", e))


to_yahoo = mkt.yahoo_symbol       # RELIANCE -> RELIANCE.NS


def spark_path(symbols, rng, interval):
    return "/v7/finance/spark?symbols=%s&range=%s&interval=%s" % (
        ",".join(mkt.yahoo_path(s) for s in symbols), rng, interval)


def chart_path(sym, rng, interval):
    return "/v8/finance/chart/%s?range=%s&interval=%s" % (mkt.yahoo_path(sym), rng, interval)


# ---------------------------------------------------------------- parsing

def series_from_result(res):
    """A Yahoo chart result (v8 or one spark response) -> plain lists."""
    q = ((res.get("indicators") or {}).get("quote") or [{}])[0] or {}
    t = res.get("timestamp") or []
    n = len(t)

    def col(k):
        v = q.get(k)
        return list(v) + [None] * (n - len(v)) if isinstance(v, list) else None
    return {"t": list(t), "c": col("close") or [None] * n, "o": col("open"), "h": col("high"),
            "l": col("low"), "v": col("volume"), "meta": res.get("meta") or {}}


def parse_spark(text_or_doc, wanted=None):
    """Spark JSON -> {SYM: series}. Symbols Yahoo does not know are simply missing
    from the answer. `wanted` maps Yahoo symbols back to ours (RELIANCE.NS -> RELIANCE)."""
    doc = json.loads(text_or_doc) if isinstance(text_or_doc, str) else text_or_doc
    sp = (doc or {}).get("spark") if isinstance(doc, dict) else None
    if not isinstance(sp, dict):
        raise ScanError("Yahoo's spark answer is not the shape this tool knows")
    err = sp.get("error")
    out = {}
    for item in sp.get("result") or []:
        resp = item.get("response") or []
        if not resp:
            continue
        ysym = item.get("symbol") or (resp[0].get("meta") or {}).get("symbol") or ""
        sym = (wanted or {}).get(ysym.upper(), mkt.plain_symbol(ysym))
        out[sym] = series_from_result(resp[0])
    if err and not out:
        raise ScanError("Yahoo spark: %s" % (err.get("description") or err.get("code") or err))
    return out


def parse_chart(text_or_doc, sym=""):
    """v8 chart JSON -> series. Raises ScanError for Yahoo's 'no data' answers."""
    try:
        doc = json.loads(text_or_doc) if isinstance(text_or_doc, str) else text_or_doc
        chart = doc["chart"]
    except (ValueError, KeyError, TypeError):
        raise ScanError("Yahoo returned something unexpected for %s" % sym)
    res = chart.get("result")
    if not res:
        err = chart.get("error") or {}
        raise ScanError("no data for %s: %s" % (sym, err.get("description", "unknown ticker")))
    return series_from_result(res[0])


def _read_maybe_gz(path):
    if path.endswith(".gz"):
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            return fh.read()
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _stem(name):
    for ext in (".json.gz", ".json"):
        if name.endswith(ext):
            return name[:-len(ext)]
    return name


def _absorb(doc, name_hint, data, errors):
    """One parsed offline JSON doc -> data / errors."""
    if isinstance(doc, dict) and "spark" in doc:
        data.update(parse_spark(doc))
    elif isinstance(doc, dict) and "chart" in doc:
        sym = name_hint
        if not sym:
            try:
                sym = (doc["chart"].get("result") or [{}])[0]["meta"]["symbol"]
            except (AttributeError, KeyError, TypeError, IndexError):
                raise ScanError("an offline v8 chart without a symbol: name the file <SYMBOL>.json")
        sym = mkt.plain_symbol(sym)
        try:
            data[sym] = parse_chart(doc, sym)
        except ScanError as e:
            errors[sym] = str(e)
    elif isinstance(doc, dict):
        for k, v in doc.items():
            _absorb(v, k, data, errors)
    else:
        raise ScanError("offline file %s is not a spark answer, a v8 chart or a bundle" % name_hint)


def load_offline(path):
    """A folder of <T>.json(.gz) files or one file -> ({SYM: series}, {SYM: error})."""
    data, errors = {}, {}
    if os.path.isdir(path):
        names = sorted(f for f in os.listdir(path) if f.endswith((".json", ".json.gz")))
        if not names:
            raise ScanError("no .json files in %s" % path)
        for f in names:
            try:
                doc = json.loads(_read_maybe_gz(os.path.join(path, f)))
            except ValueError as e:
                raise ScanError("%s is not valid JSON: %s" % (f, e))
            if isinstance(doc, dict) and ("chart" in doc or "spark" in doc):
                _absorb(doc, "" if "spark" in doc else _stem(f), data, errors)
            else:
                _absorb(doc, "", data, errors)
    elif os.path.isfile(path):
        try:
            doc = json.loads(_read_maybe_gz(path))
        except ValueError as e:
            raise ScanError("%s is not valid JSON: %s" % (path, e))
        _absorb(doc, "", data, errors)
    else:
        raise ScanError("no offline file or folder at %s" % path)
    return data, errors


# ---------------------------------------------------------------- universe

SYMBOL = re.compile(r"^[A-Z0-9][A-Z0-9&\-]{0,19}$")


def csv_rows(text):
    """CSV text -> rows with UPPER-CASE, stripped keys and stripped values."""
    rows = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    return [{(k or "").strip().upper(): (v or "").strip() for k, v in r.items() if k} for r in rows]


def parse_bands(text):
    """sec_list.csv -> {SYMBOL: {"band": 20.0, or None for "No Band", "gsm": "GSM STAGE - I" or ""}}, EQ only."""
    out = {}
    for r in csv_rows(text):
        if r.get("SERIES", "").upper() != "EQ":
            continue
        try:
            band = float(r.get("BAND", ""))
        except ValueError:
            band = None
        rem = r.get("REMARKS", "")
        out[r.get("SYMBOL", "").upper()] = {"band": band, "gsm": rem if rem.upper().startswith("GSM") else ""}
    return out


def band_label(band):
    return "No Band" if band is None else _n(band)


def build_universe(equity_text, bands_text=None, keep_gsm=False):
    """EQUITY_L.csv (+ sec_list.csv) -> (kept [(SYM, name, band label)], counts)."""
    rows = csv_rows(equity_text)
    if not rows or "SYMBOL" not in rows[0] or "SERIES" not in rows[0]:
        raise ScanError("not NSE's EQUITY_L.csv (no SYMBOL and SERIES columns)")
    bands = parse_bands(bands_text) if bands_text else {}
    kept, counts = {}, {"rows": len(rows)}
    for r in rows:
        sym, series = r["SYMBOL"].upper(), r["SERIES"].upper()
        info = bands.get(sym)
        if series in ("BE", "BZ"):
            why = "trade-to-trade (BE/BZ, no intraday)"
        elif series != "EQ":
            why = "series " + (series or "blank")
        elif not SYMBOL.match(sym):
            why = "not a plain symbol"
        elif info and info["gsm"] and not keep_gsm:
            why = "under GSM surveillance"
        else:
            why = "keep"
        counts[why] = counts.get(why, 0) + 1
        if why == "keep":
            kept[sym] = (" ".join(r.get("NAME OF COMPANY", "").split()), band_label(info["band"]) if info else "")
    return [(k,) + kept[k] for k in sorted(kept)], counts


def read_bands(path):
    """trader/universe.txt -> {SYMBOL: band percent, or None for "No Band"}; symbols without a band are left out."""
    out = {}
    if not path or not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as fh:
        for ln in fh:
            parts = [p.strip() for p in ln.rstrip("\n").split("|")]
            if len(parts) >= 3 and parts[2] and not parts[0].startswith("#"):
                try:
                    out[parts[0].upper()] = float(parts[2])
                except ValueError:
                    out[parts[0].upper()] = None
    return out


def circuit_flag(price, prev_close, band):
    """Where a price sits against its circuit (prev close +- band %), for a fixed-band stock. None otherwise.
    NSE rounds the limits to the tick; this is close enough to warn, not to price an order."""
    if band is None or not price or not prev_close:
        return None
    up, lo = prev_close * (1 + band / 100.0), prev_close * (1 - band / 100.0)
    if price >= up * 0.999:
        return "at the upper circuit (%s%% band, limit about Rs %.2f)" % (_n(band), up)
    if price >= up * 0.99:
        return "near the upper circuit (%s%% band, limit about Rs %.2f)" % (_n(band), up)
    if price <= lo * 1.001:
        return "at the lower circuit (%s%% band, limit about Rs %.2f)" % (_n(band), lo)
    if price <= lo * 1.01:
        return "near the lower circuit (%s%% band, limit about Rs %.2f)" % (_n(band), lo)
    return None


# ---------------------------------------------------------------- NSE bhavcopy (daily bars for every stock)

def bhav_name(day):
    return "BhavCopy_NSE_CM_0_0_0_%s_F_0000.csv.zip" % day.strftime("%Y%m%d")


def parse_bhavcopy(raw, series=("EQ",)):
    """A bhavcopy (.csv.zip bytes, or CSV bytes / text) -> (date, {SYM: {o, h, l, c, prev, volume, turnover}})."""
    if isinstance(raw, bytes):
        if raw[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                names = [n for n in z.namelist() if n.lower().endswith(".csv")]
                if not names:
                    raise ScanError("no CSV inside the bhavcopy zip")
                raw = z.read(names[0])
        raw = raw.decode("utf-8", "replace")
    rows = csv_rows(raw)
    if not rows or "TCKRSYMB" not in rows[0] or "CLSPRIC" not in rows[0]:
        raise ScanError("not an NSE bhavcopy (UDiFF format, TckrSymb and ClsPric columns)")
    day, out = None, {}

    def f(r, k):
        try:
            return float(r.get(k) or "")
        except ValueError:
            return None
    for r in rows:
        if r.get("SCTYSRS", "").upper() not in series:
            continue
        day = day or r.get("TRADDT")
        c = f(r, "CLSPRIC")
        if c is None:
            continue
        out[r["TCKRSYMB"].upper()] = {"o": f(r, "OPNPRIC"), "h": f(r, "HGHPRIC"), "l": f(r, "LWPRIC"), "c": c,
                                       "prev": f(r, "PRVSCLSGPRIC"), "volume": int(f(r, "TTLTRADGVOL") or 0),
                                       "turnover": f(r, "TTLTRFVAL") or 0.0}
    if not day:
        raise ScanError("the bhavcopy has no EQ rows")
    return datetime.date.fromisoformat(day[:10]), out


def bhav_days(last_day, n):
    """The last n NSE trading days on or before last_day, oldest first."""
    days, d = [], last_day
    while len(days) < n:
        if trading_day(d)[0]:
            days.append(d)
        d -= datetime.timedelta(days=1)
    return list(reversed(days))


def series_from_bhav(files):
    """[(date, {SYM: row})] -> {SYM: series} shaped like a Yahoo daily chart (one bar a day at 15:30 IST)."""
    data = {}
    for day, rows in sorted(files, key=lambda x: x[0]):
        t = int((mkt.ist_to_utc(datetime.datetime.combine(day, CLOSE)) - datetime.datetime(1970, 1, 1))
                .total_seconds())
        for sym, r in rows.items():
            s = data.setdefault(sym, {"t": [], "c": [], "o": [], "h": [], "l": [], "v": [], "meta": {}})
            s["t"].append(t)
            for k, src in (("c", "c"), ("o", "o"), ("h", "h"), ("l", "l"), ("v", "volume")):
                s[k].append(r[src])
            s["meta"] = {"regularMarketPrice": r["c"], "regularMarketVolume": r["volume"],
                         "turnover": r["turnover"], "previousClose": r["prev"], "source": "bhavcopy"}
    return data


def load_bhavcopies(now_utc, offline=None, cache=BHAV_CACHE, days=BHAV_DAYS, pause=PAUSE, a=None):
    """-> ({SYM: series}, [dates read], [dates NSE had no file for]). Offline: every BhavCopy file in a folder."""
    files, missing = [], []
    if offline:
        if not os.path.isdir(offline):
            raise ScanError("--source bhavcopy --offline wants a folder of BhavCopy_NSE_CM_*.csv(.zip) files")
        names = sorted(f for f in os.listdir(offline) if f.startswith("BhavCopy") and f.endswith((".zip", ".csv")))
        if not names:
            raise ScanError("no BhavCopy files in %s" % offline)
        for f in names:
            with open(os.path.join(offline, f), "rb") as fh:
                files.append(parse_bhavcopy(fh.read()))
        return series_from_bhav(files), [d for d, _ in files], missing
    local = to_local(now_utc)
    last = local.date()
    s = session(last)
    if s is None or local.time() < s[1]:
        last -= datetime.timedelta(days=1)      # today's file only exists after the close
    want = bhav_days(last, days)
    if cache:
        os.makedirs(cache, exist_ok=True)
    fetched = 0
    for d in want:
        p = os.path.join(cache, bhav_name(d)) if cache else None
        raw = None
        if p and os.path.exists(p):
            with open(p, "rb") as fh:
                raw = fh.read()
        else:
            if fetched and pause:
                SLEEP(pause)
            raw = nse_get(BHAV_URL % d.strftime("%Y%m%d"))
            fetched += 1
            if raw is None:
                missing.append(d)
                continue
            if p:
                with open(p, "wb") as fh:
                    fh.write(raw)
        files.append(parse_bhavcopy(raw))
    if a is not None:
        progress(a, "Bhavcopy: %d day(s) read, %d downloaded, %d missing at NSE." % (len(files), fetched, len(missing)))
    return series_from_bhav(files), [d for d, _ in files], missing


# ---------------------------------------------------------------- daily setups

def rsi(closes, n=14):
    """Wilder's RSI on closes (the same math as the reel's refs/scan.py)."""
    if len(closes) < n + 1:
        return None
    g = [max(0.0, closes[i] - closes[i - 1]) for i in range(1, len(closes))]
    lo = [max(0.0, closes[i - 1] - closes[i]) for i in range(1, len(closes))]
    ag, al = sum(g[:n]) / n, sum(lo[:n]) / n
    for i in range(n, len(g)):
        ag = (ag * (n - 1) + g[i]) / n
        al = (al * (n - 1) + lo[i]) / n
    return 100 - 100 / (1 + ag / al) if al else 100.0


def daily_closes(series, now_utc):
    """[(date, close)] of COMPLETE daily bars: null closes dropped, today's bar dropped
    until the session closes, anything dated after the clock dropped."""
    now = to_local(now_utc)
    today = now.date()
    s = session(today)
    today_done = s is None or now.time() >= s[1]
    out = {}
    for ts, c in zip(series["t"], series["c"]):
        if c is None:
            continue
        d = ts_to_local(ts).date()
        if d > today or (d == today and not today_done):
            continue
        out[d] = float(c)  # one bar a day: a late duplicate (the live tick) wins
    return sorted(out.items())


def find_setups(closes):
    """closes (oldest first, >= 30) -> (setup keys, numbers)."""
    c = closes
    last = c[-1]
    hi20 = max(c[-21:-1])
    ma20 = sum(c[-20:]) / 20.0
    ma20_prev = sum(c[-21:-1]) / 20.0
    run = c[-6] / c[-16] - 1
    rng5 = (max(c[-5:]) - min(c[-5:])) / last
    r = rsi(c)
    r_prev = rsi(c[:-1])
    tags = []
    if last > hi20:
        tags.append("breakout_20d")
    if run > 0.10 and rng5 < 0.05:
        tags.append("bull_flag")
    if c[-2] < ma20_prev and last > ma20:
        tags.append("reclaim_ma20")
    if r is not None and r < 30:
        tags.append("oversold")
    if r_prev is not None and r_prev < 30 and last > c[-2]:
        tags.append("oversold_bounce")
    return tags, {"rsi": r, "rsi_prev": r_prev, "high20": hi20, "ma20": ma20,
                  "run_pct": run * 100, "range5_pct": rng5 * 100}


def scan_daily(data, symbols, now_utc, min_price, min_turnover, bands=None):
    """Pure. data = {SYM: series}, min_turnover in rupees, bands {SYM: band %}. Returns (hits, counts, last_date)."""
    hits, dates = [], {}
    counts = {"requested": len(symbols), "fetched": 0, "illiquid": 0, "short": 0, "scanned": 0}
    for sym in symbols:
        s = data.get(sym)
        if not s:
            continue
        counts["fetched"] += 1
        bars = daily_closes(s, now_utc)
        meta = s.get("meta") or {}
        price = meta.get("regularMarketPrice")
        if price is None and bars:
            price = bars[-1][1]
        vol = meta.get("regularMarketVolume")
        turnover = meta.get("turnover")
        if turnover is None and vol is not None and price is not None:
            turnover = price * vol
        if price is None or price < min_price or (min_turnover > 0 and (turnover is None or turnover < min_turnover)):
            counts["illiquid"] += 1
            continue
        if len(bars) < MIN_DAILY_BARS:
            counts["short"] += 1
            continue
        counts["scanned"] += 1
        d_last = bars[-1][0]
        dates[d_last] = dates.get(d_last, 0) + 1
        closes = [c for _, c in bars]
        tags, nums = find_setups(closes)
        if tags:
            hit = {"symbol": sym, "setups": tags, "price": round(closes[-1], 2),
                   "close_date": d_last.isoformat(), "rsi": round(nums["rsi"], 1),
                   "volume": int(vol) if vol is not None else None,
                   "turnover": int(round(turnover)) if turnover is not None else None}
            if bands is not None and sym in bands:
                hit["band"] = band_label(bands[sym])
                flag = circuit_flag(closes[-1], closes[-2], bands[sym])
                if flag:
                    hit["flags"] = [flag]
            hits.append(hit)
    hits.sort(key=lambda h: (-(h["turnover"] or 0), h["symbol"]))  # most rupees traded first
    last_date = max(dates, key=lambda d: (dates[d], d)) if dates else None
    counts["hits"] = len(hits)
    return hits, counts, last_date


# ---------------------------------------------------------------- opening-range breakout

def slot(day, k):
    return datetime.datetime.combine(day, OPEN) + datetime.timedelta(minutes=BAR_MIN * k)


def session_bars(series, day, cutoff):
    """5-minute bars of `day` that are complete at `cutoff` (naive India time),
    on the grid, with a close. Sorted, one per slot."""
    s = session(day)
    close_t = s[1] if s else CLOSE
    out = {}
    hs, ls = series.get("h"), series.get("l")
    for i, ts in enumerate(series["t"]):
        c = series["c"][i]
        if c is None:
            continue
        et = ts_to_local(ts)
        if et.date() != day or et.second or et.minute % BAR_MIN:
            continue  # another day, or the live tick off the grid
        if et.time() < OPEN or et.time() >= close_t:
            continue  # pre-open, the 15:30 close and the closing session
        if et + datetime.timedelta(minutes=BAR_MIN) > cutoff:
            continue  # still in progress at the cutoff
        v = series.get("v")
        out[et] = {"start": et, "c": float(c),
                   "h": None if not hs or hs[i] is None else float(hs[i]),
                   "l": None if not ls or ls[i] is None else float(ls[i]),
                   "v": (v[i] or 0) if v else 0}
    return [out[k] for k in sorted(out)]


def usable(bars, day, cutoff, n_range):
    """Every slot from 9:15 to the cutoff is there, and at least the range."""
    want = int((cutoff - slot(day, 0)).total_seconds() // (BAR_MIN * 60))
    s = session(day)
    if s:
        want = min(want, int((datetime.datetime.combine(day, s[1]) - slot(day, 0)).total_seconds()
                             // (BAR_MIN * 60)))
    if want < n_range or len(bars) != want:
        return False
    return all(b["start"] == slot(day, k) for k, b in enumerate(bars))


def orb_candidate(bars, n_range):
    """Stage 1, closes only: some completed bar after the range closed at or above
    the highest close of the range. Necessary for a breakout (range high >= any range close)."""
    top = max(b["c"] for b in bars[:n_range])
    return any(b["c"] >= top for b in bars[n_range:])


def orb_hit(bars, n_range):
    """Stage 2, real highs and lows: the first completed bar to CLOSE above the range high."""
    rng = bars[:n_range]
    if any(b["h"] is None or b["l"] is None for b in rng):
        return None
    oh = max(b["h"] for b in rng)
    ol = min(b["l"] for b in rng)
    for k in range(n_range, len(bars)):
        b = bars[k]
        if b["c"] > oh:
            closes_at = b["start"] + datetime.timedelta(minutes=BAR_MIN)
            return {"price": round(b["c"], 2), "at": clock_label(closes_at),
                    "bar_start": b["start"].strftime("%H:%M"), "bar_index": k,
                    "or_high": round(oh, 2), "or_low": round(ol, 2),
                    "pct_over": round((b["c"] / oh - 1) * 100, 2), "_t": closes_at}
    return None


def orb_window(now_utc, at, or_minutes, until, explicit_day=None):
    """-> (day, cutoff naive IST) or raise ScanError with the plain message."""
    now = to_local(now_utc)
    day = explicit_day or now.date()
    if or_minutes < BAR_MIN or or_minutes % BAR_MIN or or_minutes > 120:
        raise ScanError("--or-minutes wants a multiple of 5 from 5 to 120 (15 is the classic)")
    ok, why = trading_day(day)
    if not ok:
        raise ScanError("No session on %s (%s): the market is closed. Run orb on a trading day "
                        "after the opening range, or replay a past day with --offline." % (day_label(day), why))
    s = session(day)
    range_end = slot(day, or_minutes // BAR_MIN)
    first_close = range_end + datetime.timedelta(minutes=BAR_MIN)
    close_dt = datetime.datetime.combine(day, s[1])
    if at is not None:
        cutoff = datetime.datetime.combine(day, at)
        if explicit_day is None and cutoff > now + datetime.timedelta(seconds=59):
            raise ScanError("--at %s is later than now (%s IST)." % (at.strftime("%H:%M"), clock_label(now)))
        if cutoff > close_dt:
            raise ScanError("--at %s is after the %s close on %s." % (at.strftime("%H:%M"), clock_label(close_dt),
                                                                       day_label(day)))
    else:
        cutoff = now.replace(second=0, microsecond=0)
        if cutoff >= close_dt:
            raise ScanError("The market closed at %s IST on %s. Replay the session with --at 09:45."
                            % (clock_label(close_dt), day_label(day)))
    if cutoff < first_close:
        raise ScanError("It is %s IST: the %d-minute opening range runs %s to %s and the first bar after it "
                        "closes at %s. Run orb again after %s."
                        % (clock_label(cutoff), or_minutes, clock_label(slot(day, 0)), clock_label(range_end),
                           clock_label(first_close), clock_label(first_close)))
    if until is not None and cutoff.time() > until:
        raise ScanError("It is %s IST, after %s, your last time for new entries (no_entries_after): an "
                        "opening-range breakout found now is expired. Run orb tomorrow after %s, or replay "
                        "today with --at 09:45." % (clock_label(cutoff), until.strftime("%H:%M"),
                                                      clock_label(first_close)))
    return day, cutoff


def scan_orb(stage1, symbols, day, cutoff, or_minutes, min_price=0.0, min_turnover=0, confirm=None,
             max_confirm=None, bands=None):
    """stage1 = {SYM: series} with closes (spark or v8). confirm(sym) -> series with highs/lows
    (None = use the stage-1 series). With confirm and max_confirm, only the max_confirm most
    traded candidates (rupee turnover so far) are confirmed; the rest are counted as unconfirmed.
    bands = {SYM: band %} flags hits at or near a circuit.
    Returns (hits, counts, failed {sym: why})."""
    n_range = or_minutes // BAR_MIN
    counts = {"requested": len(symbols), "fetched": 0, "unusable": 0, "illiquid": 0, "scanned": 0,
              "candidates": 0, "confirmed": 0, "unconfirmed": 0}
    hits, failed, cands = [], {}, []
    for sym in symbols:
        s = stage1.get(sym)
        if not s:
            continue
        counts["fetched"] += 1
        bars = session_bars(s, day, cutoff)
        if not usable(bars, day, cutoff, n_range):
            counts["unusable"] += 1
            continue
        if s.get("v"):
            turnover = sum(b["c"] * b["v"] for b in bars)
        else:
            turnover = bars[-1]["c"] * ((s.get("meta") or {}).get("regularMarketVolume") or 0)
        if bars[-1]["c"] < min_price or turnover < min_turnover:
            counts["illiquid"] += 1
            continue
        counts["scanned"] += 1
        if orb_candidate(bars, n_range):
            cands.append((sym, bars, turnover))
    counts["candidates"] = len(cands)
    if confirm is not None and max_confirm and len(cands) > max_confirm:
        cands.sort(key=lambda x: -x[2])
        counts["unconfirmed"] = len(cands) - max_confirm
        cands = cands[:max_confirm]
    for sym, bars, _ in cands:
        full = bars
        if confirm is not None:
            try:
                s2 = confirm(sym)
            except ScanError as e:
                failed[sym] = str(e)
                continue
            full = session_bars(s2, day, cutoff)
            if not usable(full, day, cutoff, n_range):
                failed[sym] = "the v8 chart has a missing bar"
                continue
        counts["confirmed"] += 1
        h = orb_hit(full, n_range)
        if h:
            hit = dict({"symbol": sym, "setups": ["orb"]}, **h)
            meta = (stage1.get(sym) or {}).get("meta") or {}
            prev = meta.get("chartPreviousClose") or meta.get("previousClose")
            if bands is not None and sym in bands:
                hit["band"] = band_label(bands[sym])
                flag = circuit_flag(full[-1]["c"], prev, bands[sym])
                if flag:
                    hit["flags"] = [flag]
            hits.append(hit)
    hits.sort(key=lambda x: (x["_t"], x["symbol"]))
    for h in hits:
        del h["_t"]
    counts["hits"] = len(hits)
    return hits, counts, failed


# ---------------------------------------------------------------- fetching

def progress(a, msg):
    if not getattr(a, "json", False) and not getattr(a, "quiet", False):
        print(msg, file=sys.stderr)


def fetch_spark(symbols, rng, interval, pause, a=None):
    """Batches of 20. -> ({SYM: series}, {SYM: error})."""
    data, failed = {}, {}
    batches = [symbols[i:i + SPARK_MAX] for i in range(0, len(symbols), SPARK_MAX)]
    for k, batch in enumerate(batches):
        if k and pause:
            SLEEP(pause)
        wanted = {to_yahoo(s): s for s in batch}
        try:
            got = parse_spark(yahoo_get(spark_path(batch, rng, interval)), wanted)
        except (ScanError, ValueError) as e:
            for s in batch:
                failed[s] = str(e)
            continue
        for s in batch:
            if s in got:
                data[s] = got[s]
            else:
                failed[s] = "no data from Yahoo"
        if a is not None and len(batches) > 25 and (k + 1) % 50 == 0:
            progress(a, "  spark %d of %d requests" % (k + 1, len(batches)))
    return data, failed


def read_symbols(a, offline_syms=None):
    if a.symbols:
        syms = [mkt.plain_symbol(s) for s in re.split(r"[,\s]+", a.symbols.upper()) if s]
    elif a.watchlist:
        syms = symbols_from_file(a.watchlist)
    elif offline_syms is not None and not a.universe:
        syms = sorted(offline_syms)  # offline: every chart in the file, unless a list was given
    else:
        path = a.universe or DEFAULT_UNIVERSE
        if not os.path.exists(path):
            raise ScanError("no %s yet: run `scan.py universe` first, or pass --symbols" % path)
        syms = symbols_from_file(path)
    out = []
    for s in syms:
        if s not in out:
            out.append(s)
    if a.limit:
        out = out[:a.limit]
    if not out:
        raise ScanError("no symbols to scan")
    return out


def symbols_from_file(path):
    if not os.path.exists(path):
        raise ScanError("no file at %s" % path)
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    if text.lstrip().startswith(("{", "[")):
        try:
            doc = json.loads(text)
        except ValueError as e:
            raise ScanError("%s is not valid JSON: %s" % (path, e))
        items = doc.get("hits", []) if isinstance(doc, dict) else doc
        return [mkt.plain_symbol(x.get("symbol") if isinstance(x, dict) else x) for x in items if x]
    out = []
    for ln in text.splitlines():
        ln = ln.strip()
        if ln and not ln.startswith("#"):
            out.append(mkt.plain_symbol(ln.split("|")[0]))
    return out


def read_config(path):
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except ValueError as e:
        raise ScanError("%s is not valid JSON: %s" % (path, e))
    return cfg if isinstance(cfg, dict) else {}


def write_json(path, doc):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")


def money(x):
    return mkt.inr(x)


def crore(x):
    """Rupees -> 'Rs 12.3 crore'."""
    return "Rs %s crore" % ("{:,.1f}".format(x / CRORE) if x < 100 * CRORE else "{:,.0f}".format(x / CRORE))


# ---------------------------------------------------------------- commands

def cmd_universe(a):
    t0 = time.time()
    if a.offline:
        texts = {}
        for fname in (EQUITY_FILE, BANDS_FILE):
            p = os.path.join(a.offline, fname)
            if os.path.exists(p):
                with open(p, encoding="utf-8", errors="replace") as fh:
                    texts[fname] = fh.read()
        if EQUITY_FILE not in texts:
            raise ScanError("no %s in %s" % (EQUITY_FILE, a.offline))
    else:
        texts = {}
        for k, (fname, sub) in enumerate(((EQUITY_FILE, "equities/"), (BANDS_FILE, "equities/"))):
            if k and a.pause:
                SLEEP(a.pause)
            raw = nse_get(NSE_ARCHIVE + sub + fname, timeout=60)
            if raw is None:
                if fname == EQUITY_FILE:
                    raise ScanError("NSE has no %s right now (HTTP 404): try again later" % fname)
                continue
            texts[fname] = raw.decode("utf-8", "replace")
    kept, counts = build_universe(texts[EQUITY_FILE], texts.get(BANDS_FILE), a.keep_gsm)
    if not a.no_write:
        d = os.path.dirname(a.out)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as fh:
            for sym, name, band in kept:
                fh.write("%s|%s|%s\n" % (sym, name, band))
    dropped = {k: v for k, v in counts.items() if k not in ("keep", "rows")}
    bands = {}
    for _, _, b in kept:
        bands[b or "unknown"] = bands.get(b or "unknown", 0) + 1
    if a.json:
        print(json.dumps({"count": len(kept), "rows": counts.get("rows", 0), "dropped": dropped,
                          "bands": bands, "band_file": BANDS_FILE in texts,
                          "out": None if a.no_write else a.out, "seconds": round(time.time() - t0, 1)}, indent=2))
    else:
        print("NSE equity list (%s): %s rows." % (EQUITY_FILE, "{:,}".format(counts.get("rows", 0))))
        print("Kept %s EQ-series stocks you can trade intraday." % "{:,}".format(len(kept)))
        if dropped:
            print("Dropped: " + ", ".join("%s %s" % ("{:,}".format(v), k)
                                          for k, v in sorted(dropped.items(), key=lambda kv: -kv[1])) + ".")
        if BANDS_FILE in texts:
            order = ["2", "5", "10", "20", "No Band"]
            print("Price bands: " + ", ".join("%s %s" % ("{:,}".format(bands[b]), (b + "%") if b != "No Band" else
                                                         "no fixed band (F&O)")
                                              for b in order if b in bands) + ".")
        else:
            print("No %s: price bands and GSM surveillance are unknown, so circuits are not flagged." % BANDS_FILE)
        if not a.no_write:
            print("Wrote %s (one SYMBOL|Name|band a line)." % a.out)
    return 0 if kept else 1


def cmd_daily(a):
    t0 = time.time()
    now = parse_now(a.now)
    offline_syms = None
    missing = []
    if a.source == "bhavcopy":
        data, read, missing = load_bhavcopies(now, a.offline, None if a.no_cache else a.cache, BHAV_DAYS, a.pause, a)
        failed = {}
        if a.offline or not (a.symbols or a.watchlist or a.universe or os.path.exists(DEFAULT_UNIVERSE)):
            offline_syms = sorted(data)
    elif a.offline:
        data, failed = load_offline(a.offline)
        offline_syms = sorted(set(data) | set(failed))
    symbols = read_symbols(a, offline_syms)
    if a.source == "yahoo" and not a.offline:
        progress(a, "Fetching daily closes for %s symbols (%d spark requests)..."
                 % ("{:,}".format(len(symbols)), (len(symbols) + SPARK_MAX - 1) // SPARK_MAX))
        data, failed = fetch_spark(symbols, "3mo", "1d", a.pause, a)
    bands = read_bands(a.universe or DEFAULT_UNIVERSE)
    hits, counts, last_date = scan_daily(data, symbols, now, a.min_price, a.min_turnover * CRORE, bands or None)
    nfailed = len(symbols) - counts["fetched"]
    as_of = ("%s close" % last_date.isoformat()) if last_date else None
    doc = {"created_by": "trader-scanner", "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "mode": "daily",
           "as_of": as_of, "universe": len(symbols), "scanned": counts["scanned"], "failed": nfailed,
           "source": a.source, "exchange": "NSE",
           "filters": {"min_price": a.min_price, "min_turnover_crore": a.min_turnover},
           "note": NOTE, "hits": hits}
    if missing:
        doc["bhavcopy_missing"] = [d.isoformat() for d in missing]
    if a.offline:
        doc["offline"] = os.path.basename(a.offline.rstrip("/"))
    if not a.no_write:
        write_json(a.out, doc)
    if a.json:
        print(json.dumps(dict(doc, counts=counts, seconds=round(time.time() - t0, 1)), indent=2))
        return 0 if hits else 1
    local = to_local(now)
    print("Daily scan, %s IST, closes through %s (%s, daily closes only)." % (
        local.strftime("%a %Y-%m-%d %H:%M"), last_date.isoformat() if last_date else "nothing",
        "NSE bhavcopy" if a.source == "bhavcopy" else "Yahoo spark"))
    if missing:
        print("NSE had no bhavcopy for %s: those days are left out." % ", ".join(d.isoformat() for d in missing))
    print("Fetched %s of %s charts%s. %s passed the liquidity filter (Rs %s+ and %s+ turnover)%s; "
          "%s scanned." % ("{:,}".format(counts["fetched"]), "{:,}".format(len(symbols)),
                           (" (%s failed or had no data)" % "{:,}".format(nfailed)) if nfailed else "",
                           "{:,}".format(counts["fetched"] - counts["illiquid"]), _n(a.min_price),
                           crore(a.min_turnover * CRORE),
                           (", %d had under %d days" % (counts["short"], MIN_DAILY_BARS)) if counts["short"] else "",
                           "{:,}".format(counts["scanned"])))
    if hits:
        per = [(k, sum(1 for h in hits if k in h["setups"])) for k, _ in SETUPS]
        print("%d chart%s matched a setup: %s." % (len(hits), "" if len(hits) == 1 else "s",
                                                  ", ".join("%d %s" % (n, LABEL[k]) for k, n in per if n)))
        print("Most traded first (rupee turnover):")
    else:
        print("No setups.")
    for h in hits[:a.show]:
        print("  %-12s %14s  RSI %5.1f  %s%s" % (h["symbol"], money(h["price"]), h["rsi"],
                                                 ", ".join(LABEL[t] for t in h["setups"]),
                                                 ("  [%s]" % "; ".join(h["flags"])) if h.get("flags") else ""))
    if len(hits) > a.show:
        print("  ... and %d more in the watchlist (--show N for more)." % (len(hits) - a.show))
    if not a.no_write:
        print("Wrote %s (mode daily, %d hit%s)." % (a.out, len(hits), "" if len(hits) == 1 else "s"))
    print(NOTE + " Next: pick one chart, then /trader-news SYMBOL.")
    return 0 if hits else 1


def _n(x):
    x = float(x)
    return str(int(x)) if x == int(x) else "%.2f" % x


def cmd_orb(a):
    t0 = time.time()
    now = parse_now(a.now)
    at = parse_hhmm(a.at) if a.at else None
    cfg = read_config(a.config)
    until = parse_hhmm(a.until or cfg.get("no_entries_after") or "14:45", "--until")
    data = failed = None
    explicit_day = None
    offline_syms = None
    if a.offline:
        data, failed = load_offline(a.offline)
        offline_syms = sorted(set(data) | set(failed))
        if not a.now:
            days = [ts_to_local(s["t"][-1]).date() for s in data.values() if s["t"]]
            if days:
                explicit_day = max(days)
                if at is None:
                    raise ScanError("offline replay: give --at HH:MM or --now \"YYYY-MM-DD HH:MM\"")
    day, cutoff = orb_window(now, at, a.or_minutes, until, explicit_day)
    symbols = read_symbols(a, offline_syms)
    confirm = None
    if not a.offline:
        today = to_local(parse_now(None)).date()
        if (today - day).days > 6:
            raise ScanError("Yahoo's free 5-minute history is short: replay %s with --offline" % day.isoformat())
        rng = "1d" if day == today else "5d"
        progress(a, "Stage 1: 5-minute closes for %s symbols (%d spark requests)..."
                 % ("{:,}".format(len(symbols)), (len(symbols) + SPARK_MAX - 1) // SPARK_MAX))
        data, failed = fetch_spark(symbols, rng, "%dm" % BAR_MIN, a.pause, a)
        done = []

        def confirm(sym):
            if a.pause:
                SLEEP(a.pause)
            done.append(sym)
            if len(done) % 50 == 0:
                progress(a, "  stage 2: %d v8 charts so far" % len(done))
            return parse_chart(yahoo_get(chart_path(sym, rng, "%dm" % BAR_MIN)), sym)
    bands = read_bands(a.universe or DEFAULT_UNIVERSE)
    hits, counts, failed2 = scan_orb(data, symbols, day, cutoff, a.or_minutes, a.min_price,
                                     a.min_turnover * CRORE, confirm, a.max_confirm, bands or None)
    failed = dict(failed or {})
    failed.update(failed2)
    nfailed = len([s for s in symbols if s in failed])
    as_of = "%s %s IST" % (day.isoformat(), cutoff.strftime("%H:%M"))
    doc = {"created_by": "trader-scanner", "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "mode": "orb",
           "as_of": as_of, "universe": len(symbols), "scanned": counts["scanned"], "failed": nfailed,
           "unconfirmed": counts["unconfirmed"], "source": "yahoo", "exchange": "NSE", "or_minutes": a.or_minutes,
           "interval": "%dm" % BAR_MIN,
           "filters": {"min_price": a.min_price, "min_turnover_crore": a.min_turnover}, "note": NOTE, "hits": hits}
    if a.offline:
        doc["offline"] = os.path.basename(a.offline.rstrip("/"))
    if not a.no_write:
        write_json(a.out, doc)
    if a.json:
        print(json.dumps(dict(doc, counts=counts, seconds=round(time.time() - t0, 1)), indent=2))
        return 0 if hits else 1
    print("Opening-range breakout scan, %s %s IST: %d-minute range (%s to %s), 5-minute bars, Yahoo."
          % (day_label(day), clock_label(cutoff), a.or_minutes, clock_label(slot(day, 0)),
             clock_label(slot(day, a.or_minutes // BAR_MIN))))
    print("Fetched %s of %s charts%s; %s usable%s; %s candidates, %s confirmed with real highs and lows."
          % ("{:,}".format(counts["fetched"]), "{:,}".format(len(symbols)),
             (" (%s failed or had no data)" % "{:,}".format(nfailed)) if nfailed else "",
             "{:,}".format(counts["scanned"]),
             (" (%s under the price / turnover floor)" % "{:,}".format(counts["illiquid"])) if counts["illiquid"] else "",
             "{:,}".format(counts["candidates"]), "{:,}".format(counts["confirmed"])))
    if counts["unconfirmed"]:
        print("PARTIAL: %s more candidates were not checked (only the %s most traded are; --max-confirm 0 "
              "checks all)." % ("{:,}".format(counts["unconfirmed"]), "{:,}".format(a.max_confirm)))
    if hits:
        print("%d of %s charts closed above their opening-range high by %s:"
              % (len(hits), ("the %s checked" % "{:,}".format(counts["confirmed"])) if counts["unconfirmed"]
                 else "{:,}".format(counts["scanned"]), clock_label(cutoff)))
        for h in hits[:a.show]:
            print("  %8s  %-12s %14s  range %s to %s  %+.2f%% over%s" % (
                h["at"], h["symbol"], money(h["price"]), _p(h["or_low"]), _p(h["or_high"]), h["pct_over"],
                ("  [%s]" % "; ".join(h["flags"])) if h.get("flags") else ""))
        if len(hits) > a.show:
            print("  ... and %d more in the watchlist (--show N for more)." % (len(hits) - a.show))
    else:
        print("No chart closed above its opening-range high by %s." % clock_label(cutoff))
    if not a.no_write:
        print("Wrote %s (mode orb, %d hit%s)." % (a.out, len(hits), "" if len(hits) == 1 else "s"))
    print(NOTE + " Next: pick one chart, then /trader-news SYMBOL and /trader-entry SYMBOL.")
    return 0 if hits else 1


def _p(x):
    return "{:,.2f}".format(x)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Chart Scanner (trader-scanner): NSE daily setups and "
                                             "opening-range breakouts.")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("universe", help="download NSE's equity list -> trader/universe.txt")
    p.add_argument("--out", default=DEFAULT_UNIVERSE)
    p.add_argument("--offline", metavar="DIR", help="a folder with EQUITY_L.csv (and sec_list.csv)")
    p.add_argument("--keep-gsm", action="store_true", help="keep stocks under GSM surveillance")
    p.add_argument("--no-write", action="store_true")
    p.add_argument("--pause", type=float, default=PAUSE)
    p.add_argument("--json", action="store_true")

    def common(p, min_price, min_turnover):
        g = p.add_mutually_exclusive_group()
        g.add_argument("--symbols", help="comma-separated NSE symbols instead of the universe")
        g.add_argument("--watchlist", metavar="FILE", help="a watchlist.json (hits) or a text file of symbols")
        p.add_argument("--universe", help="symbol list, one SYMBOL|Name|band a line (default %s)" % DEFAULT_UNIVERSE)
        p.add_argument("--limit", type=int, help="scan only the first N symbols")
        p.add_argument("--min-price", type=float, default=min_price, help="rupees (default %s)" % _n(min_price))
        p.add_argument("--min-turnover", type=float, default=min_turnover,
                       help="rupee turnover in crore (default %s)" % _n(min_turnover))
        p.add_argument("--offline", metavar="PATH", help="fixture folder or file instead of the network")
        p.add_argument("--now", help='pretend it is this time ("2026-12-01 09:45" India time, or ...Z)')
        p.add_argument("--out", default="trader/watchlist.json")
        p.add_argument("--no-write", action="store_true")
        p.add_argument("--pause", type=float, default=PAUSE, help="seconds between requests (%.1f)" % PAUSE)
        p.add_argument("--show", type=int, default=50, help="hits to print (all are written)")
        p.add_argument("--quiet", action="store_true")
        p.add_argument("--json", action="store_true")

    p = sub.add_parser("daily", help="pre-market setups from daily closes")
    common(p, 20.0, 10.0)
    p.add_argument("--source", choices=["yahoo", "bhavcopy"], default="yahoo",
                   help="yahoo (default) or bhavcopy (NSE's own end-of-day files)")
    p.add_argument("--cache", default=BHAV_CACHE, help="where bhavcopy files are kept (%s)" % BHAV_CACHE)
    p.add_argument("--no-cache", action="store_true", help="do not keep the bhavcopy files")
    p = sub.add_parser("orb", help="opening-range breakouts so far today")
    common(p, 20.0, 0.0)
    p.add_argument("--or-minutes", type=int, default=15)
    p.add_argument("--max-confirm", type=int, default=MAX_CONFIRM,
                   help="v8 charts to fetch in stage 2, most traded first (%d; 0 = all)" % MAX_CONFIRM)
    p.add_argument("--at", help="cut the clock at this India time, HH:MM")
    p.add_argument("--until", help="no new entries after HH:MM (default: config no_entries_after, 14:45)")
    p.add_argument("--config", default="trader/config.json")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        return {"universe": cmd_universe, "daily": cmd_daily, "orb": cmd_orb}[a.cmd](a)
    except ScanError as e:
        print("scan.py: %s" % e, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("scan.py: stopped", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
