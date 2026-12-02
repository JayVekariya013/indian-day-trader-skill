---
name: trader-budget
description: >-
  Budget Manager for NSE intraday trades. Sizes every position to your budget
  and your max loss per trade in rupees, with the round-trip charges (brokerage,
  STT, exchange, SEBI, stamp duty, GST) counted inside the max loss. Reads the
  trade plan from trader-exit (entry, stop, target), finds the whole shares that
  fit inside four limits (max loss per trade, position cap, max order, cash
  after your buffer, no leverage), says which limit decided it and what the
  trade really earns at the target after charges, and writes ONE intraday (MIS)
  order with its stop-loss and target to trader/orders.json. A stop too far
  away for your max loss is a plain refusal, not a smaller order. Nothing is
  placed. Use when the user says "how many shares", "size this trade", "how
  much should I buy", "I have Rs 1 lakh", "I only want to risk Rs 500 a trade",
  "set my rules", "keep 10% in cash", "what are the charges", or after
  /trader-exit writes a plan.
argument-hint: "[budget in rupees]"
---

# trader-budget

The Budget Manager turns a plan ("buy RELIANCE at 1412.80, stop 1403.10")
into an exact order ("buy 44 shares"), inside rules the user sets once. The
stop decides the size: the further away the stop, the fewer shares. Charges
decide it too: on the NSE a small trade pays a real share of its risk in
brokerage, STT and the rest. It writes a proposal only. trader-risk checks it
and trader-broker asks the user yes or no. Day trading loses most people
money. Sizing to a max loss keeps each loss small; it does not make a trade
win.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/size.py"                         # trader/plan.json + trader/config.json
python3 "${CLAUDE_SKILL_DIR}/size.py" --write                 # write trader/orders.json
python3 "${CLAUDE_SKILL_DIR}/size.py" --limit --write         # a limit order at the plan's entry
python3 "${CLAUDE_SKILL_DIR}/size.py" --limit 1412.00 --json  # a limit order at 1412.00
```

`--now "2026-12-01 09:46"` pins the clock (India time). A plan for another day
is refused: make a new one with trader-exit.

## What it reads and writes

| file | what |
| --- | --- |
| `trader/config.json` | the rules, in rupees (start from `config.example.json` in this folder) |
| `trader/plan.json` | the trade: entry, stop, target, tick, setup, flat-by time (trader-exit writes it) |
| `trader/prices.json` | optional: a fresh price above the plan's entry means a bigger risk (trader-alerts writes it) |
| `trader/portfolio.json` | optional: its cash caps the size (trader-broker keeps it) |
| `trader/orders.json` | the one proposed order it writes with `--write` |

## Step 1: set the rules once

If `trader/config.json` does not exist, copy `config.example.json` into
`trader/config.json` and ask the user for each value in plain words:

- **budget**: how many rupees this is for. Only money they can afford to lose.
- **cash_buffer_pct**: how much always stays in cash (default 10).
- **max_loss_per_trade_inr**: the most one trade may lose if the stop fills at
  the stop, charges included (default Rs 500).
- **max_position_pct**, **max_order_inr**, **min_order_inr**: the biggest
  position (75% of the budget), the biggest order (Rs 75,000) and the smallest
  (Rs 500).
- The day limits trader-risk enforces: **max_daily_loss_inr** (1,500),
  **max_trades_per_day** (3), **min_reward_risk** (1.0), **require_stop**
  (true), **no_entries_before** / **no_entries_after** ("09:30" / "14:45")
  and **flat_by** ("15:10"), all India time.
- **product**: `MIS`, intraday. **allow_leverage** stays false: sizes use the
  user's own cash, never the broker's intraday margin.
- **charges**: the user's broker's rates. The defaults are Zerodha's equity
  intraday charges (zerodha.com/charges, read 2026-12-02). Brokerage differs
  most between brokers; ask what theirs is.
- **blocked**: symbols they never want to trade.
- Keep **paper** true.

An old config with `_usd` keys is refused with the new names to use.

## Step 2: size the trade

```bash
python3 "${CLAUDE_SKILL_DIR}/size.py" --write
```

Whole shares only (the NSE has no fractional shares). The size is the
smallest of four limits:

| limit | shares |
| --- | --- |
| max loss | the most shares whose loss at the stop **plus the round-trip charges** fits `max_loss_per_trade_inr` |
| position cap | budget x `max_position_pct` / entry |
| max order | `max_order_inr` / entry |
| cash | (budget minus the cash buffer) / entry, never more than the cash in `trader/portfolio.json` |

**Charges** for one round trip (a buy and a sell, one order each): brokerage
(0.03 % or Rs 20 a side, whichever is lower), STT 0.025 % on the sell side,
the NSE transaction charge 0.00307 % both sides, the SEBI fee Rs 10 a crore,
stamp duty 0.003 % on the buy side, and GST 18 % on brokerage plus the
exchange and SEBI fees. The max loss uses the charges for a sell at the stop.
It also shows what the trade nets at the target after charges, and that
reward:risk. A 1R plan is less than 1R once charges are paid.

The entry it sizes at: the limit price with `--limit`. For a market order,
the plan's entry, or the price in `trader/prices.json` if it is fresh (under
15 minutes old) and higher. A price that ran up since the plan means a bigger
loss at the same stop, so fewer shares. A lower price never shrinks the risk.

It refuses, and writes no order, when: the size is zero shares, the order is
under the minimum, reward:risk is under `min_reward_risk`, a price is off the
stock's NSE tick, the stop is not below the entry, the target is not above it
(the move already happened), the plan is for another day, the symbol is
blocked, or the plan is a short. Say the reason to the user in one line.

## Step 3: show the user

Show the four limits, which one decided the size, the shares, the rupees,
the max loss at the stop split into the price move and the charges, and what
the target nets after charges. Say plainly that a stop is an order, not a
promise: in a fast market, or at a circuit, it can fill below the stop or not
at all. Then hand over to `/trader-risk`.

## Example (synthetic data)

From the made-up test plan in `tests/nse_synth.py`, not the market:
RELIANCE on Tue 2026-12-01, entry 1412.80 at 9:45 AM, stop 1403.10 (the
opening-range midpoint), target 1422.50 (1R). Risk 9.70 a share. The example
config: Rs 1,00,000 budget, 10 % cash buffer, Rs 500 max loss.

| limit | the math | shares |
| --- | --- | --- |
| max loss | Rs 500 / (9.70 + charges) | **44 (decides it)** |
| position cap | 75% of Rs 1,00,000 = Rs 75,000 / 1412.80 | 53 |
| max order | Rs 75,000 / 1412.80 | 53 |
| cash | Rs 1,00,000 minus Rs 10,000 = Rs 90,000 / 1412.80 | 63 |

44 shares = Rs 62,163.20. Max loss at the stop: 44 x 9.70 = Rs 426.80, plus
Rs 65.78 in charges = Rs 492.58. 45 shares would be Rs 436.50 on the price
alone but over Rs 500 with charges. At the target: Rs 360.46 after Rs 66.34
in charges, so this "1R" trade is 0.73R after charges. It writes:

```json
{"symbol": "RELIANCE", "exchange": "NSE", "side": "buy", "qty": 44, "product": "MIS", "type": "market",
 "validity": "DAY", "stop_loss": 1403.1, "target": 1422.5,
 "why": "opening-range breakout on RELIANCE: 44 shares, bound by your Rs 500.00 max loss per trade (...)",
 "plan": {"entry": 1412.8, "stop": 1403.1, "target": 1422.5, "tick": 0.1, "max_loss": 492.58,
          "charges_at_stop": 65.78, "flat_by": "15:10"}}
