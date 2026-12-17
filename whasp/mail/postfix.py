"""Postfix management (Linux): virtual domains, mailboxes, aliases, DKIM signing, smart-host relay, diagnostics.

Everything the panel writes lives in /etc/postfix/whasp (lookup tables read with `texthash:`, so no postmap step) and
/etc/opendkim/whasp. Mail for hosted domains is delivered to Maildir folders under /var/vmail by Postfix itself.
The panel's own list of domains, mailboxes and aliases is <config dir>/mail/state.json; `configure()` can always rebuild
the server side from it.
"""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import socket
import threading
from pathlib import Path

from ..core import config, plat
from ..core.errors import PanelError
from ..core.shell import DOMAIN, run

try:
    import pwd
except ImportError:  # Windows: the module is importable, nothing here runs there
    pwd = None

__all__ = [
    "VMAIL_ROOT",
    "add_alias",
    "add_domain",
    "add_mailbox",
    "apply_all",
    "checks",
    "configure",
    "dkim_enable",
    "dkim_value",
    "flush_queue",
    "mail_log",
    "mailbox_dir",
    "queue",
    "remove_alias",
    "remove_domain",
    "remove_mailbox",
    "state",
    "supported",
]

ETC = Path("/etc/postfix/whasp")
VMAIL_ROOT = Path("/var/vmail")
DKIM_ETC = Path("/etc/opendkim")
DKIM_CONF = Path("/etc/opendkim.conf")
SELECTOR = "whasp"
MARK = "# managed by whasp"
MILTER = "inet:127.0.0.1:8891"
LOCAL_PART = re.compile(r"^[a-z0-9][a-z0-9._+-]{0,63}$")
_lock = threading.RLock()


def supported():
    return plat.IS_LINUX


def _need():
    if not plat.IS_LINUX:
        raise PanelError(
            "Domains and mailboxes need Postfix on Linux. On Windows, manage hMailServer with its Administrator tool; "
            "the Mail page still sends, composes and reports through the SMTP server.",
            501,
        )
    if not plat.IS_ROOT:
        raise PanelError("Managing the mail server needs root: start the panel with sudo.", 403)
    if not _bin("postconf"):
        raise PanelError("Postfix is not installed. Use Set up mail server on the Mail page.", 409)


def _bin(name):
    return plat.which(name) or next((p for p in (f"/usr/sbin/{name}", f"/sbin/{name}", f"/usr/bin/{name}") if os.path.exists(p)), "")


def _run(*argv, timeout=30):
    return run([_bin(argv[0]) or argv[0], *argv[1:]], timeout=timeout)


_SASL_PKG = {"apt": "libsasl2-modules", "dnf": "cyrus-sasl-plain", "zypper": "cyrus-sasl-plain", "pacman": "cyrus-sasl", "apk": "cyrus-sasl"}
_SASL_INSTALL = {
    "apt": ["apt-get", "install", "-y", "libsasl2-modules"],
    "dnf": ["dnf", "install", "-y", "cyrus-sasl-plain"],
    "zypper": ["zypper", "--non-interactive", "install", "cyrus-sasl-plain"],
    "pacman": ["pacman", "-S", "--noconfirm", "cyrus-sasl"],
    "apk": ["apk", "add", "cyrus-sasl"],
}


def sasl_ready():
    """True when the SASL plain/login plugins Postfix needs to sign in to a relay are installed."""
    pats = ("/usr/lib*/sasl2/libplain.so*", "/usr/lib/*/sasl2/libplain.so*", "/usr/lib*/sasl2/liblogin.so*", "/usr/lib/*/sasl2/liblogin.so*")
    return any(glob.glob(x) for x in pats)


def _ensure_sasl(notes):
    if sasl_ready():
        return
    pm = plat.pkg_manager()
    cmd = _SASL_INSTALL.get(pm or "")
    if not cmd:
        raise PanelError("Postfix needs the SASL plain-text login plugin to sign in to the smart host. Install the package that provides it, then apply again.", 500)
    env_cmd = ["env", "DEBIAN_FRONTEND=noninteractive", *cmd] if pm == "apt" else cmd
    rc, out = run(env_cmd, timeout=240)
    if rc or not sasl_ready():
        raise PanelError(f"Could not install {_SASL_PKG[pm]}: {out.strip()[-200:]}", 500)
    notes.append(f"Installed {_SASL_PKG[pm]} so Postfix can sign in to the smart host.")


# ---------------------------------------------------------------- state
def _file():
    return config.HOME / "mail" / "state.json"


