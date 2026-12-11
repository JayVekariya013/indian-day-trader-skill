---
name: trader-journal
description: >-
  Trade Journal for NSE intraday setups. After the close, replays what the
  rules would have done that day on the stocks of the morning's list: which
  triggered, the stop, target and 15:10 exit each reached on the 5-minute bars,
  the net after charges, and which fit the daily limits and the cash. Keeps
  every day (days without a trade too) and reports profitability over time:
  win rate, average R, drawdown, and splits by exit, entry time, setup and the
  time machine's odds. A replay, not paper trading: nothing is placed. Use when
  the user says "were there any trades today", "record today", "add today to
  the journal", "how is the strategy doing", "is this profitable", "show my
  journal", or asks to analyse past setups.
argument-hint: "[date | report]"
---

# trader-journal

One day's result says almost nothing about a strategy. This skill records every
day the same way, so that after enough of them the numbers mean something.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).
It runs the other trader-* tools, so they must sit next to it.

```bash
python3 "${CLAUDE_SKILL_DIR}/journal.py" day 2026-12-10 --watchlist trader/lists/2026-12-10.json
python3 "${CLAUDE_SKILL_DIR}/journal.py" report                       # profitability so far
python3 "${CLAUDE_SKILL_DIR}/journal.py" report --from 2026-12-01
python3 "${CLAUDE_SKILL_DIR}/journal.py" show 2026-12-10
```

Run it from the project folder that holds `trader/`.

## Recording a day (after 15:30)

1. **The morning's list**, built from closes up to the day before, so nothing is
   picked with hindsight (the tool refuses any other):

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../trader-scanner/scan.py" daily --source bhavcopy \
     --now "2026-12-10 08:30" --out trader/lists/2026-12-10.json
   ```

2. **The day's bars** for the first 20 stocks of that list, in its order. Fetch
   5-minute candles from the Groww connector (about two months: the time machine
   needs 20 full sessions) and import each, with the previous close as a check
   that it is the right stock:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../trader-entry/feed.py" groww ANSWER_FILE --symbol SYMBOL --prev-close 123.45
   ```

   If the check refuses a stock, the connector's name search found another
   company: search by the NSE symbol instead.

3. `journal.py day <date> --watchlist <that list>`. It stops and names any stock
   without complete bars; fetch them rather than pass `--allow-missing`.
4. `journal.py report`, and tell the user what changed.

## Comparing a setting

To try a different value without touching `trader/config.json`, put it in
`trader/compare/<name>/override.json`:

```json
{"max_position_pct": 30, "tested_from": "2026-12-14"}
```

From then on `day` records each day twice, the current settings in
`trader/journal/` and the changed ones in `trader/compare/<name>/journal/`, and
`report` sets them side by side. Set `tested_from` to the next trading day: days
before it were already seen when the value was picked, so only the "new days"
line can say whether it is better. Remove the folder's `override.json` to stop.

## What a day's replay assumes

- Entry: the first 5-minute close above the 15-minute opening range, up to
  14:45, filled at that close plus one tick.
- Exit: stop at the range's midpoint, target 2R, out at 15:10. A stop fills one
  tick worse (or at the open after a gap); when one bar touches both, the stop
  counts first.
- Size and checks: trader-budget and trader-risk, as at the entry time.
- **Taken**: in time order, ties by the list's order, within the trades a day,
  the daily loss limit and the cash for positions still open. Every other
  passed setup is kept too, marked not taken.

## What is kept

| file in `trader/journal/` | what |
| --- | --- |
| `trades.csv` | one row per setup that triggered: prices, size, exit, net, R, best and worst point, time machine odds, taken or not and why |
| `days.csv` | one row per day: the list used, tested, triggered, taken, net; stocks with no entry |
| `report.md` | the latest profitability report |
| `bars/<date>.json.gz` | that day's bars of every stock tested, to try other stops and targets later |

## Reading the report

- Judge on the **taken** line: it is what the limits would have allowed.
- Below 100 taken trades, treat every figure as noise. The report prints a 95%
  range for the average R; the rules have shown an edge only if all of it is
  above zero.
- The splits (entry time, setup, time machine) are for finding ideas. Test an
  idea on later days, not on the days that suggested it.
- A change to the rules or the config is written in each row's `rules` column.
  Do not read totals across a change as one strategy.

## What it never does

- Never picks stocks by how the day went, and never leaves out a losing day.
- Never calls a replay a paper trade or a real one: no order was approved.
- Never places, changes or cancels an order.

## Safety

- Education and tooling, not financial advice.
- A replay on bars is kinder than a market: no queue, no partial fills, no halts
  inside a bar.
- Most people who day trade lose money: SEBI's study of FY 2022-23 found 7 in 10
  individual intraday traders in the equity cash segment made net losses.
