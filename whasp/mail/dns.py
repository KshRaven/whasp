"""DNS records a mail domain needs, and a live check against public DNS. Standard library only, works on any OS."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request

from ..core import config
from ..core.errors import PanelError

__all__ = ["check", "detect_public_ip", "mail_host", "records"]

DOH = "https://dns.google/resolve"
IP_URLS = ("https://api.ipify.org", "https://ifconfig.me/ip")
_IPV4 = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")


def mail_host(domain):
    return config.cfg["mail"].get("hostname") or "mail." + domain


def detect_public_ip():
    """Ask a public echo service for this server's address (only when the person presses the button)."""
    for url in IP_URLS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "whasp"})
            with urllib.request.urlopen(req, timeout=6) as r:  # noqa: S310 (fixed https URLs)
                ip = r.read(64).decode().strip()
            if _IPV4.match(ip):
                return ip
        except (OSError, ValueError):
            continue
    raise PanelError("could not detect the public address; type it in under Mail > Settings", 502)


def records(domain, dkim_value="", receive=True):
    """The records to create at the domain's DNS host. `dkim_value` is the TXT value of the signing key, if any."""
    host, ip = mail_host(domain), config.cfg["mail"].get("public_ip", "")
    spf = "v=spf1 mx " + (f"ip4:{ip} " if ip else "") + "~all"
    out = []
    if receive:
        out.append({"type": "MX", "host": domain, "value": host, "prio": 10, "note": "Where mail for this domain is delivered."})
    out.append(
        {
            "type": "A",
            "host": host,
            "value": ip or "(this server's public IP address)",
            "note": "The mail server's own name. Must point at this machine and not sit behind a proxy (grey cloud on Cloudflare).",
        }
    )
    out.append({"type": "TXT", "host": domain, "value": spf, "note": "SPF: which servers may send mail for the domain."})
    out.append(
        {
            "type": "TXT",
            "host": "whasp._domainkey." + domain,
            "value": dkim_value or "(turn on DKIM signing first)",
            "note": "DKIM: public key that proves the mail was signed by this server.",
        }
    )
    out.append(
        {
            "type": "TXT",
            "host": "_dmarc." + domain,
            "value": "v=DMARC1; p=none; adkim=r; aspf=r",
            "note": "DMARC: start with p=none, move to quarantine once reports look clean.",
        }
    )
    out.append(
        {
            "type": "PTR",
            "host": ip or "(public IP)",
            "value": host,
            "note": "Reverse DNS. Set at your hosting provider, not at the DNS host. Gmail may spam-folder mail without it.",
        }
    )
    return out


def _doh(name, rtype):
    q = urllib.parse.urlencode({"name": name, "type": rtype})
    req = urllib.request.Request(f"{DOH}?{q}", headers={"Accept": "application/dns-json", "User-Agent": "whasp"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:  # noqa: S310 (fixed https URL)
            data = json.load(r)
    except (OSError, ValueError) as e:
        raise PanelError(f"could not reach public DNS ({type(e).__name__})", 502)
    return [a.get("data", "") for a in data.get("Answer") or [] if a.get("data")]


def _norm(v):
    return re.sub(r'["\s]', "", str(v)).lower().rstrip(".")


def check(recs):
    """Add `found` (list of strings) and `ok` (True/False/None) to every record that can be looked up."""
    out = []
    for r in recs:
        r = dict(r)
        if r["type"] == "PTR" or "(" in r["value"] or "(" in r["host"]:
            r["ok"], r["found"] = None, []
            out.append(r)
            continue
        found = _doh(r["host"], r["type"])
        want = _norm(r["value"])
        if r["type"] == "MX":
            got = [_norm(f.split(None, 1)[-1]) for f in found]
            r["ok"] = want in got
        elif r["type"] == "A":
            r["ok"] = want in [_norm(f) for f in found]
        else:
            r["ok"] = any(want in _norm(f) for f in found)
            if not r["ok"] and r["host"].startswith("_dmarc."):
                r["ok"] = any(_norm(f).startswith("v=dmarc1") for f in found)
            if not r["ok"] and r["value"].startswith("v=spf1"):  # any SPF that lets this server send is fine
                r["ok"] = any(_norm(f).startswith("v=spf1") and ("mx" in f or "ip4:" in f or "include:" in f) for f in found)
        r["found"] = found
        out.append(r)
    return out
