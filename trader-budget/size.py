#!/usr/bin/env python3
"""Position sizing for trader-budget (NSE, intraday). Standard library only, no network.

Sizes ONE day trade from trader/plan.json (written by trader-exit) to your
budget and your max loss per trade, charges included, then writes one order
to trader/orders.json in the pack's NSE order shape. It never places
anything: trader-risk checks the order and trader-broker asks you yes or no.

    python3 size.py                                  # trader/plan.json + trader/config.json
    python3 size.py --write                          # write trader/orders.json
    python3 size.py --limit                          # a limit order at the plan's entry
    python3 size.py --limit 1412.80 --write          # a limit order at 1412.80
    python3 size.py --now "2026-12-01 09:46" --json  # pin the clock (India time)

How many shares. Whole shares only (the NSE has no fractional shares).

    shares = the smallest of
      max loss       the most shares whose loss at the stop, PLUS the round-trip
                     charges (brokerage, STT, exchange, SEBI, stamp duty, GST),
                     fits max_loss_per_trade_inr
      position cap   budget x max_position_pct / entry
      max order      max_order_inr / entry
      cash           (budget minus the cash buffer) / entry
                     (and no more than the cash in trader/portfolio.json, if you have one)

No leverage: the cash limit is your own cash, never a broker's intraday
margin. The entry it sizes at: a limit order's limit price; for a market
order the plan's entry, or the price in trader/prices.json if that is fresh
(under 15 minutes old) and higher, because a price that ran up since the
plan means a bigger loss at the same stop. Zero shares (the stop is too far
away for your max loss) is a plain refusal: no order is written. So is a
reward:risk under min_reward_risk, a price off the NSE tick, or a plan for
another day.

Charges come from "charges" in trader/config.json (defaults: market_in.py,
from zerodha.com/charges, read 2026-12-02). Set your own broker's brokerage.

The order (trader/orders.json, "orders": [one]):
    {"symbol": "RELIANCE", "exchange": "NSE", "side": "buy", "qty": 35, "product": "MIS",
     "type": "market", "validity": "DAY", "stop_loss": 1403.1, "target": 1422.5, "why": ..., "plan": {...}}
"price" is there for a limit order. stop_loss and target are the exits the
paper broker (trader-broker) watches; "why" and "plan" are notes, never sent.
"""

import argparse
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import market_in as mkt  # noqa: E402  the NSE clock, calendar, ticks, charges and symbols (shared by every skill)

DEFAULTS = {
    "budget": None,
    "cash_buffer_pct": 10,
    "max_position_pct": 75,
    "max_order_inr": 75000,
    "min_order_inr": 500,
    "max_loss_per_trade_inr": 500,
    "max_daily_loss_inr": 1500,
    "max_trades_per_day": 3,
    "max_orders_per_day": 10,
    "min_reward_risk": 1.0,
    "require_stop": True,
    "no_entries_before": "09:30",
    "no_entries_after": "14:45",
    "flat_by": "15:10",
    "exchange": "NSE",
    "product": "MIS",
    "paper": True,
    "blocked": [],
    "allow_short": False,
    "allow_leverage": False,
    "allow_derivatives": False,
    "tick_size": None,
    "charges": {},
}
OLD_KEYS = ("budget_usd", "max_order_usd", "min_order_usd", "max_loss_per_trade_usd", "max_daily_loss_usd")
FRESH_MINUTES = 15
SETUP_WORDS = {"orb": "opening-range breakout", "level": "close above a level", "flag": "flag",
               "bounce": "oversold bounce"}


class SizeError(Exception):
    pass


# ---------------------------------------------------------------- time (India)

def parse_now(text):
    return mkt.parse_now(text, SizeError)


def parse_utc(text):
    """"2026-12-01T04:15:00Z" -> naive UTC, or None."""
    if not text:
        return None
    try:
        dt = datetime.datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = (dt - dt.utcoffset()).replace(tzinfo=None)
    return dt


def utc_iso(now_utc=None):
    now_utc = now_utc or mkt.utc_now()
    return now_utc.replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- inputs

def read_json(path, what):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        raise SizeError("no %s at %s" % (what, path))
    except ValueError as e:
        raise SizeError("%s is not valid JSON: %s" % (path, e))


