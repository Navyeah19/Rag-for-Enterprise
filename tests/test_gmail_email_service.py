"""
Tests for Gmail SMTP Email Service and Endpoints.

Covers:
- Email address syntax validation
- Environment variable configuration & safe status diagnostics (no credential leakage)
- Draft generation with RAG retrieval & LLM generation (without sending)
- SMTP connection with STARTTLS, login with GMAIL_USERNAME/GMAIL_APP_PASSWORD, and sendmail (mocked)
- SMTP error handling (AuthenticationError, ConnectError, RecipientsRefused, SMTPException)
- Router endpoints (/config-status, /generate-draft, /send, /send-html, /send-citations, /send-conversation)
"""

import os
import smtplib
from unittest.mock import MagicMock, patch
import pytest
from fastapi.testclient import TestClient

from backend.config import settings
from backend.app import app
from backend.services.email_service import (
    EmailServiceError,
    _html_to_plain,
    _normalize_recipients,
    _validate_config,
    diagnose_smtp_connectivity,
    extract_recipient_from_text,
    extract_topic_from_command,
    generate_email_draft_from_command,
    get_gmail_config,
    get_safe_config_status,
    send_conversation_export,
    send_email,
    send_email_with_citations,
    send_html_email,
    validate_email_address,
)
from backend.services.retrieval_models import RetrievalResult, RetrievedChunk
from backend.services.security_service import get_current_user


# ── Test Client & Auth Override ─────────────────────────────────────────────

@pytest.fixture
def test_client():
    """Create FastAPI test client with mocked authenticated user."""
    def mock_get_current_user():
        return {"username": "admin", "role": "admin", "rank": 100}

    app.dependency_overrides[get_current_user] = mock_get_current_user
    client = TestClient(app)
    yield client
    app.dependency_overrides.clear()


# ── 1. Email Address Validation ─────────────────────────────────────────────

def test_validate_email_address_success():
    assert validate_email_address("abc@gmail.com") == "abc@gmail.com"
    assert validate_email_address("user.name+tag@company.co.uk") == "user.name+tag@company.co.uk"
    assert validate_email_address("  employee123@enterprise.org  ") == "employee123@enterprise.org"


def test_validate_email_address_invalid():
    with pytest.raises(EmailServiceError, match="Invalid email address format"):
        validate_email_address("")

    with pytest.raises(EmailServiceError, match="Invalid email address format"):
        validate_email_address("invalid-email")

    with pytest.raises(EmailServiceError, match="Invalid email address format"):
        validate_email_address("@missinguser.com")

    with pytest.raises(EmailServiceError, match="Invalid email address format"):
        validate_email_address("missingdomain@")


# ── 2. Configuration & Diagnostics (Safe Credential Handling) ───────────────

def test_get_gmail_config_reads_env():
    with patch.dict(os.environ, {
        "GMAIL_HOST": "smtp.gmail.com",
        "GMAIL_PORT": "587",
        "GMAIL_USERNAME": "testuser@gmail.com",
        "GMAIL_APP_PASSWORD": "abcd efgh ijkl mnop",
        "GMAIL_FROM": "testuser@gmail.com",
    }):
        cfg = get_gmail_config()
        assert cfg["host"] == "smtp.gmail.com"
        assert cfg["port"] == 587
        assert cfg["username"] == "testuser@gmail.com"
        assert cfg["password"] == "abcd efgh ijkl mnop"
        assert cfg["from_addr"] == "testuser@gmail.com"
        assert cfg["use_tls"] is True


def test_safe_config_status_never_exposes_app_password():
    with patch.dict(os.environ, {
        "GMAIL_HOST": "smtp.gmail.com",
        "GMAIL_PORT": "587",
        "GMAIL_USERNAME": "enterprise.assistant@gmail.com",
        "GMAIL_APP_PASSWORD": "supersecretpassword1234",
    }):
        status = get_safe_config_status()
        assert status["configured"] is True
        assert status["host"] == "smtp.gmail.com"
        assert status["port"] == 587
        assert status["has_app_password"] is True
        assert status["username_configured"] is True
        # Verify secret password is NOT anywhere in the response dictionary values
        for k, v in status.items():
            assert v != "supersecretpassword1234"
        # Masked username check
        assert status["masked_username"] == "e***t@gmail.com"


