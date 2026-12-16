"""Anchorline news-driven pilot. Usage: python agent/run.py open|close|inbox

open  - ~45 min before US open: read inbox, exit due positions, learn from closed trades,
        read news, decide, place orders (they fill at the open), email the evening report.
close - ~30 min before US close: sync fills, exit positions at their hold limit / pilot end.
inbox - check for emails from Karthik and apply pilot-condition changes.
"""
import datetime as dt, json, sys, time, traceback, uuid
import broker, llm, mail, news
from config import load, save, rules, DEFAULT_RULES, TRUSTED_SENDER, PILOT_START, PILOT_END, DASHBOARD_URL

NOW = dt.datetime.now(dt.timezone.utc)
TODAY = NOW.date().isoformat()  # runs happen 13:00-21:00 UTC, same date as US trading day
DEFAULT_TRUST = 0.6


# ---------------------------------------------------------------- helpers
def trading_days():
    cal = broker.calendar(PILOT_START, "2026-12-31")
    return [c["date"] for c in cal]


def held_days(entry_date, days, today=TODAY):
    """Trading days the position has been open, counting entry day as 1."""
    return sum(1 for d in days if entry_date <= d <= today)


def log_run(entry):
    runs = load("runs.json", [])
    runs.append(entry)
    save("runs.json", runs)


def snapshot():
    a = broker.account()
    eq = load("equity.json", [])
    eq.append({"t": NOW.isoformat(), "equity": float(a["equity"]), "cash": float(a["cash"])})
    save("equity.json", eq)
    return a


# ---------------------------------------------------------------- fills & learning
def sync_fills(trades):
    for t in trades:
        for leg in ("entry", "exit"):
            oid = t.get(f"{leg}_order_id")
            if oid and t.get(f"{leg}_price") is None:
                try:
                    o = broker.get_order(oid)
                except Exception:
                    continue
                if o["status"] == "filled":
                    t[f"{leg}_price"] = float(o["filled_avg_price"])
                    t[f"{leg}_time"] = o["filled_at"]
                    t["qty"] = float(o["filled_qty"])
                    if leg == "entry":
                        t["status"] = "open"
                elif o["status"] in ("canceled", "expired", "rejected"):
                    if leg == "entry":
                        t["status"] = "not_filled"
                    else:
                        t["exit_order_id"] = None  # retry exit next run
        if t["status"] == "closing" and t.get("exit_price") is not None:
            sign = 1 if t["side"] == "buy" else -1
            t["pnl"] = round(sign * (t["exit_price"] - t["entry_price"]) * t["qty"], 2)
            t["pnl_pct"] = round(sign * (t["exit_price"] / t["entry_price"] - 1) * 100, 3)
            t["status"] = "closed"
            t["closed_date"] = TODAY
    return trades


def learn(trades):
    """Update each source's trust from trades that closed and haven't been scored yet."""
    trust = load("trust.json", {})
    lessons = []
    for t in trades:
        if t["status"] != "closed" or t.get("scored"):
            continue
        src = t["news"]["source"]
        s = trust.setdefault(src, {"score": DEFAULT_TRUST, "wins": 0, "losses": 0, "history": []})
        win = t["pnl_pct"] > 0
        s["wins" if win else "losses"] += 1
        old = s["score"]
        # exponential moving hit-rate, nudged by size of the move (capped)
        target = 1.0 if win else 0.0
        s["score"] = round(max(0.05, min(0.95, 0.75 * old + 0.25 * target)), 3)
        s["history"].append({"date": TODAY, "trade": t["id"], "pnl_pct": t["pnl_pct"], "score": s["score"]})
        t["scored"] = True
        lessons.append(f"{src}: {t['symbol']} {t['pnl_pct']:+.2f}% → trust {old:.2f} → {s['score']:.2f}")
    save("trust.json", trust)
    return trust, lessons


