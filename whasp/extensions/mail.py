"""Mail: set up a mail server, host domains and mailboxes, read, compose and send mail, DNS help and diagnostics."""

from __future__ import annotations

import re

from ..core import config, plat
from ..core.errors import PanelError
from ..core.shell import DOMAIN, EMAIL
from ..mail import dns, history, postfix, reports, store, transport
from ..software import catalog
from ..system import jobs
from . import Extension, Raw

__all__ = ["EXT"]

EXT = Extension(
    "mail",
    "Mail",
    "mail",
    order=35,
    group="Server",
    glyph="✉",
    ui="mail",
    description="Send, receive and read mail for your domains, set up sign-in codes and security reports.",
)
_HOST = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$")
_IP = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")


def _m():
    return config.cfg["mail"]


def _dkim_available():
    return bool(postfix._bin("opendkim-genkey")) if postfix.supported() else False


# ---------------------------------------------------------------- status and setup
@EXT.route("status")
def status(p):
    st = transport.status()
    d = postfix.state() if postfix.supported() else {"domains": {}, "mailboxes": [], "aliases": {}}
    return {
        **st,
        "platform": plat.OS_NAME,
        "manageable": postfix.supported(),
        "root": plat.IS_ROOT,
        "hostname": transport.hostname(),
        "public_ip": _m().get("public_ip", ""),
        "dkim_installed": _dkim_available(),
        "domains": len(d["domains"]),
        "mailboxes": len(d["mailboxes"]),
        "aliases": len(d["aliases"]),
        "relay": bool((_m().get("relay") or {}).get("host")),
    }


@EXT.route("setup", write=True)
def setup(p):
    """Install the mail server if needed, then configure it."""
    if plat.IS_WIN:
        title, steps, env = catalog.install_plan("postfix")
    elif transport.local_installed():
        title, steps, env = "Configure the mail server", [catalog._mail_configure(), catalog._mail_ready()], {}
    else:
        title, steps, env = catalog.install_plan("postfix")
    j = jobs.start(title, steps, kind="install", env=env, ext="mail")
    return {"job": j.id, "title": title}


@EXT.route("dkim_setup", write=True)
def dkim_setup(p):
    if not postfix.supported():
        raise PanelError("DKIM signing through the panel needs Postfix on Linux", 501)
    if _dkim_available():
        title, steps, env = "Turn on DKIM signing", [catalog._dkim_configure()], {}
    else:
        title, steps, env = catalog.install_plan("opendkim")
    j = jobs.start(title, steps, kind="install", env=env, ext="mail")
    return {"job": j.id, "title": title}


@EXT.route("apply", write=True)
def apply(p):
    return {"text": postfix.configure()}


@EXT.route("checks")
def checks(p):
    if not postfix.supported():
        st = transport.status()
        return [
            {
                "id": "smtp",
                "title": "Mail sending",
                "level": "ok" if st["source"] != "none" else "bad",
                "detail": f"Through {st['host']}." if st["host"] else "No SMTP server is set. Fill one in under Settings > E-mail or install hMailServer.",
            }
        ]
    return postfix.checks(net=str(p.get("net", "")) in ("1", "true", True))


# ---------------------------------------------------------------- domains, mailboxes, aliases
@EXT.route("domains")
def domains(p):
    if not postfix.supported():
        return {"supported": False, "domains": [], "mailboxes": [], "aliases": []}
    d = postfix.state()
    return {
        "supported": True,
        "domains": [
            {
                "domain": k,
                "receive": v.get("receive", True),
                "dkim": bool(v.get("dkim")),
                "mailboxes": sum(1 for a in d["mailboxes"] if a.endswith("@" + k)),
                "host": dns.mail_host(k),
            }
            for k, v in sorted(d["domains"].items())
        ],
        "mailboxes": sorted(d["mailboxes"]),
        "aliases": [{"source": k, "target": v} for k, v in sorted(d["aliases"].items())],
    }


@EXT.route("domain_add", write=True)
def domain_add(p):
    return {"text": postfix.add_domain(p.get("domain"), p.get("receive", True) not in (False, "false", "0", 0))}


