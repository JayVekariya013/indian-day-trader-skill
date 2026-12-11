"""The Indian market (NSE) clock, calendar, tick sizes and symbols, shared by
every trader-* skill. Standard library only.

Every skill folder carries an identical copy of this file so each folder still
works on its own when copied into ~/.claude/skills/. tests/test_market_in.py
checks that the copies stay byte-identical: edit one, then copy it to the rest.

Time: India Standard Time is UTC+05:30 all year (no daylight saving), so the
clock is worked out here and never from the computer's own time zone.

NSE equity session (capital market segment):
  09:00-09:08  pre-open order entry, 09:08-09:15 matching (no continuous trading)
  09:15-15:30  normal market (the session every skill uses)
  15:30-15:40  closing auction for stocks with F&O (from 7 December 2026)
  15:50-16:00  post-close session (orders at the closing price only)

From 3 August to 4 December 2026 the closing auction sat inside these hours:
stocks with F&O stopped continuous trading at 15:15. Past 5-minute bars of that
period stop being continuous there (trader-timemachine allows for it). These
timings come from broker and news pages, not read from an NSE circular. Groww's
bars of 7 December 2026 agree: 75 bars to 15:30, then one auction print for
stocks with F&O.

Holidays: NSE trading holidays for the equity segment, calendar year 2026, as
listed from NSE's circular of 2025-12-12 (15 weekday holidays). NSE had not
published a 2027 list when this was written (2026-12-02): add it here when it
is out. For a year not in CALENDAR_YEARS every weekday counts as a trading day
and the skills say the holiday list is unknown. NSE sometimes adds a holiday
at short notice (an election, for example): check nseindia.com when unsure.

Muhurat trading (a one-hour evening session on Diwali) is not covered: the
skills treat that day as closed for day trading.

Tick sizes: NSE's price-band tick sizes for the capital market segment from
April 2025. NSE assigns each stock its band from a reference closing price and
reviews it monthly, so the band from today's price can differ from NSE's near a
band edge. Use the tick your broker shows (or "tick_size" in trader/config.json)
when they disagree.
"""

import datetime
import urllib.parse
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP

IST = datetime.timedelta(hours=5, minutes=30)
ZONE = "IST"

PREOPEN = datetime.time(9, 0)
OPEN = datetime.time(9, 15)
CLOSE = datetime.time(15, 30)

HOLIDAYS = {
    "2026-01-26": "Republic Day",
    "2026-03-03": "Holi",
    "2026-03-26": "Shri Ram Navami",
    "2026-03-31": "Shri Mahavir Jayanti",
    "2026-04-03": "Good Friday",
    "2026-04-14": "Dr. Baba Saheb Ambedkar Jayanti",
    "2026-05-01": "Maharashtra Day",
    "2026-05-28": "Bakri Id",
    "2026-06-26": "Muharram",
    "2026-09-14": "Ganesh Chaturthi",
    "2026-10-02": "Mahatma Gandhi Jayanti",
    "2026-10-20": "Dussehra",
    "2026-11-10": "Diwali Balipratipada",
    "2026-11-24": "Prakash Gurpurb Sri Guru Nanak Dev",
    "2026-12-25": "Christmas",
}
# A weekday session that ends early: {"YYYY-MM-DD": (datetime.time, "why")}. NSE has none planned.
SHORT_SESSIONS = {}
# Special sessions this pack does not trade (Muhurat trading on Diwali).
SPECIAL_SESSIONS = {
    "2026-11-08": "Muhurat trading (Diwali Laxmi Pujan), a special evening session",
}
CALENDAR_YEARS = (2026,)
CALENDAR_SOURCE = "NSE circular of 2025-12-12, trading holidays for 2026"