def state():
    try:
        d = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d.setdefault("domains", {})
    d.setdefault("mailboxes", [])
    d.setdefault("aliases", {})
    return d


def _save(d):
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    os.replace(tmp, f)


def _domain(v):
    v = str(v or "").strip().lower()
    if not DOMAIN.match(v):
        raise PanelError("domain must look like example.com")
    return v


def _address(v):
    v = str(v or "").strip().lower()
    local, _, dom = v.partition("@")
    if not LOCAL_PART.match(local) or not DOMAIN.match(dom):
        raise PanelError("address must look like name@example.com (letters, digits . _ + -)")
    return local, dom


def mailbox_dir(address):
    local, dom = _address(address)
    p = (VMAIL_ROOT / dom / local).resolve()
    if VMAIL_ROOT.resolve() not in p.parents:
        raise PanelError("invalid mailbox")
    return p


# ---------------------------------------------------------------- vmail user and table files
def _vmail():
    try:
        u = pwd.getpwnam("vmail")
    except KeyError:
        rc, out = _run("useradd", "--system", "--user-group", "--home-dir", str(VMAIL_ROOT), "--no-create-home", "--shell", "/usr/sbin/nologin", "vmail")
        if rc:
            raise PanelError("could not create the vmail user: " + out.strip()[:200], 500)
        u = pwd.getpwnam("vmail")
    VMAIL_ROOT.mkdir(parents=True, exist_ok=True)
    os.chown(VMAIL_ROOT, u.pw_uid, u.pw_gid)
    os.chmod(VMAIL_ROOT, 0o750)
    return u.pw_uid, u.pw_gid