def test_validate_config_raises_when_missing():
    with patch.dict(os.environ, {"GMAIL_USERNAME": "", "GMAIL_APP_PASSWORD": ""}, clear=True):
        with pytest.raises(EmailServiceError, match="Gmail SMTP is not configured"):
            _validate_config()


# ── 3. Natural Language Command Extraction ──────────────────────────────────

def test_extract_recipient_from_text():
    assert extract_recipient_from_text("Send the HR policy to abc@gmail.com") == "abc@gmail.com"
    assert extract_recipient_from_text("Email manager@test.org the report") == "manager@test.org"
    assert extract_recipient_from_text("What is the leave policy?") is None


def test_extract_topic_from_command():
    t1 = extract_topic_from_command("Send the HR leave policy to abc@gmail.com")
    assert "HR leave policy" in t1 or "leave policy" in t1

    t2 = extract_topic_from_command("Email the Project Orion architecture to team@corp.com")
    assert "Project Orion" in t2


# ── 4. RAG-Powered Draft Generation (No Sending) ────────────────────────────

@patch("backend.services.llm_service.generate_text")
@patch("backend.services.agent_service.tool_rag_search")
def test_generate_email_draft_from_command(mock_rag, mock_llm):
    mock_rag.return_value = RetrievalResult(
        chunks=[
            RetrievedChunk(
                id="chunk_1",
                text="Employees are entitled to 20 days of paid annual leave per year.",
                filename="HR_Policy_2026.pdf",
                path="HR_Policy_2026.pdf",
                page=3,
            )
        ],
        context="Employees are entitled to 20 days of paid annual leave per year.",
        citations=["HR_Policy_2026.pdf (Page 3)"],
        citation_details=[{"documentName": "HR_Policy_2026.pdf", "pageNumber": 3}],
    )

    mock_llm.return_value = '{"subject": "HR Annual Leave Policy", "body": "Hello,\\n\\nEmployees receive 20 days of paid annual leave per year.\\n\\nRegards"}'

    draft = generate_email_draft_from_command(
        command="Send the HR leave policy to abc@gmail.com",
    )

    assert draft["recipient"] == "abc@gmail.com"
    assert draft["subject"] == "HR Annual Leave Policy"
    assert "20 days of paid annual leave" in draft["body"]
    assert "HR_Policy_2026.pdf (Page 3)" in draft["citations"]
    assert draft["ready_to_send"] is True


# ── 5. SMTP Sending with STARTTLS & App Password (Mocked) ───────────────────

@patch("smtplib.SMTP")
def test_send_email_success(mock_smtp_cls):
    mock_smtp_instance = MagicMock()
    mock_smtp_cls.return_value.__enter__.return_value = mock_smtp_instance

    with patch.dict(os.environ, {
        "GMAIL_HOST": "smtp.gmail.com",
        "GMAIL_PORT": "587",
        "GMAIL_USERNAME": "sender@gmail.com",
        "GMAIL_APP_PASSWORD": "mypassword123",
        "GMAIL_FROM": "sender@gmail.com",
    }):
        result = send_email(
            to="recipient@gmail.com",
            subject="Test Subject",
            body="Test message body",
        )

        assert result["success"] is True
        assert result["message"] == "Email sent successfully."
        assert "recipient@gmail.com" in result["recipients"]

        # Verify STARTTLS and credentials
        mock_smtp_cls.assert_called_with("smtp.gmail.com", 587, timeout=30.0)
        mock_smtp_instance.starttls.assert_called_once()
        mock_smtp_instance.login.assert_called_once_with("sender@gmail.com", "mypassword123")
        mock_smtp_instance.sendmail.assert_called_once()


