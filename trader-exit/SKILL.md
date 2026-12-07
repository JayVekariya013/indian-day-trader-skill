---
name: trader-exit
description: >-
  Exit Planner for the Indian market (NSE). Sets your stop and your target
  before you enter, so you know when to get out. Reads the entry from
  trader-entry (or a price you give), puts the stop at the opening-range
  midpoint by default (or the range low, your price, a percent, or a multiple
  of the ATR), rounds it down to the stock's NSE tick (Rs 0.01 to Rs 5 by
  price band), and sets the target at 2R (or 1R, or your price) on the tick.
  Refuses a stop at or above the entry, a target at or below it or off the
  tick, or a stop too tight to survive the spread, and says why. Sets a
  flat-by time of 15:10 IST, before the brokers' intraday (MIS) square-off.
  Writes trader/plan.json for the Time Machine, the Budget Manager and Price
  Alerts. Long side only. Use when the user says "where's my stop", "set my
  stop and target", "plan the exit", "when do I get out", "stop loss",
  "what's my R", "risk reward", or right after /trader-entry triggers, before
  /trader-timemachine.
argument-hint: "[--stop or-mid|or-low|price:X|pct:X|atr:K] [--target 2R|1R|price:X]"
---

# trader-exit

The Exit Planner decides how a trade ends before it starts. The stop is where
the setup has failed. The target is where you take what you came for. Both
are set BEFORE the entry, written down and handed on, so nobody has to decide
anything in the middle of a fast move. A stop is a plan, not a guarantee: a
gap, a fast market or a stock locked at its lower circuit can fill past it, or
not fill at all. Day trading loses most people money, and a neat plan does
not change that.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan                          # trader/entry.json: midpoint stop, 2R target
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --stop or-mid --target 1R --write
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --stop atr:1.5           # needs the session's bars (Yahoo or --offline)
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --symbol RELIANCE --entry 1412.80 --or-high 1410 --or-low 1396.30
python3 "${CLAUDE_SKILL_DIR}/exit.py" show                          # the current trader/plan.json
```

Other flags: `--flat-by 15:10`, `--tick 0.05`, `--json`, `--now "2026-12-01
09:45"` (India time), `--entry PRICE` with a waiting entry.json to plan
ahead, `--setup level`, `--offline FILE` (a saved Yahoo chart JSON for an ATR
stop).

## Data from the Groww connector (when it is there)

The Python tools cannot call a connector; Claude can. When the Groww connector is
available, bring its data in with `feed.py` (in this folder), then run the tool as
usual. A stored series or quote is used when it is new enough; otherwise the tool
asks Yahoo, and says so if neither works. Every report names its source.

Only an `atr:K` stop needs bars. If they were already imported for
`/trader-entry` and reach the entry bar, they are used; otherwise import them as
trader-entry describes (`feed.py groww`).

Bars still forming when the answer was made are dropped, so a half bar can never
trigger anything. Never use a connector to place, change or cancel an order: this
pack trades on paper only.

## What it reads and writes

| file | what |
| --- | --- |
| `trader/entry.json` | the trigger from trader-entry: symbol, entry price, time, bar, opening range |
| `trader/config.json` | `flat_by` (15:10), `min_reward_risk` (1.0: a note here, trader-risk enforces it), `tick_size` (optional) |
| Yahoo chart API | only for an `atr:K` stop: the session's bars up to the entry bar, free and unofficial |
| `trader/plan.json` | with `--write`: entry, stop and its rule, target and its R, risk a share, reward:risk, tick, flat by. trader-timemachine, trader-budget and trader-alerts read it |

## Stops and targets

| stop | where it goes |
| --- | --- |
| `or-mid` | the opening-range midpoint (the default for an opening-range breakout) |
| `or-low` | the opening-range low: wider, so fewer shares for the same max loss |
| `price:X` | your price (`price:1400` or `price:Rs 1400`) |
| `pct:X` | X percent under the entry |
| `atr:K` | K times the 14-bar ATR under the entry, on the session's bars up to the entry bar. With fewer than 14 bars by then it averages all of them and says so |

A level setup has no opening range to lean on, so it needs a stop you name.

