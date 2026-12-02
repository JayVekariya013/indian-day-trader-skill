---
name: trader-news
description: >-
  News Monitor for NSE stocks. Tracks what moves every stock you watch: the
  NSE's own corporate filings (announcements, financial results, board
  meetings: results, board-meeting outcomes, director and KMP changes,
  insolvency, pledges, deals, exchange queries on a price or volume spurt),
  headlines per stock from Yahoo Finance or Google News India, and how far each
  stock is from yesterday's close. Shows only what is new since the last
  check, newest first, in India time (IST), flags the filings that move stocks,
  tags each item (results, people, risk, deal, capital, legal, regulatory,
  macro...) and never repeats one. Use when the user says "any news on
  RELIANCE", "why is this moving", "what's the news on my watchlist",
  "morning briefing", "pre-market news", "monitor the news", "did anything
  break", "any announcements", "check the filings", or after /trader-scanner
  finds setups.
argument-hint: "[NSE symbols]"
---

# trader-news

A chart can look perfect and still be about to gap on a results day, an
exchange query or an insolvency filing. Before a setup becomes a trade, this
skill reads the feeds that carry those first, for every stock on the
watchlist, and tells you only what is new. It also prints how far each stock
has moved today, so a filing and a move sit side by side.

Tool in this folder (standard library Python, no keys):

```bash
python3 "${CLAUDE_SKILL_DIR}/news.py"                          # watchlist + plan + portfolio
python3 "${CLAUDE_SKILL_DIR}/news.py" --symbols RELIANCE TCS --hours 12
python3 "${CLAUDE_SKILL_DIR}/news.py" --no-filings --json
python3 "${CLAUDE_SKILL_DIR}/news.py" --headlines google       # skip Yahoo
```

## What it reads and writes

| file / feed | what |
| --- | --- |
| `--symbols`, else `trader/watchlist.json` | the scanner's hits (trader-scanner) |
| `trader/plan.json` | the trade you are planning (trader-exit) |
| `trader/portfolio.json` | what the paper account holds (trader-broker) |
| `trader/universe.txt` | each symbol's company name (trader-scanner: `scan.py universe`): NSE's feeds name the company, not the symbol |
| NSE announcements RSS | `nsearchives.nseindia.com/content/RSS/Online_announcements.xml`: every company's filings today, one request |
| NSE financial results RSS | `.../RSS/Financial_Results.xml` |
| NSE board meetings RSS | `.../RSS/Board_Meetings.xml`: upcoming meetings, often the results date |
| Yahoo Finance headline RSS | `<SYMBOL>.NS`, India region; when Yahoo does not answer (some networks block it), Google News India's RSS search for the company name |
| Yahoo Finance chart endpoint | the last price against yesterday's close (unofficial, can lag); skipped with a note when Yahoo is blocked |
| `trader/state/news.json` | what has been shown (kept 30 days) |

NSE's feeds hold the latest few hundred filings (a day's worth), so check at
least once a day; the state file keeps what was shown.

## The rules

- **Headlines are leads, not facts.** Before telling the user something
  happened, open the filing or the story and read it. Quote the source and
  link it. Never summarise a paywalled story you could not read: say so.
- **Filings beat headlines.** If an NSE filing and a headline disagree, the
  filing is what the company told the exchange.
- **What gets a `!`:** results and board-meeting outcomes; director, KMP or
  auditor changes; insolvency, defaults, fraud, pledges or credit ratings;
  acquisitions, mergers, open offers; an exchange query on a spurt in price or
  volume; suspensions; buybacks, bonuses, splits, rights issues, fund
  raising, dividends. Routine filings (newspaper copies, trading-window
  closures, lost-share notices, NAVs, debt certificates) are shown, never
  flagged.
- **Say what it touches.** Every item lists the symbols it touches and its
  tags: results, earnings, analyst, legal, deal, capital, people, risk, halt,
  regulatory, macro, exchange query.
- **MOVING** marks a stock 3 % or more from yesterday's close (`--move-pct`).
  A move with no filing and no headline is worth saying out loud too.
- **No predictions.** Report what was published and how far the price is from
  yesterday's close. Never say what the stock will do next.

## Steps

1. Run the check: `python3 "${CLAUDE_SKILL_DIR}/news.py"`. Exit code 1 means
   nothing new. `--all` shows items already seen, `--json` gives everything
   machine readable, `--dry-run` leaves the state alone.
2. Read the items that matter: every `!` filing (open the PDF), anything
   tagged results, halt, legal, risk or exchange query, and every MOVING
   symbol first.
3. Write a short brief, per symbol: what happened, the source and link, the
   move, and one line on why it matters to the setup (for example "results
   are due tomorrow: an overnight gap can jump past any stop"; "the exchange
   has asked about the spurt in volume").
4. If a story changes the picture, say so before `/trader-entry` and
   `/trader-exit`: results inside the trade, a suspension, a pledge, an
   exchange query. Never act on a headline alone.

During the session: `/loop 15m /trader-news`, or a scheduled task each
morning before the 9:00 pre-open.

## Example: a live run

On Wed 2026-12-02 at 15:06 IST, for four symbols, on a network that blocks
Yahoo: NSE's announcements feed held 735 filings since 07:00. The check
matched a "Ceigall India Limited: Acquisition" filing at 14:49 (flagged `!`,
tagged deal) and two routine ones from other symbols, and switched to Google
News India for headlines, saying so in a note. It printed no price moves,
with one note that Yahoo was not reachable. The brief would open the
acquisition PDF before saying anything about it.

## What it never does

- Never invents or embellishes a story, a quote or a number.
- Never trades on news, and never tells the user to buy or sell because of a
  headline.
- Never hammers a server: three NSE requests per check, one headline request
  per symbol, a pause between calls.

## Safety

Education and tooling, not financial advice. This skill only reads and
reports. Nothing is filled except by `/trader-broker` (paper only), after
`/trader-risk` passes and the user types an explicit yes for that order.