# ---------------------------------------------------------------- exits
def exit_due(trades, mode, days):
    r = rules()
    last_day = TODAY >= PILOT_END or (days and TODAY == days[-1])
    pos = {p["symbol"]: p for p in broker.positions()}
    exits = []
    for t in trades:
        if t["status"] != "open" or t.get("exit_order_id"):
            continue
        h = held_days(t["opened_date"], days)
        # at close run sell on the last allowed day; at open run sell anything already at/over limit
        # entry day counts as day 1; sell on the last allowed day (at the open run if it is
        # already the last day, otherwise at the close run), and close everything on the pilot's last day
        due = h >= r["max_hold_days"]
        if mode == "close" and TODAY >= PILOT_END:
            due = True
        if not due:
            continue
        if t["symbol"] not in pos:
            t["status"] = "closed_external"
            continue
        side = "sell" if t["side"] == "buy" else "buy"
        try:
            o = broker.order(t["symbol"], abs(float(t["qty"])), side, f"x-{t['id']}")
            t["exit_order_id"] = o["id"]
            t["status"] = "closing"
            t["exit_reason"] = f"Hold limit reached ({h} trading day(s), limit {r['max_hold_days']})" + (" / pilot end" if last_day else "")
            exits.append(t)
        except Exception as e:
            print("exit failed", t["symbol"], e)
    return exits


# ---------------------------------------------------------------- inbox
RULE_KEYS = {k: type(v).__name__ for k, v in DEFAULT_RULES.items()}


def process_inbox():
    state = load("emails.json", {"seen": [], "log": []})
    try:
        msgs = mail.fetch_recent(set(state["seen"]))
    except Exception as e:
        print("imap failed", e)
        return []
    print(f"inbox: {len(msgs)} new email(s)")
    changes = []
    rulesf = load("rules.json", {"current": {}, "history": []})
    for m in msgs:
        state["seen"].append(m["id"])
        entry = {"date": m["date"], "from": m["from"], "subject": m["subject"], "action": "ignored"}
        if m["from"] != TRUSTED_SENDER:
            entry["action"] = "ignored (not from the pilot owner's address)"
            state["log"].append(entry)
            continue
        cur = rules()
        prompt = f"""You administer a paper-trading pilot. The pilot owner (Karthik) sent this email.
Decide whether it changes the pilot's conditions. Only these settings exist (with current values):
{json.dumps(cur, indent=1)}
Rules: map the instruction onto these keys where possible (percentages as numbers, e.g. 5 for 5%).
Anything that cannot be expressed by a key goes as a short imperative sentence in "extra_instructions"
(append to the existing list; keep old entries unless the email revokes them).
Never loosen safety (e.g. allowing margin/borrowing or >100% exposure) beyond what the email literally states.
Return JSON: {{"is_condition_change": bool, "updates": {{key: value}}, "summary": "one sentence of what changes",
"reply": "a short, polite plain-text acknowledgement to Karthik stating exactly what the system will do from now on"}}

EMAIL SUBJECT: {m['subject']}
EMAIL BODY:
{m['body']}"""
        res = None
        for attempt in range(3):  # the relay has already marked the email read: don't lose it to a blip
            try:
                res = llm.ask_json(prompt)
                break
            except Exception as e:
                err = e
                time.sleep(5)
        if res is None:
            e = err
            entry["action"] = f"error parsing: {e}"
            state["log"].append(entry)
            continue
        upd = {k: v for k, v in (res.get("updates") or {}).items() if k in RULE_KEYS}
        if res.get("is_condition_change") and upd:
            rulesf["current"].update(upd)
            rulesf["history"].append({"date": NOW.isoformat(), "subject": m["subject"],
                                      "updates": upd, "summary": res.get("summary")})
            entry["action"] = "applied: " + (res.get("summary") or json.dumps(upd))
            changes.append(entry["action"])
        else:
            entry["action"] = "read, no condition change: " + (res.get("summary") or "")
        state["log"].append(entry)
        if res.get("reply"):
            try:
                mail.reply(m["id"], "<pre style='font-family:inherit'>" + res["reply"] +
                          f"\n\nRules now in force:\n{json.dumps(rules() | rulesf['current'], indent=1)}</pre>")
            except Exception as e:
                print("ack failed", e)
    save("rules.json", rulesf)
    save("emails.json", state)
    return changes


# ---------------------------------------------------------------- decisions
SYSTEM = """You are the trading analyst of Anchorline Capital's paper-trading pilot. You read overnight
company news and SEC filings and propose short-term (1-3 trading day) trades in US stocks.
Every trade MUST be caused by one specific news item you were given, cited by its id. If the news is
stale, already priced in, vague, or only routine (e.g. routine filings, conference attendance, minor
insider forms), do not trade it. A trade without a good reason is worse than no trade.
Prefer clear, material catalysts: earnings beats/misses with guidance changes, M&A, FDA decisions,
large contracts, guidance updates, index inclusion, major analyst rating changes, CEO departures.
Weight sources by the trust score given (0-1); low-trust sources need much stronger evidence."""


