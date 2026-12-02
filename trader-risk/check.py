#!/usr/bin/env python3
"""Pre-trade risk check for trader-risk (NSE, intraday). Standard library only, no network.

Reads the proposed orders (trader/orders.json) and checks every one against
your rules (trader/config.json), your account (trader/portfolio.json),
prices (trader/prices.json), the NSE stock list (trader/universe.txt, from
trader-scanner) and what was placed today (trader/state/broker.json). Each
order gets PASS or BLOCK with the reasons. Orders are checked in file order
as if each PASS had filled, so buys that are fine one by one but break a
limit together are caught.

    python3 check.py                                 # the trader/ files, writes trader/state/risk.json
    python3 check.py --now "2026-12-01 09:46"        # pin the clock (India time)
    python3 check.py --orders trader/orders.json --json
    python3 check.py --no-write                      # check without recording the verdicts

The order shape (trader-budget writes it):
    {"symbol": "RELIANCE", "exchange": "NSE", "side": "buy", "qty": 44, "product": "MIS",
     "type": "market" | "limit" | "sl" | "sl-m", "price": ..., "trigger_price": ..., "validity": "DAY" | "IOC",
     "stop_loss": 1403.1, "target": 1422.5, "plan": {...}}

Entries and exits. An ENTRY opens or adds to a position (a buy, or a sell
that would go short). An EXIT only reduces what you hold. Getting out must
always be possible: an exit is checked for format, asset and short sales
only; every other rule turns into a warning for it.

What blocks an order (every order):

  format        missing symbol or side, qty not a whole number above 0, an
                exchange other than NSE, a product other than MIS or CNC, an
                unknown type or validity, a limit / SL order without its price
  asset         a symbol that is not a plain NSE equity symbol; F&O contracts
                (futures and options) unless "allow_derivatives": true
  tick          any price (limit, trigger, stop-loss, target) off the stock's
                NSE tick: the exchange rejects it
  short         selling more than you hold, unless "allow_short": true

What blocks an entry (on top):

  list          the symbol is not in trader/universe.txt (BE/BZ trade-to-trade
                and GSM stocks are left out of it), when that file exists
  blocked       a symbol on your "blocked" list
  product       not MIS for a day trade (config "product"); CNC is delivery
  size          under min_order_inr, over max_order_inr
  position      the stock would be over max_position_pct of the account
  cash          the buy would dip into your cash buffer, or need leverage
                (no intraday margin unless "allow_leverage": true)
  circuit       the entry is above today's upper circuit (prev close + band)
  duplicate     the same symbol and side twice in this batch, or already
                placed today (trader/state/broker.json)
  daily limit   max_orders_per_day orders placed today
  stop          no stop_loss while "require_stop": true; a stop on the wrong side
  loss          qty x (entry - stop) PLUS the round-trip charges over
                max_loss_per_trade_inr. The entry is the limit price for a
                limit order, else the HIGHER of the plan's entry and a fresh
                price (under 15 minutes old), so a stale plan cannot understate it
  reward:risk   (target - entry) / (entry - stop) under min_reward_risk (the plan's
                rule, before charges; the figure after charges is shown too)
  daily loss    today's entries' max losses (charges included) plus this one
                over max_daily_loss_inr (win or lose, each counts in full)
  trades        max_trades_per_day entries already placed today
  window        before no_entries_before or after no_entries_after (IST), or the
                market is closed (weekend, NSE holiday, pre-open, outside 9:15
                to 15:30)

Exit code 0 when every order passes, 1 when any order is blocked.
The verdicts go to trader/state/risk.json with a fingerprint of each order,
so trader-broker only shows an order as ready if THIS exact order passed today.
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import market_in as mkt  # noqa: E402  the NSE clock, calendar, ticks, charges and symbols (shared by every skill)

DEFAULTS = {
    "budget": None, "cash_buffer_pct": 10, "max_position_pct": 75, "max_order_inr": 75000,
    "min_order_inr": 500, "max_loss_per_trade_inr": 500, "max_daily_loss_inr": 1500, "max_trades_per_day": 3,
    "max_orders_per_day": 10, "min_reward_risk": 1.0, "require_stop": True,
    "no_entries_before": "09:30", "no_entries_after": "14:45", "flat_by": "15:10",
    "exchange": "NSE", "product": "MIS", "paper": True, "blocked": [], "allow_short": False,
    "allow_leverage": False, "allow_derivatives": False, "tick_size": None, "charges": {},
}
OLD_KEYS = ("budget_usd", "max_order_usd", "min_order_usd", "max_loss_per_trade_usd", "max_daily_loss_usd",
            "pdt_guard", "allow_options", "allow_margin")
ORDER_FIELDS = ("symbol", "exchange", "side", "qty", "product", "type", "price", "trigger_price", "validity",
                "stop_loss", "target")
TYPES = {"market", "limit", "sl", "sl-m"}
VALIDITIES = {"DAY", "IOC"}
PRODUCTS = {"MIS", "CNC"}
SYMBOL = re.compile(r"^[A-Z0-9][A-Z0-9&\-]{0,19}$")
DERIVATIVE = re.compile(r"\d.*(FUT|CE|PE)$")
HHMM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
PAISA = 0.005
FRESH_MINUTES = 15
REF_WORDS = {"plan": "the plan's entry", "price": "the latest price", "limit": "the limit price",
             "trigger": "the trigger price", "stale price": "an old price"}


class RiskError(Exception):
    pass


# ---------------------------------------------------------------- time (India)

def parse_now(text):
    return mkt.parse_now(text, RiskError)


def parse_utc(text):
    if not text:
        return None
    try:
        dt = datetime.datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = (dt - dt.utcoffset()).replace(tzinfo=None)
    return dt


def hhmm(value, key):
    """"09:30" -> time(9, 30); None or "" -> None (that bound is off)."""
    if value in (None, "", False):
        return None
    m = HHMM.match(str(value).strip())
    if not m:
        raise RiskError("%s must be an India time like \"09:30\", got %r" % (key, value))
    return datetime.time(int(m.group(1)), int(m.group(2)))


def window_check(now_ist, c):
    """Reasons an entry cannot be placed now (India time). Empty when the window is off."""
    before = hhmm(c.get("no_entries_before"), "no_entries_before")
    after = hhmm(c.get("no_entries_after"), "no_entries_after")
    if before is None and after is None:
        return [], []
    warns = []
    d, t = now_ist.date(), now_ist.time().replace(second=0, microsecond=0)
    if not mkt.calendar_known(d):
        warns.append("the NSE holiday list here covers %s only: check nseindia.com for %s"
                     % (" and ".join(map(str, mkt.CALENDAR_YEARS)), d.isoformat()))
    ok, why = mkt.trading_day(d)
    stamp = now_ist.strftime("%a %Y-%m-%d %H:%M")
    if not ok:
        return ["window: the market is closed today (%s, %s IST)" % (why, stamp)], warns
    o, close = mkt.session(d)
    if t < o or now_ist.time() >= close:
        what = "the pre-open session; the normal market" if mkt.PREOPEN <= t < o else "the market is closed; the session"
        return ["window: %s is %s to %s (%s IST)" % (what, o.strftime("%H:%M"), close.strftime("%H:%M"), stamp)], warns
    short = mkt.short_session(d)
    if short and after is not None:
        shift = (datetime.datetime.combine(d, mkt.CLOSE) - datetime.datetime.combine(d, close))
        after = (datetime.datetime.combine(d, after) - shift).time()
        warns.append("short session today (%s): no new entries after %s" % (short, after.strftime("%H:%M")))
    if before is not None and t < before:
        return ["window: no new entries before %s IST (it is %s)" % (before.strftime("%H:%M"),
                                                                     t.strftime("%H:%M"))], warns
    if after is not None and t > after:
        return ["window: no new entries after %s IST (it is %s)" % (after.strftime("%H:%M"),
                                                                    t.strftime("%H:%M"))], warns
    return [], warns


# ---------------------------------------------------------------- files and helpers

def read_json(path, what, required=True):
    if not path or not os.path.exists(path):
        if required:
            raise RiskError("no %s at %s" % (what, path))
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except ValueError as e:
        raise RiskError("%s is not valid JSON: %s" % (path, e))


def read_universe(path):
    """trader/universe.txt (trader-scanner) -> {SYMBOL: band % or None for "No Band" / unknown}, or None."""
    if not path or not os.path.exists(path):
        return None
    out = {}
    with open(path, encoding="utf-8") as fh:
        for ln in fh:
            parts = [p.strip() for p in ln.rstrip("\n").split("|")]
            if not parts[0] or parts[0].startswith("#"):
                continue
            band = None
            if len(parts) >= 3:
                try:
                    band = float(parts[2])
                except ValueError:
                    band = None
            out[parts[0].upper()] = band
    return out


def fingerprint(order):
    """Same function in trader-broker/ticket.py: the exact order that was checked."""
    core = {k: order[k] for k in ORDER_FIELDS if k in order and order[k] is not None}
    blob = json.dumps(core, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def money(x):
    return mkt.inr(x)


def _p(x):
    return "%.2f" % float(x)


def _pct(x):
    x = float(x)
    return str(int(x)) if x == int(x) else ("%.2f" % x)


def _num(x):
    x = float(x)
    return str(int(x)) if x == int(x) else ("%.4f" % x).rstrip("0")


def account(cfg, portfolio, prices):
    """Starting account: cash and position values. No portfolio = a fresh account funded with the budget."""
    warnings = []
    if portfolio is None:
        budget = _f(cfg.get("budget"))
        if not budget:
            raise RiskError("no trader/portfolio.json and no budget in the config: "
                            "nothing to check the orders against")
        return {"cash": budget, "shares": {}, "values": {}}, warnings
    cash = _f(portfolio.get("cash"))
    if cash is None:
        raise RiskError("portfolio.json needs a \"cash\" number (rupees)")
    shares, values = {}, {}
    for p in portfolio.get("positions", []):
        t = mkt.plain_symbol(p.get("ticker") or p.get("symbol") or "")
        if not t:
            continue
        n = _f(p.get("shares", p.get("qty")))
        if n is None:
            n = sum(_f(l.get("shares")) or 0 for l in p.get("lots", []))
        shares[t] = shares.get(t, 0) + n
        if prices.get(t):
            values[t] = shares[t] * prices[t]
        else:
            basis = _f(p.get("cost")) or sum(_f(l.get("cost")) or 0 for l in p.get("lots", []))
            values[t] = basis
            warnings.append("no price for %s: valued at its cost %s" % (t, money(basis)))
    return {"cash": cash, "shares": shares, "values": values}, warnings


def rec_day(rec):
    return str(rec.get("date") or str(rec.get("at", ""))[:10])


def rec_is_entry(rec):
    """trader-broker logs the kind trader-risk gave; older records: a buy is an entry."""
    k = rec.get("kind")
    if k:
        return k == "entry"
    return str(rec.get("side", "")).lower() == "buy"


def placed_today(state, today):
    return [rec for rec in (state or {}).get("orders", [])
            if rec.get("status") == "placed" and rec_day(rec) == today]


def tick_of(o, plan, c, sym, ref):
    t = _f(plan.get("tick"))
    if not t:
        cfg_t = c.get("tick_size")
        t = _f(cfg_t.get(sym)) if isinstance(cfg_t, dict) else _f(cfg_t)
    return mkt.tick_size(ref, t if t and t > 0 else None) if ref else None


# ---------------------------------------------------------------- the check

def check(orders, cfg, portfolio=None, prices=None, state=None, today=None, now=None, price_times=None,
          universe=None, prev_close=None):
    """Pure function. Returns {"results": [...], "pass": n, "block": n, "warnings": [...]}.

    now          naive UTC (default: the real clock); its India date is "today"
    price_times  {SYM: naive UTC time of that price}; None = every price counts as fresh
    universe     {SYM: band % or None} from trader/universe.txt; None = no list to check against
    prev_close   {SYM: yesterday's close} for the circuit check"""
    c = dict(DEFAULTS)
    c.update(cfg or {})
    old = [k for k in OLD_KEYS if k in (cfg or {})]
    if old:
        raise RiskError("the config still has US-pack keys (%s): this pack works in rupees on the NSE. See "
                        "trader-budget/config.example.json for the new names" % ", ".join(old))
    prices = {mkt.plain_symbol(k): float(v) for k, v in (prices or {}).items() if _f(v)}
    prev_close = {mkt.plain_symbol(k): float(v) for k, v in (prev_close or {}).items() if _f(v)}
    rates = c.get("charges") or {}
    now_utc = now or parse_now(None)
    now_ist = mkt.to_ist(now_utc)
    today = today or now_ist.date().isoformat()
    acct, top_warn = account(c, portfolio, prices)
    blocked = {mkt.plain_symbol(b) for b in c.get("blocked") or []}
    done_today = placed_today(state, today)
    count_today = len(done_today)
    entries_today = [r for r in done_today if rec_is_entry(r)]
    loss_today = 0.0
    for r in entries_today:
        ml = _f(r.get("max_loss"))
        if ml is None:
            top_warn.append("an entry placed today (%s %s) has no max loss in the log; not counted in "
                            "the daily loss" % (r.get("side"), r.get("symbol")))
        else:
            loss_today += ml
    placed_keys = {(mkt.plain_symbol(r.get("symbol", "")), r.get("side")) for r in done_today}
    win_reasons, win_warns = window_check(now_ist, c)
    if universe is None:
        top_warn.append("no trader/universe.txt: BE/BZ, GSM and circuit bands are not checked "
                        "(run trader-scanner: scan.py universe)")
    seen = set()
    results = []
    batch_entries, batch_loss = 0, 0.0
    if not c.get("paper", True):
        top_warn.append("LIVE account (\"paper\": false): these orders use real money")
    top_warn.extend(win_warns)
    want_product = str(c.get("product") or "MIS").upper()

    def fresh(sym):
        if sym not in prices:
            return None
        if price_times is None:
            return prices[sym]
        t = price_times.get(sym)
        if t is None:
            return None
        age = (now_utc - t).total_seconds()
        return prices[sym] if -60 <= age <= FRESH_MINUTES * 60 else None

    for i, o in enumerate(orders, 1):
        reasons, warns, info = [], [], []
        later = []                       # entry-only reasons, turned into warnings for an exit
        sym = mkt.plain_symbol(o.get("symbol", ""))
        side = str(o.get("side", "")).strip().lower()
        typ = str(o.get("type", "market")).strip().lower()
        validity = str(o.get("validity", "DAY")).strip().upper()
        product = str(o.get("product", want_product)).strip().upper()
        exchange = str(o.get("exchange", "NSE")).strip().upper()
        qty = o.get("qty")
        plan = o.get("plan") if isinstance(o.get("plan"), dict) else {}
        value = None

        # format
        if not sym:
            reasons.append("format: no symbol")
        if side not in ("buy", "sell"):
            reasons.append("format: side must be buy or sell, got %r" % o.get("side"))
        q = _f(qty)
        if q is None or q <= 0 or abs(q - round(q)) > 1e-9:
            reasons.append("format: qty must be a whole number of shares above 0, got %r" % qty)
            q = None
        else:
            q = int(round(q))
        if "notional" in o:
            reasons.append("format: no rupee-amount (notional) orders on the NSE: give qty in whole shares")
        if exchange != "NSE":
            reasons.append("format: exchange %r: this pack trades the NSE only" % o.get("exchange"))
        if product not in PRODUCTS:
            reasons.append("format: product must be MIS (intraday) or CNC (delivery), got %r" % o.get("product"))
        if typ not in TYPES:
            reasons.append("format: unknown order type %r (market, limit, sl, sl-m)" % typ)
        if validity not in VALIDITIES:
            reasons.append("format: validity must be DAY or IOC, got %r" % o.get("validity"))
        for k in ("price", "trigger_price", "stop_loss", "target"):
            if o.get(k) is not None:
                v = _f(o.get(k))
                if v is None or v <= 0:
                    reasons.append("format: %s must be a positive number, got %r" % (k, o.get(k)))
        if typ in ("limit", "sl") and _f(o.get("price")) is None:
            reasons.append("format: a %s order needs a price" % typ.upper())
        if typ in ("sl", "sl-m") and _f(o.get("trigger_price")) is None:
            reasons.append("format: a %s order needs a trigger_price" % typ.upper())

        # asset
        if sym and DERIVATIVE.search(sym):
            if not c.get("allow_derivatives"):
                reasons.append("asset: %s looks like an F&O contract; derivatives are off "
                               "(\"allow_derivatives\": false)" % sym)
        elif sym and not SYMBOL.match(sym):
            reasons.append("asset: %s is not a plain NSE equity symbol" % sym)

        # the reference price: what one share costs to get in
        plan_entry = _f(plan.get("entry"))
        live = fresh(sym)
        ref, ref_from = None, None
        if typ in ("limit", "sl"):
            ref, ref_from = _f(o.get("price")), "limit"
        elif typ == "sl-m":
            ref, ref_from = _f(o.get("trigger_price")), "trigger"
        if ref is None:
            cands = [(p, w) for p, w in ((plan_entry, "plan"), (live, "price")) if p]
            if cands:
                ref, ref_from = max(cands, key=lambda x: x[0])
                if live and ref_from == "price" and plan_entry and live > plan_entry + PAISA:
                    info.append("%s last %s is above the plan's entry %s: the risk is measured from %s"
                                % (sym, _p(ref), _p(plan_entry), _p(ref)))
            elif sym in prices:
                ref, ref_from = prices[sym], "stale price"
        if plan_entry and live is None and sym in prices and price_times is not None and typ == "market":
            warns.append("the %s price in trader/prices.json is older than %d minutes: not used"
                         % (sym, FRESH_MINUTES))
        if q and ref:
            value = q * ref

        # ticks: the exchange rejects a price off the tick
        tick = tick_of(o, plan, c, sym, plan_entry or ref)
        if tick:
            for k in ("price", "trigger_price", "stop_loss", "target"):
                v = _f(o.get(k))
                if v and v > 0 and not mkt.on_tick("%.2f" % v, tick=tick):
                    reasons.append("tick: %s %s is not on %s's Rs %s tick; the NSE would reject it"
                                   % (k, _p(v), sym, _p(tick)))

        # entry or exit
        held = acct["shares"].get(sym, 0.0)
        exiting = False
        if side == "sell" and held > 1e-9 and q is not None:
            exiting = q <= held + 1e-9
        elif side == "buy" and held < -1e-9 and q is not None:
            exiting = q <= -held + 1e-9
        kind = "exit" if exiting else "entry"
        if kind == "entry" and value is None and q:
            later.append("price: no price for %s to value a %s-share order; add it to trader/prices.json "
                         "(trader-alerts: alerts.py quote %s --write)" % (sym, qty, sym))

        # the NSE list, the blocked list, the product, the size
        band = None
        if universe is not None and sym and not DERIVATIVE.search(sym):
            if sym not in universe:
                later.append("list: %s is not in trader/universe.txt (NSE EQ stocks you can trade intraday): it "
                             "may be trade-to-trade (BE/BZ), under GSM surveillance, or not an NSE equity" % sym)
            else:
                band = universe[sym]
        if sym in blocked:
            later.append("blocked: %s is on your blocked list" % sym)
        if product != want_product:
            later.append("product: %s, but your config trades %s (\"product\"); CNC is delivery, held overnight"
                         % (product, want_product))
        if value is not None:
            if value < float(c.get("min_order_inr") or 0) - PAISA:
                later.append("size: %s is under your %s minimum order" % (money(value), money(c["min_order_inr"])))
            if c.get("max_order_inr") and value > float(c["max_order_inr"]) + PAISA:
                later.append("size: %s is over your %s max order" % (money(value), money(c["max_order_inr"])))

        # account effects, simulated in order
        cash = acct["cash"]
        total = cash + sum(acct["values"].values())
        buffer_inr = total * float(c.get("cash_buffer_pct") or 0) / 100.0
        held_value = acct["values"].get(sym, 0.0)
        if value is not None and side == "buy" and kind == "entry":
            after_cash = cash - value
            if after_cash < -PAISA and not c.get("allow_leverage"):
                later.append("cash: needs %s but only %s cash; that would be the broker's intraday leverage "
                             "(borrowed money), which is off" % (money(value), money(cash)))
            elif after_cash < buffer_inr - PAISA:
                later.append("cash: leaves %s cash, under your %s%% buffer of %s"
                             % (money(max(after_cash, 0)), _pct(c["cash_buffer_pct"]), money(buffer_inr)))
            pos_after = held_value + value
            limit = total * float(c.get("max_position_pct") or 100) / 100.0
            if total > 0 and pos_after > limit + PAISA:
                later.append("position: %s would be %s, %.1f%% of the %s account, over your %s%% cap"
                             % (sym, money(pos_after), 100.0 * pos_after / total, money(total),
                                _pct(c["max_position_pct"])))
        if side == "sell" and sym and kind == "entry":
            over = (q > held + 1e-9) if q is not None else held <= 0
            if over and not c.get("allow_short"):
                reasons.append("short: selling more %s than you hold (%s shares); short selling is off. "
                               "Paper positions are in trader/portfolio.json (ticket.py account)" % (sym, _num(held)))

        # circuits
        pc = prev_close.get(sym)
        if band is not None and pc and ref and kind == "entry":
            up, lo = pc * (1 + band / 100.0), pc * (1 - band / 100.0)
            if side == "buy" and ref > up + PAISA:
                later.append("circuit: the entry %s is above today's upper circuit, about %s (%s%% band on the "
                             "previous close %s): it cannot trade there" % (_p(ref), _p(up), _pct(band), _p(pc)))
            elif side == "buy" and ref >= up * 0.99:
                warns.append("near the upper circuit (about %s): if it locks there, a buy may not fill and the "
                             "stock may not trade again today" % _p(up))
            tgt = _f(o.get("target")) or _f(plan.get("target"))
            stp = _f(o.get("stop_loss")) or _f(plan.get("stop"))
            if tgt and tgt > up + PAISA:
                warns.append("the target %s is above today's upper circuit (about %s): it cannot be reached today"
                             % (_p(tgt), _p(up)))
            if stp and stp < lo - PAISA:
                warns.append("the stop %s is below today's lower circuit (about %s): a stock locked at the lower "
                             "circuit may have no buyers, so the stop may not fill" % (_p(stp), _p(lo)))

        # day-trade checks: stop, loss, reward:risk, daily loss, trades, window
        max_loss = risk_ps = rr = net_rr = stop = target = ch = None
        if kind == "entry" and side in ("buy", "sell"):
            long = side == "buy"
            stop = _f(o.get("stop_loss")) or _f(plan.get("stop"))
            target = _f(o.get("target")) or _f(plan.get("target"))
            if _f(o.get("stop_loss")) and _f(plan.get("stop")) and abs(_f(o["stop_loss"]) - _f(plan["stop"])) > PAISA:
                warns.append("the order's stop_loss %s differs from the plan's stop %s: the order's is the one "
                             "that is watched" % (_p(o["stop_loss"]), _p(plan["stop"])))
            if not stop:
                if c.get("require_stop", True):
                    later.append("stop: no stop_loss. Every entry needs one (\"require_stop\": true), from "
                                 "trader-exit and trader-budget")
                else:
                    warns.append("no stop: the max loss is not capped, so it is not counted in the daily loss")
            elif ref:
                if (long and stop >= ref - PAISA) or (not long and stop <= ref + PAISA):
                    later.append("stop: the stop %s must be %s the entry %s for a %s"
                                 % (_p(stop), "below" if long else "above", _p(ref), side))
                elif q:
                    risk_ps = round(abs(ref - stop), 2)
                    buy_v, sell_v = (q * ref, q * stop) if long else (q * stop, q * ref)
                    ch = mkt.charges(buy_v, sell_v, rates)["total"]
                    max_loss = round(q * risk_ps + ch, 2)
                    cap = _f(c.get("max_loss_per_trade_inr"))
                    if cap and max_loss > cap + PAISA:
                        later.append("loss: %d shares x %s risk a share = %s, plus %s charges = %s at the stop, "
                                     "over your %s max loss per trade" % (q, _p(risk_ps), money(q * risk_ps),
                                                                         money(ch), money(max_loss), money(cap)))
                    min_rr = _f(c.get("min_reward_risk"))
                    if target:
                        if (long and target <= ref + PAISA) or (not long and target >= ref - PAISA):
                            later.append("target: the target %s must be %s the entry %s"
                                         % (_p(target), "above" if long else "below", _p(ref)))
                        else:
                            rr = round(abs(target - ref) / risk_ps, 2)
                            tb, ts = (q * ref, q * target) if long else (q * target, q * ref)
                            net = q * abs(target - ref) - mkt.charges(tb, ts, rates)["total"]
                            net_rr = round(net / max_loss, 2) if max_loss else None
                            if min_rr and rr < min_rr - 1e-9:
                                later.append("reward:risk: %.2f (target %s, entry %s, stop %s) is under your "
                                             "minimum %s" % (rr, _p(target), _p(ref), _p(stop), _num(min_rr)))
                    elif min_rr:
                        later.append("reward:risk: no target to measure it against (min_reward_risk %s)"
                                     % _num(min_rr))
            daily = _f(c.get("max_daily_loss_inr"))
            if daily and max_loss is not None:
                used = loss_today + batch_loss
                if used + max_loss > daily + PAISA:
                    later.append("daily loss: %s already at risk today plus %s for this one = %s, over your %s "
                                 "daily loss limit" % (money(used), money(max_loss), money(used + max_loss),
                                                       money(daily)))
            cap_t = int(c.get("max_trades_per_day") or 0)
            if cap_t and len(entries_today) + batch_entries >= cap_t:
                later.append("trades: %d entries placed today plus %d passed earlier in this batch, your limit "
                             "is %d a day" % (len(entries_today), batch_entries, cap_t))
            later.extend(win_reasons)
            if stop and ref and risk_ps:
                info.append("entry %s (%s), stop %s, target %s: risk %s a share"
                            % (_p(ref), REF_WORDS.get(ref_from, ref_from), _p(stop),
                               _p(target) if target else "none", _p(risk_ps)))
                info.append("max loss %s with %s charges%s, reward:risk %s%s%s"
                            % (money(max_loss), money(ch), (" (limit %s)" % money(c["max_loss_per_trade_inr"]))
                               if _f(c.get("max_loss_per_trade_inr")) else "",
                               ("%.2f" % rr) if rr is not None else "n/a",
                               (" (min %s)" % _num(c["min_reward_risk"])) if _f(c.get("min_reward_risk")) else "",
                               (", %.2f after charges" % net_rr) if net_rr is not None else ""))
            if daily or cap_t:
                info.append("today before this: %d of %s trades, %s of %s daily loss"
                            % (len(entries_today) + batch_entries, cap_t or "unlimited",
                               money(loss_today + batch_loss), money(daily) if daily else "no limit on"))

        # duplicates and the daily order limit
        key = (sym, side)
        if key in seen:
            later.append("duplicate: a second %s %s in this batch" % (side, sym))
        if key in placed_keys:
            later.append("duplicate: a %s %s was already placed today" % (side, sym))
        passed_so_far = sum(1 for r in results if r["verdict"] == "PASS")
        cap_n = int(c.get("max_orders_per_day") or 0)
        if cap_n and count_today + passed_so_far >= cap_n:
            later.append("daily limit: %d placed today plus %d passed earlier in this batch, "
                         "your limit is %d a day" % (count_today, passed_so_far, cap_n))
        seen.add(key)

        if kind == "entry":
            reasons.extend(later)
        else:
            warns.extend("exit, not blocked: " + x for x in later)

        verdict = "BLOCK" if reasons else "PASS"
        if verdict == "PASS":
            if kind == "entry" and side in ("buy", "sell"):
                batch_entries += 1
                batch_loss += max_loss or 0.0
            if q is not None:
                if side == "buy":
                    if value is not None:
                        acct["cash"] -= value
                        acct["values"][sym] = acct["values"].get(sym, 0.0) + value
                    acct["shares"][sym] = held + q
                elif side == "sell":
                    if value is not None:
                        acct["cash"] += value
                        acct["values"][sym] = max(acct["values"].get(sym, 0.0) - value, 0.0)
                    acct["shares"][sym] = held - q
        results.append({
            "index": i, "symbol": sym, "side": side, "kind": kind, "product": product,
            "amount": "%s shares" % qty, "value_inr": round(value, 2) if value is not None else None,
            "entry_ref": round(ref, 2) if ref else None, "entry_ref_from": ref_from,
            "stop": stop, "target": target, "risk_per_share": risk_ps, "charges_at_stop": ch,
            "max_loss": max_loss, "reward_risk": rr, "net_reward_risk": net_rr, "band": band,
            "fingerprint": fingerprint(o), "verdict": verdict,
            "reasons": reasons, "warnings": warns, "info": info,
        })

    return {
        "date": today,
        "now_ist": now_ist.strftime("%Y-%m-%d %H:%M"),
        "exchange": "NSE",
        "paper": bool(c.get("paper", True)),
        "results": results,
        "pass": sum(1 for r in results if r["verdict"] == "PASS"),
        "block": sum(1 for r in results if r["verdict"] == "BLOCK"),
        "warnings": top_warn,
        "cash_after": round(acct["cash"], 2),
        "today": {"orders_placed": count_today, "entries_placed": len(entries_today),
                  "loss_at_risk": round(loss_today, 2)},
    }


def report(res):
    lines = []
    for w in res["warnings"]:
        lines.append("WARNING: " + w)
    if res["warnings"]:
        lines.append("")
    for r in res["results"]:
        lines.append("%-5s #%d %s %s %s (%s), %s" % (r["verdict"], r["index"], r["side"], r["symbol"], r["amount"],
                                                     r["product"], r["kind"]))
        for x in r.get("info", []):
            lines.append("          " + x)
        for x in r["reasons"]:
            lines.append("        - " + x)
        for x in r["warnings"]:
            lines.append("        ~ " + x)
    lines.append("")
    lines.append("%d passed, %d blocked at %s IST. Cash after the passed orders: %s (%s account)."
                 % (res["pass"], res["block"], res["now_ist"], money(res["cash_after"]),
                    "paper" if res["paper"] else "LIVE"))
    if res["block"]:
        lines.append("Blocked orders do not go to the broker. Fix the order or your rules, then check again.")
    else:
        lines.append("Every order passed. trader-broker still asks you yes or no for each one.")
    lines.append("Education and tooling, not financial advice.")
    return "\n".join(lines)


def load_prices(pdoc):
    """prices.json -> ({SYM: price}, {SYM: price time as naive UTC or None}, {SYM: previous close})."""
    if not isinstance(pdoc, dict):
        return {}, {}, {}
    prices = pdoc.get("prices", pdoc)
    if not isinstance(prices, dict):
        return {}, {}, {}
    out, times, prev = {}, {}, {}
    as_of = parse_utc(pdoc.get("as_of"))
    detail = pdoc.get("detail") or {}
    for s, p in prices.items():
        if _f(p) is None:
            continue
        s = mkt.plain_symbol(s)
        out[s] = float(p)
        d = detail.get(s) or {}
        times[s] = parse_utc(d.get("time")) or parse_utc(d.get("fetched")) or as_of
        if _f(d.get("prev_close")):
            prev[s] = float(d["prev_close"])
    return out, times, prev


def main(argv=None):
    ap = argparse.ArgumentParser(description="Check proposed NSE orders against your limits (trader-risk).")
    ap.add_argument("--orders", default="trader/orders.json")
    ap.add_argument("--config", default="trader/config.json")
    ap.add_argument("--portfolio", default="trader/portfolio.json",
                    help="your account; if missing, a fresh account funded with the budget")
    ap.add_argument("--prices", default="trader/prices.json")
    ap.add_argument("--universe", default="trader/universe.txt", help="the NSE list from trader-scanner")
    ap.add_argument("--state", default="trader/state/broker.json", help="what trader-broker placed today")
    ap.add_argument("--now", help="pretend it is this India time, e.g. \"2026-12-01 09:46\"")
    ap.add_argument("--today", help="YYYY-MM-DD (default: today in India)")
    ap.add_argument("--out", default="trader/state/risk.json", help="where the verdicts are recorded")
    ap.add_argument("--no-write", action="store_true", help="do not record the verdicts")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        now = parse_now(a.now)
        if a.today and not re.match(r"^\d{4}-\d{2}-\d{2}$", a.today):
            raise RiskError("--today wants a date like 2026-12-01")
        doc = read_json(a.orders, "orders file (run trader-budget first)")
        orders = doc.get("orders", doc) if isinstance(doc, dict) else doc
        if not isinstance(orders, list) or not orders:
            raise RiskError("no orders in %s" % a.orders)
        cfg = read_json(a.config, "config", required=False) or {}
        portfolio = read_json(a.portfolio, "portfolio", required=False)
        pdoc = read_json(a.prices, "prices", required=False) or {}
        prices, times, prev = load_prices(pdoc)
        state = read_json(a.state, "broker state", required=False)
        res = check(orders, cfg, portfolio, prices, state, a.today, now, times, read_universe(a.universe), prev)
        if pdoc.get("as_of"):
            res["prices_as_of"] = pdoc["as_of"]
        if not a.no_write:
            d = os.path.dirname(a.out)
            if d:
                os.makedirs(d, exist_ok=True)
            rec = dict(res)
            rec["checked_at"] = mkt.utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")
            rec["orders_file"] = a.orders
            tmp = a.out + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(rec, fh, indent=2)
                fh.write("\n")
            os.replace(tmp, a.out)
    except RiskError as e:
        print("check.py: %s" % e, file=sys.stderr)
        return 1
    print(json.dumps(res, indent=2) if a.json else report(res))
    return 1 if res["block"] else 0


if __name__ == "__main__":
    sys.exit(main())
