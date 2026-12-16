"""Thin Alpaca paper-trading client."""
import requests
from config import ALPACA_KEY, ALPACA_SECRET, ALPACA_TRADE, ALPACA_DATA

assert "paper-api" in ALPACA_TRADE, "paper account only"
H = {"APCA-API-KEY-ID": ALPACA_KEY, "APCA-API-SECRET-KEY": ALPACA_SECRET}


def _get(base, path, **params):
    r = requests.get(base + path, headers=H, params=params, timeout=30)
    r.raise_for_status()
    return r.json()


def account():
    return _get(ALPACA_TRADE, "/v2/account")


def clock():
    return _get(ALPACA_TRADE, "/v2/clock")


def calendar(start, end):
    return _get(ALPACA_TRADE, "/v2/calendar", start=start, end=end)


def positions():
    return _get(ALPACA_TRADE, "/v2/positions")


def asset(symbol):
    try:
        return _get(ALPACA_TRADE, f"/v2/assets/{symbol}")
    except requests.HTTPError:
        return None


def latest_price(symbol):
    try:
        q = _get(ALPACA_DATA, f"/v2/stocks/{symbol}/trades/latest", feed="iex")
        return float(q["trade"]["p"])
    except Exception:
        try:
            b = _get(ALPACA_DATA, f"/v2/stocks/{symbol}/bars/latest", feed="iex")
            return float(b["bar"]["c"])
        except Exception:
            return None


def order(symbol, qty, side, client_id):
    r = requests.post(ALPACA_TRADE + "/v2/orders", headers=H, timeout=30, json={
        "symbol": symbol, "qty": str(qty), "side": side, "type": "market",
        "time_in_force": "day", "client_order_id": client_id[:48]})
    r.raise_for_status()
    return r.json()


def get_order(oid):
    return _get(ALPACA_TRADE, f"/v2/orders/{oid}")


def open_orders():
    return _get(ALPACA_TRADE, "/v2/orders", status="open")


def close_position(symbol):
    r = requests.delete(ALPACA_TRADE + f"/v2/positions/{symbol}", headers=H, timeout=30)
    r.raise_for_status()
    return r.json()


def history(period="1M", timeframe="1D"):
    return _get(ALPACA_TRADE, "/v2/account/portfolio/history", period=period, timeframe=timeframe)


def news(start_iso, pages=5):
    out, tok = [], None
    for _ in range(pages):
        p = {"start": start_iso, "limit": 50, "sort": "desc", "include_content": "false"}
        if tok: p["page_token"] = tok
        j = _get(ALPACA_DATA, "/v1beta1/news", **p)
        out += j.get("news", [])
        tok = j.get("next_page_token")
        if not tok: break
    return out
