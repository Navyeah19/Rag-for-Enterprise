import pytest

from backend.services.storage_service import ConversationStore
from backend.services import memory_service as memory


def test_conversation_crud(tmp_path):
    store = ConversationStore(str(tmp_path / "test.db"))
    conversation = store.create_conversation("enterprise", "Leave Policy Q&A")
    assert conversation["workspace"] == "enterprise"
    assert conversation["title"] == "Leave Policy Q&A"

    renamed = store.rename_conversation(conversation["id"], "Updated Title")
    assert renamed["title"] == "Updated Title"

    assert store.get_conversation(conversation["id"])["id"] == conversation["id"]
    assert store.list_conversations("enterprise")[0]["id"] == conversation["id"]
    assert store.count_conversations("enterprise") == 1

    assert store.delete_conversation(conversation["id"])
    assert store.get_conversation(conversation["id"]) is None


def test_conversation_search_matches_title_and_messages(tmp_path):
    store = ConversationStore(str(tmp_path / "test.db"))
    conversation = store.create_conversation("enterprise")
    store.add_message(conversation["id"], "user", "What is the PTO policy for a 5-year employee?")
    store.add_message(conversation["id"], "assistant", "25 days (200 hours).")

    results = store.search_conversations("5-year employee")
    assert results[0]["id"] == conversation["id"]
    results = store.search_conversations("25 days")
    assert results[0]["id"] == conversation["id"]
    store.delete_conversation(conversation["id"])


def test_messages_and_citations_persist(tmp_path):
    store = ConversationStore(str(tmp_path / "test.db"))
    conversation = store.create_conversation("upload")
    store.add_message(conversation["id"], "user", "Summarize the handbook")
    assistant = store.add_message(conversation["id"], "assistant", "The handbook covers leave and security.")
    store.add_citations(
        assistant["id"],
        ["HR handbook.pdf"],
        [{"documentName": "HR handbook.pdf", "pageNumber": 3, "chunk_text": "leave and security"}],
    )

    messages = store.get_messages(conversation["id"])
    assert len(messages) == 2
    assert messages[1]["citations"][0]["documentName"] == "HR handbook.pdf"
    assert messages[1]["citations"][0]["pageNumber"] == 3

    history = store.get_recent_history(conversation["id"], turns=2)
    assert len(history) == 2
    store.delete_conversation(conversation["id"])


def test_conversation_files_dedupe_by_hash(tmp_path):
    store = ConversationStore(str(tmp_path / "test.db"))
    conversation = store.create_conversation("upload")
    store.add_conversation_file(
        conversation["id"],
        "report.pdf",
        "/tmp/report.pdf",
        1024,
        "abc123",
        metadata={"workspace": "upload"},
    )
    duplicate = store.find_file_by_hash(conversation["id"], "abc123")
    assert duplicate is not None
    assert store.find_file_by_name(conversation["id"], "report.pdf")["content_hash"] == "abc123"
    assert store.find_file_by_hash(conversation["id"], "zzz") is None
    store.delete_conversation(conversation["id"])


def test_kb_documents_upsert(tmp_path):
    store = ConversationStore(str(tmp_path / "test.db"))
    store.upsert_kb_document("handbook.pdf", {"path": "knowledge_base/handbook.pdf", "size": 100, "chunk_count": 4, "status": "indexed", "indexed_at": "now"})
    document = store.get_kb_document("handbook.pdf")
    assert document["chunk_count"] == 4
    assert document["status"] == "indexed"
    store.upsert_kb_document("handbook.pdf", {"path": "knowledge_base/handbook.pdf", "size": 100, "chunk_count": 6, "status": "indexed", "indexed_at": "now2"})
    assert store.get_kb_document("handbook.pdf")["chunk_count"] == 6
    store.remove_kb_document("handbook.pdf")
    assert store.get_kb_document("handbook.pdf") is None


def test_memory_entry_roundtrip(tmp_path):
    store = ConversationStore(str(tmp_path / "test.db"))
    conversation = store.create_conversation("enterprise")
    store.save_memory_entry(conversation["id"], "discussed leave policy", [0.1, 0.2, 0.3])
    entry = store.get_memory_entry(conversation["id"])
    assert entry["text"] == "discussed leave policy"
    assert len(entry["embedding"]) == 3
    assert entry["embedding"][0] == pytest.approx(0.1, abs=1e-3)
    store.save_memory_entry(conversation["id"], "updated memory", [0.5, 0.6])
    assert store.get_memory_entry(conversation["id"])["text"] == "updated memory"
    store.delete_conversation(conversation["id"])
    assert store.get_memory_entry(conversation["id"]) is None


def test_memory_intent_detection_generic():
    assert memory.has_memory_intent("Continue yesterday's discussion about leave policy")
    assert memory.has_memory_intent("What were we discussing last session?")
    assert memory.has_memory_intent("Can you remember our earlier HR discussion?")
    assert memory.has_memory_intent("Summarize what we discussed yesterday")
    assert not memory.has_memory_intent("What is the company leave policy?")


def test_memory_build_text_uses_conversation(tmp_path):
    store = ConversationStore(str(tmp_path / "test.db"))
    conversation = store.create_conversation("enterprise", "PTO Discussion")
    store.add_message(conversation["id"], "user", "How much PTO do I get?")
    store.add_message(conversation["id"], "assistant", "20 to 30 days depending on tenure.")
    text = memory.build_memory_text(conversation, store.get_messages(conversation["id"]))
    assert "PTO Discussion" in text
    assert "How much PTO do I get?" in text
    assert "20 to 30 days depending on tenure." in text
    store.delete_conversation(conversation["id"])
