"""News collection. Each item: id, source, headline, summary, url, symbols, published."""
import datetime as dt, re, xml.etree.ElementTree as ET
import requests
import broker
from config import SEC_UA

ATOM = "{http://www.w3.org/2005/Atom}"


def alpaca_news(hours=20):
    start = (dt.datetime.utcnow() - dt.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = []
    try:
        for n in broker.news(start):
            syms = [x for x in n.get("symbols", []) if re.fullmatch(r"[A-Z]{1,5}", x)]  # US tickers only
            if not syms:
                continue
            n["symbols"] = syms
            out.append({"id": f"alp-{n['id']}", "source": (n.get("source") or "alpaca").lower(),
                        "headline": n["headline"], "summary": (n.get("summary") or "")[:500],
                        "url": n.get("url"), "symbols": n["symbols"][:5],
                        "published": n.get("created_at")})
    except Exception as e:
        print("alpaca news failed", e)
    return out


_ticker_cache = None


def _cik_to_ticker():
    global _ticker_cache
    if _ticker_cache is None:
        try:
            j = requests.get("https://www.sec.gov/files/company_tickers.json",
                             headers={"User-Agent": SEC_UA, "Accept-Encoding": "gzip, deflate"}, timeout=30).json()
            _ticker_cache = {int(v["cik_str"]): v["ticker"] for v in j.values()}
        except Exception as e:
            print("sec tickers failed", e)
            _ticker_cache = {}
    return _ticker_cache


def sec_8k(limit=60):
    """Latest 8-K filings from SEC EDGAR (material events: earnings, deals, CEO changes...)."""
    url = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K"
           f"&company=&dateb=&owner=include&count={limit}&output=atom")
    out = []
    try:
        r = requests.get(url, headers={"User-Agent": SEC_UA, "Accept-Encoding": "gzip, deflate"}, timeout=30)
        if r.status_code != 200 or b"<feed" not in r.content[:2000]:
            hint = " (SEC blocked the request: set the SEC_USER_AGENT variable to 'Name contact-email')" \
                if (r.status_code in (403, 429) or b"Undeclared Automated Tool" in r.content) else ""
            print(f"sec feed unavailable: HTTP {r.status_code}{hint}")
            return out
        root = ET.fromstring(r.content)
    except Exception as e:
        print("sec failed", e)
        return out
    tick = _cik_to_ticker()
    for e in root.findall(ATOM + "entry"):
        title = e.findtext(ATOM + "title") or ""
        m = re.search(r"\((\d{10})\)", title)
        if not m:
            continue
        t = tick.get(int(m.group(1)))
        if not t:
            continue
        summ = re.sub("<[^>]+>", " ", e.findtext(ATOM + "summary") or "")
        link = e.find(ATOM + "link")
        out.append({"id": "sec-" + (e.findtext(ATOM + "id") or title)[-40:], "source": "sec-edgar-8k",
                    "headline": title, "summary": " ".join(summ.split())[:400],
                    "url": link.get("href") if link is not None else None,
                    "symbols": [t], "published": e.findtext(ATOM + "updated")})
    return out


def collect():
    items = alpaca_news() + sec_8k()
    seen, uniq = set(), []
    for i in items:
        if i["id"] not in seen and i.get("url"):
            seen.add(i["id"]); uniq.append(i)
    return uniq
