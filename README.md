# The Indian Day Trader skill

12 Claude skills for intraday trading on the NSE: scan the whole market, track filings and news, time every entry and exit, size every trade with Indian charges included, replay every outcome before you risk a rupee, and keep a journal of how the rules did. Paper trading only.

Free, MIT, no signup, no API key. The tools are plain Python that read free
public data: the NSE's own archive files (the equity list, price bands,
bhavcopy, corporate announcements, bulk and block deals, shareholding patterns,
results filings), Yahoo Finance's charts for `.NS` symbols, and Google News
India.

One scans the NSE for setups. Another tracks the filings and headlines on
every stock you watch. One watches a setup bar by bar from the 9:15 open and
tells you the moment to get in, and another sets your stop and your target on
the NSE tick before you do. The Time Machine replays the rest of the session
10,000 times from the stock's own recent bars and tells you the honest odds.
The Budget Manager counts brokerage, STT, stamp duty and GST inside your max
loss, so a "1R" trade shows what it really is after charges.

And nothing fills until you say yes, on paper. There is no live order path in
this pack.

> This is an India port of Jake Schincariol's
> [day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill) (MIT),
> rebuilt for the NSE: India time, NSE holidays and ticks, rupees and Indian
> charges, NSE data, and a local paper broker. The plan and the reasons are in
> [docs/INDIA_PORT_PLAN.md](docs/INDIA_PORT_PLAN.md); what is built, tested
> and pending is in [docs/STATUS.md](docs/STATUS.md).

## Install

Paste this into Claude:

```
https://github.com/JayVekariya013/indian-day-trader-skill

install skill
```

Or as a plugin, in Claude Code:

```
/plugin marketplace add JayVekariya013/indian-day-trader-skill
/plugin install indian-day-trader-skill@indian-day-trader-skill
```

Claude Code namespaces plugin skills, so installed as a plugin they show up as
`/indian-day-trader-skill:trader-scanner` and so on. Copy the folders instead
if you want plain `/trader-scanner`:

```bash
git clone https://github.com/JayVekariya013/indian-day-trader-skill.git
cp -r indian-day-trader-skill/trader-* ~/.claude/skills/
```

Project-local instead of global: copy the same folders into your repo's
`.claude/skills/`. Each skill folder carries its own copy of `market_in.py`
(the NSE clock, calendar, ticks, charges and symbols), so a single folder
works on its own.

The tools need Python 3.8 or newer. Nothing to pip install. Start with
`cp trader-budget/config.example.json trader/config.json` and set your budget,
your max loss per trade and your broker's brokerage.

## The twelve

| command | job | what it does |
| --- | --- | --- |
| `/trader-scanner` | Chart Scanner | Builds the NSE intraday list (EQ only, no BE/BZ or GSM stocks) and scans it for setups: opening-range breakouts, flags, oversold bounces, with circuit flags. |
| `/trader-news` | News Monitor | NSE announcements, results and board meetings, plus headlines, for every stock you watch; flags what moves stocks. |
| `/trader-entry` | Entry Timer | Watches a setup bar by bar from 9:15 IST and tells you the moment to get in. |
| `/trader-exit` | Exit Planner | Sets your stop and target on the NSE tick before you enter, and a 15:10 flat-by before the MIS square-off. |
| `/trader-timemachine` | Time Machine | Replays the rest of the session 10,000 times from the stock's own recent NSE sessions, up to your 15:10 flat-by, plus every past time the setup fired. |
| `/trader-budget` | Budget Manager | Sizes every position in rupees to your budget and your max loss, with brokerage, STT, stamp duty and GST inside it. No leverage. |
| `/trader-risk` | Risk Manager | Checks every order against your limits and the NSE's rules (ticks, circuits, the IST window, BE/BZ, GSM) and blocks anything over them. |
| `/trader-broker` | Paper Broker | Fills the one order you say yes to in a local paper account, with slippage and charges, then exits at the stop, the target or 15:10. |
| `/trader-alerts` | Price Alerts | Rings on the pre-open, the 9:15 bell, a price, your stop, your target or the flat-by time. |
| `/trader-analyst` | Earnings Analyst | Reads NSE results filings (and Yahoo fundamentals) and sums up what changed, quarter by quarter. |
| `/trader-insider` | Insider Tracker | Bulk and block deals, promoter pledges and SEBI insider-trading disclosures from NSE's files. |
| `/trader-journal` | Trade Journal | After the close, records what the rules would have done on the morning's list, and reports profitability over the days. A replay, not paper trading. |