```

`why` and `plan` are notes for trader-risk and trader-broker. They are never
sent to a broker. `stop_loss` and `target` are the exits trader-broker's paper
account watches.

## Rules

- Proposals only. This skill never calls a broker.
- Never size money the user has not said is for this. Ask for the budget and the max loss.
- Every number comes from the config, the plan or the prices. Nothing is guessed.
- No projections: never say what a trade will make. A target is a plan, not a forecast.
- Free Yahoo prices are unofficial and can lag. The broker's price is the one that fills.

## What it never does

It never places, approves or schedules an order, never raises a limit on its
own, never shrinks a stop to fit more shares, never uses leverage, and never
sizes F&O or short positions.

## Safety

- Education and tooling, not financial advice. A PASS is a rules check, not a recommendation.
- Paper trading by default (`"paper": true`). Going live is the user's own decision, in their own config.
- Nothing in this pack places an order except trader-broker, and only when all three hold: trader-risk
  passed that exact order today, the user typed an explicit yes for that one order in the chat, and the
  user clicked Allow once on Claude's own card because the order tool is set to "Needs approval"
  (Customize > Connectors > tool permissions). Never set an order tool to "Always allow".
- No options, margin, short selling or leverage unless the config allows it and the user confirms.
- Broker keys live in environment variables or the Claude Desktop config, never in the chat.
