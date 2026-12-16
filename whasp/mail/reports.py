"""E-mail alerts for sign-ins and weekly or monthly access reports."""

from __future__ import annotations

import json
import os
import socket
import threading
import time

from ..core import audit, config
from ..core.errors import PanelError
from ..core.shell import EMAIL
from . import history, pdf, transport

__all__ = ["compose", "on_login", "pdf_report", "save", "send_report", "settings", "start", "tick"]

PERIODS = {"weekly": 7, "monthly": 30}
DEFAULTS = {"to": "", "login": "off", "digest": "off", "pdf": True, "system_logins": True}
RETRY = 3600
_lock = threading.RLock()
_started = False
_retry_at = 0


def settings():
    return {**DEFAULTS, **(config.cfg["mail"].get("reports") or {})}


def recipients(to=None):
    raw = to or settings()["to"] or config.cfg["mfa"].get("email") or config.cfg.get("email") or ""
    out = [a.strip() for a in str(raw).replace(";", ",").split(",") if a.strip()]
    if any(not EMAIL.match(a) for a in out):
        raise PanelError("invalid report address")
    return out


def _state_file():
    return config.LOGDIR / "reports.json"


def _state():
    try:
        return json.loads(_state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _set_state(**kw):
    with _lock:
        data = {**_state(), **kw}
        config.LOGDIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = _state_file().with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, _state_file())


def _flag(value):
    return value not in (False, None, "", "0", "false", "off", 0)


def save(params):
    old = settings()
    new = dict(old)
    if "to" in params:
        new["to"] = ", ".join(recipients(params["to"])) if str(params["to"]).strip() else ""
    for key, allowed in (("login", ("off", "new", "all")), ("digest", ("off", *PERIODS))):
        if key in params:
            if params[key] not in allowed:
                raise PanelError(f"{key} must be one of: {', '.join(allowed)}")
            new[key] = params[key]
    for key in ("pdf", "system_logins"):
        if key in params:
            new[key] = _flag(params[key])
    if (new["login"] != "off" or new["digest"] != "off") and not recipients(new["to"]):
        raise PanelError("enter the address that should receive the reports")
    config.cfg["mail"]["reports"] = new
    config.save()
    if new["digest"] != old["digest"]:
        _set_state(last_digest=int(time.time()))
    if new["login"] == "off":
        _set_state(last_system=0)
    return new


def _when(ts):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def _line(e):
    return (
        f"{_when(e['ts'])}  {str(e.get('user', '')):<16.16} {str(e.get('ip', '')):<39.39} "
        f"{str(e.get('method', '')):<22.22} {str(e.get('device', ''))[:56]}"
    )


def _header():
    return f"{'Time':<19}  {'User':<16} {'From':<39} {'Method':<22} Device"


def _send_alert(entry):
    try:
        host = socket.gethostname()
        new = " (new address or device)" if entry.get("new") else ""
        body = (
            f"A sign-in to {host} was recorded{new}.\n\n"
            f"Time:   {_when(entry['ts'])} {time.strftime('%Z')}\nUser:   {entry['user']}\nFrom:   {entry['ip']}\n"
            f"Device: {entry['device']}\nMethod: {entry['method']}\n\n"
            "If this was not you, change the password and review two-step sign-in in Settings.\n"
        )
        transport.send(recipients(), f"Sign-in on {host}: {entry['user']} from {entry['ip']}", body)
    except Exception as e:
        audit.applog(f"sign-in alert not sent: {getattr(e, 'message', e)}")


def on_login(ip, ua, user, mfa):
    """Record a panel sign-in and mail an alert when subscribed. Never blocks or fails the sign-in."""
    try:
        entry = history.record(ip, ua, user, mfa)
        mode = settings()["login"]
        if mode == "all" or (mode == "new" and entry["new"]):
            threading.Thread(target=_send_alert, args=(entry,), daemon=True).start()
    except Exception as e:
        audit.applog(f"sign-in not recorded: {e}")