# (upper bound in rupees, upper bound included?, tick in rupees)
TICK_BANDS = (
    (Decimal("250"), False, Decimal("0.01")),
    (Decimal("1000"), True, Decimal("0.05")),
    (Decimal("5000"), True, Decimal("0.10")),
    (Decimal("10000"), True, Decimal("0.50")),
    (Decimal("20000"), True, Decimal("1")),
    (None, True, Decimal("5")),
)

YAHOO_SUFFIX = {"NSE": ".NS", "BSE": ".BO"}


# ---------------------------------------------------------------- time

def to_ist(utc):
    """Naive (or aware) UTC -> naive India time."""
    if utc.tzinfo is not None:
        utc = (utc - utc.utcoffset()).replace(tzinfo=None)
    return utc + IST


def ist_to_utc(local):
    """Naive India time -> naive UTC."""
    return local.replace(tzinfo=None) - IST


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0, tzinfo=None)


def parse_now(text, error=ValueError):
    """ISO time -> naive UTC. A time without an offset is India time. Empty = now."""
    if not text:
        return utc_now()
    t = str(text).strip().replace("Z", "+00:00")
    try:
        dt = datetime.datetime.fromisoformat(t)
    except ValueError:
        raise error("--now wants a time like \"2026-12-01 10:15\" (India time) or ...Z (UTC)")
    if dt.tzinfo is None:
        return ist_to_utc(dt)
    return (dt - dt.utcoffset()).replace(tzinfo=None)


# ---------------------------------------------------------------- calendar

def calendar_known(d):
    return d.year in CALENDAR_YEARS


def trading_day(d):
    """(is_trading_day, reason). Weekends, NSE holidays and special sessions."""
    if d.weekday() >= 5:
        return False, "weekend"
    key = d.isoformat()
    if key in HOLIDAYS:
        return False, "NSE holiday: " + HOLIDAYS[key]
    if key in SPECIAL_SESSIONS:
        return False, SPECIAL_SESSIONS[key]
    return True, ""


def session(d):
    """(open, close) India time for a trading day, else None."""
    ok, _ = trading_day(d)
    if not ok:
        return None
    short = SHORT_SESSIONS.get(d.isoformat())
    return OPEN, (short[0] if short else CLOSE)


def short_session(d):
    """The reason a day closes early, or None."""
    s = SHORT_SESSIONS.get(d.isoformat())
    return s[1] if s else None


def next_open(d, include_today=True):
    """The next trading day on or after d (after d if include_today is False)."""
    nd = d if include_today else d + datetime.timedelta(days=1)
    for _ in range(30):
        if session(nd):
            return nd
        nd += datetime.timedelta(days=1)
    return None


def minutes(t):
    return t.hour * 60 + t.minute


# ---------------------------------------------------------------- prices

def _d(x):
    return x if isinstance(x, Decimal) else Decimal(str(x))


def tick_size(price, override=None):
    """NSE tick for a price (Decimal). override wins when given."""
    if override:
        return _d(override)
    p = _d(price)
    for upper, inclusive, tick in TICK_BANDS:
        if upper is None or p < upper or (inclusive and p == upper):
            return tick
    return TICK_BANDS[-1][2]


def round_tick(price, mode="nearest", tick=None, ref=None):
    """Snap a price to the tick. mode: nearest (half up), down or up.
    The tick comes from ref (the stock's reference price) when given, else from price."""
    p = _d(price)
    t = _d(tick) if tick else tick_size(p if ref is None else ref)
    rounding = {"nearest": ROUND_HALF_UP, "down": ROUND_FLOOR, "up": ROUND_CEILING}[mode]
    n = (p / t).quantize(Decimal(1), rounding=rounding)
    return (n * t).quantize(Decimal("0.01"))


def on_tick(price, tick=None, ref=None):
    p = _d(price)
    t = _d(tick) if tick else tick_size(p if ref is None else ref)
    return (p / t) == (p / t).to_integral_value()


