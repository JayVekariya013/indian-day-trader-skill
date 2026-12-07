---
name: trader-entry
description: >-
  Entry Timer for the Indian market (NSE). Watches a setup bar by bar and
  tells you the moment to get in. Reads free Yahoo 1-minute or 5-minute bars
  for NSE stocks (RELIANCE, TCS, M&M...), builds the opening range (the first
  15 minutes from the 9:15 IST open by default) and calls the entry on the
  first completed bar that CLOSES above the range high, or above a level you
  give it (like a 20-day high from the scanner), with an optional volume
  check. Says waiting and how far, triggered with the time and the price,
  expired, or not open yet, knows the NSE holidays, and writes
  trader/entry.json for /trader-exit. Long side only. It never places an
  order. Use when the user says "tell me when to get in", "watch RELIANCE",
  "has it broken out", "did it break the opening range", "entry signal",
  "time my entry", "check my watchlist", or after /trader-scanner and
  /trader-news, before /trader-exit.
argument-hint: "[NSE SYMBOL] [--setup orb|level] [--interval 5m|1m]"
---

# trader-entry

The Entry Timer turns a setup into one moment: the bar that confirms it. It
reads bars, 1-minute or 5-minute, and waits for each one to finish. A price
that pokes above the high in the middle of a bar is not an entry. A bar that
CLOSES above it is. Then it says the time and the price, writes them down for
the Exit Planner, and stops. It never buys anything. Day trading loses most
people money, and a clean signal does not change that.