def check_config(cfg):
    old = [k for k in OLD_KEYS if k in (cfg or {})]
    if old:
        raise SizeError("the config still has dollar keys (%s): this pack works in rupees. Rename them to "
                        "%s (see trader-budget/config.example.json)"
                        % (", ".join(old), ", ".join(k.replace("_usd", "_inr") for k in old)))
    return cfg


def load_config(path):
    cfg = dict(DEFAULTS)
    if path and os.path.exists(path):
        cfg.update(check_config(read_json(path, "config")))
    return cfg


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def price_time(doc, sym):
    """When this symbol's price is from: the quote's own time, else when it was fetched, else as_of."""
    det = ((doc or {}).get("detail") or {}).get(sym) or {}
    for key in ("time", "fetched"):
        t = parse_utc(det.get(key))
        if t:
            return t
    return parse_utc((doc or {}).get("as_of"))


def fresh_price(doc, sym, now_utc, minutes=FRESH_MINUTES):
    """(price, time_utc, fresh) for sym from a prices.json doc, or (None, None, False)."""
    if not isinstance(doc, dict):
        return None, None, False
    p = _f((doc.get("prices") or {}).get(sym))
    if p is None or p <= 0:
        return None, None, False
    t = price_time(doc, sym)
    if t is None:
        return p, None, False
    age = (now_utc - t).total_seconds()
    return p, t, -60 <= age <= minutes * 60


# ---------------------------------------------------------------- money helpers (paise)

def paise(x):
    """Rupees -> whole paise, half up."""
    return int(float(x) * 100 + 0.5 + 1e-9) if float(x) >= 0 else -int(-float(x) * 100 + 0.5 + 1e-9)


def rs(p):
    """Paise -> rupees as a float."""
    return p / 100.0


def _price(x):
    return "%.2f" % float(x)


def money(x):
    return mkt.inr(x)


def _num(x):
    x = float(x)
    return str(int(x)) if x == int(x) else ("%.2f" % x)


def tick_for(plan, cfg, sym, entry):
    """The stock's tick: the plan's (trader-exit wrote it), else tick_size in the config
    (a number or {"SYMBOL": tick}), else the NSE band tick for the entry price."""
    t = _f((plan or {}).get("tick"))
    if not t:
        c = cfg.get("tick_size")
        t = _f(c.get(sym)) if isinstance(c, dict) else _f(c)
    return mkt.tick_size(entry, t if t and t > 0 else None)


def loss_with_charges(q, ref_p, stop_p, rates):
    """Paise lost if q shares bought at ref and sold at the stop, charges included."""
    if q <= 0:
        return 0, 0
    ch = mkt.charges(q * ref_p / 100.0, q * stop_p / 100.0, rates)["total"]
    return q * (ref_p - stop_p) + paise(ch), paise(ch)


def shares_for_loss(max_loss_p, ref_p, stop_p, rates):
    """The most whole shares whose loss at the stop plus charges fits max_loss_p."""
    risk = ref_p - stop_p
    if risk <= 0 or max_loss_p <= 0:
        return 0
    q = max_loss_p // risk
    while q > 0 and loss_with_charges(q, ref_p, stop_p, rates)[0] > max_loss_p:
        q -= 1
    return q


# ---------------------------------------------------------------- sizing

