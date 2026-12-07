# Plan: port the Day Trader skill pack to the Indian stock market (NSE / BSE)

Written 2026-12-02 after a full review of the repo (11 skills, ~8,600 lines of
Python, ~300 unit tests).

**Status (branch `india`):** M1 done. `market_in.py` (IST clock, NSE session,
2026 NSE holidays, April-2025 tick bands, `.NS`/`.BO` symbols, rupee format)
is shared by trader-entry, trader-exit, trader-timemachine and trader-alerts,
which now run on the NSE. Their tests run on synthetic NSE data
(`tests/nse_synth.py`). Still to check live: that Yahoo serves `.NS` 1-minute
and 5-minute bars on the 09:15 grid and how late they arrive. The other seven
skills are still US-only until M2-M7, so the pipeline past trader-exit
(budget, risk, broker) is not usable for NSE trades yet.

**M2 done (scanner):** universe from NSE's `EQUITY_L.csv` + `sec_list.csv` (EQ only, BE/BZ and GSM dropped, price band kept per stock); daily scan from Yahoo (default, D7) or `--source bhavcopy` (NSE's own end-of-day files, which this network allows); opening-range scan on the 9:15 range (Yahoo only); rupee turnover filters in crore; circuit flags. Ran live on 2026-12-02 against NSE's real files: 2,402 stocks kept, 40 bhavcopy days in 22 s. Pending: the ASM list (not in NSE's archive files), and the opening-range scan has no source on networks that block Yahoo.

**M3 done (budget + risk):** config in rupees (`*_inr` keys; old `_usd` keys are refused with the new names); round-trip charges (brokerage, STT, NSE transaction, SEBI, IPFT, stamp duty, GST) in the shared `market_in.charges()`, defaults from zerodha.com/charges read 2026-12-02 and overridable per broker; the max loss per trade includes charges; reward:risk is checked before charges and shown after; a neutral NSE order shape (`symbol, exchange, side, qty, product, type, price, trigger_price, validity, stop_loss, target`) replaces Alpaca's; risk adds tick, NSE-list (BE/BZ/GSM), product, circuit, pre-open and IST window checks and drops the US pattern-day-trader rule; no leverage. Weights mode (the v1 long-term split) was removed. trader-broker still speaks Alpaca's format until M4, so its end-to-end tests are skipped until then.

**M4 done (paper broker):** trader-broker's `ticket.py` is now a local paper broker: `approve` takes the user's explicit yes for one order that trader-risk passed today and fills it in `trader/portfolio.json` at the latest delayed price (no older than 5 minutes, or `--price`) with one tick of slippage and every NSE charge; limit orders fill at the limit or are cancelled; `exits` closes a position at its stop-loss, its target or the 15:10 flat-by; `flatten` goes through risk and a yes; `account` and `log` show the paper account. Alpaca, its desktop config and the third ("Allow once") gate are gone: there is no live order path. The Safety block in every ported skill now says paper only and cites SEBI's FY 2022-23 intraday study (7 in 10 individual intraday traders made net losses). The whole flow (scan, entry, exit, time machine, budget, risk, yes, fill, exits) runs end to end on NSE data.

**M5 done (news):** SEC EDGAR is gone from trader-news. Filings come from three NSE RSS feeds on nsearchives (announcements, financial results, board meetings: one request each for every company), matched to symbols by company name from `trader/universe.txt` or by the symbol in the filing's file name; market-moving subjects (results, board outcomes, KMP changes, insolvency, pledges, deals, exchange queries, suspensions, corporate actions) are flagged, routine ones are not. Headlines: Yahoo `.NS` first, Google News India when Yahoo does not answer. Ran live on 2026-12-02 from the office network (Yahoo blocked, NSE and Google News reachable). Pending: BSE announcements (its API answered 403), the Board_Meetings feed format (it was empty when checked), and NSE's JSON announcement API (needs a browser session).

**M7 part 1 done (trader-insider):** replaces trader-pelosi. Reads only NSE's open archive files: `bulk.csv` and `block.csv` (merged when a trade is in both), the shareholding-pattern RSS plus each filing's XBRL (promoter holding, pledged shares, change since the last filing seen), and the insider-trading RSS plus each disclosure's XBRL. That RSS was stale when checked (newest 2026-05-02), so the tool warns and gives a manual route through the user's own browser. NSE's JSON API is not used: it needs a browser session cookie, which this pack does not script. Ran live on 2026-12-02.

