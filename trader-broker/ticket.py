#!/usr/bin/env python3
"""The paper broker for trader-broker (NSE, intraday). Standard library only, no network.

This pack trades on PAPER only: a local account in trader/portfolio.json, filled
at the latest delayed price, with every NSE charge taken out. There is no live
order path. Its work is built around the one moment that matters, your yes:

  show      renders each proposed order as a plain ticket. An order is READY
            only if trader-risk passed THIS exact order today (matched by
            fingerprint) and nobody has decided on it yet.
  approve   records your explicit yes for ONE order, word for word, and fills it
            on paper straight away. It refuses "yes to all", "sure", "ok", a yes
            that names a different stock or amount, any order that is not READY,
            a closed market, and a price older than paper_price_max_age_min.
  decline   records a no.
  exits     checks every open position against the latest price: at or below its
            stop_loss it sells at that price, at or above its target it sells at
            the target, and at flat_by (15:10) it squares the position off. Your
            yes on the entry covered these exits, the way a bracket order would.
  flatten   writes a sell order that closes a symbol now. It goes through
            trader-risk and your yes like any order.
  account   the paper account: cash, open positions, today's closed trades.
  log       today's decisions and fills.

    python3 ticket.py show
    python3 ticket.py approve --index 1 --reply "yes"
    python3 ticket.py approve --index 1 --reply "yes" --price 1413.10   # the price you see now
    python3 ticket.py exits                    # after alerts.py quote --holdings --write
    python3 ticket.py flatten --symbol RELIANCE
    python3 ticket.py account
    python3 ticket.py log

How a paper fill works:
  market   the latest price (trader/prices.json, or --price), moved
           paper_slippage_ticks ticks against you (default 1), on the stock's tick
  limit    fills at the limit if the latest price is at or better than it, else it
           is cancelled (paper limit orders do not rest)
  stop     a sell at the latest price, which is at or below the stop: a gap fills worse
  target   a sell at the target
  charges  brokerage, STT, exchange, SEBI, stamp duty and GST on each side, from
           "charges" in trader/config.json (market_in.py has the defaults)

Prices are delayed and checked only when you run a command: a price can pass a
stop and come back between two checks. Paper fills are kinder than real ones.

Everything is written to trader/state/broker.json (append only) and
trader/portfolio.json. Dates are India dates; --now "2026-12-01 09:46" pins the clock.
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

ORDER_FIELDS = ("symbol", "exchange", "side", "qty", "product", "type", "price", "trigger_price", "validity",
                "stop_loss", "target")
DEFAULTS = {"paper": True, "budget": None, "flat_by": "15:10", "paper_slippage_ticks": 1,
            "paper_price_max_age_min": 5, "charges": {}, "tick_size": None}
YES_WORDS = ("yes", "y")
BATCH_WORDS = {"all", "every", "everything", "rest", "remaining", "them", "both", "batch", "each"}
DOUBT_WORDS = {"no", "not", "dont", "don't", "wait", "cancel", "stop", "but", "maybe", "later",
               "hold", "unless", "if"}
HHMM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


class TicketError(Exception):
    pass


# ---------------------------------------------------------------- time and files

def parse_now(text):
    return mkt.parse_now(text, TicketError)


def ist_iso(now_utc):
    """naive UTC -> "2026-12-01T09:46:00+05:30"."""
    return mkt.to_ist(now_utc).replace(microsecond=0).isoformat() + "+05:30"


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


def read_json(path, what, required=True):
    if not path or not os.path.exists(path):
        if required:
            raise TicketError("no %s at %s" % (what, path))
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except ValueError as e:
        raise TicketError("%s is not valid JSON: %s" % (path, e))


def write_json(path, data):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def load_config(path):
    cfg = dict(DEFAULTS)
    cfg.update(read_json(path, "config", required=False) or {})
    if cfg.get("paper") is not True or str(cfg.get("broker", "paper")).lower() not in ("paper", ""):
        raise TicketError("this pack trades on paper only (\"paper\": true, \"broker\": \"paper\"): there is no "
                          "live order path. Fix trader/config.json")
    return cfg


def rec_day(rec):
    return str(rec.get("date") or str(rec.get("at", ""))[:10])


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _p(v):
    return "%.2f" % float(v)


def money(v):
    return mkt.inr(v)


def _n(v):
    f = float(v)
    return str(int(f)) if f == int(f) else ("%.2f" % f)


# ---------------------------------------------------------------- the order

def fingerprint(order):
    """Same function as trader-risk/check.py: identifies the exact order."""
    core = {k: order[k] for k in ORDER_FIELDS if k in order and order[k] is not None}
    blob = json.dumps(core, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def max_loss(order):
    """(rupees lost at the stop with charges, stop) as trader-budget sized it, or (None, stop)."""
    plan = order.get("plan") or {}
    stop = _f(order.get("stop_loss")) or _f(plan.get("stop"))
    if _f(plan.get("max_loss")) is not None:
        return round(_f(plan["max_loss"]), 2), stop
    q, entry = _f(order.get("qty")), _f(order.get("price")) or _f(plan.get("entry"))
    if not (stop and q and entry):
        return None, stop
    ch = mkt.charges(q * entry, q * stop)["total"]
    return round(q * abs(entry - stop) + ch, 2), stop


def plain_parts(order):
    side = str(order.get("side", "")).upper()
    sym = mkt.plain_symbol(order.get("symbol", "?"))
    typ = str(order.get("type", "market")).lower()
    how = "limit %s" % _p(order["price"]) if typ == "limit" and _f(order.get("price")) else typ
    parts = ["%s %s %s on %s, %s %s, %s, %s" % (side, _n(order.get("qty", 0)), sym, order.get("exchange", "NSE"),
                                                order.get("product", "MIS"),
                                                "intraday" if order.get("product", "MIS") == "MIS" else "delivery",
                                                how, "good for today" if order.get("validity", "DAY") == "DAY"
                                                else "immediate or cancel")]
    if _f(order.get("stop_loss")):
        parts.append("stop-loss %s" % _p(order["stop_loss"]))
    if _f(order.get("target")):
        parts.append("target %s" % _p(order["target"]))
    loss, stop = max_loss(order)
    if loss is not None and str(order.get("side")).lower() == "buy":
        parts.append("max loss about %s with charges if the stop fills at %s (it can fill worse in a fast "
                     "market, or not at all at a circuit)" % (money(loss), _p(stop)))
    return parts


def plain(order):
    return " / ".join(plain_parts(order))


def amount_numbers(order):
    nums = [v for v in (_f(order.get(k)) for k in ("qty", "price", "trigger_price", "stop_loss", "target"))
            if v is not None]
    loss, _ = max_loss(order)
    if loss is not None:
        nums.append(loss)
    return nums


def parse_yes(reply, order, batch_symbols=()):
    """Is this reply an explicit yes for THIS one order? Returns (ok, why)."""
    raw = (reply or "").strip()
    if not raw:
        return False, "the reply is empty"
    if "?" in raw:
        return False, "the reply is a question, not a yes"
    words = re.findall(r"[a-z']+", raw.lower())
    if not words or words[0] not in YES_WORDS:
        return False, "only a reply that starts with \"yes\" counts (not ok, sure, go, do it)"
    if BATCH_WORDS & set(words):
        return False, "a yes covers one order at a time, not a batch"
    if DOUBT_WORDS & set(words[1:]):
        return False, "the reply has a condition or a doubt in it; ask again"
    sym = mkt.plain_symbol(order.get("symbol", ""))
    tokens = set(re.findall(r"[A-Z][A-Z0-9&\-]{0,19}", raw.upper()))
    others = {mkt.plain_symbol(s) for s in batch_symbols} - {sym}
    named = tokens & others
    if named:
        return False, "the reply names %s, but this order is for %s" % (", ".join(sorted(named)), sym)
    nums = [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", raw)]
    if nums:
        want = amount_numbers(order)
        if not any(abs(n - w) < 0.005 for n in nums for w in want):
            return False, "the reply says %s, but this order is %s" % (", ".join(_n(n) for n in nums), plain(order))
    return True, "explicit yes for %s" % plain(order)


# ---------------------------------------------------------------- state and readiness

def load_state(path):
    return read_json(path, "broker state", required=False) or {"orders": []}


def latest(state, fp, today):
    found = None
    for rec in state.get("orders", []):
        if rec.get("fingerprint") == fp and rec_day(rec) == today:
            found = rec
    return found


def risk_verdict(risk, fp, today):
    if not risk:
        return None, "trader-risk has not checked these orders (run check.py)"
    if risk.get("date") != today:
        return None, "the risk check is from %s, not today; run check.py again" % risk.get("date")
    for r in risk.get("results", []):
        if r.get("fingerprint") == fp:
            return r, None
    return None, "this exact order was not in the last risk check (it changed or is new); run check.py again"


def status_of(order, risk, state, today):
    """(ready, label, risk_result)"""
    fp = fingerprint(order)
    rv, why = risk_verdict(risk, fp, today)
    if rv is None:
        return False, "NOT READY: " + why, None
    if rv.get("verdict") != "PASS":
        return False, "BLOCKED by trader-risk: " + "; ".join(rv.get("reasons", [])), rv
    rec = latest(state, fp, today)
    if rec:
        return False, "DONE: %s at %s" % (rec.get("status"), rec.get("at")), rv
    return True, "READY: trader-risk PASS, waiting for your yes", rv


# ---------------------------------------------------------------- prices and the paper account

def latest_price(prices_doc, sym, now_utc, max_age_min):
    """(price, age in minutes) from trader/prices.json, or (None, why)."""
    if not isinstance(prices_doc, dict):
        return None, ("no trader/prices.json (trader-alerts: alerts.py quote %s --write, or feed.py quote from "
                      "the Groww connector)" % sym)
    p = _f((prices_doc.get("prices") or {}).get(sym))
    if not p or p <= 0:
        return None, ("no %s price in trader/prices.json (alerts.py quote %s --write, or feed.py quote from the "
                      "Groww connector)" % (sym, sym))
    det = (prices_doc.get("detail") or {}).get(sym) or {}
    t = parse_utc(det.get("time")) or parse_utc(det.get("fetched")) or parse_utc(prices_doc.get("as_of"))
    if t is None:
        return None, "the %s price has no time on it" % sym
    age = (now_utc - t).total_seconds() / 60.0
    if age > max_age_min or age < -1:
        return None, ("the %s price is %d minutes old (paper fills want one under %s minutes): run alerts.py "
                      "quote %s --write, or pass --price" % (sym, round(age), _n(max_age_min), sym))
    return p, round(max(age, 0), 1)


def tick_for(cfg, sym, price, plan=None):
    t = _f((plan or {}).get("tick"))
    if not t:
        c = cfg.get("tick_size")
        t = _f(c.get(sym)) if isinstance(c, dict) else _f(c)
    return mkt.tick_size(price, t if t and t > 0 else None)


def slipped(price, side, cfg, sym, plan=None):
    """The latest price moved paper_slippage_ticks ticks against you, on the tick."""
    tick = tick_for(cfg, sym, price, plan)
    n = int(cfg.get("paper_slippage_ticks") or 0)
    if side == "buy":
        return float(mkt.round_tick(mkt._d(price) + tick * n, "up", tick=tick))
    return float(mkt.round_tick(mkt._d(price) - tick * n, "down", tick=tick))


def load_account(path, cfg):
    pf = read_json(path, "portfolio", required=False)
    if pf is None:
        budget = _f(cfg.get("budget"))
        if not budget:
            raise TicketError("no %s yet and no budget in the config to start the paper account from" % path)
        pf = {"currency": "INR", "paper": True, "cash": budget, "positions": [], "closed": []}
    pf.setdefault("positions", [])
    pf.setdefault("closed", [])
    return pf


def side_charges(cfg, side, value):
    """Charges for one side of a trade (one executed order)."""
    return mkt.charges(value, 0, cfg.get("charges")) if side == "buy" else mkt.charges(0, value, cfg.get("charges"))


def market_open(now_utc):
    local = mkt.to_ist(now_utc)
    s = mkt.session(local.date())
    if not s:
        return False, "the NSE is closed today (%s)" % mkt.trading_day(local.date())[1]
    if not (s[0] <= local.time() < s[1]):
        return False, "the NSE is not in its normal market (%s to %s IST); it is %s" % (
            s[0].strftime("%H:%M"), s[1].strftime("%H:%M"), local.strftime("%H:%M"))
    return True, ""


def buy_fill(pf, cfg, order, price, now_utc, today):
    sym = mkt.plain_symbol(order["symbol"])
    q = int(_f(order["qty"]))
    value = round(q * price, 2)
    ch = side_charges(cfg, "buy", value)
    if pf["cash"] + 0.005 < value + ch["total"]:
        raise TicketError("the paper account has %s cash, short of %s for %d %s plus %s charges"
                          % (money(pf["cash"]), money(value), q, sym, money(ch["total"])))
    pf["cash"] = round(pf["cash"] - value - ch["total"], 2)
    pos = {"symbol": sym, "shares": q, "avg_price": price, "cost": value, "product": order.get("product", "MIS"),
           "stop_loss": _f(order.get("stop_loss")), "target": _f(order.get("target")),
           "tick": (order.get("plan") or {}).get("tick"), "opened": ist_iso(now_utc), "date": today,
           "buy_charges": ch["total"], "flat_by": (order.get("plan") or {}).get("flat_by") or cfg.get("flat_by")}
    for p in pf["positions"]:
        if p["symbol"] == sym:
            total = p["shares"] + q
            p["avg_price"] = round((p["avg_price"] * p["shares"] + value) / total, 4)
            p["cost"] = round(p["cost"] + value, 2)
            p["shares"] = total
            p["buy_charges"] = round(p.get("buy_charges", 0) + ch["total"], 2)
            for k in ("stop_loss", "target", "flat_by", "tick"):
                if pos[k]:
                    p[k] = pos[k]
            return p, ch
    pf["positions"].append(pos)
    return pos, ch


def sell_fill(pf, cfg, sym, q, price, now_utc, today, reason):
    pos = next((p for p in pf["positions"] if p["symbol"] == sym), None)
    if pos is None or pos["shares"] < q:
        raise TicketError("the paper account holds %s %s, not %d" % (pos["shares"] if pos else 0, sym, q))
    value = round(q * price, 2)
    ch = side_charges(cfg, "sell", value)
    share = q / float(pos["shares"])
    cost = round(pos["cost"] * share, 2)
    buy_ch = round(pos.get("buy_charges", 0) * share, 2)
    pf["cash"] = round(pf["cash"] + value - ch["total"], 2)
    net = round(value - cost - ch["total"] - buy_ch, 2)
    closed = {"date": today, "symbol": sym, "shares": q, "buy": round(cost / q, 2), "sell": price,
              "charges": round(ch["total"] + buy_ch, 2), "net": net, "reason": reason, "at": ist_iso(now_utc),
              "opened": pos.get("opened")}
    pf["closed"].append(closed)
    pos["shares"] -= q
    pos["cost"] = round(pos["cost"] - cost, 2)
    pos["buy_charges"] = round(pos.get("buy_charges", 0) - buy_ch, 2)
    if pos["shares"] <= 0:
        pf["positions"].remove(pos)
    return closed, ch


def log(state, rec):
    state.setdefault("orders", []).append(rec)


# ---------------------------------------------------------------- commands

def _clock(a):
    now = parse_now(getattr(a, "now", None))
    today = getattr(a, "today", None) or mkt.to_ist(now).date().isoformat()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", today):
        raise TicketError("--today wants a date like 2026-12-01")
    return now, today


def _load(a):
    doc = read_json(a.orders, "orders file (run trader-budget, or ticket.py flatten, first)")
    orders = doc.get("orders", doc) if isinstance(doc, dict) else doc
    if not isinstance(orders, list) or not orders:
        raise TicketError("no orders in %s" % a.orders)
    cfg = load_config(a.config)
    risk = read_json(a.risk, "risk check", required=False)
    state = load_state(a.state)
    now, today = _clock(a)
    return orders, cfg, risk, state, today, now


def _pick(orders, index):
    if index is None:
        raise TicketError("say which order: --index N")
    if not 1 <= index <= len(orders):
        raise TicketError("there is no order %d (there are %d)" % (index, len(orders)))
    return orders[index - 1]


def render(order, idx, total, risk, state, today):
    ready, label, rv = status_of(order, risk, state, today)
    lines = ["ORDER %d of %d, PAPER account (local, trader/portfolio.json)" % (idx, total)]
    for part in plain_parts(order):
        lines.append("  " + part)
    if order.get("why"):
        lines.append("  why: " + order["why"])
    lines.append("  " + label)
    for w in (rv or {}).get("warnings", []):
        lines.append("  note: " + w)
    if ready:
        lines.append("  Reply \"yes\" to fill this one order on paper at the latest price, or \"no\" to skip it.")
    return "\n".join(lines), ready


def cmd_show(a):
    orders, cfg, risk, state, today, now = _load(a)
    picks = [(a.index, _pick(orders, a.index))] if a.index else list(enumerate(orders, 1))
    if a.json:
        out = []
        for i, o in picks:
            ready, label, rv = status_of(o, risk, state, today)
            loss, stop = max_loss(o)
            out.append({"index": i, "ready": ready, "status": label, "plain": plain(o), "fingerprint": fingerprint(o),
                        "paper": True, "order": {k: o[k] for k in ORDER_FIELDS if k in o}, "why": o.get("why", ""),
                        "max_loss": loss, "stop": stop})
        print(json.dumps(out[0] if a.index else out, indent=2))
        return 0 if any(t["ready"] for t in out) else 1
    blocks, any_ready = [], False
    for i, o in picks:
        text, ready = render(o, i, len(orders), risk, state, today)
        blocks.append(text)
        any_ready = any_ready or ready
    print("\n\n".join(blocks))
    print("\nOne order at a time: a yes covers one ticket, never the batch. Paper only. Education and tooling, "
          "not financial advice.")
    return 0 if any_ready else 1


def cmd_approve(a):
    orders, cfg, risk, state, today, now = _load(a)
    order = _pick(orders, a.index)
    ready, label, rv = status_of(order, risk, state, today)
    if not ready:
        raise TicketError("order %d is not ready: %s" % (a.index, label))
    ok, why = parse_yes(a.reply, order, [o.get("symbol", "") for o in orders])
    if not ok:
        print("Not recorded: %s. Ask the user again with the ticket for order %d." % (why, a.index))
        return 1
    is_open, why = market_open(now)
    if not is_open:
        raise TicketError("not filled: %s. Nothing was recorded; ask again when the market is open" % why)
    sym = mkt.plain_symbol(order["symbol"])
    side = str(order.get("side")).lower()
    if a.price is not None:
        last, age = _f(a.price), "given"
        if not last or last <= 0:
            raise TicketError("--price wants the price you see now, like --price 1413.10")
    else:
        last, age = latest_price(read_json(a.prices, "prices", required=False), sym, now,
                                 float(cfg.get("paper_price_max_age_min") or 5))
        if last is None:
            raise TicketError("not filled: %s. Nothing was recorded" % age)
    pf = load_account(a.portfolio, cfg)
    typ = str(order.get("type", "market")).lower()
    plan = order.get("plan") or {}
    fp = fingerprint(order)
    loss, stop = max_loss(order)
    if rv and rv.get("max_loss") is not None:
        loss = rv["max_loss"]
    base = {"at": ist_iso(now), "date": today, "index": a.index, "fingerprint": fp, "symbol": sym, "side": side,
            "qty": order.get("qty"), "kind": (rv or {}).get("kind") or ("entry" if side == "buy" else "exit"),
            "max_loss": loss, "stop": stop, "plain": plain(order), "reply": a.reply, "paper": True}
    if typ == "limit":
        lim = _f(order.get("price"))
        marketable = last <= lim + 0.005 if side == "buy" else last >= lim - 0.005
        if not marketable:
            log(state, dict(base, status="cancelled",
                            note="limit %s not reached (last %s): paper limit orders do not rest" % (_p(lim), _p(last))))
            write_json(a.state, state)
            print("Recorded your yes, but the limit %s was not reached (last %s): cancelled, nothing filled. "
                  "Paper limit orders do not rest." % (_p(lim), _p(last)))
            return 1
        fill = lim
    elif typ == "market":
        fill = slipped(last, side, cfg, sym, plan)
    else:
        raise TicketError("the paper broker fills market and limit orders only, not %s" % typ.upper())
    q = int(_f(order["qty"]))
    if side == "buy":
        pos, ch = buy_fill(pf, cfg, order, fill, now, today)
        result = ("Filled on paper: BUY %d %s at %s (last %s%s). Charges %s. Cash now %s."
                  % (q, sym, _p(fill), _p(last), ", %s min old" % age if age != "given" else ", as given",
                     money(ch["total"]), money(pf["cash"])))
        if pos.get("stop_loss") or pos.get("target"):
            result += ("\nWatching: stop-loss %s, target %s, flat by %s IST. Run ticket.py exits after each price "
                       "check (alerts.py quote --holdings --write)."
                       % (_p(pos["stop_loss"]) if pos.get("stop_loss") else "none",
                          _p(pos["target"]) if pos.get("target") else "none", pos.get("flat_by")))
        extra = {"charges": ch["total"]}
    else:
        closed, ch = sell_fill(pf, cfg, sym, q, fill, now, today, "your sell")
        result = ("Filled on paper: SELL %d %s at %s (last %s). Charges %s. Net on the trade %s. Cash now %s."
                  % (q, sym, _p(fill), _p(last), money(closed["charges"]), money(closed["net"]), money(pf["cash"])))
        extra = {"charges": ch["total"], "net": closed["net"]}
    log(state, dict(base, status="approved"))
    log(state, dict(base, status="placed", fill_price=fill, last_price=last, **extra))
    log(state, {"at": ist_iso(now), "date": today, "status": "filled", "symbol": sym, "side": side, "qty": q,
                "price": fill, "kind": base["kind"], "plain": "%s %d %s at %s" % (side.upper(), q, sym, _p(fill))})
    write_json(a.state, state)
    write_json(a.portfolio, pf)
    print("Recorded your yes for order %d: %s." % (a.index, plain(order)))
    print(result)
    print("Paper only: no real order was sent anywhere.")
    return 0


def cmd_decline(a):
    orders, cfg, risk, state, today, now = _load(a)
    order = _pick(orders, a.index)
    log(state, {"at": ist_iso(now), "date": today, "index": a.index, "fingerprint": fingerprint(order),
                "symbol": mkt.plain_symbol(order.get("symbol", "")), "side": order.get("side"),
                "plain": plain(order), "status": "declined", "reply": a.reply or "no"})
    write_json(a.state, state)
    print("Recorded: you said no to order %d (%s). Nothing was filled." % (a.index, plain(order)))
    return 0


def _hhmm(text, default):
    m = HHMM.match(str(text or default))
    return datetime.time(int(m.group(1)), int(m.group(2))) if m else datetime.time(15, 10)


def check_exits(pf, cfg, prices_doc, now_utc, today, overrides=None):
    """Pure-ish: close what hit its stop, its target or its flat-by time. Returns (closed, notes)."""
    local = mkt.to_ist(now_utc)
    max_age = float(cfg.get("paper_price_max_age_min") or 5)
    closed, notes = [], []
    is_open, why = market_open(now_utc)
    for pos in list(pf["positions"]):
        sym = pos["symbol"]
        if pos.get("product", "MIS") != "MIS":
            continue
        if sym in (overrides or {}):
            last, age = overrides[sym], "given"
        else:
            last, age = latest_price(prices_doc, sym, now_utc, max_age)
        if last is None:
            notes.append("%s: %s" % (sym, age))
            continue
        stop, target = pos.get("stop_loss"), pos.get("target")
        flat = _hhmm(pos.get("flat_by"), cfg.get("flat_by"))
        stale_day = pos.get("date") and pos["date"] < today
        if not is_open and not stale_day:
            if local.time() >= mkt.CLOSE:
                reason, fill = "square-off after the close (it was still open at the last check)", \
                    slipped(last, "sell", cfg, sym, pos)
            else:
                notes.append("%s: %s" % (sym, why))
                continue
        elif stop and last <= stop + 0.005:
            reason, fill = "stop-loss %s" % _p(stop), slipped(last, "sell", cfg, sym, pos)
        elif target and last >= target - 0.005:
            reason, fill = "target %s" % _p(target), target
        elif stale_day or local.time() >= flat:
            reason = ("square-off: opened on %s and still open" % pos["date"]) if stale_day else \
                "flat by %s IST" % flat.strftime("%H:%M")
            fill = slipped(last, "sell", cfg, sym, pos)
        else:
            notes.append("%s: last %s, between the stop %s and the target %s; flat by %s IST"
                         % (sym, _p(last), _p(stop) if stop else "none", _p(target) if target else "none",
                            flat.strftime("%H:%M")))
            continue
        c, ch = sell_fill(pf, cfg, sym, pos["shares"], fill, now_utc, today, reason)
        c["last_price"] = last
        closed.append(c)
    return closed, notes


def cmd_exits(a):
    cfg = load_config(a.config)
    now, today = _clock(a)
    pf = load_account(a.portfolio, cfg)
    if not pf["positions"]:
        print("No open paper positions.")
        return 1
    overrides = {}
    for kv in a.price or []:
        if "=" not in kv or not _f(kv.split("=", 1)[1]):
            raise TicketError("--price wants SYMBOL=PRICE, like --price RELIANCE=1416.70")
        k, v = kv.split("=", 1)
        overrides[mkt.plain_symbol(k)] = float(v)
    closed, notes = check_exits(pf, cfg, read_json(a.prices, "prices", required=False), now, today, overrides)
    state = load_state(a.state)
    for c in closed:
        log(state, {"at": c["at"], "date": today, "status": "filled", "symbol": c["symbol"], "side": "sell",
                    "qty": c["shares"], "price": c["sell"], "kind": "exit", "reason": c["reason"], "net": c["net"],
                    "plain": "SELL %d %s at %s (%s)" % (c["shares"], c["symbol"], _p(c["sell"]), c["reason"])})
        print("CLOSED %s: SELL %d at %s (%s; last %s). Charges %s for the round trip. Net %s."
              % (c["symbol"], c["shares"], _p(c["sell"]), c["reason"], _p(c["last_price"]), money(c["charges"]),
                 money(c["net"])))
    for n in notes:
        print("open   " + n)
    if closed:
        write_json(a.state, state)
        write_json(a.portfolio, pf)
        print("Cash now %s. Paper only: nothing was sent anywhere." % money(pf["cash"]))
    print("Prices are delayed and checked only when this runs: a price can pass a level and come back between "
          "two checks.")
    return 0 if closed else 1


def cmd_flatten(a):
    cfg = load_config(a.config)
    sym = mkt.plain_symbol(a.symbol)
    now, today = _clock(a)
    pf = load_account(a.portfolio, cfg)
    pos = next((p for p in pf["positions"] if p["symbol"] == sym), None)
    if pos is None:
        raise TicketError("nothing to flatten: the paper account holds no %s" % sym)
    order = {"symbol": sym, "exchange": "NSE", "side": "sell", "qty": int(pos["shares"]),
             "product": pos.get("product", "MIS"), "type": "market", "validity": "DAY",
             "why": "closes the %s paper position now (%d shares, bought at %s)" % (sym, pos["shares"],
                                                                                   _p(pos["avg_price"]))}
    old = read_json(a.orders, "orders", required=False)
    replaced = len(old.get("orders", [])) if isinstance(old, dict) else 0
    write_json(a.orders, {"created_by": "trader-broker", "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                          "status": "proposed", "paper": True, "exchange": "NSE", "currency": "INR",
                          "note": "Flatten ticket. Nothing is filled until trader-risk passes it and you say yes.",
                          "source": "ticket.py flatten %s on %s" % (sym, today), "orders": [order]})
    print("Flatten %s: %s." % (sym, plain(order)))
    print("Wrote it to %s%s." % (a.orders, (" (it replaced %d earlier proposal%s)"
                                             % (replaced, "" if replaced == 1 else "s")) if replaced else ""))
    print("Next: trader-risk (check.py; a sell that only closes what you hold is never blocked by a day limit), "
          "then ticket.py show and the user's yes for this one order.")
    return 0


def cmd_account(a):
    cfg = load_config(a.config)
    now, today = _clock(a)
    pf = load_account(a.portfolio, cfg)
    pdoc = read_json(a.prices, "prices", required=False) or {}
    print("PAPER account (%s), %s IST" % (a.portfolio, mkt.to_ist(now).strftime("%Y-%m-%d %H:%M")))
    print("  cash        %s" % money(pf["cash"]))
    for p in pf["positions"]:
        last = _f((pdoc.get("prices") or {}).get(p["symbol"]))
        print("  open        %d %s at %s (%s), stop %s, target %s, flat by %s%s"
              % (p["shares"], p["symbol"], _p(p["avg_price"]), p.get("product", "MIS"),
                 _p(p["stop_loss"]) if p.get("stop_loss") else "none",
                 _p(p["target"]) if p.get("target") else "none", p.get("flat_by"),
                 (", last %s" % _p(last)) if last else ""))
    todays = [c for c in pf["closed"] if c["date"] == today]
    for c in todays:
        print("  closed      %d %s: bought %s, sold %s (%s), charges %s, net %s"
              % (c["shares"], c["symbol"], _p(c["buy"]), _p(c["sell"]), c["reason"], money(c["charges"]),
                 money(c["net"])))
    if todays:
        print("  today       %d closed trade%s, net %s after %s in charges"
              % (len(todays), "" if len(todays) == 1 else "s", money(sum(c["net"] for c in todays)),
                 money(sum(c["charges"] for c in todays))))
    print("Paper only. Education and tooling, not financial advice.")
    return 0


def cmd_log(a):
    state = load_state(a.state)
    now, today = _clock(a)
    rows = [r for r in state.get("orders", []) if a.all or rec_day(r) == today]
    if not rows:
        print("No decisions recorded%s." % ("" if a.all else " today"))
        return 1
    for r in rows:
        reply = (' reply "%s"' % r["reply"]) if r.get("reply") and r["status"] in ("approved", "declined") else ""
        loss = (" max loss %s" % money(r["max_loss"])) if r.get("max_loss") is not None and r["status"] == "placed" else ""
        idx = ("#%s" % r["index"]) if r.get("index") is not None else "  "
        print("%s  %s %-9s %s%s%s" % (r.get("at"), idx, r.get("status"), r.get("plain"), reply, loss))
    placed = sum(1 for r in rows if r.get("status") == "placed")
    print("%d placed on paper%s." % (placed, "" if a.all else " today"))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="The paper broker (trader-broker): your yes fills one order on paper.")
    sub = ap.add_subparsers(dest="cmd")

    def clock(p):
        p.add_argument("--now", help="pretend it is this India time, e.g. \"2026-12-01 09:46\"")
        p.add_argument("--today", help="YYYY-MM-DD (default: today in India)")

    def files(p):
        p.add_argument("--config", default="trader/config.json")
        p.add_argument("--state", default="trader/state/broker.json")
        p.add_argument("--portfolio", default="trader/portfolio.json")
        p.add_argument("--prices", default="trader/prices.json")
        clock(p)

    def common(p):
        files(p)
        p.add_argument("--orders", default="trader/orders.json")
        p.add_argument("--risk", default="trader/state/risk.json")

    p = sub.add_parser("show", help="render the tickets")
    common(p)
    p.add_argument("--index", type=int)
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("approve", help="record the user's explicit yes for one order and fill it on paper")
    common(p)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--reply", required=True, help="the user's reply, word for word")
    p.add_argument("--price", help="the price the user sees now (else trader/prices.json)")
    p = sub.add_parser("decline", help="record a no")
    common(p)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--reply")
    p = sub.add_parser("exits", help="close positions at their stop-loss, target or flat-by time")
    files(p)
    p.add_argument("--price", action="append", metavar="SYMBOL=PRICE", help="a price you see now (repeatable)")
    p = sub.add_parser("flatten", help="a sell order that closes a symbol's paper position")
    files(p)
    p.add_argument("--symbol", required=True)
    p.add_argument("--orders", default="trader/orders.json", help="where the ticket is written")
    p = sub.add_parser("account", help="the paper account")
    files(p)
    p = sub.add_parser("log", help="today's decisions")
    p.add_argument("--state", default="trader/state/broker.json")
    clock(p)
    p.add_argument("--all", action="store_true")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        return {"show": cmd_show, "approve": cmd_approve, "decline": cmd_decline, "exits": cmd_exits,
                "flatten": cmd_flatten, "account": cmd_account, "log": cmd_log}[a.cmd](a)
    except TicketError as e:
        print("ticket.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
