# Anchorline Capital — News-Driven Trading Pilot

An autonomous system that reads public company news and SEC filings before each US market open, decides trades with an LLM (Gemini), enforces the pilot's rules in code, and trades in an **Alpaca paper account** ($100,000 of pretend money). It emails an evening report, reads emails from the pilot owner to change its conditions, learns which news sources to trust, and publishes a dashboard.

> Paper trading only. The code is hard-wired to `paper-api.alpaca.markets`. This is a learning exercise and is not investment advice.

## How it runs (no human needed)
GitHub Actions (`.github/workflows/pilot.yml`) runs `agent/run.py`:

| When (IST) | Mode | What it does |
|---|---|---|
| 19:15 Mon–Fri (~45 min before the open) | `open` | Reads the inbox → syncs fills → exits positions at their hold limit → updates source trust from closed trades → collects news → Gemini proposes trades → rule checks → market orders (fill at the open) → **evening email report** (including on quiet days) |
| 01:45 Mon–Fri (~45 min before the close) | `close` | Sells positions on their last allowed trading day, and everything on the pilot's final day (18 Dec) |
| every 2 h | `inbox` | Reads emails; applies condition changes from the pilot owner's address; picks up late fills |

After each run the state in `site/data/*.json` is committed. That triggers a Vercel redeploy of the dashboard in `site/`.

## News sources and trust
- **Alpaca News API** (Benzinga wire: earnings, M&A, FDA, ratings), with symbols and links
- **SEC EDGAR current 8-K filings** (material events, mapped from CIK to ticker)

Each source starts with a trust score of 0.60. When a trade closes, the score of its source moves toward 1 if the trade won and toward 0 if it lost (`0.75·old + 0.25·outcome`). The model sees these scores, and sources below `min_source_trust` are blocked. History is kept in `site/data/trust.json`.

## Rules enforced in code (not just in the prompt)
- Every trade must cite a news id, and the symbol must appear in that news item. The reason and link are stored in `trades.json`.
- Each position is sized at no more than 90% of `max_position_pct` (default 10%) of equity, with a 3% buffer for the price gap at the open.
- At least `min_cash_pct` (default 10%) stays in cash. Positions are long-only by default, so there is no margin and no shorting.
- Positions are sold on trading day `max_hold_days` (default 3; the entry day counts as day 1), and everything is closed on 18 Dec.
- New trades need confidence ≥ `min_confidence`. There is a daily cap, and quiet days are allowed.

## Condition changes by email
Only mail from `squad_1@pg27.mesaschool.co` is acted on. Gemini maps the instruction onto a **whitelist** of rule keys (`site/data/rules.json` keeps the history). Anything the keys cannot express becomes an `extra_instructions` line given to the model. The system replies with an acknowledgement. Other emails are logged and ignored, which guards against prompt injection.

## Dashboard (`site/index.html`)
- `?view=karthik`: every trade with its reason, news link and source trust; daily runs with AI cost per day; rule changes; emails received
- `?view=family&family=N`: one family's pro-rata share (shares are set in `site/data/families.json`)
- `?view=owner`: overall summary for Mr Anand

## Setup
GitHub repo → Settings → Secrets and variables → Actions:
- Secrets: `ALPACA_KEY_ID`, `ALPACA_SECRET_KEY` (paper), `GEMINI_API_KEY`, `RELAY_URL` (the Apps Script web-app URL), `RELAY_SECRET` (the shared secret)

Email goes through a Google Apps Script relay (`relay/Code.gs`) deployed on the pilot's Google account as a Web App. It sends reports and replies only to squad_1, and returns only unread mail from squad_1, marking it read. Every call must carry the shared secret, which is stored in the script's properties, not in the code.
- Variables: `DASHBOARD_URL`, `SEC_USER_AGENT` (e.g. `AnchorlinePilot you@example.com`)

Live dashboard: https://anchorline-pilot-lovat.vercel.app/ (`?view=karthik`, `?view=family`, `?view=owner`)

Vercel: import the repo with no framework. `vercel.json` serves `site/`.

Manual run: Actions → pilot → Run workflow → mode `open` / `close` / `inbox`.
