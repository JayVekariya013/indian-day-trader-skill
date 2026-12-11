# Status: what is built, what is tested, what is pending

Updated at the end of every milestone. The plan and the reasons behind it are in
[INDIA_PORT_PLAN.md](INDIA_PORT_PLAN.md). Last update: 2026-12-11, the journal's fourth day (below); 2026-12-10, the trade journal and the live run after the close; then 2026-12-09; before that 2026-12-07 after the close: the new NSE timings and the square-off time checked, and a previous-close fix in the Groww feed (see below). 223 tests pass. Next: M9 (F&O) and the pending lists below.

Legend: **Unit** = covered by the offline test suite (`python3 -m unittest discover -s tests`).
**Live** = run against the real data source. "Synthetic" means the tests use made-up
data built in `tests/nse_synth.py` or in the test file, never real prices.

## Skills

| Skill | Milestone | Ported to NSE | Unit tests | Live run | Notes |
| --- | --- | --- | --- | --- | --- |
| feed.py (shared) | 2026-12-07 | yes | 19, synthetic | yes: HCLTECH, RELIANCE and SAKSOFT candles (2026-12-07) | Bars and quotes from the Groww connector. One identical copy in each skill that uses it |
| market_in.py (shared) | M1, M3 | yes | 16, synthetic | n/a | IST clock, NSE session, 2026 holidays, ticks, symbols, rupees, charges. One identical copy per ported skill (a test checks it) |
| trader-entry | M1 | yes | 31, synthetic | yes: live NSE 5-minute bars from the Groww MCP (2026-12-07) | Bars from the Groww connector (`feed.py`) or Yahoo; Yahoo is blocked on the office network |
| trader-exit | M1 | yes | 13, synthetic | yes: a live HCLTECH plan (2026-12-07) | Stops and targets on the NSE tick; ATR stop needs Yahoo bars |
| trader-timemachine | M1 | yes | 15, synthetic | yes: HCLTECH on Groww bars (2026-12-07) | Bars from the Groww connector or Yahoo; Yahoo path not run live |
| trader-alerts | M1, M4 | yes | 18, synthetic | **no** | Quotes from a fresh Groww quote, else Yahoo `.NS` (BSE `.BO` fallback) |
| trader-scanner | M2 | yes | 17, synthetic | yes: universe and bhavcopy daily scan (2026-12-02, 2026-12-07) | The Yahoo daily scan and the opening-range scan are not run live |
| trader-budget | M3 | yes | 13, synthetic | yes: a live plan and a live Groww LTP (2026-12-07) | Charges from zerodha.com/charges, read 2026-12-02 |
| trader-risk | M3 | yes | 16, synthetic | yes (synthetic orders) | |
| trader-broker | M4 | yes (paper only) | 12, synthetic | yes (synthetic day) | No live order path, by decision D3 |
| trader-news | M5 | yes | 8, synthetic | yes: NSE feeds and Google News (2026-12-02) | Yahoo headlines and price moves not run live |
| trader-insider (replaces trader-pelosi) | M7 | yes | 10, synthetic | yes: deals, pledges, insider feed (2026-12-02) | NSE's insider-trading RSS is stale (newest item 2026-05-02): the tool says so and gives the manual route |
| trader-analyst | M7 | yes | 11: 3 real NSE filings + synthetic | yes: 6 real NSE filings parsed (2026-12-02); Yahoo part **not** run live | You give it each NSE results filing (link or saved file); Yahoo fundamentals are automatic where Yahoo is reachable |
| README, plugin manifest, licence | M8 | yes | 12 repo checks | n/a | Plugin `indian-day-trader-skill` 1.0.0, your repo; the original author credited (MIT) |
| trader-journal (new, 12th skill) | 2026-12-10 | n/a | 12, synthetic: one whole day through the real tools | yes: 8, 9 and 10 December on Groww bars | Records every day's setups and outcomes and reports profitability. A replay, not paper trading. Data lives outside the repo |
| F&O | M9 | **no** | | | Decision D5 (long only) still to be pinned down for F&O |

## Built and tested

- The full paper trade flow on NSE data, end to end on a synthetic day: scanner, entry signal,
exit plan, time machine, sizing with charges, risk check, explicit yes, paper fill, automatic
stop / target / flat-by exits, account. (M1 to M4)
- NSE stock list from NSE's own files: EQ only, BE/BZ and GSM dropped, price bands kept. Live. (M2)
- Daily scan from NSE bhavcopy files, 40 days, cached. Live. (M2)
- Rupee config, round-trip charges in every max loss, tick checks, circuit checks, IST entry
window, no leverage, no F&O, no shorts. (M3)
- NSE filings (announcements, results, board meetings) matched to symbols by company name;
Google News India fallback for headlines. Live. (M5)
- Bulk and block deals (merged when a trade is in both files), promoter holding and pledges from
shareholding-pattern XBRL with the change since the last filing, SEBI insider-trading disclosures
from XBRL with a stale-feed warning. trader-pelosi removed. Live. (M7)
- Quarterly results from NSE Integrated Filings (Ind AS and non-Ind AS, lakhs / crores / actuals,
standalone and consolidated kept apart), stored per quarter with growth, margins, EBITDA and the
trailing twelve months; Yahoo fundamentals as a separate source. SEC EDGAR removed. Live on NSE. (M7)
- Release files: README for the Indian pack, plugin and marketplace manifests pointing at
JayVekariya013/indian-day-trader-skill, the original MIT notice kept with the port's line added,
User-Agents naming this repo. (M8)

