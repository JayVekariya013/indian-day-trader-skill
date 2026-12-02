---
name: trader-analyst
description: >-
  The Earnings Analyst for NSE companies. Reads a company's quarterly results
  from its NSE "Integrated Filing" (the official results page NSE publishes
  from the company's XBRL: revenue from operations, other income, expenses,
  finance costs, depreciation, profit before tax, tax, profit for the period,
  EPS, standalone or consolidated, in lakhs or crores) and from Yahoo's
  quarterly fundamentals when Yahoo is reachable, keeps every quarter it is
  given, and sums up what changed: revenue, net profit and EPS against the
  same quarter a year earlier and the quarter before, net, pre-tax and EBITDA
  margins, and the trailing twelve months, on India's April-March fiscal year.
  Reads an earnings call transcript or investor presentation when you paste
  one. Use when the user says "how did Tata Steel's results look", "analyze
  the results", "what changed this quarter", "is revenue growing", "compare
  margins", "sum up the call", "when are the results", or before trading a
  stock around its results.
argument-hint: "[add LINK | yahoo SYMBOL | show SYMBOL]"
---

# trader-analyst

Results move stocks more than anything else on the calendar, and the press
release puts the best number first. This skill reads the numbers the company
actually filed with the NSE, lines them up quarter by quarter, and says
plainly what changed. For a day trader it answers two questions before a
trade: what did the last results say, and is the next board meeting inside
this trade?

Tool in this folder (standard library Python, no keys):

```bash
python3 "${CLAUDE_SKILL_DIR}/facts.py" add <NSE integrated-filing link, or a saved file>
python3 "${CLAUDE_SKILL_DIR}/facts.py" yahoo RELIANCE         # when Yahoo is reachable
python3 "${CLAUDE_SKILL_DIR}/facts.py" show RELIANCE          # consolidated; --standalone, --json, --quarters 8
python3 "${CLAUDE_SKILL_DIR}/facts.py" list
```

## Where the numbers come from

- **NSE Integrated Filings (official).** Every listed company files its
  quarterly results with the NSE; the NSE publishes them as a readable page on
  `nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_..._iXBRL_WEB.html`.
  NSE's open files do not say which page belongs to which company and
  quarter, so the user finds it: on nseindia.com, the company's page or
  Corporate filings > Financial results, in their own browser, then gives the
  link (or saves the page and gives the file) to `facts.py add`. The tool
  reads the symbol, the company, the period, standalone or consolidated,
  audited or not, the rounding (lakhs, crores, or "INR in Actuals") and the
  income statement, and stores the quarter. Ind AS and non-Ind AS filings both
  work; a half-year filing is stored but kept out of the quarter table.
- **Yahoo's quarterly fundamentals (unofficial).** `facts.py yahoo SYMBOL`
  pulls quarterly total revenue, net income, pretax income and diluted EPS for
  `SYMBOL.NS`. Automatic, but its coverage of Indian companies can be thin,
  and some networks block Yahoo. Kept apart from the NSE figures.
- Never mixed: consolidated and standalone are separate tables, and NSE and
  Yahoo are separate tables. Show consolidated unless the user asks.
- `trader/state/results.json` keeps every quarter given to it, so the history
  grows as filings are added. A later filing for the same quarter (a revised
  one) replaces the earlier one.
- Earnings calls: the tool does not fetch transcripts. If the user pastes one
  (or the company's investor presentation), read it and sum up what
  management said changed: guidance, margins, demand, capex, anything they
  declined to answer.
- The next results date: NSE's board-meetings feed in `/trader-news` carries
  upcoming board meetings, which is usually when results come out. Say where
  the date came from.

## The rules

- **Filed numbers first.** The table comes from the NSE filing. Use the press
  release or the call for context, and say which numbers came from where.
- **Compare like with like.** Growth is against the same quarter a year
  earlier (Q2 FY26 against Q2 FY25). Quarter-on-quarter changes are shown, but
  many Indian businesses are seasonal (festive quarters, monsoon quarters).
  Growth needs that year-ago filing stored: if it is not, say so and ask for it.
- **Say the units.** Amounts print in crore (1 crore = Rs 1,00,00,000); the
  filing's own rounding is kept in the store.
- **Flag one-offs.** Profit after tax above profit before tax means a tax
  credit or a one-off is inside it; the tool says so. Exceptional items sit
  inside profit before tax, and so inside the EBITDA it shows: read the
  filing's exceptional-items line before calling a quarter strong or weak.
- **Consolidated vs standalone** can tell very different stories for a group
  with big subsidiaries. Name which one you are reading.

## Steps

1. Ask the user for the filing link(s) for the stock: the latest quarter, and
   the same quarter a year earlier for growth. Run `facts.py add` with them.
   If Yahoo is reachable, `facts.py yahoo SYMBOL` gives a longer series.
2. `facts.py show SYMBOL`. Open the filing (or the press release) when a
   number needs context.
3. Write the summary: one line on the quarter (revenue, profit, EPS and their
   growth), one on margins, one on anything unusual (a one-off, exceptional
   items, a tax credit, a revision, a missing year-ago quarter), and the links.
   Plain words, real numbers, no adjectives the numbers do not support.
4. If the next results date falls inside the planned trade (a board meeting
   today after the close, or before the open), say it before `/trader-exit`
   sets the stop: a stop does not protect against a gap; the stock can open
   past it.

## Example: a real filing

`facts.py add https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_126801_12112025193452_iXBRL_WEB.html`
(run 2026-12-02):

```
Added TATASTEEL: TATA STEEL LIMITED, consolidated, quarter ended 2025-09-30 (Q2 FY26): revenue Rs 58,689 cr, net profit Rs 3,183 cr, diluted EPS 2.49.
```

`facts.py show TATASTEEL` then shows net margin 5.4 %, pre-tax margin 7.1 %,
EBITDA Rs 8,476 cr (14.4 % of revenue, after an exceptional loss of Rs 420
cr), and the note that no year-ago quarter is stored yet: the summary asks the
user for the Q2 FY25 filing before saying anything about growth.

## What it never does

- Never says a stock is cheap, expensive, a buy or a sell. It reports what
  the company filed.
- Never invents a number the filings do not have, or estimates a quarter it
  was not given.
- Never scripts NSE's website or logs in anywhere: it reads only the filing
  pages the user points it to, and Yahoo's public endpoint.

## Safety

Education and tooling, not financial advice. This skill only reads and
reports. Nothing is filled except by `/trader-broker` (paper only), after
`/trader-risk` passes and the user types an explicit yes for that order.
