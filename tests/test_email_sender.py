import smtplib

from processors import email_sender as es


class FakeSMTP:
    instances = []

    def __init__(self, fail_first_send=False):
        self.sent = []
        self.fail_first_send = fail_first_send
        FakeSMTP.instances.append(self)

    def send_message(self, msg):
        if self.fail_first_send:
            self.fail_first_send = False
            raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")
        self.sent.append(msg)

    def quit(self):
        pass

    def close(self):
        pass


def test_reconnects_once_on_disconnect(monkeypatch):
    monkeypatch.setenv("GMAIL_ADDRESS", "a@gmail.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "pw")
    FakeSMTP.instances = []
    monkeypatch.setattr(es, "_connect", lambda a, p: FakeSMTP(fail_first_send=not FakeSMTP.instances))
    groups = {("2026", "11", "평촌"): [{"filename": "x.xlsx", "bytes": b"1", "email": "p@x.com"}]}
    res = es.send_billing_emails(groups, "")
    assert res == {"success": 1, "fail": 0, "errors": []}
    assert len(FakeSMTP.instances) == 2 and len(FakeSMTP.instances[1].sent) == 1


def test_mask():
    assert es._mask("abcdef@gmail.com") == "ab***@gmail.com"
