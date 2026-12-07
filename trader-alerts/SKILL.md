---
name: trader-alerts
description: >-
  Price Alerts for the Indian market (NSE). Rings when a price, a stop or the
  opening bell hits. Turns the trade plan into three alerts in one go (the
  stop, the target and "flat by close" at your 15:10 IST flat-by time), plus
  above / below / stop / target levels, percent moves from the previous close,
  any time of day, the 09:00 pre-open and the 09:15 NSE opening bell, each
  ringing once so you are not spammed. Knows the NSE session and the 2026 NSE
  holidays, works out India time itself, fetches free delayed quotes for NSE
  symbols from Yahoo (BSE as a second source) one ticker at a time, and writes
  trader/prices.json for sizing and the risk check. Use when the user says
  "alert me when", "tell me if RELIANCE hits", "watch my stop", "watch my
  trade", "remind me to close by 3:10", "is the market open", "when does the
  market open", "get me a price", or right after /trader-exit writes a plan.
---

# trader-alerts

Price Alerts watches the numbers so the user does not have to stare at a
chart. An alert is information, never an order: when a stop alert rings,
nothing is sold by this skill. If a stop-loss order sits at the broker, it
does the work; the alerts tell the user what happened and when it is time to
be flat.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/alerts.py" clock                          # NSE open or closed, next open
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --from-plan                # stop, target, flat by close from trader/plan.json
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --opening-bell             # 09:15
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --pre-open                 # 09:00, the pre-open order window
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --symbol RELIANCE --stop 1403.10
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --symbol RELIANCE --target 1422.50
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --at 15:10 --label "flat by close" --before-close
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --symbol TCS --pct 3
python3 "${CLAUDE_SKILL_DIR}/alerts.py" check                          # exit 0 = something rang
python3 "${CLAUDE_SKILL_DIR}/alerts.py" quote RELIANCE --write         # -> trader/prices.json
python3 "${CLAUDE_SKILL_DIR}/alerts.py" quote --holdings --write       # portfolio + plan tickers
python3 "${CLAUDE_SKILL_DIR}/alerts.py" quote RELIANCE --source bse    # the BSE listing instead
python3 "${CLAUDE_SKILL_DIR}/alerts.py" list
python3 "${CLAUDE_SKILL_DIR}/alerts.py" reset reliance-plan-stop
```

`--now "2026-12-01 15:10"` pins the clock (India time); `--offline DIR`
reads saved quote files (`yahoo-<SYMBOL>.json`) instead of the network.
Symbols are NSE symbols (`RELIANCE`, `M&M`, `BAJAJ-AUTO`); the `.NS` or
`.BO` suffix is added for you.

## What it reads and writes

| file | what |
| --- | --- |
| `trader/plan.json` | the trade from trader-exit, for `add --from-plan` |
| `trader/alerts.json` | the rules (`alerts.example.json` in this folder) |
| `trader/state/alerts.json` | which rules rang and when, so each rings once |
| `trader/prices.json` | the latest quotes, merged in, for trader-budget and trader-risk |
| `trader/portfolio.json` | the tickers held, for `quote --holdings` |

## Data from the Groww connector (when it is there)

The Python tools cannot call a connector; Claude can. When the Groww connector is
available, bring its data in with `feed.py` (in this folder), then run the tool as
usual. A stored series or quote is used when it is new enough; otherwise the tool
asks Yahoo, and says so if neither works. Every report names its source.

For alerts and sizing only a price is needed: `get_ltp` for the symbols, then for
each NSE result
`python3 "${CLAUDE_SKILL_DIR}/feed.py" quote SYMBOL PRICE --prev-close P --at "<result_timestamp>"`,
then `alerts.py check` within 5 minutes. A quote older than that is not used.

Bars still forming when the answer was made are dropped, so a half bar can never
trigger anything. Never use a connector to place, change or cancel an order: this
pack trades on paper only.

## Rule types

| type | rings when | rings again |
| --- | --- | --- |
| `above` / `target` | price at or above `price` | after `reset`, or on its own if `"rearm": true` and the price fell back |
| `below` / `stop` | price at or below `price` | same |
| `pct_move` | moved `pct` percent from the previous close (or `ref`), optional `direction` up or down | once per day at most |
| `time` | the India clock passed `at` ("15:10") on a trading day | once per trading day |
| `pre_open` | the NSE pre-open session has started (09:00) | once per trading day |
| `opening_bell` | the NSE is open (09:15) | once per trading day |

A rule with `"date"` is watched on that India date only; `--from-plan` rules
carry the plan's date, so yesterday's stop never rings today. A `time` rule
with `"before_close": true` moves up with the close on a short session, so
"flat by close" stays 20 minutes before the close.

## Quotes

- `yahoo` (default): `query2.finance.yahoo.com/v8/finance/chart/<SYMBOL>.NS`,
  an unofficial free JSON endpoint, one request per ticker, half a second
  apart. On a 429 it waits and tries once more; on a 429 or a 5xx after that
  it tries `query1`. It identifies itself as `indian-day-trader-skill/1.0`.
- `bse`: the same endpoint with the BSE listing (`<SYMBOL>.BO`), for a second
  opinion or when the NSE quote is missing.
- Free quotes are unofficial, delayed and can lag. They are fine for alerts
  and for checking a size, not for timing an order. The broker's price is the
  one that fills. Each price in `trader/prices.json` keeps its quote time, and
  trader-risk only uses one under 15 minutes old.
- If both are down, read the price from your broker and write it into
  `trader/prices.json` as `{"as_of": "...Z", "prices": {"RELIANCE": 1416.70}}`.

## The NSE clock

Pre-open 9:00 to 9:15 (orders collected until 9:08), normal market 9:15 to
15:30 India time (IST, UTC+05:30, no daylight saving), closed on weekends and
on the NSE trading holidays for 2026 (NSE circular of 2025-12-12): Jan 26,
Mar 3, Mar 26, Mar 31, Apr 3, Apr 14, May 1, May 28, Jun 26, Sep 14, Oct 2,
Oct 20, Nov 10, Nov 24 and Dec 25. The Muhurat session on Diwali is not a
day-trading session here. For 2027 the list is not out yet: the clock says
so; check nseindia.com.

## Steps

1. Right after trader-exit writes the plan, run `add --from-plan`. Confirm
   the three alerts back to the user: the stop, the target and the flat-by
   time.
2. Run `check` while the trade is open: every few minutes from a Claude
   scheduled task or `/loop`. Each run fetches only the tickers in today's
   rules and rings each alert once. A check reads the latest delayed quote;
   it is not a live feed, and a price can pass a level between two checks.
3. Tell the user what rang in one line each. Then run trader-broker's
   `ticket.py exits`: the check just wrote the prices it needs, and the paper
   broker closes a position that hit its stop-loss, its target or its flat-by
   time (the user's yes on the entry covered those exits). To close a
   position early: trader-broker `flatten`, then trader-risk, then the
   user's yes. Never act for them. A real broker squares off intraday (MIS)
   positions on its own near the close, usually with a charge: that is not a
   plan.

## Example (synthetic data)

From the made-up test plan in `tests/nse_synth.py`, not the market: RELIANCE
on Tue 2026-12-01, entry 1412.80 at 9:45 AM, stop 1403.10, target 1422.50,
flat by 15:10. `add --from-plan` writes `reliance-plan-stop`,
`reliance-plan-target` and `reliance-flat-by` for that day. A `check` at
10:53 with the price at 1416.70, between the stop and the target:

```
NSE OPEN (2026-12-01 10:53 IST, normal market).
Nothing hit. 3 rule(s) watched today, RELIANCE Rs 1416.70.
```

At 15:10:

```
ALERT Flat by close: it is 15:10 IST (set for 15:10), the market closes at 15:30. If RELIANCE is still
open, close it: trader-broker flatten --symbol RELIANCE builds the sell ticket, then trader-risk and your yes.
```

It rings once. The next morning the plan's three alerts are no longer
watched; with `add --pre-open` and `add --opening-bell`, the pre-open rings
at 9:00 and the bell at 9:15.

## Rules

- An alert is a fact about a price or the clock. Say it as a fact.
- Never present a quote as live. Free quotes are delayed and unofficial.
- Confirm every new rule back to the user: ticker, type, level, day.

## What it never does

It never places, cancels or changes an order, never claims a quote is
live, and never predicts where a price is going.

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