- **The tick.** NSE prices move in steps that depend on the stock's price
  band (from April 2025): Rs 0.01 under Rs 250, Rs 0.05 from Rs 250 to
  1,000, Rs 0.10 to 5,000, Rs 0.50 to 10,000, Rs 1 to 20,000 and Rs 5 above.
  The band comes from the entry price. NSE assigns each stock its band from a
  reference price and reviews it monthly, so near a band edge your broker's
  tick can differ: then pass `--tick` or set `"tick_size"` in the config (a
  number, or `{"RELIANCE": 0.10}`).
- **Rounding.** The stop rounds AWAY from the entry to the tick (down, for a
  long). Risk = entry minus stop. Target = entry + R x risk, rounded half up
  to the tick. `2R` by default; `1R`, `1.5R` or `price:X` also work. A
  `price:X` target must already be on the tick; if not, it says the two
  nearest valid prices.
- **Refused, with the reason.** A stop at or above the entry. A target at or
  below it. A risk under 0.05% of the price: too tight to survive the
  spread, normal wiggle would stop you out. An entry.json that has not
  triggered (unless you give `--entry`). A short: v2 plans longs only.
- **Flat by.** 15:10 IST by default (or `flat_by` in the config). Out by
  then, win or lose, no overnight hold. Brokers start squaring off intraday
  (MIS) positions on their own around 15:15 to 15:25 and often charge for
  it; being out first is your exit, not theirs. Check your broker's own time.
  On a short session it moves up with the close. An entry at or after the
  flat-by time is refused.

## Steps

1. Run it right after `/trader-entry` triggers. Before that, `--entry PRICE`
   plans ahead at the level you expect.
2. Use the default stop for an opening-range breakout unless the user names
   another. A level setup needs one: ask.
3. Run `exit.py plan --write`. Read back the entry, the stop and its rule,
   the target and its rule, the risk a share, reward:risk, the tick and flat
   by.
4. If it refuses, say the reason and the fix (a wider stop, a farther
   target). Never loosen anything on your own.
5. Say once that the stop is a plan, not a guarantee.
6. Hand off to `/trader-timemachine` to replay the plan, then `/trader-budget`
   to size it to the max loss per trade. Offer `/trader-alerts` for the stop,
   the target and the flat-by time. Claude can keep `entry.py watch` running
   in the background or on a `/loop` until a setup triggers, then come here.

## Example (synthetic data)

From the made-up test session in `tests/nse_synth.py`, not the market:
RELIANCE on Tue 2026-12-01, entry 1412.80 at 9:45 AM (the 9:40 bar, bar 5),
opening range 1396.30 to 1410.00. `exit.py plan --stop or-mid --target 1R --write`:

```
Exit plan: RELIANCE long, Tue 2026-12-01, opening-range breakout on 5-minute bars
  Entry         Rs 1,412.80 at 9:45 AM (bar 5)
  Stop          Rs 1,403.10  opening-range midpoint: (Rs 1,410.00 + Rs 1,396.30) / 2 = Rs 1403.15, rounded down to the Rs 0.10 tick
  Target        Rs 1,422.50  1R (one times the risk)
  Risk a share  Rs 9.70 (0.69% of the entry)
  Reward:risk   1.0
  Tick          Rs 0.10 (stop and target are on it)
  Flat by       15:10 IST, win or lose: no overnight hold, out before the broker's MIS square-off
```

The default 2R target would be 1412.80 + 2 x 9.70 = 1432.20. On a stock
under Rs 250 the same rule works in paise: TATASTEEL at 168.42 with a 1% stop
gives 166.73 (Rs 0.01 tick).

## Rules

- The stop and the target are set before the entry, never after.
- Never move a stop further from the entry once the trade is on.
- Plain numbers only: entry, stop, target, risk a share, reward:risk. It
  never prints a P&L or a return.
- Nothing here promises winning trades or money. A 1R target is not a
  prediction that the price gets there.
- Long side only. v2 plans longs only.

## What it never does

It never places an order, never sizes a position, never widens a stop to
make a plan pass, and never calls a stop a guarantee.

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
