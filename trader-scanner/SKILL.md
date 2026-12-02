---
name: trader-scanner
description: >-
  Chart Scanner for the Indian market (NSE). Scans thousands of charts for
  setups: opening-range breakouts, flags, oversold bounces. Builds the list of
  NSE stocks you can trade intraday from NSE's own equity list (EQ series
  only, trade-to-trade BE/BZ and GSM-surveillance stocks left out, each
  stock's circuit band kept), runs a pre-market scan of daily closes (20-day
  closing-high breakout, bull flag, reclaimed the 20-day average, oversold,
  oversold bounce) from Yahoo or NSE's bhavcopy files, and an intraday
  opening-range breakout scan on 5-minute bars from the 9:15 IST open, flags
  stocks at or near a circuit, then writes trader/watchlist.json for
  trader-news and trader-entry. Use when the user says "scan the market",
  "find me setups", "what is breaking out", "opening range breakouts", "scan
  for bull flags", "oversold stocks", "pre-market scan", "build my
  watchlist", "what should I look at today", or at the start of a trading day
  before /trader-news.
argument-hint: "[universe | daily | orb] [--source yahoo|bhavcopy] [--at HH:MM]"
---

# trader-scanner

The Chart Scanner is the first step of a day trade. It reads thousands of
free charts and lists the ones that match a rule. That is all it does. A scan
is a list of charts that match a rule, not a list of stocks to buy, and a
setup on a chart is not a prediction. Most people who day trade lose money;
the scanner does not change that. It only saves you from flipping through
2,400 charts by hand.