@patch("smtplib.SMTP")
def test_send_html_email_success(mock_smtp_cls):
    mock_smtp_instance = MagicMock()
    mock_smtp_cls.return_value.__enter__.return_value = mock_smtp_instance

    with patch.dict(os.environ, {
        "GMAIL_HOST": "smtp.gmail.com",
        "GMAIL_PORT": "587",
        "GMAIL_USERNAME": "sender@gmail.com",
        "GMAIL_APP_PASSWORD": "mypassword123",
    }):
        result = send_html_email(
            to="recipient@gmail.com",
            subject="HTML Notice",
            html_body="<p>Important update</p>",
        )

        assert result["success"] is True
        mock_smtp_instance.login.assert_called_once_with("sender@gmail.com", "mypassword123")
        mock_smtp_instance.sendmail.assert_called_once()


@patch("smtplib.SMTP")
def test_send_email_with_citations(mock_smtp_cls):
    mock_smtp_instance = MagicMock()
    mock_smtp_cls.return_value.__enter__.return_value = mock_smtp_instance

    with patch.dict(os.environ, {
        "GMAIL_HOST": "smtp.gmail.com",
        "GMAIL_PORT": "587",
        "GMAIL_USERNAME": "sender@gmail.com",
        "GMAIL_APP_PASSWORD": "mypassword123",
    }):
        result = send_email_with_citations(
            to="recipient@gmail.com",
            subject="Answer with Sources",
            answer="Here is the answer based on policy documents.",
            citations=["DocumentA.pdf (p. 2)", "DocumentB.pdf (p. 5)"],
        )

        assert result["success"] is True
        mock_smtp_instance.sendmail.assert_called_once()


@patch("smtplib.SMTP")
def test_send_conversation_export(mock_smtp_cls):
    mock_smtp_instance = MagicMock()
    mock_smtp_cls.return_value.__enter__.return_value = mock_smtp_instance

    with patch.dict(os.environ, {
        "GMAIL_HOST": "smtp.gmail.com",
        "GMAIL_PORT": "587",
        "GMAIL_USERNAME": "sender@gmail.com",
        "GMAIL_APP_PASSWORD": "mypassword123",
    }):
        result = send_conversation_export(
            to="recipient@gmail.com",
            subject="Chat Transcript",
            conversation=[
                {"role": "user", "content": "What is our travel policy?"},
                {"role": "assistant", "content": "Book through corporate portal."},
            ],
        )

        assert result["success"] is True
        mock_smtp_instance.sendmail.assert_called_once()


# ── 6. SMTP Error Handling & Safety ─────────────────────────────────────────

@patch("smtplib.SMTP")
def test_send_email_auth_error(mock_smtp_cls):
    mock_smtp_instance = MagicMock()
    mock_smtp_instance.login.side_effect = smtplib.SMTPAuthenticationError(535, b"Authentication failed")
    mock_smtp_cls.return_value.__enter__.return_value = mock_smtp_instance

    with patch.dict(os.environ, {
        "GMAIL_HOST": "smtp.gmail.com",
        "GMAIL_PORT": "587",
        "GMAIL_USERNAME": "sender@gmail.com",
        "GMAIL_APP_PASSWORD": "wrongpassword",
    }):
        with pytest.raises(EmailServiceError, match="Gmail SMTP authentication failed"):
            send_email("recipient@gmail.com", "Subject", "Body")


@patch("smtplib.SMTP")
def test_send_email_connect_error(mock_smtp_cls):
    mock_smtp_cls.side_effect = smtplib.SMTPConnectError(421, "Cannot connect")

    with patch.dict(os.environ, {
        "GMAIL_HOST": "smtp.gmail.com",
        "GMAIL_PORT": "587",
        "GMAIL_USERNAME": "sender@gmail.com",
        "GMAIL_APP_PASSWORD": "mypassword",
    }):
        with pytest.raises(EmailServiceError, match="Unable to connect to Gmail SMTP server"):
            send_email("recipient@gmail.com", "Subject", "Body")