**M7 part 2 done (trader-analyst):** SEC EDGAR is gone. `facts.py add` parses NSE "Integrated Filing" results pages (nsearchives.nseindia.com/corporate/ixbrl/...): symbol, period, basis, audit status, rounding (lakhs, crores, or INR in actuals) and the income statement, Ind AS and non-Ind AS; the user supplies each filing's link because NSE's open files do not index them. `facts.py yahoo` adds Yahoo's quarterly fundamentals as a separate series (not run live: Yahoo is blocked on the office network). `facts.py show` gives growth against the year-ago and previous quarter, margins, EBITDA and the trailing twelve months on the April-March fiscal year. Six real filings parsed on 2026-12-02; three are test fixtures. `sec_user_agent` removed from the example config.

**M8 done (release):** README rewritten for the Indian pack (install from JayVekariya013/indian-day-trader-skill, the eleven skills, a synthetic RELIANCE walk-through, NSE fine print: paper only, charges, MIS square-off, SEBI's intraday study, Indian tax treatment). Plugin `indian-day-trader-skill` 1.0.0 and its marketplace entry point at that repo; the LICENSE keeps Jake Schincariol's MIT notice and adds the port's line; every User-Agent names this repo. The repo tests check all of it.

**2026-12-07 (after the first live test):** added `feed.py` (Groww connector bars and quotes, finished bars only, previous-close check), source names in the reports, and a time-machine fix for the closing auction: from 3 August to 4 December 2026 stocks with F&O stopped continuous trading at 15:15, so a session now counts when it has every bar up to the replay's end (the plan's flat-by by default).

