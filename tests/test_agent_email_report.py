"""Tests for Agentic Report Generation + PDF Creation + Email Automation workflow."""

import uuid
from unittest.mock import MagicMock, patch

import pytest
from backend.services.agent_service import (
    _is_cancellation,
    _is_confirmation,
    _is_email_intent,
    _pending_email_drafts,
    _pending_email_reports,
    extract_report_query,
    handle_email_tool_call,
    run_agentic_rag,
    tool_email_sender,
    tool_generate_pdf_report,
    tool_generate_report,
    tool_rag_search,
)
from backend.services.pdf_report_service import (
    derive_report_title,
    generate_pdf_report,
    sanitize_filename,
)
from backend.services.retrieval_models import RetrievalResult, RetrievedChunk


@pytest.fixture(autouse=True)
def clean_pending_stores():
    """Ensure in-memory pending email stores are clean before each test."""
    _pending_email_reports.clear()
    _pending_email_drafts.clear()
    yield
    _pending_email_reports.clear()
    _pending_email_drafts.clear()


# ── Unit tests for helpers and tools ─────────────────────────────────────────


def test_is_email_intent_detection():
    assert _is_email_intent("Send this to navyashriuh@gmail.com")
    assert _is_email_intent("Who works on Project Orion? Send report to user@company.com")
    assert _is_email_intent("Email today's summary to HR")
    assert _is_email_intent("Send the report to manager@example.org")
    assert not _is_email_intent("What is the company vacation policy?")
    assert not _is_email_intent("Who works on Project Orion?")


def test_extract_report_query():
    q1 = "Who works on Project Orion and where are their departments located? Send the report to navyashriuh@gmail.com"
    assert "Who works on Project Orion" in extract_report_query(q1)

    q2 = "Send this to navyashriuh@gmail.com. Give me a report on Project Orion employees, their departments and locations."
    assert "Give me a report on Project Orion" in extract_report_query(q2)

    q3 = "Send this to navyashriuh@gmail.com"
    assert extract_report_query(q3) == ""


def test_confirmation_and_cancellation_helpers():
    assert _is_confirmation("Yes, send it.")
    assert _is_confirmation("yes")
    assert _is_confirmation("send it")
    assert _is_confirmation("Confirm")
    assert _is_confirmation("Please send")
    assert _is_confirmation("Sure, go ahead")
    assert not _is_confirmation("What is Project Orion?")

    assert _is_cancellation("No")
    assert _is_cancellation("Cancel")
    assert _is_cancellation("Don't send")
    assert _is_cancellation("Stop")
    assert not _is_cancellation("Yes, send it")


def test_pdf_report_service_generation():
    title = "Project Orion Team Report"
    content = (
        "### Project Orion Team\n\n"
        "| Employee ID | Name | Role | Department |\n"
        "|---|---|---|---|\n"
        "| EMP01 | Alice | Lead Architect | Cloud |\n"
        "| EMP02 | Bob | Security Analyst | Cybersecurity |\n\n"
        "- All team members allocated to Floor 2."
    )
    citations = ["allocations.csv", "floorplan.png"]

    pdf_bytes = generate_pdf_report(title, content, citations)
    assert isinstance(pdf_bytes, bytes)
    assert len(pdf_bytes) > 500
    assert pdf_bytes.startswith(b"%PDF")

    sanitized = sanitize_filename(title)
    assert sanitized == "Project_Orion_Team_Report.pdf"


# ── Agentic Multi-Step Workflow Tests ───────────────────────────────────────