def decide(items, trust, held, r, recent_syms):
    lines = []
    for i in items[:80]:
        tr = trust.get(i["source"], {}).get("score", DEFAULT_TRUST)
        lines.append(f"[{i['id']}] src={i['source']} (trust {tr:.2f}) {i['published']} {','.join(i['symbols'])} :: "
                     f"{i['headline']} -- {i['summary'][:250]}")
    extra = "\n".join("- " + x for x in r["extra_instructions"]) or "- none"
    prompt = f"""Today is {TODAY}. Current holdings (do not re-buy): {held or 'none'}.
Symbols traded in the last 3 days (avoid unless new news): {recent_syms or 'none'}.
Constraints: up to {r['max_new_trades_per_day']} new trades, max {r['max_position_pct']}% of equity per stock,
{'long or short allowed' if r['allow_short'] else 'LONG ONLY (buy) - you may only propose buys'}.
Banned symbols: {r['banned_symbols'] or 'none'}. {'Only these symbols allowed: ' + str(r['allowed_symbols']) if r['allowed_symbols'] else ''}
Additional instructions from the pilot owner (must be followed):
{extra}

NEWS:
{chr(10).join(lines)}

Return JSON: {{"trades":[{{"symbol":"TICKER","news_id":"id from list","side":"buy"{' or "sell_short"' if r['allow_short'] else ''},
"confidence":0-1,"size_pct":percent of equity (<= {r['max_position_pct']}),
"reason":"2-3 sentences: what the news says, why the price should move in the next 1-3 days, what would prove it wrong"}}],
"market_view":"one paragraph on today's news flow",
"no_trade_reason":"if few/no trades, why"}}"""
    return llm.ask_json(prompt, SYSTEM)