def size_trade(plan, cfg, budget=None, limit=None, price=None, cash=None, today=None):
    """Pure function: one plan + your rules -> the sizing (a dict). qty may be 0.

    limit  the limit price for a limit order (None = market)
    price  a FRESH latest price; a market order is sized at the higher of it and the plan's entry
    cash   the cash in trader/portfolio.json, if there is one
    today  India date (YYYY-MM-DD); a plan for another day is refused"""
    c = dict(DEFAULTS)
    c.update(check_config(cfg or {}))
    if not isinstance(plan, dict):
        raise SizeError("the plan is not a JSON object")
    sym = mkt.plain_symbol(plan.get("symbol"))
    if not sym:
        raise SizeError("the plan has no symbol (run trader-exit)")
    side = str(plan.get("side") or "buy").strip().lower()
    if side != "buy":
        raise SizeError("this pack sizes long (buy) day trades only; the plan says %r" % side)
    if today and plan.get("date") and str(plan["date"]) != today:
        raise SizeError("the plan is for %s and today is %s in India: make a new plan with trader-exit"
                        % (plan["date"], today))
    entry_plan, stop, target = _f(plan.get("entry")), _f(plan.get("stop")), _f(plan.get("target"))
    for name, v in (("entry", entry_plan), ("stop", stop), ("target", target)):
        if v is None or v <= 0:
            raise SizeError("the plan needs a positive %s (run trader-exit): an intraday order here always "
                            "carries a stop and a target" % name)
    blocked = {mkt.plain_symbol(b) for b in (c.get("blocked") or [])}
    if sym in blocked:
        raise SizeError("%s is on your blocked list" % sym)

    budget = float(budget if budget is not None else (c.get("budget") or 0))
    if budget <= 0:
        raise SizeError("no budget: pass --budget or set \"budget\" (rupees) in trader/config.json")
    buf_pct = float(c.get("cash_buffer_pct") or 0)
    if not 0 <= buf_pct < 100:
        raise SizeError("cash_buffer_pct must be between 0 and 100")
    rates = c.get("charges") or {}
    tick = tick_for(plan, c, sym, entry_plan)

    if limit is not None:
        ref_p, ref_from = paise(limit), "limit"
        if not mkt.on_tick(rs(ref_p), tick=tick):
            raise SizeError("the limit price %s is not on %s's Rs %s tick: the NSE would reject it"
                            % (_price(rs(ref_p)), sym, _price(tick)))
    elif price is not None and paise(price) > paise(entry_plan):
        ref_p, ref_from = paise(price), "price"
    else:
        ref_p, ref_from = paise(entry_plan), "plan"
    stop_p, target_p = paise(stop), paise(target)
    for name, v in (("stop", stop_p), ("target", target_p)):
        if not mkt.on_tick(rs(v), tick=tick):
            raise SizeError("the %s %s is not on %s's Rs %s tick: make the plan again with trader-exit"
                            % (name, _price(rs(v)), sym, _price(tick)))
    if stop_p >= ref_p:
        raise SizeError("the stop %s is not below the entry %s; a long trade needs its stop underneath"
                        % (_price(rs(stop_p)), _price(rs(ref_p))))
    if target_p <= ref_p:
        raise SizeError("the target %s is not above the entry %s: the move has already happened. "
                        "Skip it or make a new plan with trader-exit" % (_price(rs(target_p)), _price(rs(ref_p))))
    risk_p = ref_p - stop_p
    reward_p = target_p - ref_p

    cash_buffer = round(budget * buf_pct / 100.0, 2)
    available = budget - cash_buffer
    cash_note = "budget %s minus the %s cash buffer" % (money(budget), money(cash_buffer))
    if cash is not None and cash - cash_buffer < available - 0.005:
        available = cash - cash_buffer
        cash_note = "cash %s in trader/portfolio.json minus the %s buffer" % (money(cash), money(cash_buffer))
    available = max(round(available, 2), 0.0)

    limits = []
    max_loss = _f(c.get("max_loss_per_trade_inr"))
    if max_loss:
        limits.append({"name": "max loss", "inr": max_loss,
                       "shares": shares_for_loss(paise(max_loss), ref_p, stop_p, rates),
                       "how": "%s max loss / (%s risk a share + charges)" % (money(max_loss), _price(rs(risk_p)))})
    cap_pct = _f(c.get("max_position_pct"))
    if cap_pct:
        cap = round(budget * cap_pct / 100.0, 2)
        limits.append({"name": "position cap", "inr": cap, "shares": paise(cap) // ref_p,
                       "how": "%s%% of %s = %s / %s" % (_num(cap_pct), money(budget), money(cap), _price(rs(ref_p)))})
    max_order = _f(c.get("max_order_inr"))
    if max_order:
        limits.append({"name": "max order", "inr": max_order, "shares": paise(max_order) // ref_p,
                       "how": "%s / %s" % (money(max_order), _price(rs(ref_p)))})
    limits.append({"name": "cash", "inr": available, "shares": paise(available) // ref_p,
                   "how": "%s = %s / %s" % (cash_note, money(available), _price(rs(ref_p)))})

    qty = max(0, min(l["shares"] for l in limits))
    bound = [l["name"] for l in limits if l["shares"] == qty]
    for l in limits:
        l["binds"] = l["name"] == bound[0]
    cost_p = qty * ref_p
    loss_p, ch_stop_p = loss_with_charges(qty, ref_p, stop_p, rates)
    ch_target = mkt.charges(rs(cost_p), rs(qty * target_p), rates) if qty else {"total": 0.0}
    net_reward_p = qty * reward_p - paise(ch_target["total"])
    refusal = None
    if qty == 0:
        if bound[0] == "max loss":
            one, _ = loss_with_charges(1, ref_p, stop_p, rates)
            refusal = ("one share risks %s with charges (entry %s minus stop %s, plus about %s in charges), more "
                       "than your %s max loss per trade. No order. Skip this trade, or plan a closer stop with "
                       "trader-exit." % (money(rs(one)), _price(rs(ref_p)), _price(rs(stop_p)),
                                         money(rs(one - risk_p)), money(max_loss)))
        else:
            refusal = ("one share of %s costs %s, more than your %s limit (%s). No order."
                       % (sym, money(rs(ref_p)), bound[0], limits[[l["name"] for l in limits].index(bound[0])]["how"]))
    elif _f(c.get("min_reward_risk")) and reward_p < _f(c["min_reward_risk"]) * risk_p - 1e-9:
        refusal = ("reward:risk %.2f (target %s, entry %s, stop %s) is under your minimum %s, so trader-risk "
                   "would block it. No order. Skip it, or make a new plan with trader-exit."
                   % (reward_p / float(risk_p), _price(rs(target_p)), _price(rs(ref_p)), _price(rs(stop_p)),
                      _num(c["min_reward_risk"])))
    elif rs(cost_p) < float(c.get("min_order_inr") or 0) - 0.005:
        refusal = ("%d share%s of %s is %s, under your %s minimum order. No order."
                   % (qty, "" if qty == 1 else "s", sym, money(rs(cost_p)), money(c["min_order_inr"])))
    return {
        "symbol": sym, "exchange": c.get("exchange") or "NSE", "side": "buy", "product": c.get("product") or "MIS",
        "setup": plan.get("setup", ""), "date": plan.get("date"), "entry_time": plan.get("entry_time", ""),
        "entry_plan": rs(paise(entry_plan)), "entry": rs(ref_p), "entry_from": ref_from,
        "stop": rs(stop_p), "target": rs(target_p), "tick": float(tick),
        "risk_per_share": rs(risk_p), "reward_risk": round(reward_p / float(risk_p), 2),
        "stop_label": plan.get("stop_label", ""), "target_label": plan.get("target_label", ""),
        "budget": budget, "cash_buffer_pct": buf_pct, "cash_buffer": cash_buffer, "cash_available": available,
        "max_loss_per_trade_inr": max_loss, "limits": limits, "qty": qty, "bound_by": bound[0],
        "cost": rs(cost_p), "price_loss": rs(qty * risk_p), "charges_at_stop": rs(ch_stop_p),
        "max_loss": rs(loss_p), "charges_at_target": ch_target["total"], "net_reward": rs(net_reward_p),
        "net_reward_risk": round(net_reward_p / float(loss_p), 2) if loss_p > 0 else None,
        "charges_source": (c.get("charges") or {}).get("source") or mkt.CHARGES["source"],
        "flat_by": plan.get("flat_by") or c.get("flat_by"),
        "order_type": "limit" if limit is not None else "market", "refusal": refusal,
    }


