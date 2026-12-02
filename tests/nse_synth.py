"""SYNTHETIC NSE test data, built in code. Not market data.

The ported skills (entry, exit, timemachine, alerts) are tested offline on
Yahoo-shaped chart JSON for made-up prices of RELIANCE on the NSE. Times are
real NSE session times in IST (09:15-15:30, UTC+05:30) and the calendar is the
NSE 2026 holiday list in market_in.py, so the clock, the bar grid and the
holiday handling are exercised exactly as they run live. Prices and volumes
are invented: never read anything about the stock into them.

The plan day, Tue 2026-12-01 (DAY_BARS):
  09:15 bar  o 1400.00 h 1406.50 l 1396.30 c 1404.20  v 900,000
  09:20 bar  o 1404.20 h 1410.00 l 1402.10 c 1407.60  v 600,000
  09:25 bar  o 1407.60 h 1408.90 l 1401.50 c 1403.00  v 500,000   -> 15-min range 1396.30 to 1410.00
  09:30 bar  c 1406.40                                 v 400,000
  09:35 bar  h 1411.50 c 1409.90 (a wick above, a close below)
  09:40 bar  c 1412.80                                 v 300,000   -> first close above: 9:45 AM, bar 5
  09:45 bar  c 1414.60                                 v 420,000
  09:50 bar  c 1418.20                                 v 900,000   -> 1.35x the range's volume
  09:55 bar  c 1416.00                                 v 500,000
  10:00 bar  in progress, plus Yahoo's live tick at 10:03:20
"""

import datetime
import json
import random

EPOCH = datetime.datetime(1970, 1, 1)
IST = datetime.timedelta(hours=5, minutes=30)
DAY = datetime.date(2026, 12, 1)
OPEN = datetime.time(9, 15)

# (o, h, l, c, v)
DAY_BARS = [
    (1400.00, 1406.50, 1396.30, 1404.20, 900000),
    (1404.20, 1410.00, 1402.10, 1407.60, 600000),
    (1407.60, 1408.90, 1401.50, 1403.00, 500000),
    (1403.00, 1409.20, 1402.80, 1406.40, 400000),
    (1406.40, 1411.50, 1405.50, 1409.90, 350000),
    (1409.90, 1413.40, 1409.10, 1412.80, 300000),
    (1412.80, 1415.80, 1411.90, 1414.60, 420000),
    (1414.60, 1419.00, 1413.70, 1418.20, 900000),
    (1418.20, 1418.60, 1414.80, 1416.00, 500000),
    (1416.00, 1417.40, 1415.10, 1416.90, 120000),   # 10:00, still forming at 10:03
]
LIVE_TICK = (datetime.time(10, 3, 20), 1416.70)


def ts_ist(day, t):
    """Unix seconds for an India wall-clock time."""
    return int((datetime.datetime.combine(day, t) - IST - EPOCH).total_seconds())


def slot_ts(day, k, step=300):
    return ts_ist(day, OPEN) + k * step


def chart_doc(symbol, rows, data_time, interval="5m", prev_close=None, rng="1d"):
    """rows: [(ts, o, h, l, c, v)] -> Yahoo chart JSON v8 (as a dict)."""
    return {"chart": {"result": [{
        "meta": {"currency": "INR", "symbol": symbol, "exchangeName": "NSI", "fullExchangeName": "NSE",
                 "instrumentType": "EQUITY", "timezone": "IST", "exchangeTimezoneName": "Asia/Kolkata",
                 "regularMarketPrice": rows[-1][4] if rows else None, "regularMarketTime": data_time,
                 "previousClose": prev_close, "chartPreviousClose": prev_close,
                 "dataGranularity": interval, "range": rng},
        "timestamp": [r[0] for r in rows],
        "indicators": {"quote": [{"open": [r[1] for r in rows], "high": [r[2] for r in rows],
                                  "low": [r[3] for r in rows], "close": [r[4] for r in rows],
                                  "volume": [r[5] for r in rows]}]},
    }], "error": None}}


def day_rows(day=DAY, bars=DAY_BARS, live_tick=LIVE_TICK):
    rows = [(slot_ts(day, k),) + tuple(b) for k, b in enumerate(bars)]
    if live_tick:
        t, p = live_tick
        rows.append((ts_ist(day, t), p, p, p, p, 0))
    return rows


def day_chart(symbol="RELIANCE.NS", day=DAY, bars=DAY_BARS, live_tick=LIVE_TICK, data_time=None):
    """One session (a range=1d answer). data_time defaults to the live tick's time."""
    rows = day_rows(day, bars, live_tick)
    if data_time is None:
        data_time = rows[-1][0]
    return chart_doc(symbol, rows, data_time, prev_close=1398.50)


def flat_day(day=DAY, upto=datetime.time(15, 30), price=1405.0):
    """The plan day's range bars, then every bar to `upto` closing under the 1410.00 range high."""
    bars = list(DAY_BARS[:3])
    k = 3
    while True:
        start = (datetime.datetime.combine(day, OPEN) + datetime.timedelta(minutes=5 * k)).time()
        if start >= upto:
            break
        bars.append((price, price + 1.5, price - 2.0, price, 200000))
        k += 1
    return bars


def trading_days_before(day, n, holidays):
    out, d = [], day - datetime.timedelta(days=1)
    while len(out) < n:
        if d.weekday() < 5 and d.isoformat() not in holidays:
            out.append(d)
        d -= datetime.timedelta(days=1)
    return list(reversed(out))


def sixty_days(holidays, symbol="RELIANCE.NS", sessions=58, seed=7, short_day=True, plan_bars=10):
    """`sessions` full synthetic 75-bar NSE sessions before DAY (a random walk around Rs 1,400),
    one short session (40 bars, left out of the pool) when short_day, then DAY's first plan_bars bars.
    Returns the chart JSON text (a range=60d answer)."""
    rng = random.Random(seed)
    days = trading_days_before(DAY, sessions + (1 if short_day else 0), holidays)
    rows, price = [], 1400.0
    for i, d in enumerate(days):
        n = 40 if (short_day and i == len(days) // 2) else 75
        price = price * (1 + rng.gauss(0, 0.006))          # the overnight gap
        for k in range(n):
            o = price
            c = round(o * (1 + rng.gauss(0.00002, 0.0018)), 2)
            h = round(max(o, c) * (1 + abs(rng.gauss(0, 0.0007))), 2)
            l = round(min(o, c) * (1 - abs(rng.gauss(0, 0.0007))), 2)
            rows.append((slot_ts(d, k), round(o, 2), h, l, c, rng.randint(100000, 900000)))
            price = c
    for k, b in enumerate(DAY_BARS[:plan_bars]):
        rows.append((slot_ts(DAY, k),) + tuple(b))
    data_time = rows[-1][0] + 300
    return json.dumps(chart_doc(symbol, rows, data_time, rng="60d"))


def quote_doc(symbol, price, prev_close, when_ist):
    """A range=1d interval=1d Yahoo answer, as alerts.py reads it."""
    t = ts_ist(when_ist.date(), when_ist.time())
    d = chart_doc(symbol, [(t, prev_close, price, price, price, 1000000)], t, interval="1d", prev_close=prev_close)
    m = d["chart"]["result"][0]["meta"]
    m["regularMarketDayHigh"], m["regularMarketDayLow"] = price + 5, prev_close - 5
    return d