@EXT.route("domain_remove", write=True)
def domain_remove(p):
    return {"text": postfix.remove_domain(p.get("domain"))}


@EXT.route("mailbox_add", write=True)
def mailbox_add(p):
    return {"address": postfix.add_mailbox(p.get("address"))}


@EXT.route("mailbox_remove", write=True)
def mailbox_remove(p):
    return {"address": postfix.remove_mailbox(p.get("address"), p.get("purge") in (True, "true", "1", 1))}


@EXT.route("alias_add", write=True)
def alias_add(p):
    return {"source": postfix.add_alias(p.get("source"), p.get("target"))}


@EXT.route("alias_remove", write=True)
def alias_remove(p):
    postfix.remove_alias(p.get("source"))
    return {"ok": True}


@EXT.route("dns")
def dns_(p):
    domain = str(p.get("domain", "")).strip().lower()
    if not DOMAIN.match(domain):
        raise PanelError("domain must look like example.com")
    info = postfix.state()["domains"].get(domain, {}) if postfix.supported() else {}
    recs = dns.records(domain, postfix.dkim_value(domain) if postfix.supported() else "", info.get("receive", True))
    if str(p.get("check", "")) in ("1", "true", True):
        recs = dns.check(recs)
    return {"domain": domain, "records": recs}


@EXT.route("detect_ip", write=True)
def detect_ip(p):
    ip = dns.detect_public_ip()
    _m()["public_ip"] = ip
    config.save()
    return {"ip": ip}


# ---------------------------------------------------------------- reading, composing, sending
@EXT.route("folders")
def folders(p):
    return store.folders()


@EXT.route("messages")
def messages(p):
    return store.listing(str(p.get("box", "")), p.get("offset", 0), p.get("limit", 50), p.get("q", ""))


@EXT.route("message")
def message(p):
    return store.read(str(p.get("box", "")), str(p.get("key", "")))


@EXT.route("attachment")
def attachment(p):
    name, data = store.attachment(str(p.get("box", "")), str(p.get("key", "")), p.get("index", 0))
    return Raw(data, "application/octet-stream", filename=name)


@EXT.route("message_delete", write=True)
def message_delete(p):
    store.delete(str(p.get("box", "")), str(p.get("key", "")))
    return {"ok": True}


def _senders():
    """Addresses the person may send as: the panel's own sender, hosted mailboxes, aliases and any name at a hosted domain."""
    d = postfix.state() if postfix.supported() else {"domains": {}, "mailboxes": [], "aliases": {}}
    return transport.system_from().lower(), set(d["mailboxes"]) | set(d["aliases"]), set(d["domains"])


@EXT.route("senders")
def senders(p):
    sysf, known, doms = _senders()
    return {"system": sysf, "known": sorted(known), "domains": sorted(doms)}


@EXT.route("send", write=True)
def send(p):
    sender = str(p.get("from") or "").strip().lower() or transport.system_from().lower()
    sysf, known, doms = _senders()
    if not EMAIL.match(sender):
        raise PanelError("invalid sender address")
    if sender != sysf and sender not in known and sender.split("@")[1] not in doms:
        raise PanelError("you can send as the panel's address or as an address at a domain added on the Mail page")
    split = lambda v: [x.strip() for x in re.split(r"[,;\n]+", str(v or "")) if x.strip()]  # noqa: E731
    msg, s_addr, rcpts = transport.build(split(p.get("to")), p.get("subject"), p.get("body"), sender, cc=split(p.get("cc")), reply_to=p.get("reply_to") or None)
    transport.deliver(msg, s_addr, rcpts)
    try:
        store.save_sent(msg)
    except OSError:
        pass  # the message is out; only the local copy failed
    return {"message": f"Sent to {', '.join(rcpts)}. If it does not arrive, look under Queue and log."}


# ---------------------------------------------------------------- queue and log
@EXT.route("queue")
def queue(p):
    return {"text": postfix.queue()}