## How to use it

Everything lands in a `trader/` folder in your project, and each skill reads
what the last one wrote:

```
scanner -> news -> entry -> exit -> timemachine -> budget -> risk -> broker   (one trade)
alerts, then broker exits: stop, target, flat by 15:10                         (while it is open)
news / insider / analyst                                                       (on a schedule)
journal: after the close, the day's setups and their outcomes                  (every trading day)
```

An example on SYNTHETIC prices (the made-up test day in
`tests/nse_synth.py`, not the market): RELIANCE, Tuesday 1 December 2026.

1. **`/trader-scanner`** builds the list from NSE's files (on 2 December 2026,
   live: 2,402 EQ stocks kept, 211 trade-to-trade and 27 GSM stocks dropped)
   and, after 9:35, finds the charts that closed above their 15-minute
   opening range.
2. **`/trader-news`** checks NSE's filings and the headlines for the stock
   first: results due, an exchange query, a pledge.
3. **`/trader-entry`** watches bar by bar. The range is 1396.30 to 1410.00;
   the 9:35 bar pokes above it and closes under, so it waits; the 9:40 bar
   closes at 1412.80: triggered at 9:45 AM.
4. **`/trader-exit`** sets the plan before the entry: stop at the range's
   midpoint, rounded down to the Rs 0.10 tick, 1403.10; target 1R, 1422.50;
   flat by 15:10 IST.
5. **`/trader-timemachine`** replays the rest of the day 10,000 times from the
   stock's own last 58 full sessions (seed 19) and gives the odds and a
   one-line verdict. On random-walk data it says what it should: close to a
   coin flip.
6. **`/trader-budget`** with Rs 1,00,000 and a Rs 500 max loss: 44 shares.
   44 x 9.70 = Rs 426.80 on the price, plus Rs 65.78 in charges = Rs 492.58 at
   the stop. At the target it nets Rs 360.46 after charges: this "1R" trade is
   0.73R once charges are paid.
7. **`/trader-risk`** checks it: the loss with charges, the daily loss, trades
   per day, the tick, the circuit, the 09:30 to 14:45 window, cash without
   leverage. PASS or BLOCK, with the reason.
8. **`/trader-broker`** shows the ticket in plain words. You type yes for that
   one order; it fills on paper at the latest price plus one tick, charges
   taken out.
9. **`/trader-alerts`** and **`ticket.py exits`** watch the stop, the target
   and 15:10. Here the target hit at 11:05: sold at 1422.50, net Rs 342.85
   after Rs 66.35 of round-trip charges.

## The tools

All standard-library Python. The data tools read public files and endpoints
and are polite about it.

```bash
python3 trader-scanner/scan.py universe                              # NSE EQ list + price bands
python3 trader-scanner/scan.py daily --source bhavcopy               # pre-market setups from NSE's files
python3 trader-scanner/scan.py orb --at 09:45                        # opening-range breakouts so far
python3 trader-news/news.py --symbols RELIANCE TCS --hours 12        # NSE filings, headlines, today's move
python3 trader-entry/entry.py check RELIANCE                         # waiting / triggered / expired
python3 trader-entry/entry.py watch RELIANCE --until 14:45           # bar by bar until it triggers
python3 trader-exit/exit.py plan --stop or-mid --target 1R --write   # -> trader/plan.json
python3 trader-timemachine/timemachine.py run --until 15:10 --write  # 10,000 replays + the history
python3 trader-budget/size.py --write                                # -> trader/orders.json
python3 trader-risk/check.py                                         # PASS / BLOCK per order
python3 trader-broker/ticket.py show                                 # the tickets, READY or not
python3 trader-broker/ticket.py approve --index 1 --reply "yes"      # your yes: a paper fill
python3 trader-alerts/alerts.py check                                # rings what hit, once
python3 trader-broker/ticket.py exits                                # stop, target, flat by 15:10
python3 trader-insider/insider.py new                                # deals, pledges, insider filings
python3 trader-analyst/facts.py add <NSE results filing link>        # then: facts.py show SYMBOL
python3 trader-journal/journal.py day 2026-12-10 --watchlist trader/lists/2026-12-10.json   # record a day
python3 trader-journal/journal.py report                             # profitability so far
```

