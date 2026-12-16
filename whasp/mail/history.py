"""Sign-in history. Panel sign-ins are recorded here; SSH and Remote Desktop sign-ins are read from the system."""

from __future__ import annotations

import json
import os
import re
import threading
import time

from ..core import config, plat
from ..core.shell import run

__all__ = ["device", "panel_logins", "record", "system_logins"]

KEEP = 2000
_lock = threading.Lock()
_OS = (
    ("iPhone", "iOS"),
    ("iPad", "iPadOS"),
    ("Android", "Android"),
    ("Windows", "Windows"),
    ("Mac OS X", "macOS"),
    ("CrOS", "ChromeOS"),
    ("Linux", "Linux"),
)
_BROWSER = (
    ("Edg", "Edge"),
    ("OPR", "Opera"),
    ("Firefox", "Firefox"),
    ("Chrome", "Chrome"),
    ("Safari", "Safari"),
    ("curl", "curl"),
    ("python", "Python client"),
)
_ACCEPTED = re.compile(r"Accepted (\S+) for (\S+) from (\S+) port \d+(?: ssh2)?(?:: (.*))?")


def _file():
    return config.LOGDIR / "logins.jsonl"


def device(ua):
    ua = str(ua or "")[:400]
    osname = next((n for k, n in _OS if k in ua), "")
    browser = next((n for k, n in _BROWSER if k in ua), "")
    if browser and osname:
        kind = "phone" if ("Mobi" in ua or "iPhone" in ua) else "tablet" if "iPad" in ua else "computer"
        return f"{browser} on {osname} ({kind})"
    return browser or osname or "unknown device"


def panel_logins(since=0):
    try:
        lines = _file().read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            e = json.loads(line)
            if e["ts"] >= since:
                out.append(e)
        except (ValueError, KeyError, TypeError):
            pass
    return out


def record(ip, ua, user, mfa):
    """Store one panel sign-in. 'new' marks an address and device pair not seen before."""
    with _lock:
        past = panel_logins()
        dev = device(ua)
        entry = {
            "ts": int(time.time()),
            "source": "panel",
            "user": user,
            "ip": ip,
            "device": dev,
            "method": "password + code" if mfa else "password",
            "new": bool(past) and not any(e.get("ip") == ip and e.get("device") == dev for e in past),
        }
        days = config.cfg.get("audit_retention_days", 90)
        if days:
            past = [e for e in past if e["ts"] >= entry["ts"] - days * 86400]
        rows = (past + [entry])[-KEEP:]
        config.LOGDIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = _file().with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(e) + "\n" for e in rows))
        os.replace(tmp, _file())
    return entry


def _entry(ts, user, ip, method, dev):
    return {"ts": int(ts), "source": "system", "user": user, "ip": ip, "device": dev, "method": method, "new": False}


def _linux(since):
    args = ["journalctl", "-q", "--no-pager", "-o", "short-unix", "--since", f"@{int(since)}"]
    code, out = run(args + ["_COMM=sshd", "_COMM=sshd-session"])
    rows = []
    if code == 0:
        for line in out.splitlines():
            m = _ACCEPTED.search(line)
            if not m:
                continue
            try:
                ts = float(line.split()[0])
            except ValueError:
                continue
            rows.append(_entry(ts, m[2], m[3], f"SSH {m[1]}", m[4] or "SSH client"))
    return rows


_PS = r"""$ErrorActionPreference='SilentlyContinue'
$from=[DateTimeOffset]::FromUnixTimeSeconds(SINCE).LocalDateTime
function row($e,$u,$ip,$m){ '{0}|{1}|{2}|{3}' -f ([DateTimeOffset]$e.TimeCreated).ToUnixTimeSeconds(),$u,$ip,$m }
Get-WinEvent -FilterHashtable @{LogName='OpenSSH/Operational';StartTime=$from} -MaxEvents 500 | ForEach-Object {
  if($_.Message -match 'Accepted (\S+) for (\S+) from (\S+)'){ row $_ $Matches[2] $Matches[3] ('SSH '+$Matches[1]) } }
Get-WinEvent -FilterHashtable @{LogName='Security';Id=4624;StartTime=$from} -MaxEvents 2000 | ForEach-Object {
  if($_.Properties[8].Value -eq 10){ row $_ $_.Properties[5].Value $_.Properties[18].Value 'Remote Desktop' } }
exit 0"""


def _windows(since):
    code, out = run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS.replace("SINCE", str(int(since)))])
    rows = []
    for line in out.splitlines() if code == 0 else ():
        p = line.strip().split("|")
        if len(p) == 4 and p[0].isdigit():
            rows.append(_entry(p[0], p[1], p[2], p[3], "Remote Desktop" if p[3] == "Remote Desktop" else "SSH client"))
    return rows


def system_logins(since):
    """SSH / Remote Desktop sign-ins since a Unix time. Empty when the logs cannot be read."""
    try:
        rows = _windows(since) if plat.IS_WIN else _linux(since)
    except Exception:
        return []
    return sorted(rows, key=lambda e: e["ts"])