def _write(path, text, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
    os.chmod(path, mode)


def _tables(d):
    recv = sorted(k for k, v in d["domains"].items() if v.get("receive", True))
    _write(ETC / "domains", "".join(f"{k} OK\n" for k in recv))
    boxes = [a for a in sorted(d["mailboxes"]) if a.split("@")[1] in recv]
    _write(ETC / "mailboxes", "".join(f"{a} {a.split('@')[1]}/{a.split('@')[0]}/\n" for a in boxes))
    _write(ETC / "aliases", "".join(f"{k} {v}\n" for k, v in sorted(d["aliases"].items())))
    r = config.cfg["mail"].get("relay") or {}
    _write(ETC / "sasl_passwd", f"[{r['host']}]:{int(r.get('port') or 587)} {r.get('user', '')}:{r.get('password', '')}\n" if r.get("host") and r.get("user") else "", 0o600)


def _postconf(settings):
    bad = []
    for k, v in settings.items():
        rc, out = _run("postconf", "-e", f"{k} = {v}")
        if rc:
            bad.append(f"{k}: {out.strip()[:120]}")
    if bad:
        raise PanelError("postconf failed: " + "; ".join(bad), 500)


def _current(key):
    return _run("postconf", "-h", key)[1].strip()


def _tls_files(host):
    live = Path("/etc/letsencrypt/live") / host
    c, k = live / "fullchain.pem", live / "privkey.pem"
    return (str(c), str(k)) if c.exists() and k.exists() else None


def configure():
    """Write the lookup tables and point Postfix at them. Safe to run any number of times. Returns a text report."""
    _need()
    with _lock:
        d, notes = state(), []
        uid, gid = _vmail()
        _tables(d)
        recv = [k for k, v in d["domains"].items() if v.get("receive", True)]
        mydest = {x.strip().lower() for x in re.split(r"[,\s]+", _current("mydestination")) if x.strip()}
        clash = sorted(set(recv) & mydest)
        if clash:
            raise PanelError(f"{', '.join(clash)} is also a local domain in Postfix (mydestination). Remove it there first.", 409)
        s = {
            "virtual_mailbox_domains": f"texthash:{ETC}/domains",
            "virtual_mailbox_maps": f"texthash:{ETC}/mailboxes",
            "virtual_alias_maps": f"texthash:{ETC}/aliases",
            "virtual_mailbox_base": str(VMAIL_ROOT),
            "virtual_uid_maps": f"static:{uid}",
            "virtual_gid_maps": f"static:{gid}",
            "virtual_minimum_uid": "1",
        }
        if _current("inet_protocols") == "all":
            s["inet_protocols"] = "ipv4"  # cloud servers rarely have IPv6; trying it first only delays delivery
        for k in ("smtp_tls_security_level", "smtpd_tls_security_level"):
            if not _current(k):
                s[k] = "may"
        m = config.cfg["mail"]
        host = m.get("hostname")
        if host:
            s["myhostname"] = host
            tls = _tls_files(host)
            if tls:
                s["smtpd_tls_cert_file"], s["smtpd_tls_key_file"] = tls
                notes.append(f"Using the Let's Encrypt certificate for {host}.")
        if recv and _current("inet_interfaces") in ("loopback-only", "localhost", "127.0.0.1"):
            s["inet_interfaces"] = "all"
            notes.append("Postfix now accepts mail from the internet on port 25 (inet_interfaces = all).")
        r = m.get("relay") or {}
        if r.get("host") and r.get("user"):
            _ensure_sasl(notes)
            port = int(r.get("port") or 587)
            s.update(
                relayhost=f"[{r['host']}]:{port}",
                smtp_sasl_auth_enable="yes",
                smtp_sasl_password_maps=f"texthash:{ETC}/sasl_passwd",
                smtp_sasl_security_options="noanonymous",
                smtp_tls_security_level="encrypt",
                smtp_tls_wrappermode="yes" if port == 465 else "no",
            )
            notes.append(f"Outgoing mail is relayed through {r['host']}:{port}.")
            d["relay_managed"] = True
        elif d.get("relay_managed"):  # only undo what the panel set
            s.update(relayhost="", smtp_sasl_auth_enable="no", smtp_sasl_password_maps="", smtp_tls_wrappermode="no", smtp_tls_security_level="may")
            d["relay_managed"] = False
        if any(v.get("dkim") for v in d["domains"].values()):
            s.update(smtpd_milters=MILTER, non_smtpd_milters="$smtpd_milters", milter_default_action="accept", milter_protocol="6")
        elif _current("smtpd_milters") == MILTER:
            s.update(smtpd_milters="", non_smtpd_milters="")
        _postconf(s)
        _save(d)
        rc, out = _run("postfix", "check")
        if rc:
            raise PanelError("postfix check failed: " + out.strip()[:300], 500)
        _reload()
        notes.append(f"{len(recv)} domain(s), {len(d['mailboxes'])} mailbox(es), {len(d['aliases'])} alias(es) applied.")
        return "\n".join(notes)


def _reload():
    rc, _ = _run("postfix", "reload")
    if rc:
        _run("systemctl", "enable", "--now", "postfix")
        _run("systemctl", "reload-or-restart", "postfix")


def apply_all():
    return configure()


# ---------------------------------------------------------------- domains, mailboxes, aliases
def add_domain(domain, receive=True):
    _need()
    domain = _domain(domain)
    with _lock:
        d = state()
        d["domains"].setdefault(domain, {"receive": bool(receive), "dkim": False})["receive"] = bool(receive)
        _save(d)
        note = configure()
        if _bin("opendkim-genkey"):
            note += "\n" + dkim_enable(domain)
        else:
            note += "\nDKIM signing is not installed yet: use Turn on DKIM signing so Gmail trusts your mail."
        return note


def remove_domain(domain):
    _need()
    domain = _domain(domain)
    with _lock:
        d = state()
        if domain not in d["domains"]:
            raise PanelError("unknown domain", 404)
        del d["domains"][domain]
        d["mailboxes"] = [a for a in d["mailboxes"] if a.split("@")[1] != domain]
        d["aliases"] = {k: v for k, v in d["aliases"].items() if k.split("@")[1] != domain}
        _save(d)
        if DKIM_ETC.exists():
            _dkim_tables(d)
        return configure() + "\nMail already stored under /var/vmail was kept."


def add_mailbox(address):
    _need()
    local, dom = _address(address)
    with _lock:
        d = state()
        if dom not in d["domains"] or not d["domains"][dom].get("receive", True):
            raise PanelError("add the domain first (with receiving turned on)")
        a = f"{local}@{dom}"
        if a in d["aliases"]:
            raise PanelError("an alias with that address exists; remove it first")
        if a not in d["mailboxes"]:
            d["mailboxes"].append(a)
        _save(d)
        _vmail()
        configure()
        return a


def remove_mailbox(address, purge=False):
    _need()
    local, dom = _address(address)
    a = f"{local}@{dom}"
    with _lock:
        d = state()
        if a not in d["mailboxes"]:
            raise PanelError("unknown mailbox", 404)
        d["mailboxes"].remove(a)
        _save(d)
        configure()
        if purge:
            p = mailbox_dir(a)
            if p.is_dir():
                shutil.rmtree(p)
        return a


def add_alias(source, target):
    _need()
    local, dom = _address(source)
    t = str(target or "").strip().lower()
    _address(t)
    src = f"{local}@{dom}"
    with _lock:
        d = state()
        if dom not in d["domains"] or not d["domains"][dom].get("receive", True):
            raise PanelError("add the domain first (with receiving turned on)")
        if src in d["mailboxes"]:
            raise PanelError("a mailbox with that address exists; remove it first")
        if t == src:
            raise PanelError("an alias cannot point at itself")
        d["aliases"][src] = t
        _save(d)
        configure()
        return src


def remove_alias(source):
    _need()
    local, dom = _address(source)
    with _lock:
        d = state()
        if d["aliases"].pop(f"{local}@{dom}", None) is None:
            raise PanelError("unknown alias", 404)
        _save(d)
        configure()


# ---------------------------------------------------------------- DKIM (opendkim)
def _dkim_tables(d):
    names = sorted(k for k, v in d["domains"].items() if v.get("dkim"))
    base = DKIM_ETC / "whasp"
    _write(base / "key.table", "".join(f"{SELECTOR}._domainkey.{n} {n}:{SELECTOR}:{DKIM_ETC}/keys/{n}/{SELECTOR}.private\n" for n in names))
    _write(base / "signing.table", "".join(f"*@{n} {SELECTOR}._domainkey.{n}\n" for n in names))
    _write(base / "trusted.hosts", "127.0.0.1\n::1\nlocalhost\n")


def _dkim_conf():
    if DKIM_CONF.exists() and MARK not in DKIM_CONF.read_text(errors="replace"):
        shutil.copy2(DKIM_CONF, DKIM_CONF.with_name("opendkim.conf.whasp-bak"))
    b = DKIM_ETC / "whasp"
    user = "opendkim"
    _write(
        DKIM_CONF,
        f"{MARK}\nSyslog yes\nUMask 007\nMode sv\nCanonicalization relaxed/simple\nOversignHeaders From\n"
        f"Socket inet:8891@127.0.0.1\nPidFile /run/opendkim/opendkim.pid\nUserID {user}\n"
        f"KeyTable refile:{b}/key.table\nSigningTable refile:{b}/signing.table\n"
        f"InternalHosts refile:{b}/trusted.hosts\nExternalIgnoreList refile:{b}/trusted.hosts\n",
    )


def _chown_dkim():
    try:
        u = pwd.getpwnam("opendkim")
    except KeyError:
        return
    for root, dirs, files in os.walk(DKIM_ETC):
        for n in dirs + files:
            try:
                os.chown(os.path.join(root, n), u.pw_uid, u.pw_gid)
            except OSError:
                pass
    os.chown(DKIM_ETC, u.pw_uid, u.pw_gid)


def dkim_enable(domain):
    """Create a 2048-bit key for the domain (once), wire opendkim and Postfix together, restart both."""
    _need()
    domain = _domain(domain)
    if not _bin("opendkim-genkey"):
        raise PanelError("opendkim is not installed: use Turn on DKIM signing on the Mail page", 409)
    with _lock:
        d = state()
        if domain not in d["domains"]:
            raise PanelError("unknown domain", 404)
        kd = DKIM_ETC / "keys" / domain
        if not (kd / f"{SELECTOR}.private").exists():
            kd.mkdir(parents=True, exist_ok=True)
            rc, out = _run("opendkim-genkey", "-b", "2048", "-s", SELECTOR, "-d", domain, "-D", str(kd), timeout=60)
            if rc:
                raise PanelError("could not create the DKIM key: " + out.strip()[:200], 500)
        os.chmod(kd / f"{SELECTOR}.private", 0o600)
        d["domains"][domain]["dkim"] = True
        _save(d)
        _dkim_tables(d)
        _dkim_conf()
        _chown_dkim()
        _run("systemctl", "enable", "opendkim")
        rc, out = _run("systemctl", "restart", "opendkim", timeout=60)
        if rc:
            raise PanelError("opendkim would not start: " + out.strip()[:200], 500)
        configure()
        return f"DKIM signing is on for {domain}. Publish the DKIM record shown under DNS records."


def dkim_value(domain):
    """TXT value of the domain's public key, or ''."""
    f = DKIM_ETC / "keys" / domain / f"{SELECTOR}.txt"
    try:
        parts = re.findall(r'"([^"]*)"', f.read_text(errors="replace"))
    except OSError:
        return ""
    return "".join(parts)


# ---------------------------------------------------------------- diagnostics, queue, log
def _check(id, title, level, detail):
    return {"id": id, "title": title, "level": level, "detail": detail}


def checks(net=False):
    out = []
    if not _bin("postconf"):
        return [_check("postfix", "Postfix", "bad", "Not installed. Use Set up mail server.")]
    rc, active = _run("systemctl", "is-active", "postfix")
    out.append(_check("postfix", "Postfix service", "ok" if active.strip() == "active" else "bad", active.strip() or "unknown"))
    out.append(_check("port25", "Listening on port 25", "ok" if socket_open("127.0.0.1", 25) else "bad", "The panel connected to 127.0.0.1:25." if socket_open("127.0.0.1", 25) else "Nothing answers on 127.0.0.1:25."))
    d = state()
    recv = [k for k, v in d["domains"].items() if v.get("receive", True)]
    iface = _current("inet_interfaces")
    if recv:
        out.append(_check("iface", "Accepts mail from the internet", "ok" if iface == "all" else "bad", f"inet_interfaces = {iface}. Press Apply settings to fix."))
    host = _current("myhostname")
    out.append(
        _check(
            "hostname",
            "Mail server name (HELO)",
            "ok" if "." in host and not host.endswith((".localdomain", ".local", ".internal")) and not _is_ip(host) else "warn",
            f"{host}. Set a real name such as mail.example.com under Mail > Settings, with an A record pointing here.",
        )
    )
    out.append(_check("ip", "Public IP address known", "ok" if config.cfg["mail"].get("public_ip") else "warn", config.cfg["mail"].get("public_ip") or "Used for the SPF record. Detect it under Mail > Settings."))
    dk = [k for k, v in d["domains"].items() if v.get("dkim")]
    if d["domains"]:
        if dk:
            st = _run("systemctl", "is-active", "opendkim")[1].strip()
            out.append(_check("dkim", "DKIM signing", "ok" if st == "active" else "bad", f"opendkim is {st or 'unknown'} for {', '.join(dk)}."))
        else:
            out.append(_check("dkim", "DKIM signing", "warn", "Off. Gmail and most providers treat unsigned mail as suspicious."))
    relay = config.cfg["mail"].get("relay") or {}
    if relay.get("host"):
        out.append(_check("relay", "Smart host", "ok", f"Outgoing mail goes through {relay['host']}."))
        if relay.get("user") and not sasl_ready():
            out.append(_check("sasl", "Smart host sign-in support", "bad", "The SASL plain-text plugin is missing. Press Apply settings and it is installed."))
    if net:
        ok = socket_open("gmail-smtp-in.l.google.com", 25, 6)
        out.append(
            _check(
                "out25",
                "Outgoing port 25",
                "ok" if ok else ("ok" if relay.get("host") else "bad"),
                "Reached Gmail's mail server on port 25."
                if ok
                else (
                    "Direct delivery is blocked, but the smart host is used instead."
                    if relay.get("host")
                    else "Blocked. Oracle Cloud, AWS, Azure, Google Cloud and many home networks block outgoing port 25. Set a smart host under Mail > Settings (any SMTP service on port 587)."
                ),
            )
        )
    try:
        q = queue()
    except PanelError as e:
        q = e.message
    out.append(_check("queue", "Mail queue", "ok" if "empty" in q.lower() else "warn", q.strip().splitlines()[-1] if q.strip() else "unknown"))
    return out


def _is_ip(v):
    try:
        socket.inet_aton(v)
        return True
    except OSError:
        return False


def socket_open(host, port, timeout=1.0):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def queue():
    _need()
    return _run("postqueue", "-p")[1][-8000:] or "Mail queue is empty"


def flush_queue():
    _need()
    rc, out = _run("postqueue", "-f")
    if rc:
        raise PanelError(out.strip()[:200] or "could not flush the queue", 500)


def mail_log(lines=120):
    for f in ("/var/log/mail.log", "/var/log/maillog"):
        p = Path(f)
        if p.is_file():
            try:
                with open(p, "rb") as h:
                    h.seek(0, 2)
                    h.seek(max(0, h.tell() - 200 * lines))
                    return "\n".join(h.read().decode(errors="replace").splitlines()[-lines:])
            except OSError as e:
                raise PanelError(f"cannot read {f}: {e.strerror}", 403)
    rc, out = run(["journalctl", "-u", "postfix", "-u", "postfix@-", "-n", str(lines), "--no-pager"], timeout=20)
    return out if out.strip() else "No mail log found."