def collect(days):
    since = int(time.time()) - days * 86400
    rows = history.panel_logins(since)
    if settings()["system_logins"]:
        rows += history.system_logins(since)
    failed = [e for e in audit.tail(5000) if e.get("event") == "auth_fail" and e.get("ts", 0) >= since]
    return since, sorted(rows, key=lambda e: e["ts"], reverse=True), failed


def compose(days):
    """Return (subject, text body, report lines)."""
    since, rows, failed = collect(days)
    host = socket.gethostname()
    sources = {}
    for e in failed:
        sources[e.get("ip", "?")] = sources.get(e.get("ip", "?"), 0) + 1
    summary = [
        f"Server: {host}",
        f"Period: {_when(since)} to {_when(time.time())} {time.strftime('%Z')}",
        f"Successful sign-ins: {len(rows)}",
        f"Distinct addresses: {len({e.get('ip') for e in rows})}",
        f"Failed panel attempts: {len(failed)}",
    ]
    fails = [f"  {ip}: {n}" for ip, n in sorted(sources.items(), key=lambda kv: -kv[1])[:20]]
    lines = summary + ["", "Sign-ins", _header(), "-" * pdf.COLS] + [_line(e) for e in rows]
    lines += ["", "Failed attempts by address"] + (fails or ["  none"])
    recent = [_line(e) for e in rows[:25]]
    body = "\n".join(summary + ["", "Recent sign-ins:"] + (recent or ["  none"]) + [""])
    return f"Access report for {host}: {len(rows)} sign-in(s) in {days} days", body, lines


def pdf_report(days):
    _, _, lines = compose(days)
    return pdf.render(f"Access report: {socket.gethostname()}", lines)


def send_report(to=None, days=None):
    days = int(days or PERIODS.get(settings()["digest"], 7))
    if not 1 <= days <= 366:
        raise PanelError("days must be between 1 and 366")
    rcpts = recipients(to)
    if not rcpts:
        raise PanelError("enter the address that should receive the report")
    subject, body, lines = compose(days)
    files = []
    if settings()["pdf"]:
        name = f"access-report-{time.strftime('%Y-%m-%d')}.pdf"
        files.append((name, pdf.render(f"Access report: {socket.gethostname()}", lines), "application/pdf"))
    transport.send(rcpts, subject, body, attachments=files)
    return rcpts


def _system_alerts(now):
    last = _state().get("last_system") or 0
    if not last:
        _set_state(last_system=int(now))
        return
    rows = [e for e in history.system_logins(last) if e["ts"] > last]
    if not rows:
        return
    _set_state(last_system=rows[-1]["ts"])
    known = {e.get("ip") for e in history.system_logins(now - 30 * 86400) if e["ts"] <= last}
    for e in rows[-10:]:
        e["new"] = e["ip"] not in known
        if settings()["login"] == "all" or e["new"]:
            _send_alert(e)


def tick(now=None):
    """Run whatever is due. Returns True when a scheduled report was sent."""
    global _retry_at
    now = now or time.time()
    s = settings()
    if s["login"] != "off" and s["system_logins"]:
        _system_alerts(now)
    if s["digest"] not in PERIODS or now < _retry_at:
        return False
    with _lock:
        last = _state().get("last_digest") or 0
        if not last:
            _set_state(last_digest=int(now))
            return False
        if now - last < PERIODS[s["digest"]] * 86400:
            return False
        try:
            send_report()
        except PanelError as e:
            _retry_at = now + RETRY
            audit.applog(f"scheduled report not sent: {e.message}")
            return False
        _set_state(last_digest=int(now))
    return True


def _loop():
    while True:
        time.sleep(60)
        try:
            tick()
        except Exception as e:
            audit.applog(f"report scheduler: {e}")


def start():
    global _started
    if not _started:
        _started = True
        threading.Thread(target=_loop, name="whasp-reports", daemon=True).start()
