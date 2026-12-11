#!/usr/bin/env python3
"""Trade Journal (trader-journal): what the rules would have done each day, kept so you can
judge the strategy later. Standard library only.

    python3 journal.py day 2026-12-10 --watchlist trader/watchlist.json --top 20
    python3 journal.py report [--from 2026-12-01] [--to 2026-12-31]
    python3 journal.py show 2026-12-10

day     replays one finished NSE session for the first --top stocks of the pre-market list. The
        list must be a daily scan whose closes end before that day, so nothing is picked with
        hindsight. Each stock goes through the pack's own tools (trader-entry, trader-exit,
        trader-budget, trader-risk, trader-timemachine) with the clock pinned to its entry time,
        then the stop, target or flat-by exit is read off that day's 5-minute bars. It needs
        those bars in trader/data/5m (feed.py groww). Running a day again replaces its rows.
report  profitability over the recorded days, after charges.

This is a replay, not paper trading: nothing is approved, filled or placed.

Comparing a setting: a file trader/compare/<name>/override.json, such as
{"max_position_pct": 30, "tested_from": "2026-12-14"}, makes `day` record the same day a second
time with those config values changed, into trader/compare/<name>/journal/, and `report` sets the
two side by side. Days before tested_from were seen before the setting was chosen.

Files, in trader/journal/ (--journal): trades.csv (one row per setup that triggered), days.csv
(one row per replayed day, days without a trade included), report.md, and bars/<date>.json.gz
(that day's bars of every stock tested, so other stops and targets can be tried later: free
data sources keep only a few weeks).
"""

import argparse
import csv
import datetime
import gzip
import json
import math
import os
import statistics
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import market_in as mkt  # noqa: E402  the NSE clock, calendar, ticks and charges

JOURNAL = os.path.join("trader", "journal")
DATA_DIR = os.path.join("trader", "data", "5m")
SEED = 7
DEFAULTS = {"budget": 100000, "cash_buffer_pct": 10, "max_loss_per_trade_inr": 500, "max_daily_loss_inr": 1500,
            "max_trades_per_day": 3, "flat_by": "15:10", "no_entries_after": "14:45", "paper_slippage_ticks": 1,
            "charges": None}
TRADE_FIELDS = ["date", "symbol", "list_rank", "list_setups", "trigger_time", "entry", "fill_in", "stop", "target",
                "qty", "value", "planned_max_loss", "risk_check", "block_reason", "taken", "not_taken_why",
                "exit_reason", "exit_time", "fill_out", "gross", "charges", "net", "r_multiple", "high_r", "low_r",
                "tm_target_first", "tm_stop_first", "tm_avg_r", "history_avg_r", "warnings", "rules"]
DAY_FIELDS = ["date", "list_date", "candidates", "tested", "triggered", "passed", "taken", "net_taken", "net_all",
              "no_entry", "missing", "rules", "recorded_at"]


class JournalError(Exception):
    pass


# ---------------------------------------------------------------- the day's bars

def stored_chart(symbol, data_dir=DATA_DIR):
    path = os.path.join(data_dir, "%s.json" % mkt.plain_symbol(symbol))
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)["chart"]["result"][0]


def day_bars(chart, day):
    """[(India time "HH:MM", open, high, low, close, volume)] of one day, oldest first."""
    q = chart["indicators"]["quote"][0]
    out = []
    for i, t in enumerate(chart.get("timestamp") or []):
        ist = mkt.to_ist(datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=t))
        if ist.date() == day and q["close"][i] is not None:
            out.append((ist.strftime("%H:%M"), q["open"][i], q["high"][i], q["low"][i], q["close"][i],
                        q["volume"][i]))
    return sorted(out)


# ---------------------------------------------------------------- replay and limits

def _slip(price, tick, ticks, up):
    """price moved `ticks` ticks against you, on the tick."""
    d = mkt._d(tick) * ticks
    p = mkt._d(price) + d if up else mkt._d(price) - d
    return float(mkt.round_tick(p, "up" if up else "down", tick=tick))


