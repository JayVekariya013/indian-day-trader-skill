# Status: what is built, what is tested, what is pending

Updated at the end of every milestone. The plan and the reasons behind it are in
[INDIA_PORT_PLAN.md](INDIA_PORT_PLAN.md). Last update: 2026-12-02, M8 done (release: README, plugin manifest, licence, User-Agents). Next: M9 (F&O) and the pending lists below.

Legend: **Unit** = covered by the offline test suite (`python3 -m unittest discover -s tests`).
**Live** = run against the real data source. "Synthetic" means the tests use made-up
data built in `tests/nse_synth.py` or in the test file, never real prices.

## Skills

| Skill | Milestone | Ported to NSE | Unit tests | Live run | Notes |
| --- | --- | --- | --- | --- | --- |
| market_in.py (shared) | M1, M3 | yes | 15, synthetic | n/a | IST clock, NSE session, 2026 holidays, ticks, symbols, rupees, charges. One identical copy per ported skill (a test checks it) |
| trader-entry | M1 | yes | 31, synthetic | **no** | Needs Yahoo `.NS` bars; Yahoo is blocked on the office network |
| trader-exit | M1 | yes | 13, synthetic | yes (flags) | Stops and targets on the NSE tick; ATR stop needs Yahoo bars |
| trader-timemachine | M1 | yes | 11, synthetic | **no** | Needs 60 days of Yahoo `.NS` 5-minute bars |
| trader-alerts | M1, M4 | yes | 18, synthetic | **no** | Quotes from Yahoo `.NS` (BSE `.BO` fallback) |
| trader-scanner | M2 | yes | 17, synthetic | yes: universe and bhavcopy daily scan (2026-12-02) | The Yahoo daily scan and the opening-range scan are not run live |
| trader-budget | M3 | yes | 13, synthetic | yes (synthetic plan) | Charges from zerodha.com/charges, read 2026-12-02 |
| trader-risk | M3 | yes | 16, synthetic | yes (synthetic orders) | |
| trader-broker | M4 | yes (paper only) | 12, synthetic | yes (synthetic day) | No live order path, by decision D3 |
| trader-news | M5 | yes | 8, synthetic | yes: NSE feeds and Google News (2026-12-02) | Yahoo headlines and price moves not run live |
| trader-insider (replaces trader-pelosi) | M7 | yes | 11, synthetic | yes: deals, pledges, insider feed (2026-12-02) | NSE's insider-trading RSS is stale (newest item 2026-05-02): the tool says so and gives the manual route |
| trader-analyst | M7 | yes | 11: 3 real NSE filings + synthetic | yes: 6 real NSE filings parsed (2026-12-02); Yahoo part **not** run live | You give it each NSE results filing (link or saved file); Yahoo fundamentals are automatic where Yahoo is reachable |
| README, plugin manifest, licence | M8 | yes | 12 repo checks | n/a | Plugin `indian-day-trader-skill` 1.0.0, your repo; the original author credited (MIT) |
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

## Pending: to build

- [x] M7: trader-insider (bulk and block deals, promoter pledges, SEBI insider-trading disclosures)
- [x] M7: trader-analyst on NSE quarterly results instead of SEC EDGAR
- [ ] trader-analyst cannot find a company's results filing by itself: NSE's open files do not list them
      (the list is behind NSE's gated API), so you give it the link
- [x] M8: README, plugin manifest and marketplace entry, licence credit, User-Agent strings
- [ ] M9: F&O (lot sizes, expiries, premiums, margin, the F&O ban list); decide what "long only" means there
- [ ] ASM (additional surveillance) list: not in NSE's archive files, so ASM stocks are not filtered
- [ ] BSE announcements in trader-news (BSE's API answered 403)
- [ ] Fresh SEBI insider-trading (PIT) data: NSE's RSS feed is stale, and NSE's JSON API needs a browser
      session, which this pack does not script (the permission system also treats that as unauthorized
      access). Today: the manual route through the user's own browser
- [ ] Pledge events between quarters (SAST regulation 31 disclosures): not in NSE's archive files;
      trader-insider only sees the quarterly shareholding pattern
- [ ] The opening-range scan has no data source on a network that blocks Yahoo
- [ ] NSE 2027 holiday list (not published when checked; add it to market_in.py when it is)

## Pending: to test or verify

- [ ] **Run the Yahoo-based tools live** on a network that allows Yahoo: trader-entry, trader-timemachine,
      trader-alerts quotes, the scanner's Yahoo daily scan and opening-range scan, news price moves.
      In particular: do Yahoo's `.NS` 5-minute bars start at 09:15 IST, and how late do they arrive?
- [ ] trader-analyst's Yahoo fundamentals (`facts.py yahoo`): the answer's shape is coded from Yahoo's known
      format and tested on a synthetic answer only
- [ ] NSE's Board_Meetings RSS format (the feed was empty when checked)
- [ ] The 2026 holiday list and the tick-size bands against NSE's own circulars (taken from broker copies)
- [ ] Charges against a real contract note from your broker
- [ ] A full trading day on paper with real prices, from scan to flat-by
- [ ] Installing the plugin from GitHub (`/plugin marketplace add JayVekariya013/indian-day-trader-skill`)