def test_same_turn_report_and_email_asks_confirmation_then_sends():
    """When user requests report + email in single query, agent runs RAG, creates PDF, asks for confirmation, then sends on confirm."""
    mock_retrieval = RetrievalResult(
        chunks=[
            RetrievedChunk(
                id="c1",
                text="Alice Smith and Bob Jones work on Project Orion in Cloud Engineering on Floor 2.",
                filename="project_orion.docx",
                path="project_orion.docx",
            )
        ],
        context="### Project Orion Team\n\n| ID | Name | Department | Location |\n|---|---|---|---|\n| E1 | Alice Smith | Cloud | Floor 2 |\n| E2 | Bob Jones | Cloud | Floor 2 |",
        citations=["project_orion.docx"],
        citation_details=[{"documentName": "project_orion.docx"}],
    )

    conv_id = "test-conv-001"
    user_query = "Who works on Project Orion and where are their departments located? Send the report to navyashriuh@gmail.com"

    with patch("backend.services.agent_service.AgentOrchestrator.execute_plan", return_value=mock_retrieval), \
         patch("backend.services.agent_service.generate_answer", return_value=mock_retrieval.context):

        # Turn 1: User asks query + email
        response1 = run_agentic_rag(
            question=user_query,
            conversation_id=conv_id,
            workspace="enterprise",
        )

        assert response1["agent_action"] == "email_confirmation_pending"
        assert "Recipient: navyashriuh@gmail.com" in response1["answer"]
        assert "Attachment:" in response1["answer"]
        assert ".pdf" in response1["answer"]
        assert "Report generated successfully." in response1["answer"]
        assert "Do you want me to send it?" in response1["answer"]

        # Verify email was NOT sent yet
        assert conv_id in _pending_email_reports

    # Turn 2: User confirms
    with patch("backend.services.agent_service.send_html_email", return_value={"success": True, "message": "Email sent successfully."}) as mock_send:
        response2 = run_agentic_rag(
            question="Yes, send it.",
            conversation_id=conv_id,
            workspace="enterprise",
        )

        assert response2["agent_action"] == "email_sent"
        assert "Report sent successfully to navyashriuh@gmail.com with the PDF attachment." in response2["answer"]
        mock_send.assert_called_once()
        call_kwargs = mock_send.call_args.kwargs
        assert call_kwargs["to"] == "navyashriuh@gmail.com"
        assert call_kwargs["attachments"] is not None
        assert len(call_kwargs["attachments"]) == 1
        assert call_kwargs["attachments"][0]["filename"].endswith(".pdf")
        assert conv_id not in _pending_email_reports


def test_question_first_then_email_in_next_turn():
    """User asks question in turn 1, then requests to email it in turn 2."""
    conv_id = "test-conv-002"
    first_answer = "Key Responsibilities of the IT Department\n\n**IT Asset Management**: Manage hardware and software."
    first_citations = ["IT_Policy.pdf"]

    # Turn 2: User says "Send this to manager@example.com" providing last_answer
    response1 = run_agentic_rag(
        question="Send this to manager@example.com",
        last_answer=first_answer,
        last_citations=first_citations,
        conversation_id=conv_id,
        workspace="enterprise",
    )

    assert response1["agent_action"] == "email_confirmation_pending"
    assert "Recipient: manager@example.com" in response1["answer"]
    assert "Report generated successfully." in response1["answer"]
    assert "Do you want me to send it?" in response1["answer"]

    # Turn 3: User confirms
    with patch("backend.services.agent_service.send_html_email", return_value={"success": True, "message": "Email sent successfully."}) as mock_send:
        response2 = run_agentic_rag(
            question="Confirm, please send.",
            conversation_id=conv_id,
            workspace="enterprise",
        )

        assert response2["agent_action"] == "email_sent"
        assert "Report sent successfully to manager@example.com with the PDF attachment." in response2["answer"]
        mock_send.assert_called_once()


def test_email_prompt_first_then_topic_in_next_turn():
    """User gives email first with no topic, agent asks what to include, user gives topic in next turn."""
    conv_id = "test-conv-003"

    # Turn 1: User says send email with no context
    response1 = run_agentic_rag(
        question="Send this to navyashriuh@gmail.com",
        last_answer="",
        last_citations=[],
        conversation_id=conv_id,
        workspace="enterprise",
    )

    assert response1["agent_action"] == "email_topic_needed"
    assert "What would you like me to include in the report?" in response1["answer"]
    assert "No content available to send" not in response1["answer"]

    # Turn 2: User provides topic
    mock_retrieval = RetrievalResult(
        chunks=[RetrievedChunk(id="c1", text="Project Orion team details.", filename="orion.pdf", path="orion.pdf")],
        context="### Project Orion Report\n\n- Lead: Alice\n- Department: Cloud",
        citations=["orion.pdf"],
        citation_details=[{"documentName": "orion.pdf"}],
    )

    with patch("backend.services.agent_service.AgentOrchestrator.execute_plan", return_value=mock_retrieval), \
         patch("backend.services.agent_service.generate_answer", return_value=mock_retrieval.context):

        response2 = run_agentic_rag(
            question="Give me a report on Project Orion employees, their departments and locations.",
            conversation_id=conv_id,
            workspace="enterprise",
        )

        assert response2["agent_action"] == "email_confirmation_pending"
        assert "Recipient: navyashriuh@gmail.com" in response2["answer"]
        assert "Report generated successfully." in response2["answer"]
        assert "Do you want me to send it?" in response2["answer"]

    # Turn 3: User confirms
    with patch("backend.services.agent_service.send_html_email", return_value={"success": True, "message": "Email sent."}) as mock_send:
        response3 = run_agentic_rag(
            question="Yes, send it.",
            conversation_id=conv_id,
            workspace="enterprise",
        )
        assert response3["agent_action"] == "email_sent"
        assert "Report sent successfully to navyashriuh@gmail.com with the PDF attachment." in response3["answer"]
        mock_send.assert_called_once()


