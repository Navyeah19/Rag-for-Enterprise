"""
Email Service — SMTP email delivery with HTML, attachments, and signatures.

The LLM never sends email directly; callers invoke send_email() / send_html_email()
after detecting an email intent and building the payload.
"""

import os
import smtplib
import ssl
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

from dotenv import load_dotenv

from backend.services.storage_service import storage

load_dotenv()

SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USE_TLS = os.getenv("SMTP_USE_TLS", "true").lower() == "true"
EMAIL_ADDRESS = os.getenv("EMAIL_ADDRESS", "")
EMAIL_PASSWORD = os.getenv("EMAIL_PASSWORD", "")
COMPANY_NAME = os.getenv("COMPANY_NAME", "Querya Enterprise")
EMAIL_SIGNATURE = os.getenv(
    "EMAIL_SIGNATURE",
    f"Best regards,\n{COMPANY_NAME} AI Assistant",
)


class EmailServiceError(Exception):
    """Raised when email sending fails."""


def _validate_config() -> None:
    if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
        raise EmailServiceError(
            "SMTP not configured. Set EMAIL_ADDRESS and EMAIL_PASSWORD in .env"
        )


def _log_send(
    action: str,
    recipients: list[str],
    subject: str | None,
    status: str,
    error: str | None = None,
) -> None:
    try:
        storage.record_email_log(
            action=action,
            recipient=", ".join(recipients) if recipients else None,
            subject=subject,
            status=status,
            error=error,
        )
    except Exception:  # pragma: no cover - logging must never break sending
        pass


def _build_message(
    to: list[str],
    subject: str,
    html_body: str | None = None,
    text_body: str | None = None,
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
    attachments: list[dict] | None = None,
) -> MIMEMultipart:
    msg = MIMEMultipart("mixed")
    msg["From"] = EMAIL_ADDRESS
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject

    if cc:
        msg["Cc"] = ", ".join(cc)
    if bcc:
        msg["Bcc"] = ", ".join(bcc)

    alternative = MIMEMultipart("alternative")

    plain = text_body or _html_to_plain(html_body or "")
    alternative.attach(MIMEText(plain, "plain", "utf-8"))

    if html_body:
        alternative.attach(MIMEText(html_body, "html", "utf-8"))

    msg.attach(alternative)

    for attachment in attachments or []:
        _attach_file(msg, attachment)

    return msg


def _html_to_plain(html: str) -> str:
    import re
    text = re.sub(r"<br\s*/?>", "\n", html, flags=re.IGNORECASE)
    text = re.sub(r"</p>", "\n\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    return text.strip()


def _attach_file(msg: MIMEMultipart, attachment: dict) -> None:
    filename = attachment.get("filename", "attachment.txt")
    content = attachment.get("content", b"")
    content_type = attachment.get("content_type", "application/octet-stream")

    part = MIMEBase(*content_type.split("/", 1) if "/" in content_type else ("application", "octet-stream"))
    part.set_payload(content)
    encoders.encode_base64(part)
    part.add_header("Content-Disposition", f'attachment; filename="{filename}"')
    msg.attach(part)


def _send_smtp(msg: MIMEMultipart, recipients: list[str]) -> None:
    _validate_config()

    context = ssl.create_default_context()
    try:
        if SMTP_PORT == 465:
            with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=context) as server:
                server.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
                server.sendmail(EMAIL_ADDRESS, recipients, msg.as_string())
        else:
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
                if SMTP_USE_TLS:
                    server.starttls(context=context)
                server.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
                server.sendmail(EMAIL_ADDRESS, recipients, msg.as_string())
    except smtplib.SMTPException as e:
        raise EmailServiceError(f"SMTP error: {e}") from e


def send_email(
    to: str | list[str],
    subject: str,
    body: str,
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
    attachments: list[dict] | None = None,
) -> dict:
    """
    Send a plain-text email.

    Args:
        to: Recipient email(s)
        subject: Email subject
        body: Plain text body (signature appended automatically)
        cc: CC recipients
        bcc: BCC recipients
        attachments: List of {"filename", "content" (bytes), "content_type"}

    Returns:
        {"success": True, "message": "Email sent successfully.", "recipients": [...]}
    """
    recipients = _normalize_recipients(to, cc, bcc)
    full_body = f"{body.rstrip()}\n\n---\n{EMAIL_SIGNATURE}"

    msg = _build_message(
        to=_as_list(to),
        subject=subject,
        text_body=full_body,
        cc=cc,
        bcc=bcc,
        attachments=attachments,
    )
    _send_smtp(msg, recipients)

    _log_send("send_email", recipients, subject, "sent")

    return {
        "success": True,
        "message": "Email sent successfully.",
        "recipients": recipients,
        "subject": subject,
    }