Market: the NSE, 9:15 to 15:30 India time (IST). Symbols are NSE symbols
(`RELIANCE`, `M&M`, `BAJAJ-AUTO`). Prices and turnover are rupees; turnover
filters are in crore (1 crore = Rs 1,00,00,000).

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/scan.py" universe                          # -> trader/universe.txt
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily                             # before the open, Yahoo -> trader/watchlist.json
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily --source bhavcopy           # the same from NSE's end-of-day files
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily --symbols RELIANCE,TCS,M&M  # or --watchlist FILE, --limit 200
python3 "${CLAUDE_SKILL_DIR}/scan.py" orb                               # after 9:35 AM IST -> trader/watchlist.json
python3 "${CLAUDE_SKILL_DIR}/scan.py" orb --at 09:45                    # cut the clock at 9:45 AM IST
```

Flags: `--min-price 20` (rupees) and `--min-turnover` (crore: daily 10, orb
0), `--or-minutes 15`, `--max-confirm 200` (orb stage 2), `--keep-gsm`
(universe), `--now "2026-12-01 09:45"` (India time) to pin the clock,
`--offline PATH` to read saved files, `--no-write`, `--show N`, `--json`.
Exit code 0 when the scan found something, 1 when it found nothing or could
not run (the reason is one plain line).

## What it reads and writes

| file | what |
| --- | --- |
| `trader/universe.txt` | written by `universe`: one `SYMBOL\|Name\|band` a line, read by `daily` and `orb` |
| `trader/watchlist.json` | written by `daily` and `orb`: `mode`, `as_of`, `source`, `universe`, `scanned`, `failed`, `hits[]` (with `band` and circuit `flags`). trader-news and trader-entry read `hits[].symbol` |
| `trader/cache/bhavcopy/` | the bhavcopy files `daily --source bhavcopy` downloaded, so each day is fetched once |
| `trader/config.json` | read by `orb`: `no_entries_after` (default 14:45) |

## The universe

`universe` downloads two files from NSE's archive (nsearchives.nseindia.com):
`EQUITY_L.csv`, every listed equity with its series, and `sec_list.csv`, each
security's price band and surveillance stage. It keeps a stock when:

1. Its series is **EQ**. BE and BZ stocks are trade-to-trade: every trade
   must be delivered, so they cannot be day traded. They are left out.
2. It is a plain NSE symbol (A-Z, 0-9, `&` and `-`).
3. It is not under **GSM** (graded surveillance) in the band file. Brokers
   often block or restrict those. `--keep-gsm` keeps them.

Each line keeps the stock's **price band**: 2, 5, 10 or 20 percent, the
circuit limit around the previous close, or "No Band" for F&O stocks, which
move inside a wider dynamic band instead. The ASM (additional surveillance)
list is not in NSE's archive files, so ASM stocks are not filtered yet: check
your broker before trading a stock that has run up sharply.

## The daily scan (before the open)

Two sources, same rules:

- `--source yahoo` (the default): Yahoo's spark endpoint, 20 symbols a
  request, 3 months of daily closes per stock (`<SYMBOL>.NS`).
- `--source bhavcopy`: NSE's own daily bhavcopy, one file a day for every
  stock, for the last 40 trading days. Official, and it carries the day's
  turnover. Files are cached in `trader/cache/bhavcopy/`; a day NSE has no
  file for is listed and left out. Today's file only exists after the close.

Liquidity: last close at least `--min-price` and the last session's turnover
at least `--min-turnover` crore. Run it before the open or after the close:
today's daily bar is left out until 15:30.

| setup | the rule on closes |
| --- | --- |
| `breakout_20d` | the last close is above every close of the 20 sessions before it |
| `bull_flag` | up more than 10 % over the 10 sessions before the last 5, then the last 5 closes inside a 5 % range |
| `reclaim_ma20` | the close before was under its 20-day average, the last close is above it |
| `oversold` | RSI 14 (Wilder) under 30 |
| `oversold_bounce` | RSI 14 was under 30 yesterday and today closed up |

Hits are listed most traded first (rupee turnover).

## Circuits

A hit whose last price is at or within 1 % of its **upper or lower circuit**
(the previous close plus or minus its band) is flagged, for example `[at the
upper circuit (5% band, limit about Rs 105.00)]`. A stock locked at its upper
circuit can have no sellers, so a buy may not fill; one locked at its lower
circuit can have no buyers, so a stop may not fill either. Say every flag to
the user. F&O stocks ("No Band") are not flagged.

## The opening-range breakout scan (during the session)

The opening range is the first `--or-minutes` (15) of the session: the 9:15,
9:20 and 9:25 five-minute bars. A hit is the first completed 5-minute bar to
CLOSE above the range high, at that bar's close time. This scan needs
intraday bars, so it always uses Yahoo (the bhavcopy is end of day).

1. Stage 1, every symbol: spark closes of today's 5-minute bars, 20 a
   request. A chart goes on only if a completed bar after the range closed at
   or above the highest close of the range (a necessary condition).
2. Stage 2, each candidate: the v8 chart with real highs and lows, one
   request each, at most `--max-confirm` (200), most traded first. It prints
   PARTIAL with the count it skipped. `--max-confirm 0` checks them all.

A chart is usable only when every 5-minute bar from 9:15 to the cutoff is
there; a missing bar means a halt or a thin stock. Before 9:35 AM, on a
weekend or NSE holiday, after the close, or after `no_entries_after` (14:45)
it prints one plain line and writes nothing.

## Data and limits

- Yahoo's chart and spark endpoints are free, unofficial and can lag. Bars
  are 5-minute bars, bar by bar, never tick by tick. Some networks block
  yahoo.com entirely; then use `--source bhavcopy` for the daily scan (the
  opening-range scan has no other source yet).
- NSE's archive files are official. NSE only serves requests that look like a
  browser, so the tool sends a browser-style User-Agent that also names it.
- Partial results are said as partial. Never round a partial scan up to "the
  whole market".

## Steps

1. Once a week or so: `scan.py universe`.
2. Before the open: `scan.py daily` (or `--source bhavcopy`). Tell the user
   the counts (fetched, liquid, scanned, hits), the top few by setup, and
   every circuit flag.
3. After 9:35 AM IST (9:45 is the classic): `scan.py orb`. Tell the user how
   many usable charts broke their range and when, and that a later hit is
   closer to the price now.
4. The user picks one chart. Hand it on: `/trader-news SYMBOL` (what is moving
   it), then `/trader-entry SYMBOL` (the entry bar by bar). Never pick for them.

## Example: a live run

On Wed 2026-12-02 at 14:30 IST, from NSE's real files: `universe` read 2,640
rows and kept 2,402 EQ stocks, dropping 211 trade-to-trade (BE/BZ) and 27
under GSM surveillance. Bands: 132 at 5 %, 176 at 10 %, 1,876 at 20 % and 218
F&O stocks with no fixed band. `daily --source bhavcopy` read 40 bhavcopy
files in 22 seconds (closes through 2026-12-01): 793 stocks passed Rs 20 and
Rs 10 crore of turnover, 770 had 30 days of closes, and 250 matched a rule
(150 20-day breakouts, 43 bull flags, 48 reclaims of the 20-day average, 14
oversold, 9 oversold bounces). One of them was flagged near its upper
circuit. These are charts that matched a rule on that day, not stocks to buy.

## Rules

- Say what was scanned: how many symbols, how many charts came back, how many
  were usable, the source and the time of the data.
- Say "matched a rule", never "a buy", "a winner" or "a good trade".
- Never print a P&L, a return or a profit figure.
- A hit is stale once the price has moved on. Re-run before acting on it.

## What it never does

It never places, sizes or checks an order, never says which stock to buy,
never calls data live, and never promises that a setup works.

## Safety

- Education and tooling, not financial advice. A PASS is a rules check, not a recommendation.
- Paper trading by default (`"paper": true`). Going live is the user's own decision, in their own config.
- Nothing in this pack places an order except trader-broker, and only when all three hold: trader-risk
  passed that exact order today, the user typed an explicit yes for that one order in the chat, and the
  user clicked Allow once on Claude's own card because the order tool is set to "Needs approval"
  (Customize > Connectors > tool permissions). Never set an order tool to "Always allow".
- No options, margin, short selling or leverage unless the config allows it and the user confirms.
- Broker keys live in environment variables or the Claude Desktop config, never in the chat.