```bash
python3 -m unittest discover -s tests -v
```

The tests run offline. Prices and most feeds are synthetic, built in code
(`tests/nse_synth.py`) on the real NSE session, calendar and tick rules; the
analyst's fixtures are three real public NSE results filings. What has and
has not been run against live data is listed in [docs/STATUS.md](docs/STATUS.md).

## Fine print

**Not financial advice.** This is software that reads public data and does
arithmetic. It does not know your situation and it cannot see the future.
Most people who day trade lose money: SEBI's study of FY 2022-23 found 7 in 10
individual intraday traders in the equity cash segment made net losses, and 8
in 10 of the most frequent ones. You can lose money. Decide for yourself, and
talk to a SEBI-registered adviser if you need advice.

**Paper only.** `/trader-broker` fills orders in a local paper account
(`trader/portfolio.json`). Nothing is sent to a real broker; there are no
broker keys to give it. An order fills only after `/trader-risk` passes that
exact order and you type yes for it in the chat.

**Paper fills are kinder than real ones.** No queue, no partial fills, and the
price is the latest delayed quote plus one tick. Real fills, especially stops
in a fast market or at a circuit, can be worse, or not happen at all.

**Charges are estimates.** The defaults are Zerodha's equity intraday rates
(zerodha.com/charges, read 2 December 2026). Set your own broker's brokerage
in `trader/config.json`, and check against a real contract note.

**The Time Machine is a simulation, not a prediction.** It is built from the
stock's own last 60 days of 5-minute bars. Results, news, circuits and halts
can do things those 60 days never did.

**A stop is a plan, not a guarantee.** Across a gap, or with a stock locked at
its lower circuit, a stop can fill well past its price or not fill.

**Groww, if you have the connector.** With the Groww MCP connector in Claude,
Claude can fetch 5-minute bars and quotes there and hand them to the tools
(`feed.py`), which then use them instead of Yahoo and say so in their reports.
It reads data only; this pack never places an order through a connector.

**The data is free and partly unofficial.** NSE's archive files are official.
Yahoo Finance's chart endpoint is not: it can lag, change, rate-limit you, or
be blocked on your network (it is on some office networks; the NSE-based
tools still work there). Check anything that matters against your broker.

**MIS square-off.** Brokers close intraday (MIS) positions on their own near
the close, usually with a charge. The pack's flat-by time is 15:10 so you are
out first; check your broker's own square-off time.

**Deals, pledges and insider filings are public, not inside information.**
NSE publishes bulk and block deals after each session, shareholding patterns
after each quarter and insider-trading disclosures within days. The insider
skill reads those files quickly; it is not early.

**Taxes.** In India, intraday equity profits are generally treated as
speculative business income, taxed differently from delivery trades. Nothing
here is tax advice: ask a chartered accountant.

## Files

```
trader-scanner/     SKILL.md, scan.py
trader-news/        SKILL.md, news.py
trader-entry/       SKILL.md, entry.py
trader-exit/        SKILL.md, exit.py
trader-timemachine/ SKILL.md, timemachine.py
trader-risk/        SKILL.md, check.py
trader-budget/      SKILL.md, size.py, config.example.json
trader-broker/      SKILL.md, ticket.py
trader-alerts/      SKILL.md, alerts.py, alerts.example.json
trader-analyst/     SKILL.md, facts.py
trader-insider/     SKILL.md, insider.py
trader-journal/     SKILL.md, journal.py
(each folder)       market_in.py: the shared NSE clock, calendar, ticks, charges and symbols
(data users)        feed.py: bars and quotes brought in from the Groww connector
docs/               INDIA_PORT_PLAN.md, STATUS.md
tests/              unittest suite, synthetic NSE data (nse_synth.py) and real NSE results filings
```

MIT. India port by [JayVekariya013](https://github.com/JayVekariya013), based on
[day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill) by
[Jake Schincariol](https://opusjake.ai).
