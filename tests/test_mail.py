"""Mail, sign-in history, reports and upgrades. Runs on Linux and Windows without a mail server."""

from __future__ import annotations

import copy, json, time, unittest

from helpers import config, http, jhttp, start
import helpers  # noqa: F401  (sets WHASP_HOME to a throwaway folder before whasp is imported)
from whasp.auth import mfa
from whasp.core import audit
from whasp.core.errors import PanelError
from whasp.mail import history, pdf, reports, transport

UA = "Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Chrome/130.0 Safari/537.36"


class Base(unittest.TestCase):
    def setUp(self):
        start()
        self.saved = copy.deepcopy({k: config.cfg[k] for k in ("mail", "smtp")})
        self.sent = []
        self._send = transport.send
        transport.send = lambda to, subject, body, sender=None, **kw: self.sent.append((to, subject, body, kw))
        for f in (history._file(), reports._state_file()):
            f.unlink(missing_ok=True)

    def tearDown(self):
        transport.send = self._send
        config.cfg.update(self.saved)
        config.save()


class Messages(unittest.TestCase):
    def test_build(self):
        msg, sender, rcpts = transport.build("a@example.com", "Hi", "Body", "hr@example.org", cc="b@example.com")
        self.assertEqual((sender, rcpts), ("hr@example.org", ["a@example.com", "b@example.com"]))
        self.assertEqual(msg["Subject"], "Hi")

    def test_header_injection_refused(self):
        with self.assertRaises(PanelError):
            transport.build("a@example.com", "Hi\nBcc: x@example.com", "", "hr@example.org")

    def test_pdf(self):
        data = pdf.render("Report (test)", [f"line {i}" for i in range(120)])
        self.assertTrue(data.startswith(b"%PDF-1.4") and data.endswith(b"%%EOF\n"))
        self.assertIn(b"/Count 3", data)
        xref = int(data.rsplit(b"startxref\n", 1)[1].split()[0])
        self.assertEqual(data[xref : xref + 4], b"xref")


class Reports(Base):
    def subscribe(self, **kw):
        reports.save({"to": "me@example.com", "system_logins": False, **kw})

    def wait_for_mail(self):
        for _ in range(100):
            if self.sent:
                return
            time.sleep(0.02)

    def test_device(self):
        self.assertEqual(history.device(UA), "Chrome on Windows (computer)")
        self.assertEqual(history.device(""), "unknown device")

    def test_new_address_or_device(self):
        self.assertFalse(history.record("10.0.0.1", UA, "tester", False)["new"])
        self.assertFalse(history.record("10.0.0.1", UA, "tester", False)["new"])
        self.assertTrue(history.record("10.0.0.2", UA, "tester", False)["new"])

    def test_sign_in_sends_alert(self):
        self.subscribe(login="all")
        code, _ = jhttp("/api/auth/login", "POST", {"username": "tester", "password": "test-password-1"})
        self.assertEqual(code, 200)
        self.wait_for_mail()
        self.assertEqual(self.sent[0][0], ["me@example.com"])
        self.assertEqual(len(history.panel_logins()), 1)

    def test_invalid_settings(self):
        for bad in ({"login": "sometimes"}, {"digest": "daily"}, {"to": "nobody"}):
            with self.assertRaises(PanelError):
                reports.save(bad)

    def test_schedule(self):
        self.subscribe(digest="weekly")
        now = time.time()
        self.assertFalse(reports.tick(now + 6 * 86400))
        self.assertTrue(reports.tick(now + 8 * 86400))
        self.assertFalse(reports.tick(now + 8 * 86400 + 60))
        name, data, ctype = self.sent[0][3]["attachments"][0]
        self.assertEqual(ctype, "application/pdf")

    def test_routes(self):
        token = mfa.login("tester", "test-password-1")["session"]
        code, r = jhttp("/api/ext/mail/reports_save", "POST", {"to": "me@example.com", "digest": "monthly"}, bearer=token)
        self.assertEqual(code, 200, r)
        self.assertEqual(jhttp("/api/ext/mail/reports", bearer=token)[1]["digest"], "monthly")
        reports.save({"system_logins": False})
        code, body, headers = http("/api/ext/mail/report_pdf?days=7", bearer=token)
        self.assertEqual((code, headers["Content-Type"]), (200, "application/pdf"))
        self.assertTrue(body.startswith(b"%PDF"))
        self.assertEqual(jhttp("/api/ext/mail/reports")[0], 401)

    def test_erase_removes_history(self):
        history.record("10.0.0.1", UA, "tester", False)
        audit.erase()
        self.assertEqual(history.panel_logins(), [])


class Upgrade(Base):
    def test_old_settings_gain_mail_defaults(self):
        old = json.loads(config.CONFIG.read_text(encoding="utf-8"))
        admin = old["admin"]
        del old["mail"]
        old["port"] = 9001
        config.CONFIG.write_text(json.dumps(old), encoding="utf-8")
        port = config.cfg["port"]
        try:
            config.reload()
            self.assertEqual((config.cfg["admin"], config.cfg["port"]), (admin, 9001))
            self.assertEqual(config.cfg["mail"], config.DEFAULTS["mail"])
            self.assertEqual(reports.settings()["login"], "off")
        finally:
            config.cfg["port"] = port


if __name__ == "__main__":
    unittest.main()