def replay(bars, entry_time, entry, stop, target, tick, flat_by="15:10", slip=1):
    """Buy at the trigger close plus slippage at entry_time ("HH:MM"), then walk the bars that start
    from then on. A stop is assumed first when one bar touches both. -> dict, or None with no bar left."""
    after = [b for b in bars if b[0] >= entry_time]
    if not after:
        return None
    fill_in = _slip(entry, tick, slip, True)
    out = None
    for t, o, h, l, c, _ in after:
        if t >= flat_by:
            out = ("flat-by", t, _slip(o, tick, slip, False))
        elif l <= stop:
            out = ("stop", t, _slip(min(stop, o), tick, slip, False))
        elif h >= target:
            out = ("target", t, float(max(target, o)))
        if out:
            break
    if not out:                                   # no bar at the flat-by time: the last price seen
        out = ("last bar", after[-1][0], _slip(after[-1][4], tick, slip, False))
    held = [b for b in after if b[0] < flat_by] or after[:1]
    risk = entry - stop
    return {"fill_in": fill_in, "exit_reason": out[0], "exit_time": out[1], "fill_out": out[2],
            "high_r": round((max(b[2] for b in held) - entry) / risk, 2),
            "low_r": round((min(b[3] for b in held) - entry) / risk, 2)}


def apply_limits(trades, cfg):
    """Mark which setups the day's limits would have let you take: in time order, ties by the list's
    order; at most max_trades_per_day, planned losses within max_daily_loss_inr, and the cash for the
    positions open at that moment."""
    cash = float(cfg["budget"]) * (1 - float(cfg["cash_buffer_pct"]) / 100.0)
    taken = []
    for t in sorted(trades, key=lambda t: (t["trigger_time"], int(t["list_rank"]))):
        why = ""
        open_value = sum(x["value"] for x in taken if x["exit_time"] >= t["trigger_time"])    # exit_time: bar start
        if t["risk_check"] != "PASS":
            why = "blocked by the risk check"
        elif len(taken) >= int(cfg["max_trades_per_day"]):
            why = "already %d trades" % len(taken)
        elif sum(x["planned_max_loss"] for x in taken) + t["planned_max_loss"] > float(cfg["max_daily_loss_inr"]):
            why = "over the daily loss limit"
        elif open_value + t["value"] > cash:
            why = "not enough cash"
        t["taken"], t["not_taken_why"] = ("no", why) if why else ("yes", "")
        if not why:
            taken.append(t)
    return taken


def rules_text(cfg, top):
    return ("orb 15m on 5m | stop range midpoint | target 2R | out %s | entry by %s | max loss %s | %s a day | "
            "daily loss %s | budget %s less %s%% | position cap %s%%, order %s | slip %s tick | top %s by turnover" % (
                cfg["flat_by"], cfg["no_entries_after"], cfg["max_loss_per_trade_inr"], cfg["max_trades_per_day"],
                cfg["max_daily_loss_inr"], cfg["budget"], cfg["cash_buffer_pct"], cfg.get("max_position_pct"),
                cfg.get("max_order_inr"), cfg["paper_slippage_ticks"], top))


# ---------------------------------------------------------------- running the pack's tools

def tool(folder, name, args):
    path = os.path.join(HERE, os.pardir, folder, name + ".py")
    if not os.path.isfile(path):
        raise JournalError("%s is not installed next to trader-journal" % folder)
    return subprocess.run([sys.executable, "-B", path] + args, capture_output=True, text=True, timeout=600)


def _json_of(p):
    try:
        return json.loads(p.stdout)
    except ValueError:
        return None


def _last_line(p):
    lines = (p.stderr.strip() or p.stdout.strip()).splitlines()
    for line in lines:
        if line.startswith("No order"):               # trader-budget's own reason
            return line
    return lines[-1] if lines else "no answer"


