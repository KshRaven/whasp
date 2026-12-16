"""Mail commands: status, send, report."""

from __future__ import annotations

import sys
from pathlib import Path

from ...core import config
from ...core.errors import PanelError
from ...mail import reports, transport

__all__ = ["cmd_mail"]


def cmd_mail(a):
    config.reload()
    try:
        if a.action == "status":
            s = transport.status()
            print(f"Sends through : {s['source']} {s['host']}".rstrip())
            print(f"Sends as      : {s['from']}")
            r = reports.settings()
            print(f"Alerts        : {r['login']}")
            print(f"Access report : {r['digest']}")
        elif a.action == "send":
            if not a.to:
                sys.exit("add a recipient: whasp mail send you@example.com")
            transport.send(a.to, a.subject or "Test message", a.body or "Sent by whasp.", sender=a.sender)
            print(f"Sent to {a.to}")
        elif a.pdf:
            Path(a.pdf).write_bytes(reports.pdf_report(a.days or 7))
            print(f"Saved {a.pdf}")
        else:
            print(f"Report sent to {', '.join(reports.send_report(a.to, a.days))}")
    except PanelError as e:
        sys.exit(e.message)
    except OSError as e:
        sys.exit(str(e))