@patch("smtplib.SMTP")
def test_send_email_recipients_refused(mock_smtp_cls):
    mock_smtp_instance = MagicMock()
    mock_smtp_instance.sendmail.side_effect = smtplib.SMTPRecipientsRefused({"bad@address.com": (550, b"User not found")})
    mock_smtp_cls.return_value.__enter__.return_value = mock_smtp_instance

    with patch.dict(os.environ, {
        "GMAIL_HOST": "smtp.gmail.com",
        "GMAIL_PORT": "587",
        "GMAIL_USERNAME": "sender@gmail.com",
        "GMAIL_APP_PASSWORD": "mypassword",
    }):
        with pytest.raises(EmailServiceError, match="recipient email address was rejected"):
            send_email("bad@address.com", "Subject", "Body")


# ── 7. Router Endpoint Tests (FastAPI TestClient) ───────────────────────────

def test_api_config_status(test_client):
    with patch.dict(os.environ, {
        "GMAIL_HOST": "smtp.gmail.com",
        "GMAIL_PORT": "587",
        "GMAIL_USERNAME": "test@gmail.com",
        "GMAIL_APP_PASSWORD": "secretpassword",
    }):
        response = test_client.get("/email/config-status")
        assert response.status_code == 200
        data = response.json()
        assert data["configured"] is True
        assert data["host"] == "smtp.gmail.com"
        assert "secretpassword" not in str(data)