def send_html_email(
    to: str | list[str],
    subject: str,
    html_body: str,
    text_body: str | None = None,
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
    attachments: list[dict] | None = None,
) -> dict:
    """
    Send an HTML email with plain-text fallback.
    """
    recipients = _normalize_recipients(to, cc, bcc)

    signature_html = EMAIL_SIGNATURE.replace("\n", "<br>")
    full_html = f"{html_body}<br><br><hr><p>{signature_html}</p>"

    msg = _build_message(
        to=_as_list(to),
        subject=subject,
        html_body=full_html,
        text_body=text_body,
        cc=cc,
        bcc=bcc,
        attachments=attachments,
    )
    _send_smtp(msg, recipients)

    _log_send("send_html_email", recipients, subject, "sent")

    return {
        "success": True,
        "message": "Email sent successfully.",
        "recipients": recipients,
        "subject": subject,
    }


def send_email_with_citations(
    to: str | list[str],
    subject: str,
    answer: str,
    citations: list[str],
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
) -> dict:
    """Send an answer with citations attached as a text file."""
    citation_text = "Sources and Citations\n" + "=" * 40 + "\n"
    for i, cite in enumerate(citations, 1):
        citation_text += f"{i}. {cite}\n"

    attachments = [
        {
            "filename": "citations.txt",
            "content": citation_text.encode("utf-8"),
            "content_type": "text/plain",
        }
    ]

    html_body = f"""
    <html><body>
    <h2>Knowledge Base Response</h2>
    <div style="font-family: Arial, sans-serif; line-height: 1.6;">
    {answer.replace(chr(10), '<br>')}
    </div>
    <h3>Sources</h3>
    <ul>
    {"".join(f"<li>{c}</li>" for c in citations)}
    </ul>
    </body></html>
    """

    return send_html_email(
        to=to,
        subject=subject,
        html_body=html_body,
        cc=cc,
        bcc=bcc,
        attachments=attachments,
    )


def send_conversation_export(
    to: str | list[str],
    subject: str,
    conversation: list[dict],
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
) -> dict:
    """Export and email a conversation transcript."""
    lines = ["Conversation Transcript", "=" * 40, ""]
    for entry in conversation:
        role = entry.get("role", "user").upper()
        content = entry.get("content", "")
        lines.append(f"[{role}]")
        lines.append(content)
        lines.append("")

    transcript = "\n".join(lines)

    html_parts = []
    for entry in conversation:
        role = entry.get("role", "user").upper()
        content = entry.get("content", "").replace("\n", "<br>")
        html_parts.append(f"<p><strong>[{role}]</strong><br>{content}</p>")

    html_body = f"<html><body><h2>Conversation Transcript</h2>{''.join(html_parts)}</body></html>"

    attachments = [
        {
            "filename": "conversation_transcript.txt",
            "content": transcript.encode("utf-8"),
            "content_type": "text/plain",
        }
    ]

    return send_html_email(
        to=to,
        subject=subject,
        html_body=html_body,
        text_body=transcript,
        cc=cc,
        bcc=bcc,
        attachments=attachments,
    )


def attach_file_from_path(file_path: str | Path) -> dict:
    """Build an attachment dict from a file on disk."""
    path = Path(file_path)
    if not path.exists():
        raise EmailServiceError(f"Attachment not found: {path}")

    suffix = path.suffix.lower()
    content_types = {
        ".pdf": "application/pdf",
        ".txt": "text/plain",
        ".csv": "text/csv",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".json": "application/json",
    }

    return {
        "filename": path.name,
        "content": path.read_bytes(),
        "content_type": content_types.get(suffix, "application/octet-stream"),
    }


def _as_list(value: str | list[str]) -> list[str]:
    if isinstance(value, str):
        return [value]
    return value


def _normalize_recipients(
    to: str | list[str],
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
) -> list[str]:
    recipients = _as_list(to)
    if cc:
        recipients.extend(cc)
    if bcc:
        recipients.extend(bcc)
    return list(dict.fromkeys(recipients))
