---
name: trader-broker
description: >-
  Order Executor for NSE intraday trades, on PAPER only. Shows each approved
  order as a plain ticket (quantity, MIS, stop-loss, target and the max loss
  at the stop with charges), records your explicit yes word for word, and
  fills that one order in a local paper account at the latest delayed price,
  with slippage and every NSE charge (brokerage, STT, exchange, SEBI, stamp
  duty, GST) taken out. Then it watches the position: at its stop-loss, its
  target or the 15:10 flat-by time it closes it. Builds the ticket that closes
  a position early, and keeps the paper account and the log trader-risk reads
  for the daily limits. There is no live order path. Use when the user says
  "place the order", "buy it", "execute", "get me out", "close my position",
  "flatten", "did my stop hit", "how is my paper account", "show my
  positions", or after /trader-risk passes.
argument-hint: "[order number]"
---

# trader-broker

The Order Executor is where a proposal becomes a trade, so it is the
strictest skill in the pack. This pack trades on **paper only**: a local
account in `trader/portfolio.json`, started from the budget in the config.
Nothing is ever sent to a real broker. An order is filled only after two
separate gates, every time, for every order:

1. **trader-risk passed this exact order today** (matched by fingerprint).
2. **The user typed an explicit yes for this one order** in the chat.

One PASS from the rules, one yes from the user. No yes, no fill.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/ticket.py" show                                  # every ticket, READY or not
python3 "${CLAUDE_SKILL_DIR}/ticket.py" approve --index 1 --reply "yes"        # the yes, and the paper fill
python3 "${CLAUDE_SKILL_DIR}/ticket.py" approve --index 1 --reply "yes" --price 1413.10
python3 "${CLAUDE_SKILL_DIR}/ticket.py" exits                                 # stop-loss, target, flat by
python3 "${CLAUDE_SKILL_DIR}/ticket.py" exits --price RELIANCE=1418.00
python3 "${CLAUDE_SKILL_DIR}/ticket.py" flatten --symbol RELIANCE              # close it early: risk + a yes
python3 "${CLAUDE_SKILL_DIR}/ticket.py" account
python3 "${CLAUDE_SKILL_DIR}/ticket.py" log
```

`--now "2026-12-01 09:47"` pins the clock (India time).

## What it reads and writes

| file | what |
| --- | --- |
| `trader/orders.json` | the proposed orders (trader-budget writes it; `flatten` replaces it) |
| `trader/state/risk.json` | trader-risk's verdicts; only a PASS from today is READY |
| `trader/prices.json` | the latest delayed price for each fill and each exit check (trader-alerts writes it) |
| `trader/portfolio.json` | the paper account: cash, open positions (with their stop-loss, target and flat-by), closed trades |
| `trader/state/broker.json` | every yes, no, fill and exit, with each entry's max loss for trader-risk's daily limit |
| `trader/config.json` | `budget`, `charges`, `flat_by`, `paper_slippage_ticks` (1), `paper_price_max_age_min` (5) |

A config with `"paper": false`, or any broker other than `"paper"`, is
refused: there is nothing live to send an order to.

## How a paper fill works

- **Market order**: the latest price from `trader/prices.json` (no older than
  5 minutes), or the price the user reads off their own screen with
  `--price`, moved one tick against them (slippage), on the stock's tick.
- **Limit order**: fills at the limit if the latest price is at or better
  than it. Otherwise it is cancelled: paper limit orders do not rest.
- **Charges** on each side: brokerage, STT on the sell, the NSE transaction
  charge, the SEBI fee, stamp duty on the buy and GST, from `charges` in the
  config (defaults: Zerodha's equity intraday rates, read 2026-12-02).
- **Only in the normal market**, 9:15 to 15:30 IST on an NSE trading day. Not
  in the pre-open, not on a holiday.

Paper fills are kinder than real ones: no queue, no partial fills, and a
delayed price that may already be stale. Say so when the user reads the
result.

## Data from the Groww connector (when it is there)

The Python tools cannot call a connector; Claude can. When the Groww connector is
available, bring its data in with `feed.py` (in this folder), then run the tool as
usual. A stored series or quote is used when it is new enough; otherwise the tool
asks Yahoo, and says so if neither works. Every report names its source.

Before a fill or an exit check, store a current price: `get_ltp` for the symbol,
then `python3 "${CLAUDE_SKILL_DIR}/feed.py" quote SYMBOL PRICE --at "<result_timestamp>"`.
`ticket.py approve` and `exits` accept it for 5 minutes. This never replaces the
user's yes.

Bars still forming when the answer was made are dropped, so a half bar can never
trigger anything. Never use a connector to place, change or cancel an order: this
pack trades on paper only.

## Steps: the entry

1. `ticket.py show`. Only READY tickets go to the user. A ticket that is NOT
   READY or BLOCKED goes back to `/trader-risk`.
2. Refresh the price if it is more than a few minutes old: trader-alerts
   `alerts.py quote SYMBOL --write` (or ask the user for the price they see,
   for `--price`).
3. Show ONE ticket and ask: "Place this order? Reply yes or no." One order
   per question. Never offer "yes to all".
4. Run `ticket.py approve --index N --reply "<the user's reply, word for word>"`.
   If it prints "Not recorded", the reply was not an explicit yes for this
   order (for example "sure", "yes to all", or a yes that names a different
   stock or amount). Ask again. Never turn a reply into a yes yourself.
5. Read back the fill: the price, the slippage, the charges and the cash left,
   and the stop-loss, target and flat-by time it now watches.

## Steps: while it is open, and out by 15:10

- Every few minutes (a `/loop` or a scheduled task): trader-alerts
  `alerts.py check` (or `quote --holdings --write`), then `ticket.py exits`.
  - At or below the **stop-loss** it sells at the latest price: a gap fills
    worse than the stop.
  - At or above the **target** it sells at the target.
  - At the **flat-by time** (15:10 IST) it squares the position off at the
    latest price, before a real broker's own MIS square-off would. A position
    found still open after the close, or on a later day, is squared off at the
    first price it sees, and says so.
  These exits need no new yes: the yes on the entry covered its stop-loss,
  target and flat-by, the way a bracket order does.
- To get out early: `ticket.py flatten --symbol SYMBOL` writes the sell, then
  `/trader-risk` (a sell that only closes what the user holds is never blocked
  by a day limit), `ticket.py show`, and the user's yes.
- A check only sees the price when it runs. A price can pass the stop and come
  back between two checks; then the paper account keeps a trade a real stop
  would have closed. Check often while a trade is open.

## Example (synthetic data)

From the made-up test plan in `tests/nse_synth.py`, not the market. The
RELIANCE order trader-budget sized and trader-risk passed at 9:46 AM IST:

```
ORDER 1 of 1, PAPER account (local, trader/portfolio.json)
  BUY 44 RELIANCE on NSE, MIS intraday, market, good for today
  stop-loss 1403.10
  target 1422.50
  max loss about Rs 492.58 with charges if the stop fills at 1403.10 (it can fill worse in a fast market, or not at all at a circuit)
  READY: trader-risk PASS, waiting for your yes
