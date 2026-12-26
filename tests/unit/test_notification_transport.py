from dataclasses import replace
from uuid import uuid4

import pytest

from src.core import config
from src.services import notification_service as notices


@pytest.mark.parametrize(
    "failure,exception",
    [(None, None), ("reject", notices.DeliveryRejectedError), ("unknown", notices.DeliveryUnknownError)],
)
def test_smtp_ack_rejection_and_ambiguous_disconnect_are_distinct(monkeypatch, failure, exception):
    messages = []

    class FakeSMTP:
        def __init__(self, *args, **kwargs):
            pass

        def starttls(self, **kwargs):
            pass

        def send_message(self, message):
            messages.append(message)
            if failure == "reject":
                raise notices.smtplib.SMTPDataError(550, b"synthetic rejection")
            if failure == "unknown":
                raise notices.smtplib.SMTPServerDisconnected("synthetic disconnect")

        def close(self):
            raise OSError("synthetic close after response")

    monkeypatch.setattr(notices.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(
        config,
        "settings",
        replace(
            config.settings,
            mail_enabled=True,
            smtp_host="synthetic.invalid",
            mail_from="HomeMatch <sender@synthetic.invalid>",
        ),
    )
    row = {"id": uuid4(), "recipient": "owner@synthetic.invalid"}
    if exception:
        with pytest.raises(exception):
            notices.SMTPTransport().send(row, "Synthetic subject", "Synthetic body")
    else:
        notices.SMTPTransport().send(row, "Synthetic subject", "Synthetic body")
    assert str(messages[0]["Message-ID"]) == f"<hm-{row['id']}@synthetic.invalid>"
