"""Send reports over SMTP, read Karthik's emails over IMAP (Gmail app password)."""
import email, imaplib, smtplib, datetime as dt
from email.mime.text import MIMEText
from email.utils import parseaddr
from config import SMTP_USER, SMTP_PASS, REPORT_TO


def send(subject, html):
    if not (SMTP_USER and SMTP_PASS):
        print("SMTP not configured; would send:", subject)
        return False
    msg = MIMEText(html, "html", "utf-8")
    msg["Subject"], msg["From"], msg["To"] = subject, SMTP_USER, REPORT_TO
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as s:
        s.login(SMTP_USER, SMTP_PASS)
        s.sendmail(SMTP_USER, [REPORT_TO], msg.as_string())
    return True


def _body(m):
    if m.is_multipart():
        for part in m.walk():
            if part.get_content_type() == "text/plain":
                return part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
        for part in m.walk():
            if part.get_content_type() == "text/html":
                return part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
        return ""
    return m.get_payload(decode=True).decode(m.get_content_charset() or "utf-8", "replace")


def fetch_recent(seen_ids, days=7):
    """Return new inbox messages: [{id, from, subject, date, body}]."""
    if not (SMTP_USER and SMTP_PASS):
        return []
    out = []
    since = (dt.date.today() - dt.timedelta(days=days)).strftime("%d-%b-%Y")
    with imaplib.IMAP4_SSL("imap.gmail.com") as im:
        im.login(SMTP_USER, SMTP_PASS)
        im.select("INBOX", readonly=True)
        _, ids = im.search(None, f'(SINCE "{since}")')
        for num in ids[0].split()[-50:]:
            _, d = im.fetch(num, "(RFC822)")
            m = email.message_from_bytes(d[0][1])
            mid = m.get("Message-ID") or num.decode()
            if mid in seen_ids:
                continue
            out.append({"id": mid, "from": parseaddr(m.get("From", ""))[1].lower(),
                        "subject": str(email.header.make_header(email.header.decode_header(m.get("Subject", "")))),
                        "date": m.get("Date"), "body": _body(m)[:4000]})
    return out