def open_trades(trades, items, trust, acct, days):
    r = rules()
    by_id = {i["id"]: i for i in items}
    pos = {p["symbol"] for p in broker.positions()}
    pend = {o["symbol"] for o in broker.open_orders()}
    held = sorted(pos | pend)
    recent = sorted({t["symbol"] for t in trades if t["opened_date"] >= (NOW.date() - dt.timedelta(days=4)).isoformat()})
    if not items:
        return [], {"market_view": "", "no_trade_reason": "No news could be collected today."}
    d = decide(items, trust, held, r, recent)
    equity, cash = float(acct["equity"]), float(acct["cash"])
    budget = cash - equity * r["min_cash_pct"] / 100
    placed, rejected = [], []
    for p in sorted(d.get("trades", []), key=lambda x: -x.get("confidence", 0)):
        sym = (p.get("symbol") or "").upper().strip()
        n = by_id.get(p.get("news_id"))
        why = None
        if len(placed) >= r["max_new_trades_per_day"]: why = "daily trade cap"
        elif not n: why = "news id not found"
        elif sym not in n["symbols"]: why = "symbol not in cited news"
        elif sym in held: why = "already held"
        elif sym in r["banned_symbols"]: why = "banned"
        elif r["allowed_symbols"] and sym not in r["allowed_symbols"]: why = "not in allowed list"
        elif p.get("confidence", 0) < r["min_confidence"]: why = "low confidence"
        elif trust.get(n["source"], {}).get("score", DEFAULT_TRUST) < r["min_source_trust"]: why = "source trust too low"
        side = "sell" if p.get("side") == "sell_short" and r["allow_short"] else "buy"
        a = None if why else broker.asset(sym)
        if not why and (not a or not a.get("tradable") or (side == "sell" and not a.get("shortable"))):
            why = "not tradable"
        price = None if why else broker.latest_price(sym)
        if not why and (not price or price < 5):
            why = "no price / penny stock"
        if why:
            rejected.append({"symbol": sym, "why": why}); continue
        pct = min(float(p.get("size_pct", r["max_position_pct"])), r["max_position_pct"] * 0.9)  # 10% headroom for price gap
        notional = min(equity * pct / 100, budget)
        qty = int(notional // (price * 1.03))  # 3% buffer for gap at open
        if qty < 1:
            rejected.append({"symbol": sym, "why": "cash buffer exhausted"}); continue
        tid = f"{TODAY}-{sym}-{uuid.uuid4().hex[:4]}"
        try:
            o = broker.order(sym, qty, side, tid)
        except Exception as e:
            rejected.append({"symbol": sym, "why": f"broker rejected: {e}"}); continue
        budget -= qty * price * 1.03
        held.append(sym)
        t = {"id": tid, "symbol": sym, "side": side, "qty": qty, "ref_price": price,
             "size_pct": round(qty * price / equity * 100, 2), "confidence": p.get("confidence"),
             "reason": p.get("reason"), "news": {k: n[k] for k in ("id", "source", "headline", "url", "published")},
             "source_trust": trust.get(n["source"], {}).get("score", DEFAULT_TRUST),
             "rules_in_force": {k: r[k] for k in ("max_position_pct", "max_hold_days", "min_cash_pct")},
             "opened_date": TODAY, "entry_order_id": o["id"], "entry_price": None, "status": "pending",
             "exit_order_id": None, "exit_price": None}
        trades.append(t); placed.append(t)
    d["rejected"] = rejected
    return placed, d


# ---------------------------------------------------------------- report
def fmt_money(x): return f"${x:,.2f}"


def report(acct, placed, exits, closed_now, decision, lessons, rule_changes, open_list, quiet_reason):
    eq = float(acct["equity"])
    pnl = eq - 100000
    rows = "".join(
        f"<tr><td><b>{t['side'].upper()} {t['symbol']}</b> × {t['qty']}</td><td>{t['size_pct']}%</td>"
        f"<td>{t['reason']}<br><small>Source: {t['news']['source']} (trust {t['source_trust']:.2f}) — "
        f"<a href='{t['news']['url']}'>{t['news']['headline'][:120]}</a></small></td></tr>" for t in placed)
    closed_rows = "".join(
        f"<li>{t['symbol']}: {t['entry_price']:.2f} → {t['exit_price']:.2f}, "
        f"<b>{t['pnl_pct']:+.2f}% ({fmt_money(t['pnl'])})</b> — {t.get('exit_reason','')}</li>" for t in closed_now)
    open_rows = "".join(f"<li>{p['symbol']} {p['qty']} sh, unrealised {float(p['unrealized_plpc'])*100:+.2f}%</li>" for p in open_list)
    exit_rows = "".join(f"<li>Selling {t['symbol']} ({t['exit_reason']})</li>" for t in exits)
    trades = load("trades.json", [])
    n_closed = sum(1 for t in trades if t["status"] == "closed")
    html = f"""<div style="font-family:Arial,sans-serif;max-width:760px">
<h2>Anchorline pilot — evening report {TODAY}</h2>
<p>Portfolio: <b>{fmt_money(eq)}</b> ({pnl:+,.2f} / {pnl/1000:+.2f}% since start) · Cash {fmt_money(float(acct['cash']))}
· Completed trades so far: <b>{n_closed}</b></p>
{('<h3>Pilot condition changes applied</h3><ul>' + ''.join(f'<li>{c}</li>' for c in rule_changes) + '</ul>') if rule_changes else ''}
<h3>Bought / sold today (orders fill at tonight's US open)</h3>
{('<table border=1 cellpadding=6 style="border-collapse:collapse">' + rows + '</table>') if placed else '<p><b>No new trades today.</b> ' + (quiet_reason or '') + '</p>'}
{('<h3>Exits</h3><ul>' + exit_rows + '</ul>') if exit_rows else ''}
<h3>What happened to earlier trades</h3>{('<ul>' + closed_rows + '</ul>') if closed_rows else '<p>No trades closed since the last report.</p>'}
{('<h3>Still open</h3><ul>' + open_rows + '</ul>') if open_rows else ''}
{('<h3>What the system learned</h3><ul>' + ''.join(f'<li>{l}</li>' for l in lessons) + '</ul>') if lessons else ''}
<h3>Market view</h3><p>{decision.get('market_view','')}</p>
<p><small>Ideas rejected by the rule checks: {', '.join(f"{x['symbol']} ({x['why']})" for x in decision.get('rejected', [])) or 'none'}.<br>
AI cost of this run: ${llm.cost_usd():.4f}. Dashboard: {DASHBOARD_URL}<br>Paper trading only — no real money.</small></p></div>"""
    return mail.send(f"Anchorline daily report — {TODAY}", html)


# ---------------------------------------------------------------- modes
def preflight():
    """Check every external connection and print the result. Places no orders, sends no email."""
    ok = True
    def check(name, fn):
        nonlocal ok
        try:
            print(f"[ok]   {name}: {fn()}")
        except Exception as e:
            ok = False
            from config import RELAY_SECRET, RELAY_URL
            msg = repr(e)
            for v in (RELAY_SECRET, RELAY_URL):
                if v:
                    msg = msg.replace(v, "***")
            print(f"[FAIL] {name}: {msg}")
    check("mail relay (Apps Script)", lambda: f"runs as {mail.ping()}" if mail._ok() else (_ for _ in ()).throw(RuntimeError("RELAY_URL/RELAY_SECRET missing")))
    check("alpaca paper account", lambda: (lambda a: f"{a['status']}, equity ${float(a['equity']):,.2f}, cash ${float(a['cash']):,.2f}")(broker.account()))
    check("alpaca clock", lambda: (lambda c: f"open={c['is_open']} next_open={c['next_open']}")(broker.clock()))
    check("news (alpaca)", lambda: f"{len(news.alpaca_news())} items")
    check("news (SEC 8-K)", lambda: (lambda n: f"{n} filings" if n else (_ for _ in ()).throw(RuntimeError("0 filings - see line above")))(len(news.sec_8k())))
    check("gemini", lambda: f"{llm.ask_json('Return JSON {\"ok\": true}')} (cost ${llm.cost_usd():.5f})")
    print("PREFLIGHT", "PASSED" if ok else "FAILED")
    if not ok:
        sys.exit(1)


def main(mode):
    if mode == "ping":
        return preflight()
    run = {"date": TODAY, "time": NOW.isoformat(), "mode": mode}
    try:
        rule_changes = process_inbox()
        run["rule_changes"] = rule_changes
        if mode == "inbox":
            trades = sync_fills(load("trades.json", []))  # pick up late fills, keep learning
            learn(trades)
            save("trades.json", trades)
            return
        days = trading_days()
        trades = sync_fills(load("trades.json", []))
        before_closed = {t["id"] for t in trades if t["status"] == "closed"}
        if TODAY not in days:
            run["note"] = "market closed today"
            if mode == "open":
                acct = snapshot()
                report(acct, [], [], [], {}, [], rule_changes, broker.positions(), "US market is closed today.")
            return
        exits = exit_due(trades, mode, days)
        if exits and mode == "close":
            time.sleep(30)  # market orders fill within seconds during the session
            trades = sync_fills(trades)
        trust, lessons = learn(trades)
        placed, decision, quiet = [], {}, None
        already = any(r.get("date") == TODAY and r.get("mode") == "open" and "placed" in r
                      for r in load("runs.json", []))
        if mode == "open":
            if already:
                quiet = "Today's trading run already happened; this duplicate run only re-checked exits."
                run["note"] = "duplicate open run skipped"
            elif TODAY > PILOT_END:
                quiet = "The pilot window has ended; no new positions."
            else:
                acct = broker.account()
                items = news.collect()
                run["news_items"] = len(items)
                placed, decision = open_trades(trades, items, trust, acct, days)
                quiet = decision.get("no_trade_reason")
            run.update({"placed": [t["id"] for t in placed], "market_view": decision.get("market_view"),
                        "rejected": decision.get("rejected"), "no_trade_reason": quiet})
        save("trades.json", trades)
        acct = snapshot()
        closed_now = [t for t in trades if t["status"] == "closed" and t["id"] not in before_closed]
        # closed trades the report hasn't mentioned yet
        reported = set(load("reported.json", []))
        to_report = [t for t in trades if t["status"] == "closed" and t["id"] not in reported]
        run["exits"] = [t["id"] for t in exits]
        run["lessons"] = lessons
        if (mode == "open" and not already) or (mode == "close" and TODAY >= PILOT_END):
            if report(acct, placed, exits, to_report, decision, lessons, rule_changes, broker.positions(), quiet):
                save("reported.json", sorted(reported | {t["id"] for t in to_report}))
    except Exception as e:
        run["error"] = repr(e)
        traceback.print_exc()
        try:
            mail.send(f"Anchorline pilot — run error {TODAY} ({mode})", f"<pre>{traceback.format_exc()}</pre>")
        except Exception:
            pass
    finally:
        run["llm"] = dict(llm.USAGE)
        run["cost_usd"] = round(llm.cost_usd(), 5)
        if mode != "inbox" or run.get("rule_changes"):
            log_run(run)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "open")