def test_user_cancels_pending_email():
    """User requests email report, but then cancels when prompted for confirmation."""
    conv_id = "test-conv-004"
    mock_retrieval = RetrievalResult(
        chunks=[RetrievedChunk(id="c1", text="Policy text.", filename="policy.pdf", path="policy.pdf")],
        context="Leave policy allows 20 days PTO.",
        citations=["policy.pdf"],
        citation_details=[{"documentName": "policy.pdf"}],
    )

    with patch("backend.services.agent_service.AgentOrchestrator.execute_plan", return_value=mock_retrieval), \
         patch("backend.services.agent_service.generate_answer", return_value="Leave policy allows 20 days PTO."):

        response1 = run_agentic_rag(
            question="What is the leave policy? Send report to user@example.com",
            conversation_id=conv_id,
            workspace="enterprise",
        )
        assert response1["agent_action"] == "email_confirmation_pending"

    # Turn 2: User cancels
    with patch("backend.services.agent_service.send_html_email") as mock_send:
        response2 = run_agentic_rag(
            question="No, cancel",
            conversation_id=conv_id,
            workspace="enterprise",
        )
        assert response2["agent_action"] == "email_cancelled"
        assert "cancelled" in response2["answer"].lower()
        mock_send.assert_not_called()
        assert conv_id not in _pending_email_reports


def test_direct_handle_email_tool_call_without_previous_content_prompts_user():
    """handle_email_tool_call does not return restrictive legacy error when content is missing."""
    res = handle_email_tool_call("Send email to test@domain.org", last_answer="")
    assert res["success"] is False
    assert "No content available to send. Ask a question first" not in res["message"]
    assert "What would you like me to include in the report?" in res["message"]


def test_normal_rag_query_unaffected():
    """Normal RAG queries with no email intent continue untouched through standard pipeline."""
    mock_retrieval = RetrievalResult(
        chunks=[RetrievedChunk(id="c1", text="Vendor security procedures require SOC 2.", filename="vendor.pdf", path="vendor.pdf")],
        context="Vendor security procedures require SOC 2.",
        citations=["vendor.pdf"],
        citation_details=[{"documentName": "vendor.pdf"}],
    )

    with patch("backend.services.agent_service.AgentOrchestrator.execute_plan", return_value=mock_retrieval), \
         patch("backend.services.agent_service.generate_answer", return_value="Vendor security procedures require SOC 2."):

        response = run_agentic_rag(
            question="What are the vendor security review procedures?",
            workspace="enterprise",
        )

        assert response["agent_action"] == "agentic_rag"
        assert "Vendor security procedures require SOC 2." in response["answer"]
        assert response["citations"] == ["vendor.pdf"]


# ── Title & Filename Edge Cases ───────────────────────────────────────────────


def test_derive_report_title_variations():
    # Markdown heading in content
    assert derive_report_title("query", "### **Cloud Infrastructure & Security**\nBody") == "Cloud Infrastructure & Security Report"
    assert derive_report_title("query", "## Q3 Financial Overview Report\nBody") == "Q3 Financial Overview Report"

    # Derived from question
    assert "Project Orion" in derive_report_title("Who works on Project Orion?")
    assert "Vacation Policy" in derive_report_title("What is the vacation policy?")

    # Fallback
    assert derive_report_title("", "") == "Enterprise Intelligence Report"
    assert derive_report_title("   ", "") == "Enterprise Intelligence Report"


def test_sanitize_filename_edge_cases():
    assert sanitize_filename("Project Orion: Architecture (v2)?") == "Project_Orion_Architecture_v2.pdf"
    assert sanitize_filename("Report.pdf") == "Report.pdf"
    assert sanitize_filename("???") == "Report.pdf"
    assert sanitize_filename("") == "Report.pdf"


def test_pdf_report_with_citation_details_fallback():
    title = "Test Citations Report"
    content = "Summary of findings."
    details = [
        {"documentName": "handbook.pdf", "location": "Page 5"},
        {"documentName": "architecture.docx", "location": "Section 2.1"},
    ]
    pdf_bytes = generate_pdf_report(title, content, citations=None, citation_details=details)
    assert isinstance(pdf_bytes, bytes)
    assert len(pdf_bytes) > 500
    assert pdf_bytes.startswith(b"%PDF")


# ── Discrete Agent Tools ───────────────────────────────────────────────────────


