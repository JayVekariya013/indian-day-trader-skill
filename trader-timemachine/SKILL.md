---
name: trader-timemachine
description: >-
  Time Machine for the Indian market (NSE). Replays every possible outcome of
  a trade before you risk a rupee: 10,000 simulated sessions plus every past
  time the setup fired. Takes the plan from trader-exit (entry, stop, target),
  rebuilds the rest of the day 10,000 times from the stock's own 5-minute bars
  over the last 60 days (NSE sessions from 9:15 IST), and re-runs
  the same rule on every past session. Prints the odds of target first, stop
  first, or neither by the close (or your 15:10 flat-by), where the price sits
  then, the average R, the history, and one honest verdict, then hands off to
  /trader-budget. Use when the user says "run the time machine", "replay this
  trade", "what are the odds", "simulate this trade", "monte carlo",
  "backtest this setup", "how often does this hit the target", "is this a
  coin flip", or after /trader-exit writes a plan, before /trader-budget.
argument-hint: "[path to plan.json, or NSE SYMBOL]"
---

# trader-timemachine

The Time Machine sits between the plan and the money. trader-exit has set
the entry, the stop and the target. Before anything is sized or sent, this
skill asks one question: if today plays out like the stock's own last 60
days, how often does this plan hit the target first, the stop first, or
neither? It answers with 10,000 replays and with the real record of the same
rule on every past session. It is a simulation built from the stock's own
recent bars, not a prediction. Day trading loses most people money, and a
good-looking replay does not change that.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run                    # trader/plan.json, 10,000 replays, seed 19
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --write            # also save trader/timemachine.json
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --until 14:30      # end each replay earlier than your flat-by
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --json
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --symbol RELIANCE --date 2026-12-01 \
    --entry 1412.80 --stop 1403.10 --target 1422.50 --entry-time "9:45 AM"
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" chart --from           # ASCII fan chart of the saved run
```

Other flags: `--replays N`, `--seed N` (default 19), `--window N` (default 2
bars), `--offline FILE` (a saved Yahoo chart JSON, `.json` or `.json.gz`, or a
folder holding `<SYMBOL>-60d5m.json`), `--now "2026-12-01 10:06"` (India
time) to pin the clock.

## Data from the Groww connector (when it is there)

The Python tools cannot call a connector; Claude can. When the Groww connector is
available, bring its data in with `feed.py` (in this folder), then run the tool as
usual. A stored series or quote is used when it is new enough; otherwise the tool
asks Yahoo, and says so if neither works. Every report names its source.

1. Get the quote first (`get_ltp` for the NSE symbol): it names the stock and
   gives the previous close.
2. Call `fetch_historical_candle_data` with the company name, segment `CASH`,
   `interval_in_minutes` 5, and `start_date` 89 days back to today (the connector keeps about two months
   of 5-minute bars). An answer that large is saved to a file by
   the app: pass that file on as it is. Never retype candles by hand when you can
   ask for more days instead.
3. `python3 "${CLAUDE_SKILL_DIR}/feed.py" groww <that file> --symbol SYMBOL --prev-close P`
   (it refuses candles that do not match that previous close).
4. `timemachine.py run --write`. The series must hold the plan's entry bar.

Bars still forming when the answer was made are dropped, so a half bar can never
trigger anything. Never use a connector to place, change or cancel an order: this
pack trades on paper only.

## What it reads and writes

| file | what |
| --- | --- |
| `trader/plan.json` | the plan from trader-exit: symbol, date, entry, entry_time / entry_bar, stop, stop_rule, target, target_r, opening range, tick |
| Yahoo chart API | one request: 60 days of 5-minute bars for `<SYMBOL>.NS` (`range=60d&interval=5m`), free and unofficial, can lag |
| `trader/timemachine.json` | with `--write`: `{plan, mc, history}` plus the verdict. `mc` holds the odds, percentiles, the fan-chart bands, 160 sample paths and a 24-bin histogram of the close |

## How it works

1. **The pool.** It keeps the sessions before the plan's date that have EVERY
   five-minute bar from 9:15 IST up to where the replay ends. Gaps, halts and
   today are left out. From 3 August to 4 December 2026 stocks with F&O stopped
   continuous trading at 15:15 for a closing auction (it moved after 15:30 on 7
   December), so those days count only when the replay ends by 15:15, as the
   default does. Every bar becomes four ratios to the bar before it: open,
   high, low and close over the previous close.
2. **One replay.** Start at the entry price. For each bar left in the day,
   pick a past bar from the same time of day (plus or minus 2 bars) at
   random, and scale it to the current price. Bar by bar, it checks the stop
   first, then the target. A bar that touches both counts as the stop.
3. **10,000 replays** give four odds. Target first. Stop first. Neither,
   which means the trade was still open at `--until` (default: the plan's
   flat-by time, else 15:10). Green, which means target first or above the entry at `--until`.
   R is +1 at a 1R target, -1 at the stop, and otherwise the distance from
   the entry at `--until` divided by the risk. A gap through the stop still
   counts as -1R here. A real fill can be worse, and a stock locked at its
   lower circuit may not fill at all.
4. **The history.** The plan's own rule (the same opening range, stop rule
   and target R, with stops and targets on the NSE tick) runs again on every
   one of those past sessions. That is what really happened, not a
   simulation.
5. **The verdict** is one line from the numbers. It looks only at the
   replays that hit one side, and asks how often the target came first. A
   bigger target needs to win less often to break even: 1 in (1 + R). That
   is 50 % at 1R, 33 % at 2R, 25 % at 3R. Less than 5 points from break-even:
   "Close to a coin flip" at 1R, "Close to break-even" at any other R. 5 to
   15 points: "Leans toward the target" or "Leans toward the stop". 15 or
   more: "Strongly toward" one of them.
6. **Below the verdict**, when it applies: a line when more than 40 % of the
   replays hit neither (the price at `--until` decides those), and the
   average R when its sign goes against the lean.

**The seed.** The draws come from Python's `random.Random(seed)`, seed 19 by
default. Same plan, same data, same seed: the same numbers, on any machine.
Say the seed with every result so the user can repeat it.

**5-minute bars only.** Yahoo keeps about 60 days of 5-min bars but only
about 7 days of 1-min bars, too few sessions for a fair pool. It refuses, in
one plain line, when there are fewer than 20 full sessions, when the entry
bar is not in the data (wrong date, not closed yet, a future day), or when
the plan does not make sense (a stop above a buy's entry, an entry off the
5-minute grid, an entry before 9:20 AM or after 3:25 PM). A live in-progress
bar is never used.

## Steps

1. Make sure `trader/plan.json` is today's plan from `/trader-exit`. If there
   is none, run that first, or pass the plan as flags.
2. Run `timemachine.py run --write`. The replay ends at the plan's flat-by
   time, so "neither" means still open at the time you would get out.
3. Tell the user, in this order: the four odds, the median and the 5 to 95
   range of the price at `--until`, the average R, the history line, then the
   verdict line and any line under it exactly as printed. Say the seed.
4. If the verdict is a coin flip or close to break-even, say so plainly. Do
   not dress it up. If the history and the replays disagree, say that too.
5. Say once that this is built from the last 60 days and is not a prediction.
   Results, news, circuit limits and halts can do things those 60 days never
   did. Check `/trader-news` for the stock before going on.
6. If the user still wants the trade, hand off to `/trader-budget` to size it.

## Example (synthetic data)

This run uses the made-up test data in `tests/nse_synth.py` (58 random-walk
sessions, not the market), so its odds say nothing about any real stock. The
plan: RELIANCE, Tue 2026-12-01, entry 1412.80 at 9:45 AM (bar 5), stop
1403.10, target 1422.50 (1R), flat by 15:10:

```
10,000 replays of the rest of the session, 9:45 AM to 3:10 PM (65 five-minute bars), seed 19.
  target first   49.3 %
  stop first     49.8 %
  neither        0.9 %    still open at 3:10 PM
  green          49.8 %   target first, or above the entry at 3:10 PM
  Price at 3:10 PM: median 1413.97, 90 % of replays between 1381.16 and 1448.07.
  Average R: -0.005 (R = the 9.70 risk: +1R at the target, -1R at the stop).
Close to a coin flip: target first 49.3 % vs stop first 49.8 %.
```

A random walk should come out as a coin flip, and it does. That is the shape
of an honest answer: say it plainly before `/trader-budget` sizes anything.

## Rules

- Every number comes from the run. Never round a coin flip up into an edge.
- The verdict line and the lines under it are printed by the tool. Repeat
  them, do not rewrite them. Never judge a 2R or 3R plan by target first vs
  stop first alone: the verdict already weighs the target's R.
- Simulated odds are not predictions and not promises. Say it once, plainly.
- Free Yahoo data is unofficial and can lag. Bars are 5-minute bars, checked
  bar by bar, never tick by tick and never live.
- Always say the seed, so any run can be repeated.
- One plan per run. A changed entry, stop, target or date is a new run.

## What it never does

It never places an order, never sizes a position, never changes the plan,
and never calls a result a sure thing. It never prints a P&L or a return.
It never uses a bar that has not closed yet, and never mixes today's bars
into the pool.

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
