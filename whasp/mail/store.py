"""Mailbox storage: list, read and delete messages in Maildir folders (hosted mailboxes and the panel's Sent folder).

Message files are only ever renamed or deleted, never rewritten, so they keep the owner Postfix gave them.
Message bodies are returned as plain text. HTML is reduced to text and never sent to the browser as markup.
"""

from __future__ import annotations

import html
import os
import re
import secrets
import socket
import time
from email import policy
from email.parser import BytesHeaderParser, BytesParser
from email.utils import parsedate_to_datetime

from ..core import config
from ..core.errors import PanelError
from . import postfix

__all__ = ["attachment", "counts", "delete", "folders", "listing", "read", "save_sent"]

SENT = "sent"
KEY = re.compile(r"^[A-Za-z0-9._,=+%@!-]{1,200}$")
CAP = 2000  # newest messages considered for a search
_TAGS = re.compile(r"(?s)<(script|style)\b.*?</\1\s*>|<!--.*?-->")
_BR = re.compile(r"(?i)<\s*(br|/p|/div|/tr|/li|/h[1-6])\b[^>]*>")


def _root(box):
    if box == SENT:
        p = config.HOME / "mail" / SENT
        for d in ("cur", "new", "tmp"):
            (p / d).mkdir(parents=True, exist_ok=True)
        return p
    if box not in postfix.state()["mailboxes"]:
        raise PanelError("unknown mailbox", 404)
    return postfix.mailbox_dir(box)


def _files(root):
    """[(path, key, flags, mtime)] for every message in new/ and cur/."""
    out = []
    for sub in ("new", "cur"):
        d = root / sub
        try:
            with os.scandir(d) as it:
                for e in it:
                    if e.is_file(follow_symlinks=False) and not e.name.startswith("."):
                        key, _, info = e.name.partition(":")
                        flags = info.split(",", 1)[1] if info.startswith("2,") else ""
                        out.append((e.path, key, flags if sub == "cur" else "", e.stat().st_mtime))
        except OSError:
            continue
    return out


def _find(root, key):
    if not KEY.match(str(key or "")):
        raise PanelError("invalid message")
    for path, k, flags, _ in _files(root):
        if k == key:
            return path, flags
    raise PanelError("message not found", 404)


def counts(box):
    root = _root(box)
    f = _files(root)
    return {"total": len(f), "unread": sum(1 for x in f if "S" not in x[2])}


def folders():
    out = [{"box": SENT, "label": "Sent from the panel", **counts(SENT)}]
    if postfix.supported():
        for a in postfix.state()["mailboxes"]:
            try:
                out.append({"box": a, "label": a, **counts(a)})
            except (PanelError, OSError):
                out.append({"box": a, "label": a, "total": 0, "unread": 0})
    return out


def _ts(msg, fallback):
    try:
        return int(parsedate_to_datetime(str(msg["Date"])).timestamp())
    except (TypeError, ValueError, AttributeError, IndexError):
        return int(fallback)


def _head(path, key, flags, mtime):
    try:
        with open(path, "rb") as f:
            m = BytesHeaderParser(policy=policy.default).parse(f)
        g = lambda h: str(m[h] or "")[:300]  # noqa: E731
        return {"key": key, "from": g("From"), "to": g("To"), "subject": g("Subject") or "(no subject)", "date": _ts(m, mtime), "size": os.path.getsize(path), "seen": "S" in flags}
    except (OSError, ValueError, LookupError):
        return {"key": key, "from": "", "to": "", "subject": "(unreadable message)", "date": int(mtime), "size": 0, "seen": True}


def listing(box, offset=0, limit=50, q=""):
    root = _root(box)
    files = sorted(_files(root), key=lambda x: x[3], reverse=True)
    q = str(q or "").strip().lower()
    limit = max(1, min(int(limit or 50), 200))
    offset = max(0, int(offset or 0))
    if q:
        rows = [r for r in (_head(*f) for f in files[:CAP]) if q in (r["from"] + " " + r["to"] + " " + r["subject"]).lower()]
        total = len(rows)
        rows = rows[offset : offset + limit]
    else:
        total = len(files)
        rows = [_head(*f) for f in files[offset : offset + limit]]
    rows.sort(key=lambda r: r["date"], reverse=True)
    return {"items": rows, "total": total}


def _text(msg):
    body = msg.get_body(preferencelist=("plain", "html"))
    if body is None:
        return "", False
    try:
        text = body.get_content()
    except (LookupError, ValueError):
        text = body.get_payload(decode=True).decode("utf-8", "replace") if body.get_payload() else ""
    if body.get_content_type() == "text/html":
        text = _BR.sub("\n", _TAGS.sub("", text))
        text = html.unescape(re.sub(r"<[^>]+>", "", text))
        text = re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()
        return text, True
    return text, False


def _attachments(msg):
    out = []
    for i, p in enumerate(msg.iter_attachments()):
        data = p.get_payload(decode=True) or b""
        out.append({"index": i, "name": p.get_filename() or f"attachment-{i + 1}", "type": p.get_content_type(), "size": len(data)})
    return out


def _mark_seen(path, flags):
    if "S" in flags and "/cur/" in path.replace("\\", "/"):
        return
    d, name = os.path.split(path)
    base = name.partition(":")[0]
    root = os.path.dirname(d)
    new_flags = "".join(sorted(set(flags) | {"S"}))
    try:
        os.rename(path, os.path.join(root, "cur", f"{base}:2,{new_flags}"))
    except OSError:
        pass  # read-only mailbox: the message still opens


def read(box, key, mark=True):
    root = _root(box)
    path, flags = _find(root, key)
    try:
        with open(path, "rb") as f:
            msg = BytesParser(policy=policy.default).parse(f)
    except OSError as e:
        raise PanelError(f"cannot read the message: {e.strerror}", 500)
    text, was_html = _text(msg)
    g = lambda h: str(msg[h] or "")  # noqa: E731
    out = {
        "key": key,
        "from": g("From"),
        "to": g("To"),
        "cc": g("Cc"),
        "subject": g("Subject") or "(no subject)",
        "date": _ts(msg, os.path.getmtime(path)),
        "message_id": g("Message-ID"),
        "auth": g("Authentication-Results")[:400],
        "text": text[:200_000],
        "html_only": was_html,
        "attachments": _attachments(msg),
    }
    if mark and box != SENT:
        _mark_seen(path, flags)
    return out


def attachment(box, key, index):
    path, _ = _find(_root(box), key)
    with open(path, "rb") as f:
        msg = BytesParser(policy=policy.default).parse(f)
    parts = list(msg.iter_attachments())
    try:
        p = parts[int(index)]
    except (ValueError, IndexError):
        raise PanelError("attachment not found", 404)
    return p.get_filename() or "attachment", p.get_payload(decode=True) or b""


def delete(box, key):
    path, _ = _find(_root(box), key)
    try:
        os.unlink(path)
    except OSError as e:
        raise PanelError(f"cannot delete: {e.strerror}", 500)


def save_sent(msg):
    """Keep a copy of a message the panel sent."""
    root = _root(SENT)
    name = f"{int(time.time())}.M{os.getpid()}R{secrets.token_hex(4)}.{re.sub(r'[^A-Za-z0-9-]', '', socket.gethostname()) or 'host'}"
    tmp = root / "tmp" / name
    tmp.write_bytes(msg.as_bytes())
    os.replace(tmp, root / "cur" / f"{name}:2,S")