```

The user replies "sure": not recorded, asked again. The user replies "yes"
with the price on their screen at 1413.10:

```
Filled on paper: BUY 44 RELIANCE at 1413.20 (last 1413.10, as given). Charges Rs 26.20. Cash now Rs 37,793.00.
Watching: stop-loss 1403.10, target 1422.50, flat by 15:10 IST.
```

At 10:30 the price is 1418.00, between the stop and the target: nothing
happens. At 11:05 it is 1423.40:

```
CLOSED RELIANCE: SELL 44 at 1422.50 (target 1422.50; last 1423.40). Charges Rs 66.35 for the round trip. Net Rs 342.85.
```

44 x 9.30 = Rs 409.20 on the price, less Rs 66.35 in charges. Had the price
fallen to 1401.00 instead, the stop would have sold at 1400.90 (the latest
price, one tick of slippage), worse than the 1403.10 stop.

## What it never does

- Never fills an order without both gates, and never two orders on one yes.
- Never fills from a scheduled or background task: nobody is there to say yes.
  (`exits` may run there: it only closes positions the user already said yes to.)
- Never sends anything to a real broker, never asks for broker keys or
  passwords, and never switches `"paper"` off.
- Never fills F&O, short sales or leveraged buys.
- Never promises a fill price: a real market order and a real stop fill at
  whatever the market gives.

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