@patch("backend.services.llm_service.generate_text")
@patch("backend.services.agent_service.tool_rag_search")
def test_api_generate_draft_endpoint(mock_rag, mock_llm, test_client):
    mock_rag.return_value = RetrievalResult(
        chunks=[
            RetrievedChunk(
                id="c1",
                text="Leave policy info",
                filename="HR.pdf",
                path="HR.pdf",
                page=1,
            )
        ],
        context="Leave policy info",
        citations=["HR.pdf (p. 1)"],
        citation_details=[{"documentName": "HR.pdf", "pageNumber": 1}],
    )
    mock_llm.return_value = '{"subject": "HR Policy Details", "body": "Here is the leave policy info."}'

    # Draft generation must NOT call SMTP send
    with patch("backend.services.email_service._send_smtp") as mock_smtp_send:
        response = test_client.post(
            "/email/generate-draft",
            json={"command": "Send the HR policy to test@gmail.com"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["recipient"] == "test@gmail.com"
        assert data["subject"] == "HR Policy Details"
        assert "leave policy info" in data["body"]
        # Ensure draft generation NEVER sends automatically
        mock_smtp_send.assert_not_called()


@patch("backend.services.email_service._send_smtp")
def test_api_send_endpoint(mock_smtp_send, test_client):
    with patch.dict(os.environ, {
        "GMAIL_HOST": "smtp.gmail.com",
        "GMAIL_PORT": "587",
        "GMAIL_USERNAME": "sender@gmail.com",
        "GMAIL_APP_PASSWORD": "app_password_16_chars",
    }):
        response = test_client.post(
            "/email/send",
            json={
                "to": "recipient@gmail.com",
                "subject": "Explicit Send Test",
                "body": "This was confirmed by the user.",
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["message"] == "Email sent successfully."
        mock_smtp_send.assert_called_once()


# ── 8. Activity / Delivery Log Regression (must be 200, never 404) ───────────

def test_email_activity_routes_are_registered():
    """Guard against the stale/missing-route regression that produced the
    frontend 'Not Found' toast: the activity log and config-status endpoints the
    Email Assistant depends on must be present in the app's route table."""
    paths = app.openapi()["paths"]
    assert "/email/log" in paths
    assert "get" in paths["/email/log"]
    assert "/email/config-status" in paths
    assert "get" in paths["/email/config-status"]
    assert "/email/generate-draft" in paths


@patch("backend.routers.email_router.storage.list_email_log")
def test_api_email_log_returns_200_not_404(mock_list, test_client):
    """GET /email/log must return HTTP 200 with the activity records, not 404."""
    mock_list.return_value = [
        {
            "id": "log_1",
            "created_at": "2026-10-08T00:00:00Z",
            "recipient": "recipient@gmail.com",
            "subject": "Explicit Send Test",
            "status": "sent",
        }
    ]
    response = test_client.get("/email/log", params={"limit": 50})
    assert response.status_code == 200
    assert response.status_code != 404
    data = response.json()
    assert "emails" in data
    assert data["emails"][0]["status"] == "sent"
    assert data["emails"][0]["recipient"] == "recipient@gmail.com"
    mock_list.assert_called_once_with(limit=50)


@patch("backend.routers.email_router.storage.list_email_log")
def test_api_email_log_never_exposes_credentials(mock_list, test_client):
    """The activity endpoint must not leak the Gmail app password / SMTP creds."""
    mock_list.return_value = [
        {
            "id": "log_1",
            "created_at": "2026-10-08T00:00:00Z",
            "recipient": "recipient@gmail.com",
            "subject": "Explicit Send Test",
            "status": "sent",
        }
    ]
    with patch.dict(os.environ, {
        "GMAIL_USERNAME": "sender@gmail.com",
        "GMAIL_APP_PASSWORD": "super_secret_app_password",
    }):
        response = test_client.get("/email/log", params={"limit": 10})
        assert response.status_code == 200
        assert "super_secret_app_password" not in response.text


# ── 9. SMTP Robustness: STARTTLS handshake, retry, duplicate protection ──────

_CREDS = {
    "GMAIL_HOST": "smtp.gmail.com",
    "GMAIL_PORT": "587",
    "GMAIL_USERNAME": "sender@gmail.com",
    "GMAIL_APP_PASSWORD": "app_password_16_chars",
}


@patch("smtplib.SMTP")
def test_send_email_ehlo_starttls_ehlo_sequence(mock_smtp_cls):
    """Root-cause fix: EHLO must be re-issued after STARTTLS, before LOGIN."""
    server = MagicMock()
    mock_smtp_cls.return_value.__enter__.return_value = server

    with patch.dict(os.environ, _CREDS):
        result = send_email("recipient@gmail.com", "Subject", "Body")

    assert result["success"] is True
    assert server.starttls.call_count == 1
    assert server.ehlo.call_count >= 2
    ordered = [c[0] for c in server.mock_calls if c[0] in ("ehlo", "starttls", "login", "sendmail")]
    assert ordered[:5] == ["ehlo", "starttls", "ehlo", "login", "sendmail"]


@patch("backend.services.email_service.time.sleep", return_value=None)
@patch("smtplib.SMTP")
def test_send_email_retries_transient_disconnect_with_new_connection(mock_smtp_cls, mock_sleep):
    """A pre-transmission SMTPServerDisconnected is retried once on a NEW connection."""
    good = MagicMock()
    good_server = MagicMock()
    good.__enter__.return_value = good_server
    mock_smtp_cls.side_effect = [
        smtplib.SMTPServerDisconnected("Connection unexpectedly closed"),
        good,
    ]

    with patch.dict(os.environ, _CREDS):
        result = send_email("recipient@gmail.com", "Subject", "Body")

    assert result["success"] is True
    assert mock_smtp_cls.call_count == 2          # brand-new connection on retry
    assert good_server.sendmail.call_count == 1   # delivered exactly once
    mock_sleep.assert_called_once()


@patch("backend.services.email_service.time.sleep", return_value=None)
@patch("smtplib.SMTP")
def test_no_retry_after_send_stage_disconnect(mock_smtp_cls, mock_sleep):
    """Duplicate protection: a disconnect at SEND is never retried (mail may be delivered)."""
    server = MagicMock()
    server.sendmail.side_effect = smtplib.SMTPServerDisconnected("Connection unexpectedly closed")
    mock_smtp_cls.return_value.__enter__.return_value = server

    with patch.dict(os.environ, _CREDS):
        with pytest.raises(EmailServiceError) as ei:
            send_email("recipient@gmail.com", "Subject", "Body")

    assert server.sendmail.call_count == 1   # never resent
    assert mock_smtp_cls.call_count == 1     # no retry connection
    assert ei.value.category == "SMTP_CONNECTION_ERROR"
    assert ei.value.stage == "SEND"
    mock_sleep.assert_not_called()


@patch("backend.services.email_service.time.sleep", return_value=None)
@patch("smtplib.SMTP")
def test_auth_failure_is_not_retried(mock_smtp_cls, mock_sleep):
    server = MagicMock()
    server.login.side_effect = smtplib.SMTPAuthenticationError(535, b"Username and Password not accepted")
    mock_smtp_cls.return_value.__enter__.return_value = server

    with patch.dict(os.environ, _CREDS):
        with pytest.raises(EmailServiceError, match="authentication failed"):
            send_email("recipient@gmail.com", "Subject", "Body")

    assert server.login.call_count == 1
    assert mock_smtp_cls.call_count == 1
    mock_sleep.assert_not_called()


@patch("smtplib.SMTP")
def test_diagnose_smtp_connectivity_ok(mock_smtp_cls):
    """Diagnostic performs TCP+EHLO+STARTTLS+EHLO only: no login, no send."""
    server = MagicMock()
    mock_smtp_cls.return_value = server

    with patch.dict(os.environ, _CREDS):
        result = diagnose_smtp_connectivity()

    assert result["ok"] is True
    assert result["stage_reached"] == "EHLO_AFTER_STARTTLS"
    server.starttls.assert_called_once()
    assert server.ehlo.call_count >= 2
    server.login.assert_not_called()
    server.sendmail.assert_not_called()


@patch("smtplib.SMTP")
def test_diagnose_smtp_connectivity_reports_network_failure(mock_smtp_cls):
    mock_smtp_cls.side_effect = smtplib.SMTPConnectError(421, "Cannot connect")
    with patch.dict(os.environ, _CREDS):
        result = diagnose_smtp_connectivity()
    assert result["ok"] is False
    assert result["category"] == "SMTP_CONNECTION_ERROR"
    assert result["stage_reached"] == "CONNECT"


@patch("backend.services.email_service._send_smtp")
def test_activity_log_records_success(mock_send):
    mock_send.return_value = None
    with patch.dict(os.environ, _CREDS), \
         patch("backend.services.email_service.storage.record_email_log") as mock_rec:
        result = send_email("recipient@gmail.com", "Subject", "Body")

    assert result["success"] is True
    kwargs = mock_rec.call_args.kwargs
    assert kwargs["status"] == "sent"
    assert kwargs["recipient"] == "recipient@gmail.com"


@patch("backend.services.email_service._send_smtp")
def test_activity_log_records_failure_with_safe_category(mock_send):
    mock_send.side_effect = EmailServiceError(
        "Email could not be sent because the Gmail SMTP connection was interrupted.",
        category="SMTP_CONNECTION_ERROR",
        stage="STARTTLS",
    )
    with patch.dict(os.environ, _CREDS), \
         patch("backend.services.email_service.storage.record_email_log") as mock_rec:
        with pytest.raises(EmailServiceError):
            send_email("recipient@gmail.com", "Subject", "Body")

    kwargs = mock_rec.call_args.kwargs
    assert kwargs["status"] == "failed"
    assert "SMTP_CONNECTION_ERROR" in kwargs["error"]
    assert "STARTTLS" in kwargs["error"]
    # Never persist credentials
    assert "app_password_16_chars" not in kwargs["error"]


@patch("backend.services.email_service.time.sleep", return_value=None)
@patch("smtplib.SMTP")
def test_auth_stage_disconnect_is_not_retried(mock_smtp_cls, mock_sleep):
    """A connection drop during AUTH (login) is never retried (lockout safety)
    and yields an actionable App-Password message."""
    server = MagicMock()
    server.login.side_effect = smtplib.SMTPServerDisconnected("Connection unexpectedly closed")
    mock_smtp_cls.return_value.__enter__.return_value = server

    with patch.dict(os.environ, _CREDS):
        with pytest.raises(EmailServiceError) as ei:
            send_email("recipient@gmail.com", "Subject", "Body")

    assert server.login.call_count == 1
    assert mock_smtp_cls.call_count == 1     # no retry connection
    assert ei.value.stage == "AUTH"
    assert ei.value.category == "SMTP_CONNECTION_ERROR"
    assert "16-character App Password" in str(ei.value)
    mock_sleep.assert_not_called()
