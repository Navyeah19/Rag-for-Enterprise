"""
Email Service — Gmail SMTP email delivery with STARTTLS, HTML support, and RAG draft generation.

Configuration:
  - GMAIL_HOST (default: smtp.gmail.com)
  - GMAIL_PORT (default: 587)
  - GMAIL_USERNAME (Gmail address)
  - GMAIL_APP_PASSWORD (16-character App Password, never regular password)
  - GMAIL_FROM (Sender address, defaults to GMAIL_USERNAME)
"""

from __future__ import annotations

import logging
import os
import re
import smtplib
import ssl
import time
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any, Mapping, Sequence

from dotenv import load_dotenv

from backend.config import settings
from backend.services.storage_service import storage

load_dotenv()
logger = logging.getLogger(__name__)

EMAIL_REGEX = re.compile(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")

# SMTP delivery lifecycle stages, tracked so failures report exactly where they
# occurred (CONNECT -> STARTTLS -> AUTH -> SEND -> QUIT). Never log credentials.
SMTP_STAGES = ("CONNECT", "STARTTLS", "AUTH", "SEND", "QUIT")

# Stages eligible for a controlled retry. Limited to CONNECT/STARTTLS: these are
# pure transport failures where no credentials were rejected and no mail could
# have been sent. AUTH-stage disconnects are NOT retried — a drop during sign-in
# is usually credential-related, and retrying risks Gmail rate-limiting/lockout.
# SEND/QUIT failures are never retried because the mail may already be delivered.
_RETRYABLE_STAGES = frozenset({"CONNECT", "STARTTLS"})

# Maximum total delivery attempts (1 initial + 1 retry) for transient failures.
SMTP_MAX_ATTEMPTS = 2
SMTP_RETRY_DELAY_SECONDS = 1.0
SMTP_TIMEOUT_SECONDS = 30.0

# Safe, user-facing messages (never expose raw exceptions or credentials).
MSG_AUTH_FAILED = (
    "Gmail SMTP authentication failed. Please check GMAIL_USERNAME and "
    "GMAIL_APP_PASSWORD (use a 16-character App Password, not your normal password)."
)
MSG_CONNECT_FAILED = (
    "Unable to connect to Gmail SMTP server at {host}:{port}. "
    "Please verify outbound access to port {port}."
)
MSG_CONN_INTERRUPTED = (
    "Email could not be sent because the Gmail SMTP connection was interrupted. "
    "Please try again."
)
MSG_CONN_INTERRUPTED_FINAL = (
    "Email could not be delivered. Please check the SMTP connection and try again."
)
MSG_RECIPIENT_REFUSED = "The recipient email address was rejected by the mail server."
MSG_AUTH_INTERRUPTED = (
    "Email could not be delivered. The Gmail SMTP connection was interrupted during "
    "sign-in. Please confirm GMAIL_APP_PASSWORD is a valid 16-character App Password "
    "(not your normal Gmail password) and try again."
)
MSG_PROTOCOL_ERROR = "Email could not be sent due to an SMTP protocol error. Please try again."
MSG_UNEXPECTED = "Failed to send email. Please try again."


class EmailServiceError(Exception):
    """Raised when email validation or sending fails safely.

    Carries an optional machine-readable ``category`` (e.g. SMTP_CONNECTION_ERROR)
    and the ``stage`` of the SMTP lifecycle where the failure occurred, so the
    activity log and API can report precise, non-sensitive diagnostics.
    """

    def __init__(self, message: str, category: str | None = None, stage: str | None = None):
        super().__init__(message)
        self.category = category
        self.stage = stage


class _SMTPStageError(Exception):
    """Internal: an SMTP failure tagged with its lifecycle stage and retryability."""

    def __init__(
        self,
        stage: str,
        category: str,
        message: str,
        retryable: bool,
        original: BaseException | None = None,
        transmitted: bool = False,
    ):
        super().__init__(message)
        self.stage = stage
        self.category = category
        self.message = message
        self.retryable = retryable
        self.original = original
        self.transmitted = transmitted


def get_gmail_config() -> dict[str, Any]:
    """Retrieve Gmail SMTP configuration strictly from environment variables.

    All credential/host values are stripped of leading/trailing whitespace so a
    stray newline or space in ``.env`` cannot break authentication. Internal
    characters (e.g. spaces inside a 16-char App Password) are preserved.
    """
    host = (os.getenv("GMAIL_HOST") or os.getenv("SMTP_HOST") or "smtp.gmail.com").strip()
    try:
        port = int((os.getenv("GMAIL_PORT") or os.getenv("SMTP_PORT") or "587").strip())
    except ValueError:
        port = 587

    username = (os.getenv("GMAIL_USERNAME") or os.getenv("EMAIL_ADDRESS") or "").strip()
    password = (os.getenv("GMAIL_APP_PASSWORD") or os.getenv("EMAIL_PASSWORD") or "").strip()
    from_addr = (os.getenv("GMAIL_FROM") or username).strip()
    company = os.getenv("COMPANY_NAME", "Querya Enterprise")
    signature = os.getenv("EMAIL_SIGNATURE", f"Best regards,\n{company} AI Assistant")

    return {
        "host": host,
        "port": port,
        "username": username,
        "password": password,
        "from_addr": from_addr,
        "company": company,
        "signature": signature,
        "use_tls": port == 587 or os.getenv("SMTP_USE_TLS", "true").lower() == "true",
    }


def get_safe_config_status() -> dict[str, Any]:
    """Return non-sensitive configuration status for frontend diagnostics."""
    cfg = get_gmail_config()
    is_configured = bool(cfg["username"] and cfg["password"])
    
    # Mask username for safety (e.g. a***b@gmail.com)
    masked_user = ""
    if cfg["username"]:
        parts = cfg["username"].split("@", 1)
        if len(parts) == 2 and len(parts[0]) > 2:
            masked_user = f"{parts[0][0]}***{parts[0][-1]}@{parts[1]}"
        else:
            masked_user = cfg["username"]

    return {
        "configured": is_configured,
        "host": cfg["host"],
        "port": cfg["port"],
        "from_address": cfg["from_addr"] or None,
        "username_configured": bool(cfg["username"]),
        "has_app_password": bool(cfg["password"]),
        "masked_username": masked_user or None,
        "use_tls": cfg["use_tls"],
    }


def _validate_config() -> dict[str, Any]:
    """Validate that Gmail SMTP credentials are configured in environment variables."""
    cfg = get_gmail_config()
    if not cfg["username"] or not cfg["password"]:
        raise EmailServiceError(
            "Gmail SMTP is not configured. Please set GMAIL_USERNAME and GMAIL_APP_PASSWORD environment variables."
        )
    return cfg


def validate_email_address(email: str) -> str:
    """Validate recipient email syntax."""
    cleaned = (email or "").strip()
    if not cleaned or not EMAIL_REGEX.match(cleaned):
        raise EmailServiceError(f"Invalid email address format: '{email}'")
    return cleaned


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


def _safe_log_error(exc: BaseException) -> str:
    """Build a credential-free activity-log error string with a safe category.

    Example: ``SMTP_CONNECTION_ERROR (stage=STARTTLS): Email could not be sent...``
    Never includes the App Password or a raw stack trace.
    """
    message = str(exc) or exc.__class__.__name__
    category = getattr(exc, "category", None)
    stage = getattr(exc, "stage", None)
    prefix = category or "SMTP_ERROR"
    if stage:
        prefix = f"{prefix} (stage={stage})"
    return f"{prefix}: {message}"


def _build_message(
    to: list[str],
    subject: str,
    from_addr: str,
    html_body: str | None = None,
    text_body: str | None = None,
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
    attachments: list[dict] | None = None,
) -> MIMEMultipart:
    msg = MIMEMultipart("mixed")
    msg["From"] = from_addr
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


def _smtp_send_once(cfg: dict[str, Any], msg: MIMEMultipart, recipients: list[str]) -> None:
    """Perform a single SMTP delivery attempt with explicit lifecycle stages.

    Sequence (port 587 / STARTTLS): connect -> EHLO -> STARTTLS -> EHLO -> LOGIN
    -> SEND -> QUIT. For port 465 the connection is implicit-TLS (SMTP_SSL) and
    STARTTLS is skipped.

    Raises ``_SMTPStageError`` tagged with the stage where the failure occurred.
    The connection is always closed safely. A failure during QUIT *after* the
    message was accepted is treated as success (the mail was already transmitted)
    to avoid both false failures and duplicate resends.
    """
    context = ssl.create_default_context()
    stage = "CONNECT"
    transmitted = False
    use_starttls = bool(cfg["use_tls"]) and cfg["port"] != 465

    try:
        if cfg["port"] == 465:
            connection = smtplib.SMTP_SSL(
                cfg["host"], cfg["port"], context=context, timeout=SMTP_TIMEOUT_SECONDS
            )
        else:
            connection = smtplib.SMTP(
                cfg["host"], cfg["port"], timeout=SMTP_TIMEOUT_SECONDS
            )

        with connection as server:
            logger.info("SMTP stage: CONNECT")
            server.ehlo()

            if use_starttls:
                stage = "STARTTLS"
                logger.info("SMTP stage: STARTTLS")
                server.starttls(context=context)
                # Re-EHLO after STARTTLS is required so the server re-advertises
                # ESMTP features (including AUTH) over the encrypted channel.
                # Omitting this is a common cause of Gmail dropping the
                # connection ("Connection unexpectedly closed") during login.
                server.ehlo()

            stage = "AUTH"
            logger.info("SMTP stage: AUTH")
            server.login(cfg["username"], cfg["password"])

            stage = "SEND"
            logger.info("SMTP stage: SEND")
            server.sendmail(cfg["from_addr"], recipients, msg.as_string())
            transmitted = True

            stage = "QUIT"
            logger.info("SMTP stage: QUIT")
        return

    except smtplib.SMTPAuthenticationError as e:
        # Never retry authentication failures.
        raise _SMTPStageError("AUTH", "SMTP_AUTH_ERROR", MSG_AUTH_FAILED, False, e, transmitted) from e
    except smtplib.SMTPRecipientsRefused as e:
        # Never retry invalid/refused recipients.
        raise _SMTPStageError(stage, "SMTP_RECIPIENT_ERROR", MSG_RECIPIENT_REFUSED, False, e, transmitted) from e
    except smtplib.SMTPSenderRefused as e:
        raise _SMTPStageError(stage, "SMTP_SENDER_ERROR", MSG_PROTOCOL_ERROR, False, e, transmitted) from e
    except smtplib.SMTPServerDisconnected as e:
        # "Connection unexpectedly closed". Retry only for pure transport stages
        # (CONNECT/STARTTLS). A drop during AUTH is treated as credential-related
        # and is never retried (avoids Gmail rate-limiting); a drop at/after SEND
        # is ambiguous (mail may be delivered) so it is never retried either.
        retryable = (not transmitted) and stage in _RETRYABLE_STAGES
        if stage == "AUTH":
            message = MSG_AUTH_INTERRUPTED
        else:
            message = MSG_CONN_INTERRUPTED if retryable else MSG_CONN_INTERRUPTED_FINAL
        raise _SMTPStageError(stage, "SMTP_CONNECTION_ERROR", message, retryable, e, transmitted) from e
    except smtplib.SMTPConnectError as e:
        retryable = (not transmitted) and stage in _RETRYABLE_STAGES
        message = MSG_CONNECT_FAILED.format(host=cfg["host"], port=cfg["port"])
        raise _SMTPStageError(stage, "SMTP_CONNECTION_ERROR", message, retryable, e, transmitted) from e
    except (smtplib.SMTPHeloError, smtplib.SMTPNotSupportedError) as e:
        retryable = (not transmitted) and stage in _RETRYABLE_STAGES
        raise _SMTPStageError(stage, "SMTP_PROTOCOL_ERROR", MSG_PROTOCOL_ERROR, retryable, e, transmitted) from e
    except smtplib.SMTPException as e:
        retryable = (not transmitted) and stage in _RETRYABLE_STAGES
        raise _SMTPStageError(stage, "SMTP_PROTOCOL_ERROR", MSG_PROTOCOL_ERROR, retryable, e, transmitted) from e
    except (ssl.SSLError, OSError) as e:
        # Network/timeout/socket failures (e.g. ConnectionResetError, socket.timeout).
        retryable = (not transmitted) and stage in _RETRYABLE_STAGES
        message = MSG_CONN_INTERRUPTED if retryable else MSG_CONN_INTERRUPTED_FINAL
        raise _SMTPStageError(stage, "SMTP_CONNECTION_ERROR", message, retryable, e, transmitted) from e
    except Exception as e:  # pragma: no cover - defensive
        raise _SMTPStageError(stage, "SMTP_ERROR", MSG_UNEXPECTED, False, e, transmitted) from e


def _send_smtp(
    msg: MIMEMultipart,
    recipients: list[str],
    max_attempts: int = SMTP_MAX_ATTEMPTS,
) -> None:
    """Deliver a message via Gmail SMTP with a single controlled retry.

    Retries happen ONLY for transient pre-transmission failures
    (SMTPServerDisconnected / connection / timeout before SEND). Each attempt
    builds a brand-new SMTP connection; a broken connection is never reused.
    Authentication and recipient errors are never retried, and nothing is
    retried once the message may have been transmitted (duplicate protection).
    """
    cfg = _validate_config()
    last_error: _SMTPStageError | None = None
    attempted_retry = False

    for attempt in range(1, max_attempts + 1):
        try:
            _smtp_send_once(cfg, msg, recipients)
            if attempted_retry:
                logger.info("SMTP delivery succeeded on retry attempt %d", attempt)
            return
        except _SMTPStageError as e:
            last_error = e
            if e.transmitted:
                # Message was already accepted by the server; do not retry.
                logger.warning(
                    "SMTP connection closed at stage %s after transmission; treating as delivered",
                    e.stage,
                )
                return
            if e.retryable and attempt < max_attempts:
                attempted_retry = True
                logger.warning(
                    "SMTP transient failure at stage %s (category=%s, attempt %d/%d); retrying with a new connection",
                    e.stage, e.category, attempt, max_attempts,
                )
                time.sleep(SMTP_RETRY_DELAY_SECONDS)
                continue
            break

    assert last_error is not None
    # Escalate the user-facing message only for an interrupted connection that
    # still failed after a retry; keep other categories' specific messages intact.
    message = last_error.message
    if attempted_retry and message == MSG_CONN_INTERRUPTED:
        message = MSG_CONN_INTERRUPTED_FINAL
    logger.error(
        "SMTP delivery failed at stage %s (category=%s, retry_attempted=%s)",
        last_error.stage, last_error.category, attempted_retry,
    )
    raise EmailServiceError(message, category=last_error.category, stage=last_error.stage) from last_error.original


def diagnose_smtp_connectivity(timeout: float = 15.0) -> dict[str, Any]:
    """Safe SMTP connectivity diagnostic: TCP -> EHLO -> STARTTLS -> EHLO.

    Performs NO login and sends NO email, so it cannot leak credentials or
    trigger authentication lockouts. It distinguishes a network/TCP failure from
    a STARTTLS failure, which is the key signal for telling a local problem
    apart from a deployment environment that blocks outbound port 587.
    """
    cfg = get_gmail_config()
    context = ssl.create_default_context()
    result: dict[str, Any] = {
        "host": cfg["host"],
        "port": cfg["port"],
        "configured": bool(cfg["username"] and cfg["password"]),
        "ok": False,
        "stage_reached": "CONNECT",
        "category": None,
        "message": "",
    }
    server = None
    try:
        server = smtplib.SMTP(cfg["host"], cfg["port"], timeout=timeout)
        server.ehlo()
        result["stage_reached"] = "EHLO"
        if bool(cfg["use_tls"]) and cfg["port"] != 465:
            server.starttls(context=context)
            result["stage_reached"] = "STARTTLS"
            server.ehlo()
            result["stage_reached"] = "EHLO_AFTER_STARTTLS"
        result["ok"] = True
        result["message"] = "SMTP connectivity OK (TCP + EHLO + STARTTLS succeeded)."
    except smtplib.SMTPConnectError as e:
        result.update(category="SMTP_CONNECTION_ERROR", stage_reached="CONNECT",
                      message=f"Unable to establish TCP connection to {cfg['host']}:{cfg['port']}.")
        logger.warning("SMTP diagnostic CONNECT failure: %s", type(e).__name__)
    except smtplib.SMTPServerDisconnected as e:
        result.update(category="SMTP_CONNECTION_ERROR",
                      message=f"Connection unexpectedly closed during {result['stage_reached']}.")
        logger.warning("SMTP diagnostic disconnect at %s", result["stage_reached"])
    except (ssl.SSLError, OSError) as e:
        result.update(category="SMTP_NETWORK_ERROR",
                      message=f"Network/SSL failure during {result['stage_reached']}: {type(e).__name__}.")
        logger.warning("SMTP diagnostic network failure at %s: %s", result["stage_reached"], type(e).__name__)
    except smtplib.SMTPException as e:
        result.update(category="SMTP_PROTOCOL_ERROR",
                      message=f"SMTP protocol failure during {result['stage_reached']}: {type(e).__name__}.")
        logger.warning("SMTP diagnostic protocol failure at %s", result["stage_reached"])
    finally:
        if server is not None:
            try:
                server.quit()
            except Exception:
                try:
                    server.close()
                except Exception:
                    pass
    return result


def send_email(
    to: str | list[str],
    subject: str,
    body: str,
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
    attachments: list[dict] | None = None,
) -> dict[str, Any]:
    """
    Send a plain-text email via Gmail SMTP.
    """
    recipients = _normalize_recipients(to, cc, bcc)
    for r in recipients:
        validate_email_address(r)

    if not subject.strip():
        raise EmailServiceError("Email subject cannot be empty.")
    if not body.strip():
        raise EmailServiceError("Email body cannot be empty.")

    cfg = _validate_config()
    full_body = f"{body.rstrip()}\n\n---\n{cfg['signature']}"

    msg = _build_message(
        to=_as_list(to),
        subject=subject,
        from_addr=cfg["from_addr"],
        text_body=full_body,
        cc=cc,
        bcc=bcc,
        attachments=attachments,
    )
    
    try:
        _send_smtp(msg, recipients)
        _log_send("send_email", recipients, subject, "sent")
    except Exception as exc:
        _log_send("send_email", recipients, subject, "failed", _safe_log_error(exc))
        raise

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
) -> dict[str, Any]:
    """
    Send an HTML email via Gmail SMTP with plain-text fallback.
    """
    recipients = _normalize_recipients(to, cc, bcc)
    for r in recipients:
        validate_email_address(r)

    if not subject.strip():
        raise EmailServiceError("Email subject cannot be empty.")
    if not html_body.strip():
        raise EmailServiceError("Email body cannot be empty.")

    cfg = _validate_config()
    signature_html = cfg["signature"].replace("\n", "<br>")
    full_html = f"{html_body}<br><br><hr><p style='font-size:12px;color:#666;'>{signature_html}</p>"

    msg = _build_message(
        to=_as_list(to),
        subject=subject,
        from_addr=cfg["from_addr"],
        html_body=full_html,
        text_body=text_body or _html_to_plain(full_html),
        cc=cc,
        bcc=bcc,
        attachments=attachments,
    )
    
    try:
        _send_smtp(msg, recipients)
        _log_send("send_html_email", recipients, subject, "sent")
    except Exception as exc:
        _log_send("send_html_email", recipients, subject, "failed", _safe_log_error(exc))
        raise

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
) -> dict[str, Any]:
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
) -> dict[str, Any]:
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


