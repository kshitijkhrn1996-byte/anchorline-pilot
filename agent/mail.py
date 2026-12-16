"""Mail via the Google Apps Script relay (relay/Code.gs) deployed on the pilot's Google account.

send  -> evening reports / error alerts to squad_1
fetch -> new unread emails from squad_1 (the relay marks them read)
reply -> confirmation replies in the same thread
"""
import requests
from email.utils import parseaddr
from config import RELAY_URL, RELAY_SECRET, REPORT_TO


def _ok():
    if not (RELAY_URL and RELAY_SECRET):
        print("mail relay not configured (RELAY_URL / RELAY_SECRET)")
        return False
    return True


def _post(payload):
    # Apps Script answers a POST with a 302 to googleusercontent.com; requests follows it with a GET,
    # which is exactly what Apps Script expects.
    r = requests.post(RELAY_URL, json={"secret": RELAY_SECRET, **payload}, timeout=60)
    r.raise_for_status()
    j = r.json()
    if not j.get("ok"):
        raise RuntimeError(f"relay error: {j.get('error')}")
    return j


def send(subject, html):
    if not _ok():
        print("would send:", subject)
        return False
    _post({"action": "send", "to": REPORT_TO, "subject": subject, "html": html})
    return True


def reply(message_id, html):
    if not _ok():
        return False
    _post({"action": "reply", "id": message_id, "html": html})
    return True


def fetch_recent(seen_ids, days=7):
    """Return new messages: [{id, from, subject, date, body}]."""
    if not _ok():
        return []
    r = requests.get(RELAY_URL, params={"secret": RELAY_SECRET, "action": "fetch"}, timeout=60)
    r.raise_for_status()
    j = r.json()
    if not j.get("ok"):
        raise RuntimeError(f"relay error: {j.get('error')}")
    return [{**m, "from": parseaddr(m.get("from", ""))[1].lower()}
            for m in j.get("messages", []) if m["id"] not in seen_ids]


def ping():
    """Health check: returns the Google account the relay runs as."""
    if not _ok():
        return None
    r = requests.get(RELAY_URL, params={"secret": RELAY_SECRET, "action": "ping"}, timeout=60)
    r.raise_for_status()
    j = r.json()
    if not j.get("ok"):
        raise RuntimeError(f"relay error: {j.get('error')}")
    return j.get("account")