Market: the NSE's normal session, 9:15 to 15:30 India time (IST, UTC+05:30,
no daylight saving). Symbols are NSE symbols (`RELIANCE`, `M&M`,
`BAJAJ-AUTO`); the tool adds Yahoo's `.NS` suffix itself. Prices are rupees.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/entry.py" check RELIANCE              # 15-minute opening range, 5-minute bars
python3 "${CLAUDE_SKILL_DIR}/entry.py" check RELIANCE --write      # also save trader/entry.json
python3 "${CLAUDE_SKILL_DIR}/entry.py" check RELIANCE --setup level --level 1415
python3 "${CLAUDE_SKILL_DIR}/entry.py" check RELIANCE --interval 1m --min-volume-x 1.5
python3 "${CLAUDE_SKILL_DIR}/entry.py" watch RELIANCE --until 14:45  # one line per closed bar, stops on the trigger
python3 "${CLAUDE_SKILL_DIR}/entry.py" watchlist                   # every hit in trader/watchlist.json
```

Other flags: `--or-minutes N` (default 15), `--json`, `--offline FILE` (a
saved Yahoo chart JSON, `.json` or `.json.gz`, or a folder of
`<SYMBOL>.json`), `--now "2026-12-01 09:45"` (India time) to replay a day.
`watch` with `--now` or `--offline` runs on a simulated clock and replays the
day bar by bar without waiting.

## Data from the Groww connector (when it is there)

The Python tools cannot call a connector; Claude can. When the Groww connector is
available, bring its data in with `feed.py` (in this folder), then run the tool as
usual. A stored series or quote is used when it is new enough; otherwise the tool
asks Yahoo, and says so if neither works. Every report names its source.

1. Get the quote first (`get_ltp` for the NSE symbol): it names the stock and
   gives the previous close.
2. Call `fetch_historical_candle_data` with the company name, segment `CASH`,
   `interval_in_minutes` 5, and `start_date` about 15 days back to today. An answer that large is saved to a file by
   the app: pass that file on as it is. Never retype candles by hand when you can
   ask for more days instead.
3. `python3 "${CLAUDE_SKILL_DIR}/feed.py" groww <that file> --symbol SYMBOL --prev-close P`
   (it refuses candles that do not match that previous close).
4. `entry.py check SYMBOL` straight away. The series must have been fetched after
   the last finished bar: to check again after the next bar closes, fetch again.
   `entry.py watch` cannot refresh a connector by itself: use `check` in a loop
   in which you fetch and import first.

Bars still forming when the answer was made are dropped, so a half bar can never
trigger anything. Never use a connector to place, change or cancel an order: this
pack trades on paper only.

## What it reads and writes

| file | what |
| --- | --- |
| `trader/watchlist.json` | the scanner's hits (`hits[].symbol`), for `watchlist` |
| `trader/config.json` | `no_entries_before` (09:30) and `no_entries_after` (14:45), IST. Optional |
| Yahoo chart API | today's bars for `<SYMBOL>.NS`, `range=1d&interval=5m` (or `1m`): free, unofficial, can lag |
| `trader/entry.json` | with `check --write`, or when `watch` triggers: symbol, setup, status, time, bar, price, level, opening range |
| `market_in.py` | the NSE clock, holidays, ticks and symbols (an identical copy sits in each ported skill) |

## The rule

- **Opening range (orb).** The high and low of the first 15 minutes: the
  9:15, 9:20 and 9:25 five-minute bars, or fifteen 1-minute bars. The level
  to beat is the range high.
- **Level.** A price you give, like a 20-day high from `/trader-scanner`.
- **The trigger** is the first completed bar after the range that CLOSES
  above the level. A wick above is not a trigger. A close exactly at the
  level is not above it.
- **The time** is that bar's close time (the 9:40 bar closes at 9:45 AM).
  The price is its close.
- **Only closed bars count.** A bar is closed when the clock passes its start
  plus 5 (or 1) minutes and Yahoo has caught up to that moment (it waits a
  minute at most). Yahoo's live tick, like 10:03:20, is never a bar.
- **Volume, if you want it.** `--min-volume-x 1.5` also needs the trigger
  bar's volume at 1.5 times the range bars' average. The 9:15 bar carries the
  orders from the pre-open session (9:00 to 9:08), so 1.0 is already strict.
- **Time limits.** No entries before 9:30 or after 14:45 (config). The late
  cutoff leaves time to plan the exit and be flat by 15:10, before brokers
  square off intraday (MIS) positions on their own. On a short session the
  cutoff moves up with the close.
- **What it says.** Waiting (and how far the last close is from the level),
  triggered, expired, or no data. Before 9:15: not open yet. Before 9:30: the
  range is still forming. Weekends and NSE holidays: the market is closed,
  with the next open. The holiday list covers 2026; for a later year it says
  to check nseindia.com.

## Steps

1. Get the symbol from the user, or run `entry.py watchlist` after
   `/trader-scanner`. Check `/trader-news` for it first.
2. Run `entry.py check SYMBOL`. Tell the user the status in one line:
   waiting and how far, triggered at what time and price, or expired.
3. To wait for it, Claude can run `entry.py watch SYMBOL --until 14:45` in
   the background, or `entry.py check SYMBOL --write` on a `/loop` every 5
   minutes. `watch` wakes just after each bar closes, prints one line per
   bar, and exits 0 on the trigger (it writes `trader/entry.json`) or 1 when
   the setup expires. Keep the computer awake while it watches: a sleeping
   laptop pauses it, and it catches up, late, when it wakes.
4. When it triggers, say the time and the price, and that nothing was placed.
   If the trigger is more than a bar old, say that too: a late entry is a
   different trade.
5. Hand off to `/trader-exit` to set the stop and the target BEFORE anything
   is bought.

## Example (synthetic data)

These numbers come from the made-up test session in `tests/nse_synth.py`,
not from the market: RELIANCE on Tue 2026-12-01, 5-minute bars, opening range
1396.30 to 1410.00. At 9:43 the 9:40 bar is still open, so it waits:

```
WAITING  last close Rs 1409.90 (9:35 bar), Rs 0.10 under the range high Rs 1410.00 (-0.01%).
The 9:40 bar is still forming (Rs 1412.80 so far, closes 9:45 AM); it does not count until it closes.
```

The 9:35 bar's high was 1411.50, a wick above the range, but it closed under
it, so it did not count. At 9:45 the 9:40 bar has closed:

```
RELIANCE  Tue 2026-12-01 09:45 IST  opening-range breakout (15-minute range) on 5-minute bars (Yahoo, free, can lag)
Opening range 9:15-9:30: high Rs 1410.00, low Rs 1396.30 (3 of 3 bars).
TRIGGERED 9:45 AM at Rs 1412.80: the 9:40 bar (bar 5) closed above the range high Rs 1410.00 (+0.20%).
This is the moment to get in, if you take the trade. Nothing was placed.
Next: set the stop and target BEFORE you buy: /trader-exit (exit.py plan --from trader/entry.json).
```

With `--min-volume-x 1` the 9:40 bar is too thin (0.45x the range's volume)
and the trigger moves to 9:55 AM at 1418.20 (the 9:50 bar, 1.35x).

## Rules

- Bar by bar, on free Yahoo 1-minute or 5-minute bars. They are unofficial
  and can lag. Say so when a minute matters.
- A signal is information, not an order, and not a promise. Nothing here
  promises winning trades or money.
- Long side only. v2 plans longs only. If the user wants a short, say that.
- One trigger per setup per day: the first close above. Later closes do not
  reset it.
- Never call an entry early because a bar looks like it will close above.

## What it never does

It never places an order, never sizes a position, never sets the stop (that
is `/trader-exit`), never moves the level after the fact, and never counts a
bar that has not closed. It never runs `/trader-broker` from a background
watch: nobody is there to say yes.

## Safety

- Education and tooling, not financial advice. A PASS is a rules check, not a recommendation.
- Paper trading only: trader-broker fills orders in a local paper account (`trader/portfolio.json`). This
  pack has no live order path.
- Nothing is filled except by trader-broker, and only when both hold: trader-risk passed that exact order
  today, and the user typed an explicit yes for that one order in the chat. A position's stop-loss, target
  and flat-by exits are covered by the yes on its entry.
- No F&O, short selling or leverage unless the config allows it and the user confirms.
- Most people who day trade lose money: SEBI's study of FY 2022-23 found 7 in 10 individual intraday traders
  in the equity cash segment made net losses (8 in 10 of the most frequent ones).
