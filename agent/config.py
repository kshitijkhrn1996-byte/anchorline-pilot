"""Static settings and the live pilot rules (rules can be changed by Karthik's email)."""
import json, os, pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "site" / "data"
DATA.mkdir(parents=True, exist_ok=True)

ALPACA_KEY = os.environ.get("ALPACA_KEY_ID", "")
ALPACA_SECRET = os.environ.get("ALPACA_SECRET_KEY", "")
ALPACA_TRADE = "https://paper-api.alpaca.markets"   # paper ONLY - never change
ALPACA_DATA = "https://data.alpaca.markets"
GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-flash-latest")
# USD per 1M tokens, used for the daily cost line on the dashboard
GEMINI_PRICE_IN = float(os.environ.get("GEMINI_PRICE_IN", "0.30"))
GEMINI_PRICE_OUT = float(os.environ.get("GEMINI_PRICE_OUT", "2.50"))

RELAY_URL = os.environ.get("RELAY_URL", "")          # Apps Script web app (relay/Code.gs)
RELAY_SECRET = os.environ.get("RELAY_SECRET", "")
REPORT_TO = os.environ.get("REPORT_TO", "squad_1@pg27.mesaschool.co")
TRUSTED_SENDER = os.environ.get("TRUSTED_SENDER", REPORT_TO).lower()
DASHBOARD_URL = os.environ.get("DASHBOARD_URL") or "https://anchorline-pilot-lovat.vercel.app/"
# SEC requires "Company/Name contact-email"; set the SEC_USER_AGENT repo variable
SEC_UA = os.environ.get("SEC_USER_AGENT") or "AnchorlinePilot research-bot admin@example.com"

PILOT_START = "2026-12-14"
PILOT_END = "2026-12-18"

DEFAULT_RULES = {
    "max_position_pct": 10.0,     # no stock above this % of equity
    "min_cash_pct": 10.0,         # always keep this much cash, never borrow
    "max_hold_days": 3,           # trading days
    "max_new_trades_per_day": 8,
    "min_confidence": 0.6,        # LLM conviction required to trade
    "min_source_trust": 0.3,
    "allow_short": False,
    "banned_symbols": [],
    "allowed_symbols": [],        # empty = any
    "extra_instructions": [],     # free-text changes from Karthik, fed to the model
}


def load(name, default):
    p = DATA / name
    if p.exists():
        return json.loads(p.read_text())
    return default


def save(name, obj):
    (DATA / name).write_text(json.dumps(obj, indent=2, default=str))


def rules():
    r = dict(DEFAULT_RULES)
    r.update(load("rules.json", {}).get("current", {}))
    return r