# ── Natural Language Email Agent Draft Generation ──────────────────────────

def extract_recipient_from_text(text: str) -> str | None:
    """Extract email address or employee name from command string."""
    match = re.search(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", text or "")
    if match:
        return match.group()
    return None


def extract_topic_from_command(command: str) -> str:
    """Extract the underlying query topic from a user email command."""
    q = (command or "").strip()
    # Remove email addresses
    q_no_email = re.sub(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", "", q)
    # Remove command prefixes
    cleaned = re.sub(
        r"(?i)\b(send\s+(an?\s+)?(email|mail|message|report|answer|summary)\s+(about|on|for|to)?\s*(to)?|send\s+(this\s+|the\s+)?(report\s+|answer\s+|summary\s+|email\s+|mail\s+)?(about|on|for|to)?\s*(to)?|email\s+(this\s+|the\s+)?(report\s+|answer\s+|summary\s+)?(about|on|for|to)?\s*(to)?|mail\s+(this\s+|the\s+)?(report\s+|answer\s+|summary\s+)?(about|on|for|to)?\s*(to)?|send\s+to|email\s+to|mail\s+to)\b",
        "",
        q_no_email,
    )
    cleaned = re.sub(
        r"(?i)\b(send\s+an?\s+email|send\s+email|send\s+this\s+report|send\s+this|send\s+the\s+report|send\s+report|email\s+this|email\s+the\s+report|send\s+it|email\s+it)\b",
        "",
        cleaned,
    )
    cleaned = re.sub(r"(?i)\b(to|on|about|for)\s*$", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = cleaned.strip(",.-;: ")
    if cleaned.lower() in ("email", "mail", "report", "summary", "this", "send", "the report", "the summary", "an email", ""):
        return ""
    return cleaned


def generate_email_draft_from_command(
    command: str,
    recipient: str | None = None,
    topic: str | None = None,
    workspace: str = "enterprise",
    session_id: str | None = None,
) -> dict[str, Any]:
    """
    RAG-powered Email Agent Draft Generator.
    
    1. Extracts recipient email address.
    2. Identifies requested enterprise topic.
    3. Retrieves relevant knowledge from Pinecone / RAG pipeline.
    4. Uses Nemotron LLM to compose grounded email subject and body.
    5. Returns draft preview without sending.
    """
    from backend.services.hybrid_search import hybrid_search_service
    from backend.services.llm_service import generate_text, parse_json_response
    from backend.services.employee_directory_service import resolve_recipient

    target_recipient = recipient or extract_recipient_from_text(command)
    target_recipient_name = ""

    # If no direct email, try employee directory resolution
    if not target_recipient:
        emp = resolve_recipient(command)
        if emp:
            target_recipient_name = str(emp.get("name") or emp.get("employee_name") or "").strip()
            if emp.get("email"):
                target_recipient = emp["email"]

    target_topic = topic or extract_topic_from_command(command) or command

    if not target_topic:
        target_topic = "Enterprise Overview"

    # Fast focused retrieval for email drafting: skip heavy multi-step planning
    # and cap context length so draft generation responds much faster.
    collection_id = (
        f"{settings.upload_namespace_prefix}{session_id}"
        if session_id and workspace == "upload"
        else "enterprise"
    )
    retrieval = hybrid_search_service.retrieve(
        target_topic,
        collection_id=collection_id,
        semantic_namespace=collection_id,
        allow_auto_filter=True,
    )

    raw_context = retrieval.context or "No specific documentation found."
    context_text = raw_context[:5000]
    citations = retrieval.citations or []

    greeting_target = target_recipient_name or "Colleague"

    # Compose a concise, grounded email subject and body quickly
    prompt = f"""Compose a concise, professional enterprise email draft from the verified context below.

Recipient Name: {greeting_target}
Topic / Request: {target_topic}

Verified Context:
{context_text}

Instructions:
1. Write a clear, concise subject line.
2. Start with "Dear {greeting_target}," and summarize the key verified facts cleanly.
3. Do not invent facts outside the context.
4. Return ONLY valid JSON:
{{
  "subject": "Subject line here",
  "body": "Email body content here"
}}
"""

    subject = f"{target_topic.title()} — Querya Enterprise"
    body = f"Dear {greeting_target},\n\nPlease find the requested information regarding {target_topic} below:\n\n{context_text}"

    try:
        response_text = generate_text(prompt)
        parsed = parse_json_response(response_text)
        if parsed and isinstance(parsed, dict):
            if parsed.get("subject"):
                subject = str(parsed["subject"]).strip()
            if parsed.get("body"):
                body = str(parsed["body"]).strip()
    except Exception as e:
        logger.warning(f"LLM email draft generation fallback used: {e}")

    return {
        "recipient": target_recipient or "",
        "recipient_name": target_recipient_name,
        "subject": subject,
        "body": body,
        "topic": target_topic,
        "citations": citations,
        "contexts": [c.text for c in retrieval.chunks[:4] if getattr(c, "text", None)],
        "ready_to_send": bool(target_recipient),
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
