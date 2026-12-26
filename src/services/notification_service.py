"""Durable notice materialization and bounded, fenced SMTP delivery."""

import json
import secrets
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import parseaddr
from urllib.parse import quote, urlsplit

from cryptography.fernet import InvalidToken

from src.core import config
from src.core.security import digest
from src.services import identity_service as identity
from src.services import job_service as jobs


class DeliveryRejectedError(RuntimeError):
    """Known not accepted; safe to retry within the fixed attempt bound."""


class DeliveryUnknownError(RuntimeError):
    """May have been accepted; automatic resend would duplicate delivery."""


SUBJECTS = {
    "INVITE": "Lời mời HomeMatch",
    "OWNER_CLAIM": "Xác minh chủ đại lý HomeMatch",
    "RESET": "Khôi phục tài khoản HomeMatch",
    "PAYMENT_AWAITING_ACTIVATION": "Đã nhận tiền — chờ sẵn sàng kích hoạt",
    "PAYMENT_RECEIVED": "Đã nhận tiền dịch vụ",
    "TERM_ACTIVATED": "Kỳ dịch vụ đã được kích hoạt",
    "TOP_UP_FULFILLED": "Đã ghi grant action bổ sung",
    "BILLING_REVIEW": "Thanh toán cần đối soát",
    "RENEWAL_7": "Kỳ dịch vụ còn 7 ngày",
    "RENEWAL_3": "Kỳ dịch vụ còn 3 ngày",
    "RENEWAL_1": "Kỳ dịch vụ còn 1 ngày",
    "USAGE_70": "Đã dùng hoặc giữ 70% action",
    "USAGE_90": "Đã dùng hoặc giữ 90% action",
    "KEY_BUDGET_70": "Khóa API đạt 70% giới hạn action",
    "KEY_BUDGET_90": "Khóa API đạt 90% giới hạn action",
    "TERM_ENDED": "Kỳ dịch vụ đã kết thúc",
    "MANUAL_CUTOFF": "Đã đến hạn chỉ đọc/xuất dữ liệu",
    "SELF_SERVICE_CUTOFF": "Đã kết thúc truy cập dữ liệu tự phục vụ",
    "DELETE_ELIGIBLE": "Dữ liệu đến hạn kiểm tra lưu giữ",
}


def render(row, payload):
    purpose = row["purpose"]
    if purpose not in SUBJECTS:
        raise ValueError("Unknown mail template")
    if purpose in {"INVITE", "OWNER_CLAIM", "RESET"}:
        path = {"INVITE": "accept", "OWNER_CLAIM": "owner-claim", "RESET": "reset"}[purpose]
        origin = config.settings.origin.split(",")[0].rstrip("/")
        if urlsplit(origin).scheme not in {"http", "https"}:
            raise ValueError("Invalid configured mail origin")
        text = f"{SUBJECTS[purpose]}\n{origin}/staff/{path}#token={quote(payload['token'], safe='')}\nLiên kết có thời hạn, chỉ dùng một lần. Không chuyển tiếp liên kết."
    else:
        text = SUBJECTS[purpose] + "\n" + json.dumps(payload["data"], ensure_ascii=False, indent=2)
        if purpose == "PAYMENT_AWAITING_ACTIVATION":
            text += "\nChưa bắt đầu kỳ trả phí và chưa cấp action. Chủ đại lý kích hoạt sau khi xác minh sẵn sàng."
        elif purpose == "DELETE_ELIGIBLE":
            text += "\nĐây là hạn kiểm tra chính sách lưu giữ và hold; thư này không xác nhận dữ liệu đã bị xóa."
        text += "\nMở trang quản lý HomeMatch để kiểm tra trạng thái đã ghi nhận."
    return SUBJECTS[purpose], text


class SMTPTransport:
    def send(self, row, subject, text):
        s = config.settings
        if not s.mail_enabled or not s.smtp_host or not s.mail_from:
            raise DeliveryRejectedError("MAIL_NOT_CONFIGURED")
        message = EmailMessage()
        message["From"] = s.mail_from
        message["To"] = row["recipient"]
        message["Subject"] = subject
        sender = parseaddr(s.mail_from)[1]
        if "@" not in sender:
            raise DeliveryRejectedError("MAIL_SENDER_INVALID")
        message["Message-ID"] = f"<hm-{row['id']}@{sender.rsplit('@', 1)[-1]}>"
        message.set_content(text)
        transport = None
        try:
            transport = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15)
            transport.starttls(context=ssl.create_default_context())
            if s.smtp_user:
                transport.login(s.smtp_user, s.smtp_password)
        except (OSError, smtplib.SMTPException):
            if transport is not None:
                try:
                    transport.close()
                except OSError:
                    pass
            raise DeliveryRejectedError("SMTP_CONNECTION_REJECTED") from None
        try:
            transport.send_message(message)
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError):
            raise DeliveryRejectedError("SMTP_DELIVERY_REJECTED") from None
        except (OSError, smtplib.SMTPException):
            raise DeliveryUnknownError("SMTP_DELIVERY_UNKNOWN") from None
        finally:
            # A failed QUIT must not turn an acknowledged DATA response into a
            # failed send and cause an automatic duplicate.
            try:
                transport.close()
            except OSError:
                pass


def maintain():
    with jobs.worker_db() as c:
        result = c.execute("SELECT pilot_maintenance_tick() AS result").fetchone()["result"]
        if c.execute("SELECT to_regprocedure('ai_logs_maintenance()') AS present").fetchone()['present']:
            result['ai_logs'] = c.execute('SELECT ai_logs_maintenance() AS result').fetchone()['result']
        events = c.execute("SELECT * FROM notification_pending()").fetchall()
        for event in events:
            payload = (
                identity.cipher()
                .encrypt(
                    json.dumps({"purpose": event["purpose"], "data": event["payload"]}, ensure_ascii=False).encode()
                )
                .decode()
            )
            c.execute("SELECT notification_materialize(%s,%s)", (event["id"], payload))
    return {**result, "materialized": len(events)}


def deliver_one(transport=None):
    if transport is None and not config.settings.mail_enabled:
        return None
    lease = digest(secrets.token_urlsafe(32))
    with jobs.worker_db() as c:
        row = c.execute("SELECT * FROM notification_mail_claim(%s)", (lease,)).fetchone()
    if not row:
        return None
    try:
        payload = json.loads(identity.cipher().decrypt(row["encrypted_payload"].encode()))
    except (InvalidToken, ValueError, KeyError):
        payload = None
    # Hold only the outbox row across bounded SMTP I/O. A reviewer or scheduler
    # cannot replace this sender while it may still transmit. Financial writes
    # are already committed and never share this transaction.
    with jobs.worker_db() as c:
        outcome = "CANCELLED"
        authorized = (
            payload is not None
            and c.execute(
                "SELECT notification_mail_authorized(%s,%s,%s) AS valid",
                (row["id"], digest(payload.get("token", "")), lease),
            ).fetchone()["valid"]
        )
        if authorized:
            try:
                subject, text = render(row, payload)
                (transport or SMTPTransport()).send(row, subject, text)
                outcome = "SENT"
            except DeliveryRejectedError:
                outcome = "REJECTED"
            except (DeliveryUnknownError, OSError, smtplib.SMTPException):
                outcome = "UNKNOWN"
            except (ValueError, KeyError):
                outcome = "CANCELLED"
        settled = c.execute(
            "SELECT notification_mail_finish(%s,%s,%s) AS settled", (row["id"], lease, outcome)
        ).fetchone()["settled"]
    return {"id": row["id"], "outcome": outcome if settled else "UNKNOWN"}