def inr(x, decimals=2):
    """Rs 1,23,456.78 (Indian digit grouping)."""
    v = _d(x).quantize(Decimal(1) / (Decimal(10) ** decimals), rounding=ROUND_HALF_UP) if decimals else \
        _d(x).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    neg = v < 0
    s = "%s" % abs(v)
    whole, _, frac = s.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return "%sRs %s%s" % ("-" if neg else "", whole, ("." + frac) if frac else "")


# ---------------------------------------------------------------- charges (NSE equity intraday)

# What one intraday round trip costs on top of the price move, from Zerodha's charges page
# (zerodha.com/charges, read 2026-12-02). Brokerage differs by broker: set yours in
# trader/config.json under "charges". Statutory charges change rarely but do change: check
# your broker's contract note against these now and then.
CHARGES = {
    "source": "zerodha.com/charges, equity intraday, read 2026-12-02",
    "brokerage_pct": 0.03,          # per executed order ...
    "brokerage_max": 20.0,          # ... or Rs 20, whichever is lower
    "stt_sell_pct": 0.025,          # securities transaction tax, sell side only
    "exchange_pct": 0.00307,        # NSE transaction charge, both sides
    "sebi_per_crore": 10.0,         # SEBI turnover fee, both sides
    "ipft_per_crore": 0.01,         # NSE investor protection fund, both sides
    "stamp_buy_pct": 0.003,         # stamp duty, buy side only
    "gst_pct": 18.0,                # on brokerage + exchange + SEBI (+ IPFT) charges
}
CRORE = 10000000.0


def charges(buy_value, sell_value, rates=None):
    """Charges for one intraday round trip: a buy of buy_value and a sell of sell_value rupees,
    one executed order each. -> {"brokerage", "stt", "exchange", "sebi", "ipft", "stamp", "gst", "total"},
    rupees rounded to the paisa. rates overrides CHARGES key by key."""
    r = dict(CHARGES)
    r.update(rates or {})
    b, s = float(buy_value), float(sell_value)

    def brokerage(v):
        if v <= 0:
            return 0.0
        return min(v * float(r["brokerage_pct"]) / 100.0, float(r["brokerage_max"]))
    turnover = b + s
    out = {
        "brokerage": brokerage(b) + brokerage(s),
        "stt": s * float(r["stt_sell_pct"]) / 100.0,
        "exchange": turnover * float(r["exchange_pct"]) / 100.0,
        "sebi": turnover * float(r["sebi_per_crore"]) / CRORE,
        "ipft": turnover * float(r["ipft_per_crore"]) / CRORE,
        "stamp": b * float(r["stamp_buy_pct"]) / 100.0,
    }
    out["gst"] = (out["brokerage"] + out["exchange"] + out["sebi"] + out["ipft"]) * float(r["gst_pct"]) / 100.0
    out = {k: round(v, 2) for k, v in out.items()}
    out["total"] = round(sum(out.values()), 2)
    return out


# ---------------------------------------------------------------- symbols

def plain_symbol(sym):
    """'reliance.ns' -> 'RELIANCE'. NSE symbols keep & and - (M&M, BAJAJ-AUTO)."""
    s = str(sym or "").strip().upper()
    for suffix in YAHOO_SUFFIX.values():
        if s.endswith(suffix):
            return s[:-len(suffix)]
    return s


def yahoo_symbol(sym, exchange="NSE"):
    """'RELIANCE' -> 'RELIANCE.NS' (BSE: '.BO'). A symbol that already has a suffix,
    or an index like ^NSEI, is kept as it is."""
    s = str(sym or "").strip().upper()
    if s.startswith("^") or any(s.endswith(x) for x in YAHOO_SUFFIX.values()):
        return s
    return s + YAHOO_SUFFIX.get(str(exchange).upper(), ".NS")


def yahoo_path(sym, exchange="NSE"):
    """The symbol as it goes into a Yahoo URL path: M&M.NS -> M%26M.NS."""
    return urllib.parse.quote(yahoo_symbol(sym, exchange), safe=".-")