def nse_order(s):
    """The one proposed order in the pack's NSE shape, plus why and plan (notes, never sent)."""
    if s["refusal"] or s["qty"] <= 0:
        return None
    o = {"symbol": s["symbol"], "exchange": s["exchange"], "side": "buy", "qty": int(s["qty"]),
         "product": s["product"], "type": s["order_type"], "validity": "DAY"}
    if s["order_type"] == "limit":
        o["price"] = s["entry"]
    setup = SETUP_WORDS.get(s["setup"], s["setup"] or "day trade")
    bound = {"max loss": "%s max loss per trade" % money(s["max_loss_per_trade_inr"] or 0),
             "position cap": "position cap", "max order": "max order", "cash": "cash after the buffer"}[s["bound_by"]]
    why = ("%s on %s: %d shares, bound by your %s (%d x %s = %s at the stop, plus %s charges = %s)"
           % (setup, s["symbol"], s["qty"], bound, s["qty"], _price(s["risk_per_share"]), money(s["price_loss"]),
              money(s["charges_at_stop"]), money(s["max_loss"])))
    o.update({
        "stop_loss": s["stop"], "target": s["target"], "why": why,
        "plan": {"entry": s["entry"], "stop": s["stop"], "target": s["target"], "tick": s["tick"],
                 "risk_per_share": s["risk_per_share"], "max_loss": s["max_loss"],
                 "charges_at_stop": s["charges_at_stop"], "setup": s["setup"], "date": s["date"],
                 "entry_time": s["entry_time"], "flat_by": s["flat_by"]},
    })
    return o