def test_discrete_agent_tools_execution():
    mock_retrieval = RetrievalResult(
        chunks=[RetrievedChunk(id="c1", text="Sample chunk text.", filename="doc.pdf", path="doc.pdf")],
        context="Sample chunk context.",
        citations=["doc.pdf"],
        citation_details=[{"documentName": "doc.pdf"}],
    )

    # 1. tool_rag_search
    with patch("backend.services.agent_service.AgentOrchestrator.execute_plan", return_value=mock_retrieval):
        res = tool_rag_search("test query")
        assert isinstance(res, RetrievalResult)
        assert len(res.chunks) == 1

    # 2. tool_generate_report
    with patch("backend.services.agent_service.generate_answer", return_value="### Executive Summary\nSample generated answer."):
        rep = tool_generate_report("test query", mock_retrieval)
        assert "title" in rep
        assert "content" in rep
        assert rep["citations"] == ["doc.pdf"]

    # 3. tool_generate_pdf_report
    pdf_info = tool_generate_pdf_report("Test Title", "Report body text", citations=["doc.pdf"])
    assert pdf_info["filename"] == "Test_Title.pdf"
    assert isinstance(pdf_info["pdf_bytes"], bytes)
    assert pdf_info["size_bytes"] > 100

    # 4. tool_email_sender
    with patch("backend.services.agent_service.send_html_email", return_value={"success": True, "message": "Email sent."}) as mock_send:
        email_res = tool_email_sender(
            to="user@example.com",
            subject="Test Subject",
            content="Test content",
            pdf_bytes=pdf_info["pdf_bytes"],
            filename=pdf_info["filename"],
        )
        assert email_res["success"] is True
        mock_send.assert_called_once()
        args = mock_send.call_args.kwargs
        assert args["to"] == "user@example.com"
        assert args["subject"] == "Test Subject"
        assert len(args["attachments"]) == 1
        assert args["attachments"][0]["filename"] == "Test_Title.pdf"


# ── FastAPI Router Integration Tests ──────────────────────────────────────────


def test_agent_chat_router_endpoint():
    from fastapi.testclient import TestClient
    from backend.app import app
    from backend.services.security_service import get_current_user, hash_password
    from backend.services.storage_service import storage

    client = TestClient(app)
    # /agent/chat authorizes conversation_id against the caller; the user must
    # own the conversation (and belong to its workspace) for a 200.
    user = storage.create_user(
        email=f"agent-api-{uuid.uuid4().hex[:10]}@example.com",
        password_hash=hash_password("Agent-Api-test-pass"),
        name="agent api",
        role="employee",
    )
    app.dependency_overrides[get_current_user] = lambda: {
        "id": user["id"],
        "sub": user["id"],
        "role": "employee",
    }
    storage.add_workspace_member("enterprise", user["id"], "employee")
    conversation = storage.create_conversation("enterprise", "Agent API test", user["id"])

    try:
        mock_retrieval = RetrievalResult(
            chunks=[RetrievedChunk(id="c1", text="Project Orion info.", filename="orion.pdf", path="orion.pdf")],
            context="Project Orion info.",
            citations=["orion.pdf"],
            citation_details=[{"documentName": "orion.pdf"}],
        )

        with patch("backend.services.agent_service.AgentOrchestrator.execute_plan", return_value=mock_retrieval), \
             patch("backend.services.agent_service.generate_answer", return_value="Project Orion details."):

            # 1. Ask report + email
            resp1 = client.post(
                "/agent/chat",
                json={
                    "question": "Who works on Project Orion? Send report to analyst@example.com",
                    "conversation_id": conversation["id"],
                },
            )
            assert resp1.status_code == 200
            data1 = resp1.json()
            assert data1["agent_action"] == "email_confirmation_pending"
            assert "Recipient: analyst@example.com" in data1["answer"]

        # 2. Confirm send
        with patch("backend.services.agent_service.send_html_email", return_value={"success": True, "message": "Sent"}):
            resp2 = client.post(
                "/agent/chat",
                json={
                    "question": "Yes, send it.",
                    "conversation_id": conversation["id"],
                },
            )
            assert resp2.status_code == 200
            data2 = resp2.json()
            assert data2["agent_action"] == "email_sent"
            assert "Report sent successfully to analyst@example.com" in data2["answer"]

    finally:
        app.dependency_overrides.clear()


def test_email_router_agent_send_endpoint():
    from fastapi.testclient import TestClient
    from backend.app import app
    from backend.services.security_service import get_current_user

    client = TestClient(app)
    app.dependency_overrides[get_current_user] = lambda: {"sub": "test-user", "role": "employee"}

    try:
        with patch("backend.services.agent_service.send_html_email", return_value={"success": True, "message": "Sent"}) as mock_send:
            resp = client.post(
                "/email/agent-send",
                json={
                    "command": "Send this report to manager@example.com",
                    "last_answer": "### Quarterly Summary\nRevenue increased by 15%.",
                    "last_citations": ["finance.xlsx"],
                },
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["success"] is True
            assert data["recipient"] == "manager@example.com"
            assert data["attachment"].endswith(".pdf")
            mock_send.assert_called_once()
    finally:
        app.dependency_overrides.clear()