@EXT.route("flush", write=True)
def flush(p):
    postfix.flush_queue()
    return {"message": "Queue flush requested"}


@EXT.route("log")
def log(p):
    if not postfix.supported():
        raise PanelError("The mail log is read from Postfix on Linux", 501)
    return {"text": postfix.mail_log(int(p.get("lines") or 120))}


# ---------------------------------------------------------------- settings
@EXT.route("settings")
def settings(p):
    m, r = _m(), _m().get("relay") or {}
    return {
        "system_from": m.get("system_from", ""),
        "system_name": m.get("system_name", "whasp"),
        "hostname": m.get("hostname", ""),
        "public_ip": m.get("public_ip", ""),
        "relay": {"host": r.get("host", ""), "port": r.get("port", 587), "user": r.get("user", ""), "password_set": bool(r.get("password"))},
        "effective_from": transport.system_from(),
        "manageable": postfix.supported(),
    }


def _clean(v, limit=200):
    v = str(v or "").strip()
    if "\n" in v or "\r" in v or len(v) > limit:
        raise PanelError("values cannot contain line breaks")
    return v


@EXT.route("settings_save", write=True)
def settings_save(p):
    m = _m()
    if "system_from" in p:
        v = _clean(p["system_from"]).lower()
        if v and not EMAIL.match(v):
            raise PanelError("sender address must look like no-reply@example.com")
        m["system_from"] = v
    if "system_name" in p:
        v = re.sub(r'[<>"]', "", _clean(p["system_name"], 60))
        m["system_name"] = v or "whasp"
    if "hostname" in p:
        v = _clean(p["hostname"]).lower()
        if v and not DOMAIN.match(v):
            raise PanelError("mail server name must look like mail.example.com")
        m["hostname"] = v
    if "public_ip" in p:
        v = _clean(p["public_ip"])
        if v and not (_IP.match(v) and all(int(x) < 256 for x in v.split("."))):
            raise PanelError("public address must look like 203.0.113.10")
        m["public_ip"] = v
    if isinstance(p.get("relay"), dict):
        n, r = p["relay"], m.setdefault("relay", {})
        if "host" in n:
            v = _clean(n["host"])
            if v and not _HOST.match(v):
                raise PanelError("relay server must be a host name such as smtp.example.com")
            r["host"] = v
        if str(n.get("port", "")).strip():
            port = int(n["port"])
            if not 1 <= port <= 65535:
                raise PanelError("relay port must be 1-65535 (587 is usual)")
            r["port"] = port
        if "user" in n:
            r["user"] = _clean(n["user"])
        if n.get("password") and n["password"] != "<set>":
            r["password"] = _clean(n["password"])
        if n.get("clear_password"):
            r["password"] = ""
    config.save()
    note = ""
    managed = postfix.supported() and (postfix.state()["domains"] or m.get("hostname") or (m.get("relay") or {}).get("host"))
    if managed and plat.IS_ROOT and postfix._bin("postconf"):
        try:
            note = " " + postfix.configure().splitlines()[-1]
        except PanelError as e:
            note = " The mail server could not be updated: " + e.message
    return {"message": "Saved." + note}


# ---------------------------------------------------------------- security reports
def _days(p, default=7):
    try:
        days = int(p.get("days") or default)
    except (TypeError, ValueError):
        raise PanelError("days must be a number")
    if not 1 <= days <= 366:
        raise PanelError("days must be between 1 and 366")
    return days


@EXT.route("reports")
def reports_get(p):
    return {
        **reports.settings(),
        "default_to": ", ".join(reports.recipients()),
        "recent": history.panel_logins()[::-1][:50],
    }


@EXT.route("reports_save", write=True)
def reports_save(p):
    reports.save(p)
    return {"message": "Report settings saved"}


@EXT.route("report_send", write=True)
def report_send(p):
    return {"message": f"Report sent to {', '.join(reports.send_report(days=_days(p)))}"}


@EXT.route("report_pdf")
def report_pdf(p):
    return Raw(reports.pdf_report(_days(p)), "application/pdf", filename="access-report.pdf")