def plan_report(s, order, notes=()):
    lines = []
    setup = SETUP_WORDS.get(s["setup"], s["setup"] or "setup")
    lines.append("%s buy (%s %s), %s, entry %s%s" % (s["symbol"], s["exchange"], s["product"], setup,
                                                    _price(s["entry_plan"]),
                                                    (" at " + s["entry_time"]) if s["entry_time"] else ""))
    lines.append("Stop %s%s. Target %s%s." % (_price(s["stop"]), (": " + s["stop_label"]) if s["stop_label"] else "",
                                             _price(s["target"]),
                                             (": " + s["target_label"]) if s["target_label"] else ""))
    for n in notes:
        lines.append(n)
    src = {"plan": "the plan's entry", "price": "the latest price, above the plan's entry",
           "limit": "your limit price"}[s["entry_from"]]
    lines.append("Sized at %s (%s). Risk %s a share (entry %s minus stop %s). Reward:risk %.2f."
                 % (_price(s["entry"]), src, _price(s["risk_per_share"]), _price(s["entry"]), _price(s["stop"]),
                    s["reward_risk"]))
    lines.append("")
    lines.append("Limits (whole shares; the smallest one wins):")
    for l in s["limits"]:
        lines.append("  %-13s %-64s %5d shares%s" % (l["name"], l["how"], l["shares"],
                                                      "  <- binds" if l["binds"] else ""))
    lines.append("")
    if order is None:
        lines.append("No order: " + s["refusal"])
        lines.append("Education and tooling, not financial advice.")
        return "\n".join(lines)
    lines.append("Size: %d shares of %s = %s at %s." % (s["qty"], s["symbol"], money(s["cost"]), _price(s["entry"])))
    lines.append("Max loss at the stop: %d x %s = %s, plus %s in charges = %s."
                 % (s["qty"], _price(s["risk_per_share"]), money(s["price_loss"]), money(s["charges_at_stop"]),
                    money(s["max_loss"])))
    lines.append("At the target: %s after %s in charges (reward:risk after charges %.2f)."
                 % (money(s["net_reward"]), money(s["charges_at_target"]), s["net_reward_risk"] or 0))
    lines.append("Charges: brokerage, STT, exchange, SEBI, stamp duty and GST (%s)." % s["charges_source"])
    lines.append("A stop is an order, not a promise: in a fast market, or at a circuit, it can fill below %s or "
                 "not at all." % _price(s["stop"]))
    lines.append("")
    lines.append("Proposed order (nothing has been placed):")
    how = "limit %s" % _price(order["price"]) if order["type"] == "limit" else "market"
    lines.append("  BUY %d %s on %s, %s, %s, day; stop-loss %s, target %s"
                 % (order["qty"], order["symbol"], order["exchange"], order["product"], how,
                    _price(order["stop_loss"]), _price(order["target"])))
    if s["flat_by"]:
        lines.append("Flat by %s IST: anything still open then gets closed (trader-alerts rings, "
                     "trader-broker flatten), before the broker's own intraday square-off." % s["flat_by"])
    lines.append("")
    lines.append("Next: trader-risk checks it, then trader-broker asks you yes or no.")
    lines.append("Education and tooling, not financial advice.")
    return "\n".join(lines)