## Live test, Monday 2026-12-07, market open (Groww MCP for live prices)

The Groww connector has read-only tools (quotes, depth, candles, movers, positions); no order tool, so
fills stayed on paper. What ran on live data, in order:

- Clock: the pack's `alerts.py clock` and Groww agreed (11:45 IST, NSE open).
- Scanner: universe 2,410 EQ stocks (214 BE/BZ and 27 GSM dropped); bhavcopy daily scan through
2026-12-04: 181 charts matched a rule. HCLTECH was both a scan hit and a Groww top large-cap gainer.
- News: no NSE filing for HCLTECH; Google News headlines came through.
- Entry: Groww's 5-minute bars for HCLTECH (09:15 to 11:45) in the chart format: range 1448.00 to
1479.70, first close above it the 10:00 bar at 1483.80, triggered 10:05 AM, flagged as 101 minutes late.
This matches a check by hand.
- Exit: stop 1463.80 (the midpoint 1463.85 rounded down to the Rs 0.10 tick), 2R target 1523.80.
- Budget: with Groww's live price 1496.80 the risk is 33.00 a share and reward:risk 0.82, under the 1.0
minimum: no order. The late trade was refused, as it should be. Risk, broker and exits were not reached.

Found while testing:

- [x] A Groww data source (built 2026-12-07): `feed.py` imports the connector's 5-minute candle answer
      (saved to a file by the app, so nothing is retyped) and quotes; entry, exit, time machine and alerts use
      them when new enough, else Yahoo. Run live on HCLTECH: 3,099 bars, entry, time machine and budget.
- [x] trader-timemachine rejected F&O stocks' recent history (their continuous trading stopped at 15:15 from
      3 August to 4 December 2026). Fixed 2026-12-07: a session counts when it has every bar up to where the
      replay ends, which is the plan's flat-by time by default. Live: HCLTECH, 41 sessions (was 0 of 14).
- [x] Reports said "Yahoo" for bars from elsewhere. They now name the source.
- [x] After the close: a day under the new timings has bars to 15:30. HCLTECH and RELIANCE (F&O) had 75 bars,
      09:15 to 15:25, plus one closing-auction print stamped 15:35 at the official close; SAKSOFT (no F&O) had 75
      bars and no print. Friday 4 December (old timings) had 74 for the F&O two. This is Groww's data; the NSE
      circular itself has still not been read.
- [x] Intraday square-off (read 2026-12-07): Groww's help and risk-policy pages say 15:20 for equity (Rs 50 + GST
      per position), and do not mention the 7 December change; Zerodha and Angel One give 15:25 under the new
      timings. The pack's 15:10 flat-by is before all of them, so nothing changed.
- [x] The feed took the previous close from the last 5-minute bar, which is not the official close (on 7 December:
      RELIANCE 0.43 % under, SAKSOFT 1.41 % over), and a quote could carry yesterday's previous close into today.
      Fixed: it comes from the connector's quote or a closing-auction print, else it stays unknown. Re-run on that
      day's real candles.
- [ ] The Groww connector keeps about two months of 5-minute bars (89 days asked, from 2026-10-05 given), so
      the time machine's pool is smaller than Yahoo's 60 sessions.
- [ ] Without the app saving large results to a file, the candles would have to be written by hand. Groww's
      paid Trade API (not built) is the route to unattended watching.

## Live run, Wednesday 2026-12-09, after the close (about 19:00 IST), no intraday bars

Ran on live data: the stock list (2,414 EQ kept; 208 BE/BZ and 22 GSM dropped); the bhavcopy daily scan, with
the 2026-12-09 file already out by 18:54 IST (215 of 785 charts matched a rule); news and filings for 8
symbols (NSE and Google News; Yahoo unreachable, Google News answered 429 for ZENTEC); and the deals feed
(165 bulk and block deals for 9 December). Not run: entry, exit, time machine, budget, risk and broker, which
need that day's intraday bars (Yahoo is blocked here and the Groww connector was not in the session).

Found:

- [ ] The scanner's circuit label uses the price band in the list downloaded that evening, not the band that
      applied during the day. QUICKHEAL's high on 9 December was exactly +20 % of the previous close, yet it is
      labelled "at the upper circuit (10% band)" although it closed +16.17 %; SAKSOFT closed +10.42 % under the
      same 10 % label. To fix: show the flag only when the move fits the band, or read the band from that day's file.
- [x] The deals feed showed the same firm buying and selling the same size in QUICKHEAL, SAKSOFT, TATAELXSI,
      KPITTECH and OLAELEC (net zero). The tool lists them as deals in your symbols; read them as turnover,
      not accumulation.

### Same evening, with the Groww connector: replay of 9 December

The morning's list (bhavcopy through 8 December, 258 charts) was rebuilt, and the 12 most-traded hits were taken
before looking at any result: INFY, DATAPATTNS, BHARATFORG, HSCL, TECHM, BEML, VIKRAMSOLR, TCS, TITAN, LT, HCLTECH,
FORCEMOT. Their 5-minute bars came from Groww (about 42 sessions each) into `feed.py`: 12 of 12 imported, and every
`--prev-close` check passed against the NSE close of 8 December. Then entry, exit, budget and time machine ran on those
real bars with the clock pinned to each entry time (`--now`).

- Entry: 5 triggered (HCLTECH 9:40, DATAPATTNS 9:40, TCS 9:50, INFY 9:55, TECHM 13:00); 7 never closed above their
  opening range by 14:45.
- Replay of the rules (entry at the trigger close plus one tick, stop at the opening-range midpoint, 2R target,
  out at 15:10; one tick of slippage on market exits; a stop assumed first when one bar touches both): HCLTECH +Rs 710
  (+1.43R), INFY +Rs 175, TECHM +Rs 150, DATAPATTNS -Rs 443 (stop), TCS -Rs 483 (stop). All five: +Rs 110 net of
  charges. The first three by time, which is all the 3-trades-a-day limit allows: -Rs 216.
- The time machine at each entry leaned toward the stop for all five (average R from -0.27 to +0.23; the same rule over
  each stock's last 40 sessions averaged -0.13R to +0.23R): about a coin flip, so five trades say little.
- Not run: trader-risk, trader-broker, trader-alerts (no yes was given and nothing was placed; this was a replay, not a
  paper trade). The replay script lives only in the working folder, not in the pack.

- [x] A day replay that keeps its results: built 2026-12-10 as `trader-journal` (entry to risk and time machine; no
      broker step and no yes, because it is a replay).
- Correction (2026-12-10): the "-Rs 216 for the first three" above counted a TCS trade there was no cash for. With
      the cash limit and the same 20-stock list as other days, 9 December reads +Rs 418 taken, +Rs 549 for all seven
      setups that passed.

## Live run, Thursday 2026-12-10, after the close (about 16:30 IST), Groww bars

Candidates fixed before looking at the day: the 20 most-traded of the 215 charts on the 9 December close. All 20
imported with `feed.py`, every `--prev-close` check passing. The intraday scan (`scan.py orb --offline`) and the
entry rule agree: 7 triggered (DIVISLAB, QUICKHEAL, SAKSOFT, TECHM, ZENTEC at 9:35; MAHABANK 11:00; TCS 11:30),
13 did not. All 7 passed trader-risk one at a time. Replay (same rules as 9 December):

- SAKSOFT +Rs 942 (target at 10:00); QUICKHEAL -Rs 493, TECHM -Rs 501, ZENTEC -Rs 469 (stops); DIVISLAB -Rs 302,
  MAHABANK -Rs 187, TCS -Rs 149 (out at 15:10). All seven: -Rs 1,160.
- With the 3-trades-a-day limit, five setups tie at 9:35. Taking them in the list's order (QUICKHEAL, ZENTEC,
  SAKSOFT): -Rs 21. Any three of the five that fit the cash: from -Rs 1,464 to +Rs 146.
- Time machine at entry: no setup leaned toward the target; QUICKHEAL had only 11 full sessions, under the 20 needed.
- Not run: trader-broker and trader-alerts (nothing was approved or placed).

Found:

- [x] Journal back-filled for 8, 9 and 10 December, 20 stocks each: 9 taken trades, +Rs 1,647; all 29 passed
      setups, -Rs 1,250. Far too few to judge (95 % range for the average R of the taken trades: -0.45 to +1.15),
      and the gap between the two figures shows how much rests on which setups come first and fit the cash.
- [x] Fixed on 2026-12-10: the journal freed a position's cash in the same candle it exited, so it could count a
      trade there was no money for; a sizing refusal recorded the disclaimer line as its reason.
- Groww's name search can return another company ("LTM Limited" gave a Rs 190 stock; search "LTM"). The
      `--prev-close` check of `feed.py` caught it.