Checked in M1: the 2026 holiday list (15 weekday holidays, from a broker's
copy of NSE's 2025-12-12 circular; no 2027 list published yet) and the tick
bands (from broker summaries of NSE's March 2025 circular). Both are secondary
sources: confirm against nseindia.com.

Anything marked **[verify]** below is a fact about Indian market rules, fees or
endpoints that must be checked against the current NSE / SEBI / broker source
before it goes into code. Rules and fees change; do not hard-code from this doc.

---

## 1. What the review found

The pack is well built (standard-library Python, integer-cent maths, atomic
writes, three-gate order approval), but **US assumptions are hard-coded in
every script**, not kept in one place:

| US assumption | Where | Count |
| --- | --- | --- |
| New York clock (`eastern_offset`, US daylight-saving rule) | every script except analyst / pelosi | 9 copies |
| NYSE holidays + 1:00 p.m. early closes, 2026-2027 | alerts, entry, exit, risk, scanner, timemachine | 6 copies |
| Session 9:30-16:00 (`OPEN`, `CLOSE`, `SESSION_BARS = 78`) | entry, exit, risk, scanner, alerts, timemachine | 6 |
| Defaults 09:45 / 15:30 / flat by 15:55 | budget, exit, entry, risk, broker | 5 |
| Yahoo symbol mapping `sym.replace(".", "-")` (turns `RELIANCE.NS` into `RELIANCE-NS`, a broken symbol) | entry, scanner, news, alerts, timemachine | 5 |
| US ticker regex (1-5 letters) | scanner `scan.py:400`, risk `check.py:87` | 2 |
| Prices rounded to the cent (US $0.01 tick) | exit, risk, budget, timemachine | 4 |
| Dollar amounts and `*_usd` config keys | budget, risk, broker, config | 3 + config |
| Universe from Nasdaq Trader symbol files | scanner | 1 |
| Alpaca order JSON shape (`place_stock_order`, bracket fields) | budget, risk, broker | 3 |
| Pattern-day-trader (FINRA) guard | risk | 1 |
| SEC EDGAR (8-K, XBRL company facts, CIK map, User-Agent) | news, analyst | 2 |
| US Congress trade disclosures (House Clerk) | pelosi | 1 |
| Stooq `.us` fallback quotes | alerts | 1 |
| All test fixtures are US (TSLA 2026-10-19 etc.) | tests/ | all 12 test files |

What carries over almost unchanged: the opening-range, breakout and RSI logic,
the Monte Carlo engine, the 4-limit position sizing, the risk-check framework,
the yes-word parser and the three-gate approval design.

---

## 2. Decisions (made 2026-12-02)

| # | Decision | Chosen |
| --- | --- | --- |
| D1 | India-only fork, or a US/IN switch? | **India-only.** |
| D2 | Exchanges | **NSE first** (Yahoo `.NS`); BSE (`.BO`) only as a quote fallback for now. |
| D3 | Broker | **Local paper trading only.** No broker connection; M6 (live broker) is dropped for now. |
| D4 | Product | **Cash-equity intraday (MIS-style, no leverage) first. F&O later** as its own milestone (M9). |
| D5 | Long only? | **Long only.** For F&O (M9) this still has to be pinned down: buying options only, long futures, or both. |
| D6 | Replace the Pelosi tracker with | **trader-insider:** SEBI insider-trading (PIT) disclosures, bulk and block deals, promoter pledges. |
| D7 | Price data | **Yahoo only.** The company network blocks yahoo.com (TLS cut by server name), so the tools only fetch data from a network that allows it, e.g. home. Offline files (`--offline`) still work anywhere. |
| D8 | Groww (2026-12-07) | **Add the Groww MCP connector as a data source** where available: `feed.py` imports its bars and quotes; Yahoo stays the fallback. Data only, never orders. The paid Groww Trade API is not used. |

---

## 3. Architecture change: one shared market module

Today every script carries its own copy of the clock and calendar. Replace
them with one module, `market_in.py`, holding:

- **IST clock:** fixed UTC+05:30, no daylight saving (simpler than New York).
- **NSE session [verify]:** pre-open 09:00-09:08 (order entry), 09:08-09:15
  matching; normal market 09:15-15:30; closing session 15:40-16:00.
- **NSE trading holidays** for 2026 and 2027, loaded from NSE's published
  list (`nseindia.com` > Resources > Exchange communication > Holidays)
  **[verify]**, plus the **Muhurat trading** special session on Diwali
  (a short evening session; treat it as "closed for this pack's purposes").
- **Tick-size table [verify]:** NSE moved to price-band tick sizes in 2025
  (roughly ₹0.01 under ₹250, ₹0.05 for ₹250-1,000, then ₹0.10 / ₹0.50 / ₹1 /
  ₹5 for higher bands). Every stop, target and limit must snap to the tick.
- **Yahoo symbol mapping:** `RELIANCE` → `RELIANCE.NS`, `M&M` → `M%26M.NS`,
  `BAJAJ-AUTO` → `BAJAJ-AUTO.NS` (URL-encoded; never replace `.` with `-`).
- **Rupee formatting:** `₹1,23,456.78` (Indian lakh grouping), optional.

**Constraint:** each skill folder must stay self-contained (users copy single
folders into `~/.claude/skills/`). So vendor an identical copy of
`market_in.py` into each folder and add a test in `tests/test_repo.py` that
asserts all copies are byte-identical. That keeps one source of truth without
breaking per-folder installs.

---

## 4. Skill by skill

### 4.1 trader-scanner (`scan.py`): large change
- **Universe:** replace Nasdaq Trader with NSE's equity list
  (`EQUITY_L.csv` from NSE archives **[verify URL]**). Keep series `EQ`;
  drop `BE`/`BZ` (trade-to-trade, delivery only: **no intraday allowed**),
  SME series (`SM`, `ST`) unless a flag allows them. About 2,000+ symbols.
- **Exclude surveillance stocks:** NSE's ASM (Additional Surveillance
  Measure) and GSM lists. Brokers often block intraday on them.
- **Ticker rule:** NSE symbols are up to 20 characters of `A-Z 0-9 & -`.
- **Daily scan:** prefer the NSE **bhavcopy** (one CSV per day for every stock,
  UDiFF format since 2024 **[verify]**): 25 files cover the 20-day setups,
  instead of ~100 Yahoo spark calls. Fallback: Yahoo spark with `.NS`.
- **Liquidity filters in rupees:** `--min-price` (e.g. ₹50) and
  `--min-turnover` (e.g. ₹10 crore a day) instead of a share-volume floor.
- **ORB:** the 15-minute range is the 09:15, 09:20 and 09:25 bars; earliest
  scan 09:35.
- **Circuit limits:** flag stocks at or near their upper or lower price band
  (2 / 5 / 10 / 20 %). A breakout into the upper circuit can lock with no
  sellers; a stock at the lower circuit can make a stop unfillable.

### 4.2 trader-entry (`entry.py`): small change
IST clock via `market_in`; range 09:15-09:30; defaults
`no_entries_before 09:30`, `no_entries_after 14:45`; remove early-close logic;
Yahoo `.NS` mapping. Check how late Yahoo's NSE 1-minute and 5-minute bars
arrive **[verify]**, and tune `SETTLE` to that.

### 4.3 trader-exit (`exit.py`): small change
Round the stop down to the **tick**, not the cent; target to the tick.
Default `flat_by` **15:10**, before brokers' MIS auto square-off, which
starts around 15:15-15:25 depending on the broker **[verify for your broker]**.
Warn when the target is above the day's upper circuit or the stop is below
the lower circuit.

### 4.4 trader-timemachine (`timemachine.py`): small change
`SESSION_BARS = 75` (09:15-15:30), `OPEN_MIN = 555`, `CLOSE_MIN = 930`,
remove early closes, exclude the Muhurat session from the pool. Confirm
Yahoo serves 60 days of 5-minute bars for `.NS` symbols **[verify]**.

### 4.5 trader-budget (`size.py`): medium change
- Config keys in rupees: `max_loss_per_trade_inr`, `max_order_inr`,
  `min_order_inr`, `max_daily_loss_inr` (read the old `_usd` keys once, with
  a warning, for migration).
- **Costs in the maths.** Intraday round-trip charges are large relative to a
  small stop: brokerage, STT on the sell side, exchange transaction charges,
  SEBI turnover fee, stamp duty on the buy side, and GST on brokerage and
  exchange fees **[verify current rates]**. Put the rates in config, and
  size on max loss = qty × (entry − stop) + round-trip charges.
- Product `MIS` or `CNC` in the order; no fractional shares (already true).
- Weights mode (v1 leftover): keep or delete.

### 4.6 trader-risk (`check.py`): medium change
- New ticker rule and asset check: NSE symbol, series `EQ`, not on ASM/GSM,
  not F&O contracts unless `allow_options` (rename to `allow_derivatives`).
- **Tick check:** every price a multiple of its tick.
- **Price-band check:** block an entry whose stop is outside the day's band.
- **Window:** IST, NSE holidays; block entries during pre-open.
- **Remove `pdt_guard`** (FINRA rule, does not apply in India).
- Daily loss and reward:risk include charges (from budget).
- Order format: validate the new neutral order shape (see 4.7) instead of
  Alpaca's fields and TIFs (`day`, `ioc` only in India; no `gtc` on intraday).

### 4.7 trader-broker (`ticket.py` + SKILL.md): large change
- **Neutral order shape** written by budget and checked by risk:
  `{symbol, exchange, side, qty, product, type, price, trigger_price,
  stop, target}`, then one **adapter** per broker turns it into that
  broker's tool call.
- **Bracket orders:** Zerodha withdrew bracket orders; most Indian brokers
  offer either a GTT OCO (good for CNC, not ideal intraday) or nothing. For
  MIS you place the entry, then two exit orders (SL-M stop + limit target)
  and cancel the other when one fills. That makes the "manual OCO" a
  tracked state in `broker.json`, and every leg still needs its own yes
  unless you decide one yes covers a planned exit pair (a design decision;
  keep it strict by default).
- **Connector options [verify each]:** Zerodha's official Kite MCP server;
  Upstox, Dhan and Angel One have public APIs with community MCP servers.
  Most Indian broker APIs need a **daily login** (an access token that
  expires each day): the user logs in themselves, never in chat.
- **Paper trading:** Indian brokers generally have no paper account, so build
  a **local paper broker** (fills at the next delayed quote, logs to
  `trader/state/paper.json`). This should be the default and the first
  milestone.
- **Compliance [verify]:** SEBI's retail algo-trading framework (2025-26)
  sets rules for orders placed through broker APIs (registration above an
  order-rate threshold, static IP whitelisting). A human-approved,
  one-order-at-a-time flow is likely below the threshold, but check with
  your broker before going live.

### 4.8 trader-alerts (`alerts.py`): small change
IST clock and NSE calendar via `market_in`; opening bell 09:15 and an
optional pre-open alert at 09:00; `flat by close` default 15:10; drop the
Stooq `.us` fallback (no NSE data) and use the `.BO` (BSE) Yahoo quote as the
fallback for dual-listed stocks.

### 4.9 trader-news (`news.py`): large change
- Yahoo RSS with `region=IN&lang=en-IN` and `.NS` symbols (check it returns
  Indian headlines **[verify]**); optional Google News RSS for `en-IN`.
- Replace SEC 8-K with **NSE corporate announcements** and **BSE
  announcements** (board meeting outcomes, financial results, acquisitions,
  credit ratings, KMP resignations, pledges, fund raising / QIP). NSE's site
  needs a browser-like session (cookie warm-up) and blocks fast clients: one
  request per ticker, polite pauses, and read their terms of use.
- Drop the SEC User-Agent requirement and the CIK map.
- Mention patterns `NSE:` / `BSE:`; "MOVING" stays at 3 %.

### 4.10 trader-analyst (`facts.py`): rewrite
- Source: quarterly results that listed companies file under SEBI LODR
  Regulation 33, available as XBRL from NSE / BSE **[verify endpoints]**.
- Indian fiscal year April-March; standalone vs consolidated results (show
  consolidated by default, say which).
- Q4 is filed with the annual results, so the "derived Q4" logic goes away.
- **Upcoming results date:** NSE's board-meeting / event calendar gives it,
  which answers "is the next report inside my trade?" better than the US
  version can.
- Hardest data work in the plan; can ship last.

### 4.11 trader-pelosi → trader-insider (`ptr.py` → `insider.py`): rewrite
- Daily **bulk deals** and **block deals** files from NSE (and BSE).
- **SEBI PIT insider-trading disclosures** (promoters, directors, KMPs).
- **SAST** disclosures (substantial acquisitions) and **promoter pledge** changes.
- Same shape as today: alert once per new filing, flag stocks you hold, say
  the filing delay, never claim inside information.

---

## 5. Tests and fixtures

- Every test file is pinned to US fixtures (TSLA on 2026-10-19). Record a new
  set from one NSE stock day: 60 days of 5-minute bars for one liquid stock
  (e.g. `RELIANCE.NS`), one day of 1-minute bars, a small NSE equity list,
  one bhavcopy, a few announcements, one bulk-deal file.
- Add a small `tests/capture.py` that records fixtures once, so the suite
  stays offline.
- New unit tests: IST conversion, NSE holiday and Muhurat handling, tick
  rounding at every band edge, charges maths, ASM/BE exclusion, the
  `M&M` / `BAJAJ-AUTO` symbol mapping, circuit-band checks, manual-OCO state.
- Update `tests/test_repo.py` (skill names, root folder list, the new
  `docs/` folder, the byte-identical `market_in.py` copies).

---

## 6. Order of work (milestones)

| Milestone | Scope | Result |
| --- | --- | --- |
| M0 | Branch, decisions D1-D7 (done), verify every **[verify]** item | Facts in hand |
| M1 | `market_in.py` + entry, exit, timemachine, alerts (**done**, live Yahoo check pending) | Plan and simulate an NSE trade end to end |
| M2 | scanner (NSE universe, bhavcopy, ORB, GSM/circuit filters) (**done**; ASM list pending) | Find NSE setups |
| M3 | budget + risk in rupees with charges, tick and band checks (**done**) | Correct sizing and limits |
| M4 | local paper broker + neutral order shape (**done**) | Full pipeline on paper |
| M5 | news (NSE announcements, results, board meetings) (**done**; BSE pending) | Pre-trade checks |
| M6 | ~~real broker adapter~~ dropped by D3 (paper only) | - |
| M7 | insider tracker, then analyst (**done**) | Extras |
| M8 | README, SKILL.md texts, plugin manifest, safety wording (**done**) | Release |
| M9 | F&O: lot sizes, expiries, option premiums, margin, the F&O ban list; long only per D5 | F&O on paper |

M1-M4 is the usable core: everything needed to paper-trade NSE intraday.

---

## 7. Safety wording to update

- Replace FINRA / PDT text with Indian context. SEBI's own study of FY2022-23
  found most retail intraday traders lost money **[verify the exact figure]**.
- Tax: intraday equity profit in India is speculative business income, taxed
  differently from delivery trades. Not tax advice.
- Keep every existing guard: paper by default, explicit yes per order, the
  broker tool on "Needs approval", keys never in chat.
