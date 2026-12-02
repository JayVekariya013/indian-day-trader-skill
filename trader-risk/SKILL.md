---
name: trader-risk
description: >-
  Risk Manager for NSE intraday trades. Checks every order against your
  limits and stops anything over them, before it can reach the broker. For a
  day trade: a stop is required, the loss at the stop PLUS the round-trip
  charges must fit your max loss per trade in rupees (measured from the higher
  of the plan's entry and a fresh price), reward:risk must meet your minimum,
  the day's total risk must fit your daily loss limit, no more than your trades
  per day, and no new entries outside your IST entry window, in the pre-open or
  when the NSE is closed. NSE rules too: every price on the stock's tick, the
  stock in the NSE intraday list (no BE/BZ trade-to-trade or GSM stocks), no
  entry past today's upper circuit, MIS only, no leverage, no F&O, no short
  sales. Getting out is never blocked by a day limit. Prints PASS or BLOCK with
  the reason and records the verdicts so trader-broker only shows an order that
  passed. Use when the user says "check my order", "is this safe", "risk
  check", "does this break my rules", "can I take this trade", "how much have I
  risked today", or before /trader-broker, always.
argument-hint: "[path to orders.json]"
---

# trader-risk

The Risk Manager is the gate between a proposal and the broker. Every order
written by trader-budget or trader-broker's flatten passes through it. A
BLOCK is final for that order: it does not go to the user for a yes, and it
does not go to the broker. Most people who day trade lose money. These limits
keep each loss and each day's losses small. They do not make a trade win.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/check.py"                           # trader/ files; writes trader/state/risk.json
python3 "${CLAUDE_SKILL_DIR}/check.py" --json
python3 "${CLAUDE_SKILL_DIR}/check.py" --no-write                # look without recording
python3 "${CLAUDE_SKILL_DIR}/check.py" --now "2026-12-01 09:46"  # pin the clock (India time)
```

## What it reads and writes

| file | what |
| --- | --- |
| `trader/orders.json` | the proposed orders (trader-budget, or trader-broker's flatten) |
| `trader/config.json` | the limits, in rupees (trader-budget ships `config.example.json`) |
| `trader/portfolio.json` | cash and holdings; if missing, a fresh account funded with the budget |
| `trader/prices.json` | a fresh price raises the entry it measures risk from; its previous close sets today's circuit |
| `trader/universe.txt` | the NSE intraday list and each stock's price band (trader-scanner: `scan.py universe`) |
| `trader/state/broker.json` | what was placed today: duplicates, trades per day, daily loss |
| `trader/state/risk.json` | the verdicts it writes, with a fingerprint of each exact order |

## Entries and exits

An **entry** opens or adds to a position: a buy, or a sell that would go
short. An **exit** only reduces what you already hold. Getting out must
always be possible, so an exit is checked for format, asset, ticks and short
sales only. Every other rule (day limits, entry window, loss, reward:risk,
lists, size, duplicates) turns into a warning for an exit, never a BLOCK.

## The checks

Orders are checked in file order, as if each passed order had filled, so a
batch that is fine order by order but breaks a limit together is caught.

| check | blocks when |
| --- | --- |
| format | no symbol, side not buy or sell, qty not a whole number above 0, a rupee-amount (notional) order, an exchange other than NSE, a product other than MIS or CNC, an unknown type (market, limit, sl, sl-m) or validity (DAY, IOC), a limit or SL order without its price |
| asset | a symbol that is not a plain NSE equity symbol; an F&O contract while `allow_derivatives` is false |
| tick | any price (limit, trigger, stop_loss, target) off the stock's NSE tick: the exchange rejects it |
| short | a sell of more than you hold (`allow_short` false) |
| list | (entries) the symbol is not in `trader/universe.txt`: BE/BZ trade-to-trade and GSM surveillance stocks are left out of it |
| blocked | (entries) the symbol is on the `blocked` list |
| product | (entries) not your config's `product` (MIS); CNC is delivery, held overnight |
| size | (entries) under `min_order_inr` or over `max_order_inr` |
| position | (entries) the stock would be over `max_position_pct` of the account |
| cash | (entries) the buy would leave less than the cash buffer, or need the broker's intraday leverage |
| circuit | (entries) the entry is above today's upper circuit (the previous close plus the stock's band) |
| stop | (entries) no `stop_loss` while `require_stop` is true; a stop on the wrong side of the entry |
| loss | (entries) qty x (entry minus stop) plus the round-trip charges over `max_loss_per_trade_inr` |
| reward:risk | (entries) (target minus entry) / (entry minus stop) under `min_reward_risk` |
| daily loss | (entries) the max losses of today's entries, plus this one, over `max_daily_loss_inr` |
| trades | (entries) `max_trades_per_day` entries already placed today |
| window | (entries) before `no_entries_before` or after `no_entries_after`, in the pre-open, or the NSE is closed |
| duplicate | (entries) the same symbol and side twice in one batch, or already placed today |
| daily limit | (entries) `max_orders_per_day` orders already placed today |

How the numbers work:

- **The entry it measures from**: the limit price for a limit order. For a
  market order, the HIGHER of the plan's entry and a fresh price from
  `trader/prices.json` (under 15 minutes old). A plan written at 9:45 cannot
  understate the risk at 10:30 after the price ran up. An older price is not
  used, and it says so.
- **Charges** are counted in the loss: brokerage, STT, the exchange and SEBI
  fees, stamp duty and GST, from `charges` in the config (defaults: Zerodha's
  equity intraday rates, read 2026-12-02). Reward:risk is checked on the
  plan's own numbers, before charges; the figure after charges is printed
  next to it, and it is always lower.
- **Daily loss** counts the full max loss of every entry placed today, win or
  lose, as trader-broker logged it. Three full-size trades use up a Rs 1,500 day.
- **The window** is India time, worked out in the tool (IST has no daylight
  saving), never from the computer's clock zone. Weekends and NSE holidays are
  closed; so is the pre-open (9:00 to 9:15). Set both `no_entries_*` to null
  to switch the window off.
- **Circuits** need the stock's band (`trader/universe.txt`) and yesterday's
  close (`prev_close` in `trader/prices.json`, which trader-alerts writes).
  Without them the circuit check is skipped. F&O stocks have no fixed band.

Warnings do not block, but say them to the user: a LIVE account, no NSE list
to check against, a price too old to use, a stock near its upper circuit, a
target past the upper circuit, a stop below the lower circuit (a stock locked
at its lower circuit may have no buyers, so the stop may not fill).

An old config with dollar keys or US-only keys (`pdt_guard`, `allow_options`,
`allow_margin`) is refused with the new names to use.

## Steps

1. If the price may have moved since the plan, refresh it first
   (trader-alerts: `alerts.py quote RELIANCE --write`).
2. Run `check.py`. Exit code 0 means every order passed, 1 means at least one
   was blocked.
3. Tell the user the result in plain words, order by order: the max loss at
   the stop with its charges, reward:risk before and after charges, and how
   much of today's limits it uses. For a BLOCK, give the reason and the fix
   (fewer shares, a closer stop from trader-exit, wait for the window, or skip
   the trade). Never change a limit yourself.
4. If the order changes in any way, run the check again. trader-broker matches
   each order to its verdict by fingerprint, so an edited order is not ready
   until it passes again, and a verdict from yesterday does not count today.

## Example (synthetic data)

The RELIANCE order from trader-budget (made-up test data in
`tests/nse_synth.py`, not the market), at 9:46 AM IST on Tue 2026-12-01, on a
fresh Rs 1,00,000 paper account with the example config:

```
PASS  #1 buy RELIANCE 44 shares (MIS), entry
          entry 1412.80 (the plan's entry), stop 1403.10, target 1422.50: risk 9.70 a share
          max loss Rs 492.58 with Rs 65.78 charges (limit Rs 500.00), reward:risk 1.00 (min 1), 0.73 after charges
          today before this: 0 of 3 trades, Rs 0.00 of Rs 1,500.00 daily loss
```

At 47 shares it is blocked: 47 x 9.70 = Rs 455.90 on the price move, plus
Rs 70.27 charges = Rs 526.17, over the Rs 500 limit. At 9:20 it is blocked
by the window (no new entries before 9:30). A stop of 1403.15 is blocked: the
stock's tick is Rs 0.10. The 15:10 sell that closes the position passes, even
though it is after the 14:45 entry cutoff: it is an exit.

## Rules

- A PASS only means the order is allowed to be shown to the user. It is not a yes.
- Every number comes from the config, the order, the portfolio, the prices or the broker log.
- Free Yahoo prices are unofficial and can lag; the broker's price is the one that fills, and a
  stop can fill worse than its price in a fast market, or not at all at a circuit.

## What it never does

It never places an order, never edits an order to make it pass, never
loosens a limit, never blocks a sell that only gets the user out, and never
treats a PASS as the user's yes.

## Safety

- Education and tooling, not financial advice. A PASS is a rules check, not a recommendation.
- Paper trading by default (`"paper": true`). Going live is the user's own decision, in their own config.
- Nothing in this pack places an order except trader-broker, and only when all three hold: trader-risk
  passed that exact order today, the user typed an explicit yes for that one order in the chat, and the
  user clicked Allow once on Claude's own card because the order tool is set to "Needs approval"
  (Customize > Connectors > tool permissions). Never set an order tool to "Always allow".
- No options, margin, short selling or leverage unless the config allows it and the user confirms.
- Broker keys live in environment variables or the Claude Desktop config, never in the chat.