- [ ] Journal: a larger sample, either day by day or by back-filling the weeks Groww still holds.
- [x] 2026-12-11 recorded after the close with the installed plugin and Groww bars (20 of 20 imported): 11 triggered,
      all passed, 2 taken (HAL, KEC: -Rs 730), all 11 +Rs 1,089. Four days now: 11 taken trades, +Rs 917; all 40
      passed setups, -Rs 161.
- [ ] To decide: `max_position_pct` 75 lets one tight-stop trade use most of the cash, so later setups cannot be
      taken (11 December: HAL held Rs 71,000 of the Rs 90,000 until 15:10). Compared on 8 to 11 December:
      75 %: 11 taken, +Rs 917, average R +0.15; all 40 passed -Rs 161. 30 %: 12 taken, +Rs 1,183, average R +0.35;
      all 40 +Rs 645. 30 % was better on two days, the same on one, much worse on 8 December (+Rs 341 against
      +Rs 1,250). It also shrinks 26 of the 40 setups below Rs 400 of planned loss (2 at 75 %). Four days, and 30 %
      was picked after seeing them: no basis to change yet. Config left at 75.
      From 2026-12-14 the journal records both (`trade-journal/trader/compare/cap30/override.json`); judge 30 % on
      those new days only.
- [x] 2026-12-11: `journal.py day` records every `trader/compare/<name>/override.json` beside the current settings,
      and `report` sets them side by side, new days separate from days already seen. Checked on 11 December.
- [x] 2026-12-11: the journal's `rules` column did not show the budget or the position cap, so a change in them
      would have been invisible. Fixed (plugin version 1.1.1); the four days were re-recorded with identical results.
- [ ] `scan.py orb --offline` prints "Yahoo" in its header when the bars it reads came from Groww.
- [ ] Several setups can trigger on the same bar and the pack has no rule for choosing among them under the
      trade limit.
- [ ] trader-risk's circuit warning reads the same list as the scanner's circuit label (see 9 December): built after
      the close, it may not hold the band of the day being checked.

## Pending: to build

- [x] M7: trader-insider (bulk and block deals, promoter pledges, SEBI insider-trading disclosures)
- [x] M7: trader-analyst on NSE quarterly results instead of SEC EDGAR
- [ ] trader-analyst cannot find a company's results filing by itself: NSE's open files do not list them
  ```
  (the list is behind NSE's gated API), so you give it the link
  ```
- [x] M8: README, plugin manifest and marketplace entry, licence credit, User-Agent strings
- [ ] Scanner circuit label (found 2026-12-09, user chose to fix it later): "at the upper circuit (N% band)" uses the band in
  ```
  the list downloaded that evening, not the band in force that day (QUICKHEAL, SAKSOFT). Show the flag only when the
  move fits the band, or read the band from that day's file. Details in the 2026-12-09 section above
  ```
- [ ] M9: F&O (lot sizes, expiries, premiums, margin, the F&O ban list); decide what "long only" means there
- [ ] ASM (additional surveillance) list: not in NSE's archive files, so ASM stocks are not filtered
- [ ] BSE announcements in trader-news (BSE's API answered 403)
- [ ] Fresh SEBI insider-trading (PIT) data: NSE's RSS feed is stale, and NSE's JSON API needs a browser
  ```
  session, which this pack does not script (the permission system also treats that as unauthorized
  access). Today: the manual route through the user's own browser
  ```
- [ ] Pledge events between quarters (SAST regulation 31 disclosures): not in NSE's archive files;
  ```
  trader-insider only sees the quarterly shareholding pattern
  ```
- [ ] The opening-range scan has no data source on a network that blocks Yahoo
- [ ] NSE 2027 holiday list (not published when checked; add it to market_in.py when it is)

## Pending: to test or verify

- [ ] **Run the Yahoo-based tools live** on a network that allows Yahoo: trader-entry, trader-timemachine,
  ```
  trader-alerts quotes, the scanner's Yahoo daily scan and opening-range scan, news price moves.
  In particular: do Yahoo's `.NS` 5-minute bars start at 09:15 IST, and how late do they arrive?
  ```
- [ ] trader-analyst's Yahoo fundamentals (`facts.py yahoo`): the answer's shape is coded from Yahoo's known
  ```
  format and tested on a synthetic answer only
  ```
- [ ] Your broker's square-off time as the app shows it now (if it is Groww, its pages still say 15:20)
- [ ] NSE's Board_Meetings RSS format (the feed was empty when checked)
- [ ] The 2026 holiday list and the tick-size bands against NSE's own circulars (taken from broker copies)
- [ ] Charges against a real contract note from your broker
- [ ] A full trading day on paper with real prices, from scan to flat-by
- [x] Installing the plugin from GitHub (`/plugin marketplace add JayVekariya013/indian-day-trader-skill`): seen on
      2026-12-11, version 1.1.0, all 12 skills loaded; the plugin's `scan.py` ran on NSE data