def one_setup(sym, day, prev_close, cfg_path, universe, tmp):
    """Entry, exit plan, size, risk check and time machine for one stock. -> (status, row or reason)."""
    f = lambda name: os.path.join(tmp, "%s_%s" % (mkt.plain_symbol(sym).replace("&", "_"), name))
    common = ["--config", cfg_path]
    p = tool("trader-entry", "entry", ["check", sym, "--now", "%s 15:25" % day, "--write", f("entry.json"),
                                       "--json"] + common)
    found = _json_of(p)
    if found is None:
        raise JournalError("trader-entry %s: %s" % (sym, _last_line(p)))
    if found.get("status") != "triggered":
        return "no entry", found.get("status")
    at = found["trigger"]["close_time"]
    when = "%s %s" % (day, at)
    p = tool("trader-exit", "exit", ["plan", "--from", f("entry.json"), "--now", when, "--write", f("plan.json")]
             + common)
    if p.returncode or not os.path.exists(f("plan.json")):
        return "no entry", "no exit plan: %s" % _last_line(p)
    with open(f("plan.json"), encoding="utf-8") as fh:
        plan = json.load(fh)
    row = {"symbol": mkt.plain_symbol(sym), "trigger_time": at, "entry": plan["entry"], "stop": plan["stop"],
           "target": plan["target"], "tick": plan["tick"], "qty": 0, "value": 0.0, "planned_max_loss": 0.0,
           "risk_check": "BLOCK", "block_reason": "", "warnings": "", "tm_target_first": "", "tm_stop_first": "",
           "tm_avg_r": "", "history_avg_r": ""}
    stamp = mkt.ist_to_utc(datetime.datetime.strptime(when, "%Y-%m-%d %H:%M")).strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(f("prices.json"), "w", encoding="utf-8") as fh:
        json.dump({"as_of": stamp, "prices": {row["symbol"]: plan["entry"]},
                   "detail": {row["symbol"]: {"prev_close": prev_close, "time": stamp, "source": "groww"}}}, fh)
    fresh = ["--portfolio", f("no-portfolio.json")]
    p = tool("trader-budget", "size", ["--plan", f("plan.json"), "--prices", f("prices.json"), "--now", when,
                                       "--write", f("order.json")] + common + fresh)
    if p.returncode or not os.path.exists(f("order.json")):
        row["block_reason"] = "sizing: %s" % _last_line(p)
    else:
        args = ["--orders", f("order.json"), "--prices", f("prices.json"), "--now", when, "--no-write", "--json",
                "--state", f("no-state.json")] + common + fresh
        if os.path.exists(universe):
            args += ["--universe", universe]
        p = tool("trader-risk", "check", args)
        answer = _json_of(p)
        if not answer or not answer.get("results"):
            raise JournalError("trader-risk %s: %s" % (sym, _last_line(p)))
        res = answer["results"][0]
        with open(f("order.json"), encoding="utf-8") as fh:
            qty = int(json.load(fh)["orders"][0]["qty"])
        row.update({"qty": qty, "value": round(qty * plan["entry"], 2), "planned_max_loss": res.get("max_loss") or 0.0,
                    "risk_check": res["verdict"], "block_reason": "; ".join(res.get("reasons") or []),
                    "warnings": "; ".join(res.get("warnings") or [])})
    p = tool("trader-timemachine", "timemachine", ["run", "--plan", f("plan.json"), "--now", when, "--seed",
                                                   str(SEED), "--json"])
    odds = _json_of(p)
    if odds and odds.get("mc"):
        row.update({"tm_target_first": odds["mc"]["p_target"], "tm_stop_first": odds["mc"]["p_stop"],
                    "tm_avg_r": odds["mc"]["avg_R"],
                    "history_avg_r": (odds.get("history") or {}).get("avg_R", "")})
    return "trade", row


# ---------------------------------------------------------------- the journal files