# ---------------------------------------------------------------- orders file

def write_orders(path, orders, cfg, source="", now_utc=None):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    doc = {
        "created_by": "trader-budget",
        "created_at": utc_iso(now_utc),
        "status": "proposed",
        "paper": bool(cfg.get("paper", True)),
        "exchange": cfg.get("exchange") or "NSE",
        "currency": "INR",
        "note": ("Proposals only. Nothing is placed until trader-risk passes each order "
                 "and you say yes to it in the chat."),
        "source": source,
        "orders": orders,
    }
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


# ---------------------------------------------------------------- main

def run_plan(a, cfg):
    now = parse_now(a.now)
    today = mkt.to_ist(now).date().isoformat()
    plan = read_json(a.plan, "plan (run trader-exit first)")
    limit = None
    if a.limit is not None:
        if a.limit == "plan":
            limit = _f((plan or {}).get("entry"))
        else:
            limit = _f(a.limit)
            if limit is None or limit <= 0:
                raise SizeError("--limit wants a price, like --limit 1412.80")
    sym = mkt.plain_symbol((plan or {}).get("symbol"))
    notes, price = [], None
    ppath = a.prices or ("trader/prices.json" if os.path.exists("trader/prices.json") else None)
    if ppath and limit is None and sym:
        pdoc = read_json(ppath, "prices")
        p, t, fresh = fresh_price(pdoc, sym, now)
        if p is not None and fresh:
            price = p
            if paise(p) > paise(_f(plan.get("entry")) or 0):
                notes.append("%s last %s (as of %s IST) is above the plan's entry %s, so the risk is bigger: "
                             "sized at %s." % (sym, _price(p), mkt.to_ist(t).strftime("%H:%M"),
                                               _price(plan.get("entry")), _price(p)))
        elif p is not None:
            notes.append("%s in %s is %s: not used (older than %d minutes). Sized at the plan's entry."
                         % (sym, ppath, ("from " + mkt.to_ist(t).strftime("%Y-%m-%d %H:%M") + " IST")
                            if t else "undated", FRESH_MINUTES))
    cash = None
    if a.portfolio and os.path.exists(a.portfolio):
        pf = read_json(a.portfolio, "portfolio")
        cash = _f(pf.get("cash")) if isinstance(pf, dict) else None
    s = size_trade(plan, cfg, a.budget, limit, price, cash, today)
    order = nse_order(s)
    if order and a.write:
        src = "trader/plan.json (%s %s %s)" % (s["symbol"], s["setup"] or "plan", s["date"] or today)
        write_orders(a.write, [order], cfg, src, now)
    if a.json:
        print(json.dumps({"sizing": s, "orders": [order] if order else [], "notes": notes}, indent=2))
    else:
        print(plan_report(s, order, notes))
        if order and a.write:
            print("Wrote 1 proposed order to %s" % a.write)
    return 0 if order else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="Size an NSE day trade to your budget and max loss (trader-budget).")
    ap.add_argument("--plan", default="trader/plan.json", help="the trade plan (default trader/plan.json)")
    ap.add_argument("--config", default="trader/config.json", help="rules (default trader/config.json)")
    ap.add_argument("--budget", type=float, help="override the budget in the config (rupees)")
    ap.add_argument("--limit", nargs="?", const="plan", metavar="PRICE",
                    help="a limit order instead of market, at the plan's entry or at PRICE")
    ap.add_argument("--prices", help="prices JSON (default trader/prices.json if it exists)")
    ap.add_argument("--portfolio", default="trader/portfolio.json",
                    help="your account; its cash caps the size if it exists")
    ap.add_argument("--now", help="pretend it is this India time, e.g. \"2026-12-01 09:46\"")
    ap.add_argument("--write", nargs="?", const="trader/orders.json", metavar="PATH",
                    help="write the proposed order (default trader/orders.json)")
    ap.add_argument("--json", action="store_true", help="print JSON instead of the report")
    a = ap.parse_args(argv)
    try:
        return run_plan(a, load_config(a.config))
    except SizeError as e:
        print("size.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
