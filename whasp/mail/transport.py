"""Outgoing mail. Decides which SMTP server the panel uses, builds messages and sends them. Standard library only.

Order of preference: the SMTP server filled in under Settings > E-mail, else a mail server listening on this
machine (Postfix / hMailServer on 127.0.0.1:25), else nothing.
"""

from __future__ import annotations

import os
import smtplib
import socket
import ssl
import sys
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid, parseaddr

from ..core import config, plat
from ..core.errors import PanelError
from ..core.shell import EMAIL

__all__ = [
    "build",
    "deliver",
    "effective",
    "hostname",
    "local_installed",
    "local_listening",
    "send",
    "status",
    "system_from",
]

LOCAL = ("127.0.0.1", 25)
_SBIN = ("/usr/sbin/postfix", "/usr/sbin/postconf", "/sbin/postfix", "/usr/local/sbin/postfix")


def _m():
    return config.cfg.get("mail") or {}


def local_listening(timeout=0.6):
    try:
        with socket.create_connection(LOCAL, timeout=timeout):
            return True
    except OSError:
        return False


def local_installed():
    if plat.IS_WIN:
        from ..software import catalog

        return bool(catalog.win_service("hMailServer"))
    return bool(plat.which("postfix") or plat.which("postconf") or any(os.path.exists(p) for p in _SBIN))


def hostname():
    h = _m().get("hostname") or socket.getfqdn() or "localhost"
    return h if "." in h else h + ".localdomain"


def system_from():
    """Address the panel sends its own mail (sign-in codes, alerts, reports) from."""
    addr = _m().get("system_from") or config.cfg["smtp"].get("from")
    return addr or "whasp@" + hostname()


def effective():
    """(settings, source). source is 'custom', 'local' or 'none'; settings is None for 'none'."""
    s = config.cfg["smtp"]
    if s.get("host"):
        return {**s, "from": system_from()}, "custom"
    if local_listening():
        return {"host": LOCAL[0], "port": LOCAL[1], "security": "none", "user": "", "password": "", "from": system_from()}, "local"
    return None, "none"


def status():
    eff, src = effective()
    return {
        "source": src,
        "host": eff["host"] if eff else "",
        "from": system_from(),
        "local_installed": local_installed(),
        "local_listening": src == "local" or local_listening(),
    }


def _addr(value, what):
    name, addr = parseaddr(str(value or ""))
    if not EMAIL.match(addr or ""):
        raise PanelError(f"invalid {what} address")
    return name, addr


def build(to, subject, body, sender=None, cc=(), reply_to=None, attachments=(), html=None):
    """Return (EmailMessage, envelope sender, recipients). Header values may not contain line breaks."""
    s_name, s_addr = _addr(sender or system_from(), "sender")
    if sender is None:
        s_name = _m().get("system_name") or "whasp"
    tos = [to] if isinstance(to, str) else list(to)
    ccs = [cc] if isinstance(cc, str) else list(cc)
    rcpts = [_addr(a, "recipient")[1] for a in tos + ccs if str(a).strip()]
    if not tos or not rcpts:
        raise PanelError("add at least one recipient")
    if len(rcpts) > 50:
        raise PanelError("too many recipients (50 at most)")
    msg = EmailMessage()
    try:
        msg["From"] = formataddr((s_name, s_addr)) if s_name else s_addr
        msg["To"] = ", ".join(_addr(a, "recipient")[1] for a in tos)
        if ccs:
            msg["Cc"] = ", ".join(_addr(a, "recipient")[1] for a in ccs)
        if reply_to:
            msg["Reply-To"] = _addr(reply_to, "reply-to")[1]
        msg["Subject"] = str(subject or "")[:300]
    except ValueError:
        raise PanelError("headers cannot contain line breaks")
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=s_addr.split("@")[1])
    msg["X-Mailer"] = "whasp"
    msg.set_content(str(body or ""))
    if html:
        msg.add_alternative(html, subtype="html")
    for name, data, ctype in attachments:
        main, _, sub = (ctype or "application/octet-stream").partition("/")
        msg.add_attachment(data, maintype=main or "application", subtype=sub or "octet-stream", filename=name)
    return msg, s_addr, rcpts


def deliver(msg, sender, rcpts, eff=None):
    eff = eff or effective()[0]
    if not eff:
        raise PanelError(
            "no way to send mail yet: open the Mail page to set up a mail server, or fill in an SMTP server under Settings > E-mail",
            503,
        )
    port, sec = int(eff.get("port") or 587), eff.get("security", "starttls")
    try:
        ctx = ssl.create_default_context()
        helo = hostname()
        cli = (
            smtplib.SMTP_SSL(eff["host"], port, timeout=20, context=ctx, local_hostname=helo)
            if sec == "ssl"
            else smtplib.SMTP(eff["host"], port, timeout=20, local_hostname=helo)
        )
        with cli:
            if sec == "starttls":
                cli.starttls(context=ctx)
            if eff.get("user"):
                cli.login(eff["user"], eff.get("password", ""))
            cli.send_message(msg, from_addr=sender, to_addrs=rcpts)
    except smtplib.SMTPRecipientsRefused as e:
        detail = "; ".join(f"{a}: {c} {m.decode(errors='replace')[:120]}" for a, (c, m) in e.recipients.items())
        raise PanelError(f"the mail server refused the recipient ({detail})", 502)
    except smtplib.SMTPResponseException as e:
        raise PanelError(f"the mail server answered {e.smtp_code} {str(e.smtp_error, 'utf-8', 'replace')[:160]}", 502)
    except (OSError, smtplib.SMTPException) as e:
        raise PanelError(f"could not send e-mail ({type(e).__name__}: {str(e)[:120]})", 502)


def send(to, subject, body, sender=None, **kw):
    """Send one message. Returns its Message-ID."""
    eff, _ = effective()
    if eff and eff.get("host") == "console" and os.environ.get("WHASP_DEV") == "1":  # dev/test only
        print(f"[dev mail] to={to} subject={subject}\n{body}", file=sys.stderr, flush=True)
        return ""
    msg, s_addr, rcpts = build(to, subject, body, sender, **kw)
    deliver(msg, s_addr, rcpts, eff)
    return msg["Message-ID"]