def read_rows(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return [dict(r) for r in csv.DictReader(fh)]


def write_rows(path, fields, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, path)


def replace_day(path, fields, day, new):
    rows = [r for r in read_rows(path) if r.get("date") != day] + new
    rows.sort(key=lambda r: (r["date"], str(r.get("trigger_time", "")), str(r.get("list_rank", "")).zfill(4)))
    write_rows(path, fields, rows)


# ---------------------------------------------------------------- settings to compare

def variants(journal):
    """[(name, overrides, journal folder)] from compare/<name>/override.json beside the journal folder."""
    base = os.path.join(os.path.dirname(os.path.abspath(journal)), "compare")
    found = []
    for name in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        path = os.path.join(base, name, "override.json")
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as fh:
                found.append((name, json.load(fh), os.path.join(base, name, "journal")))
    return found


# ---------------------------------------------------------------- day

def load_list(path, day, top):
    """The pre-market list: (its date, the first `top` hits). Refuses anything with hindsight."""
    if not os.path.exists(path):
        raise JournalError("no %s: scan.py daily --source bhavcopy --now \"%s 08:30\"" % (path, day))
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    as_of = str(doc.get("as_of") or "")[:10]
    if doc.get("mode") != "daily" or len(as_of) != 10:
        raise JournalError("%s is not a daily scan" % path)
    if as_of >= day.isoformat():
        raise JournalError("the list has closes up to %s: for %s it must end the trading day before, or the stocks "
                           "were picked with hindsight" % (as_of, day))
    d = datetime.date.fromisoformat(as_of) + datetime.timedelta(days=1)
    while d < day:
        if mkt.session(d):
            raise JournalError("the list ends %s but %s was a trading day too: scan again with --now \"%s 08:30\""
                               % (as_of, d, day))
        d += datetime.timedelta(days=1)
    hits = doc.get("hits") or []
    if not hits:
        raise JournalError("%s has no hits" % path)
    return as_of, hits[:top]


def run_day(a):
    day = datetime.date.fromisoformat(a.date)
    if not mkt.session(day):
        raise JournalError("%s was not an NSE trading day" % day)
    if not os.path.exists(a.config):
        raise JournalError("no %s: copy trader-budget/config.example.json there" % a.config)
    with open(a.config, encoding="utf-8") as fh:
        own = json.load(fh)
    cfg = dict(DEFAULTS, **own)
    list_date, hits = load_list(a.watchlist, day, a.top)
    flat_by = str(cfg["flat_by"])
    charts, missing = {}, []
    for h in hits:
        sym = mkt.plain_symbol(h["symbol"])
        chart = stored_chart(sym)
        bars = day_bars(chart, day) if chart else []
        if bars and bars[-1][0] >= flat_by:
            charts[sym] = bars
        else:
            missing.append(sym)
    if missing and not a.allow_missing:
        raise JournalError("no complete 5-minute bars of %s for: %s. Fetch them with the connector and run feed.py "
                           "groww (or --allow-missing to record the day without them)" % (day, " ".join(missing)))
    listed = (list_date, hits, charts, missing)
    got = record_day(a, day, cfg, a.config, a.journal, listed)
    os.makedirs(os.path.join(a.journal, "bars"), exist_ok=True)
    with gzip.open(os.path.join(a.journal, "bars", "%s.json.gz" % day), "wt", encoding="utf-8") as fh:
        json.dump({"date": day.isoformat(), "columns": ["time", "open", "high", "low", "close", "volume"],
                   "bars": charts}, fh)
    print("\n%s: %d tested, %d triggered, %d passed risk, %d taken under the limits." % (
        day, len(charts), got["triggered"], got["passed"], got["taken"]))
    print("Net after charges: taken %+.2f, every passed setup %+.2f. Recorded in %s." % (
        got["net_taken"], got["net_all"], a.journal))
    for name, over, folder in variants(a.journal):
        changed = {k: v for k, v in over.items() if k != "tested_from"}
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "config.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(dict(own, **changed), fh)
            other = record_day(a, day, dict(cfg, **changed), path, folder, listed, quiet=True)
        write_report(folder)
        print("Also with %s: %d taken, net %+.2f, every passed setup %+.2f." % (
            name, other["taken"], other["net_taken"], other["net_all"]))
    write_report(a.journal)
    return 0


def record_day(a, day, cfg, cfg_path, journal, listed, quiet=False):
    """Run the day's list through the tools under one config and write its rows into `journal`."""
    list_date, hits, charts, missing = listed
    flat_by = str(cfg["flat_by"])
    say = (lambda *x, **k: None) if quiet else print
    rules = rules_text(cfg, a.top)
    trades, no_entry = [], []
    with tempfile.TemporaryDirectory() as tmp:
        for rank, h in enumerate(hits, 1):
            sym = mkt.plain_symbol(h["symbol"])
            if sym not in charts:
                continue
            say("  %2d %-12s" % (rank, sym), end=" ", flush=True)
            status, row = one_setup(sym, day.isoformat(), h.get("price"), cfg_path, a.universe, tmp)
            if status != "trade":
                no_entry.append(sym)
                say(row)
                continue
            r = replay(charts[sym], row["trigger_time"], row["entry"], row["stop"], row["target"], row["tick"],
                       flat_by, int(cfg["paper_slippage_ticks"]))
            if r is None:
                no_entry.append(sym)
                say("triggered with no bar left to trade")
                continue
            row.update(r)
            gross = (row["fill_out"] - row["fill_in"]) * row["qty"]
            ch = mkt.charges(row["fill_in"] * row["qty"], row["fill_out"] * row["qty"], cfg.get("charges"))["total"] \
                if row["qty"] else 0.0
            per_share = row["fill_out"] - row["fill_in"]
            r_mult = (gross - ch) / row["planned_max_loss"] if row["planned_max_loss"] else \
                per_share / (row["entry"] - row["stop"])
            row.update({"date": day.isoformat(), "list_rank": rank, "list_setups": " ".join(h.get("setups") or []),
                        "gross": round(gross, 2) + 0.0, "charges": round(ch, 2), "net": round(gross - ch, 2) + 0.0,
                        "r_multiple": round(r_mult, 2), "rules": rules})
            trades.append(row)
            say("%s %s, %s %s, net %+.2f (%s)" % (row["trigger_time"], row["risk_check"], row["exit_reason"],
                                                  row["exit_time"], row["net"], "%+.2fR" % row["r_multiple"]))
    taken = apply_limits(trades, cfg)
    passed = [t for t in trades if t["risk_check"] == "PASS"]
    summary = {"triggered": len(trades), "passed": len(passed), "taken": len(taken),
               "net_taken": round(sum(t["net"] for t in taken), 2), "net_all": round(sum(t["net"] for t in passed), 2)}
    replace_day(os.path.join(journal, "trades.csv"), TRADE_FIELDS, day.isoformat(), trades)
    replace_day(os.path.join(journal, "days.csv"), DAY_FIELDS, day.isoformat(), [dict(summary, **{
        "date": day.isoformat(), "list_date": list_date, "candidates": len(hits), "tested": len(charts),
        "no_entry": " ".join(no_entry), "missing": " ".join(missing), "rules": rules,
        "recorded_at": mkt.utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")})])
    return summary


# ---------------------------------------------------------------- report

def stats(rows):
    """Profitability of a set of trade rows (net, r_multiple, charges)."""
    if not rows:
        return {"trades": 0}
    nets = [float(r["net"]) for r in rows]
    rs = [float(r["r_multiple"]) for r in rows]
    wins, losses = [x for x in nets if x > 0], [x for x in nets if x <= 0]
    out = {"trades": len(rows), "wins": len(wins), "win_rate": len(wins) / float(len(rows)),
           "net": sum(nets), "charges": sum(float(r["charges"]) for r in rows),
           "avg_net": sum(nets) / len(rows), "avg_r": sum(rs) / len(rs),
           "avg_win": sum(wins) / len(wins) if wins else 0.0,
           "avg_loss": sum(losses) / len(losses) if losses else 0.0,
           "profit_factor": sum(wins) / -sum(losses) if losses and sum(losses) < 0 else None}
    if len(rs) > 1:
        half = 1.96 * statistics.stdev(rs) / math.sqrt(len(rs))
        out["avg_r_low"], out["avg_r_high"] = out["avg_r"] - half, out["avg_r"] + half
    return out


def drawdown(days_net):
    """The deepest fall of the running total from its high, in rupees (0 or negative)."""
    peak = total = worst = 0.0
    for x in days_net:
        total += x
        peak = max(peak, total)
        worst = min(worst, total - peak)
    return worst


def _line(name, s):
    if not s["trades"]:
        return "| %s | 0 | | | | |" % name
    return "| %s | %d | %.0f%% | %+.2f | %+.2f | %+.0f |" % (name, s["trades"], 100 * s["win_rate"], s["avg_r"],
                                                          s["avg_net"], s["net"])


def _table(title, groups):
    return ["", "## " + title, "", "| group | trades | win rate | avg R | avg net Rs | total net Rs |",
            "| --- | --- | --- | --- | --- | --- |"] + [_line(n, stats(rows)) for n, rows in groups]


def _bucket(t):
    return "9:35 to 10:00" if t <= "10:00" else "10:05 to 12:00" if t <= "12:00" else "after 12:00"


def report_text(trades, days):
    if not days:
        return "Nothing recorded yet.\n"
    passed = [t for t in trades if t["risk_check"] == "PASS"]
    taken = [t for t in passed if t["taken"] == "yes"]
    per_day = [float(d["net_taken"]) for d in sorted(days, key=lambda d: d["date"])]
    out = ["# Trade journal report", "",
           "%d trading days recorded, %s to %s. A replay of the rules on 5-minute bars, after charges: not real or "
           "paper fills, and not a prediction." % (len(days), min(d["date"] for d in days),
                                                   max(d["date"] for d in days))]
    out += _table("Profitability", [("taken (within the daily limits)", taken), ("every setup that passed risk", passed)])
    s = stats(taken)
    if s["trades"]:
        pf = "no losing trade" if s["profit_factor"] is None else "%.2f" % s["profit_factor"]
        out += ["", "Taken trades: average win Rs %+.2f, average loss Rs %+.2f, profit factor %s, charges paid "
                "Rs %.2f." % (s["avg_win"], s["avg_loss"], pf, s["charges"]),
                "Days: %d up, %d down, %d with nothing taken. Best day Rs %+.2f, worst Rs %+.2f, deepest "
                "drawdown Rs %+.2f." % (sum(x > 0 for x in per_day), sum(x < 0 for x in per_day),
                                        sum(int(d["taken"]) == 0 for d in days), max(per_day), min(per_day),
                                        drawdown(per_day))]
        if "avg_r_low" in s:
            out.append("Average R per taken trade %+.2f; 95%% range %+.2f to %+.2f." % (
                s["avg_r"], s["avg_r_low"], s["avg_r_high"]))
        if s["trades"] < 100:
            out.append("**Only %d taken trades: too few to say whether the rules make money.** Judge after 100 or "
                       "more, and only when the range above is wholly above zero." % s["trades"])
    out += _table("Every passed setup, by how it ended",
                  [(k, [t for t in passed if t["exit_reason"] == k])
                   for k in sorted(set(t["exit_reason"] for t in passed))])
    out += _table("Every passed setup, by entry time",
                  [(k, [t for t in passed if _bucket(t["trigger_time"]) == k])
                   for k in ("9:35 to 10:00", "10:05 to 12:00", "after 12:00")])
    scored = [t for t in passed if t["tm_avg_r"] != ""]
    out += _table("Does the time machine help? (its average R at entry)",
                  [("above 0", [t for t in scored if float(t["tm_avg_r"]) > 0]),
                   ("0 or below", [t for t in scored if float(t["tm_avg_r"]) <= 0]),
                   ("no odds", [t for t in passed if t["tm_avg_r"] == ""])])
    setups = sorted(set(s for t in passed for s in t["list_setups"].split()))
    out += _table("Every passed setup, by why it was on the list",
                  [(k, [t for t in passed if k in t["list_setups"].split()]) for k in setups])
    rules = sorted(set(d["rules"] for d in days))
    out += ["", "## Rules in force", ""] + ["- %s" % r for r in rules]
    if len(rules) > 1:
        out.append("")
        out.append("The rules changed between days: the totals above mix them.")
    return "\n".join(out) + "\n"


def _between(rows, a, b):
    return [r for r in rows if (not a or r["date"] >= a) and (not b or r["date"] <= b)]


def comparison_text(journal, trades, days):
    """The current settings against each variant, on the days both have recorded."""
    out = []
    for name, over, folder in variants(journal):
        v_trades = read_rows(os.path.join(folder, "trades.csv"))
        v_days = read_rows(os.path.join(folder, "days.csv"))
        common = set(d["date"] for d in days) & set(d["date"] for d in v_days)
        if not common:
            continue
        changed = ", ".join("%s %s" % (k, v) for k, v in sorted(over.items()) if k != "tested_from")
        since = str(over.get("tested_from") or "")
        windows = [("all days", common)]
        if since:
            windows.insert(0, ("new days, from %s" % since, set(d for d in common if d >= since)))
        out += ["", "## Comparison: %s (%s)" % (name, changed), "",
                "| days | setting | taken | win rate | avg R | net taken Rs | net all passed Rs |",
                "| --- | --- | --- | --- | --- | --- | --- |"]
        tally = []
        for label, picked in windows:
            for who, t_rows in (("current", trades), (name, v_trades)):
                passed = [t for t in t_rows if t["date"] in picked and t["risk_check"] == "PASS"]
                s = stats([t for t in passed if t["taken"] == "yes"])
                out.append("| %s (%d) | %s | %d | %s | %s | %+.0f | %+.0f |" % (
                    label, len(picked), who, s["trades"],
                    "%.0f%%" % (100 * s["win_rate"]) if s["trades"] else "-",
                    "%+.2f" % s["avg_r"] if s["trades"] else "-", s.get("net", 0.0),
                    sum(float(t["net"]) for t in passed)))
            mine = dict((d["date"], float(d["net_taken"])) for d in days if d["date"] in picked)
            theirs = dict((d["date"], float(d["net_taken"])) for d in v_days if d["date"] in picked)
            if picked:
                tally.append("%s, day by day: %s better on %d, the same on %d, worse on %d." % (
                    label.capitalize(), name, sum(theirs[d] > mine[d] for d in picked),
                    sum(theirs[d] == mine[d] for d in picked), sum(theirs[d] < mine[d] for d in picked)))
        out += [""] + tally
        if since and not windows[0][1]:
            out.append("No new day yet: every day so far was seen before this setting was chosen, so it proves "
                       "nothing.")
    return out


def write_report(journal, start=None, end=None, save=True):
    trades = _between(read_rows(os.path.join(journal, "trades.csv")), start, end)
    days = _between(read_rows(os.path.join(journal, "days.csv")), start, end)
    text = report_text(trades, days)
    extra = comparison_text(journal, trades, days)
    if extra:
        text += "\n".join(extra) + "\n"
    if save:
        with open(os.path.join(journal, "report.md"), "w", encoding="utf-8") as fh:
            fh.write(text)
    return text


# ---------------------------------------------------------------- command line

def main(argv=None):
    ap = argparse.ArgumentParser(description="Record each day's setups and judge the rules over time.")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("day", help="replay one finished session and record it")
    p.add_argument("date", help="YYYY-MM-DD")
    p.add_argument("--watchlist", default=os.path.join("trader", "watchlist.json"),
                   help="the daily scan made as of the morning of that day")
    p.add_argument("--top", type=int, default=20, help="how many of the list's stocks, in its order")
    p.add_argument("--config", default=os.path.join("trader", "config.json"))
    p.add_argument("--universe", default=os.path.join("trader", "universe.txt"))
    p.add_argument("--allow-missing", action="store_true", help="record the day even if some bars are missing")
    r = sub.add_parser("report", help="profitability over the recorded days")
    r.add_argument("--from", dest="start")
    r.add_argument("--to", dest="end")
    s = sub.add_parser("show", help="one day's rows")
    s.add_argument("date")
    for sp in (p, r, s):
        sp.add_argument("--journal", default=JOURNAL)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "day":
            return run_day(a)
        if a.cmd == "report":
            print(write_report(a.journal, a.start, a.end, save=False), end="")
            return 0
        if a.cmd == "show":
            rows = _between(read_rows(os.path.join(a.journal, "trades.csv")), a.date, a.date)
            seen = _between(read_rows(os.path.join(a.journal, "days.csv")), a.date, a.date)
            if not seen:
                print("%s is not in the journal." % a.date)
                return 1
            for t in rows:
                print("%-12s %s %-4s qty %-4s %-8s %s net %s (%sR) taken: %s %s" % (
                    t["symbol"], t["trigger_time"], t["risk_check"], t["qty"], t["exit_reason"], t["exit_time"],
                    t["net"], t["r_multiple"], t["taken"], t["not_taken_why"]))
            print("No entry: %s" % (seen[0]["no_entry"] or "none"))
            return 0
        ap.print_help()
        return 1
    except (JournalError, ValueError) as e:
        print("journal.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
