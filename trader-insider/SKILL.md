---
name: trader-insider
description: >-
  Insider and Deal Tracker for NSE stocks. Reads what the NSE publishes
  openly about who is buying and selling: every bulk deal and block deal from
  the last session (client, buy or sell, quantity, price, rupee value, biggest
  first, your stocks marked), promoter holding and promoter pledges from each
  new shareholding-pattern filing (flagged when a quarter or more of the
  promoter stake is pledged, or the pledge went up), and SEBI insider-trading
  (PIT) disclosures by promoters, directors and KMPs (who, buy or sell, how
  many shares, the value, the mode, the holding before and after). Shows each
  item once, and says plainly when NSE's insider feed looks stale. Use when the
  user says "any bulk deals", "block deals today", "who bought RELIANCE",
  "are promoters pledging", "promoter pledge", "insider trading", "insider
  buying", "did the promoter sell", "SAST", or before trading a stock with a
  big recent move.
argument-hint: "[deals | pledges | insider | new] [NSE symbols]"
---

# trader-insider

Big holders leave tracks: a fund buying 2 % of a company in one day shows up
in the bulk deals, a promoter pledging most of their shares shows up in the
shareholding pattern, a director selling shows up as an insider disclosure.
This skill reads those public filings from NSE's own files and tells you only
what is new for the stocks you watch.

It is fast. It is not early. Every one of these is reported after the fact:
bulk and block deals after the session, a shareholding pattern after the
quarter, an insider disclosure within two trading days of the trade. There is
no inside information here, only public filings read quickly. Say that every
time.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/insider.py" deals                          # every deal, biggest first, yours marked
python3 "${CLAUDE_SKILL_DIR}/insider.py" deals --symbols RELIANCE TCS
python3 "${CLAUDE_SKILL_DIR}/insider.py" pledges                        # your symbols' new shareholding filings
python3 "${CLAUDE_SKILL_DIR}/insider.py" pledges --all                  # every company in the feed
python3 "${CLAUDE_SKILL_DIR}/insider.py" insider                        # SEBI PIT disclosures for your symbols
python3 "${CLAUDE_SKILL_DIR}/insider.py" new                            # all three, only what is new
```

`--json` for everything machine readable, `--dry-run` to leave the state
alone, `--now "2026-12-02 08:30"` (India time) to pin the clock.

## What it reads and writes

| file / feed | what |
| --- | --- |
| `nsearchives.nseindia.com/content/equities/bulk.csv` | bulk deals: a client trading more than 0.5 % of a company's shares in a day |
| `.../equities/block.csv` | block deals: single trades of Rs 10 crore or more in the block-deal window. A big trade can be in both files; it is counted once ("block+bulk") |
| `.../RSS/Shareholding_Pattern.xml` + each filing's XBRL | the promoter group's holding, its pledged shares and the pledged share of its holding |
| `.../RSS/Insider_Trading.xml` + each disclosure's XBRL | SEBI PIT disclosures: person, category, buy or sell, shares, value, mode, dates, holding before and after |
| `trader/universe.txt` | company names (trader-scanner): filings name the company, not the symbol |
| `--symbols`, else `trader/watchlist.json`, `trader/plan.json`, `trader/portfolio.json` | your symbols |
| `trader/state/insider.json` | what was shown (60 days) and each symbol's last promoter holding and pledge |

## The rules

- **Quote the filing.** Every row comes from NSE's file, with its link.
  Third-party trackers can lag or misread; the filing wins.
- **A deal is not a view.** A fund buying in a bulk deal may be closing a
  short, rebalancing or buying from another fund in the same block. Say who
  and how much; never say why unless the filing does.
- **Pledges are a risk, not a signal.** A pledged promoter stake can be sold
  by the lender if the price falls, which can make a fall worse. Flag it,
  with the figure, and say that is the reason.
- **Say the date.** Deals are from the date in the file; a shareholding
  pattern is "as on" a date that can be weeks old; an insider trade has its
  own trade dates.
- **When NSE's insider feed looks stale** (nothing in the last 7 days), the
  tool says so. Then the manual route: the user opens
  `https://www.nseindia.com/companies-listing/corporate-filings-insider-trading`
  in their own browser, searches the symbol, and pastes the table into the
  chat; write it up the same way, with the link. Never script NSE's website
  or its API: only the archive files above are read.

## Steps

1. Morning, before the 9:00 pre-open: `insider.py new` for the watchlist and
   the paper positions. Exit code 1 means nothing new.
2. For a stock you are about to trade: `insider.py deals --symbols SYMBOL`
   and `insider.py pledges --symbols SYMBOL`.
3. Tell the user, per symbol: the deals (who, buy or sell, how much in
   crore), the promoter holding and pledge with any change, and any insider
   trade, each with its date and link. Then one plain line: these are public
   filings after the fact.
4. If the user wants to act on it, it goes the long way: a filing is a reason
   to look at a chart, not a setup. `/trader-scanner` and `/trader-entry`
   decide if there is a trade today; `/trader-budget`, `/trader-risk` and
   the user's yes come after.

## Example: a live run

On Wed 2026-12-02 at 15:15 IST, from NSE's real files: `deals` read 158 bulk
and block deals from 2026-12-01 (163 rows; five trades were in both files),
the biggest a Rs 512 crore block sale. `pledges --all` read 4 new
shareholding filings; one showed promoters holding 5.25 % of the company with
98.66 % of that stake pledged, flagged `!`. `insider --all` found NSE's
insider-trading feed stale (20 items, the newest from 2026-05-02) and printed
the manual route.

## What it never does

- Never says or implies anyone has inside information, or that copying a
  fund or a promoter beats the market. No return claims.
- Never presents a deal or a filing as a reason to buy or sell.
- Never places an order, and never logs in anywhere or scripts NSE's website.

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
