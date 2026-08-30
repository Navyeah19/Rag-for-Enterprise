from datetime import datetime, timedelta, timezone

from backend.services import memory_service as memory
from backend.services.storage_service import ConversationStore


def test_is_expired_boundaries():
    fresh = datetime.now(timezone.utc).isoformat()
    assert memory._is_expired(fresh) is False
    old = (datetime.now(timezone.utc) - timedelta(days=10_000)).isoformat()
    assert memory._is_expired(old) is True
    assert memory._is_expired("not-a-date") is False


def test_similarity_dedup_collapses_near_duplicates():
    scored = [
        {"id": "a", "embedding": [1.0, 0.0]},
        {"id": "b", "embedding": [0.99, 0.1]},
        {"id": "c", "embedding": [0.0, 1.0]},
    ]
    result = memory._similarity_dedup(scored, threshold=0.95)
    ids = {item["id"] for item in result}
    assert "a" in ids
    assert "b" not in ids
    assert "c" in ids


def test_record_memory_dedup_skips_unchanged(monkeypatch, tmp_path):
    store = ConversationStore(str(tmp_path / "memory.db"))
    monkeypatch.setattr(memory, "storage", store)
    conversation = store.create_conversation("enterprise", "PTO Discussion")
    store.add_message(conversation["id"], "user", "How much PTO do I get?")
    store.add_message(conversation["id"], "assistant", "20 to 30 days.")

    monkeypatch.setattr(memory, "generate_embedding", lambda text: [1.0, 0.0, 0.0])
    first = memory.record_memory(conversation["id"])
    assert first is not None

    second = memory.record_memory(conversation["id"])
    assert second["conversation_id"] == first["conversation_id"]
    assert len(store.list_memory_entries()) == 1

    store.add_message(conversation["id"], "assistant", "Plus 5 more days on tenure.")
    monkeypatch.setattr(memory, "generate_embedding", lambda text: [0.0, 0.0, 1.0])
    refreshed = memory.record_memory(conversation["id"])
    assert refreshed is not None
    assert len(store.list_memory_entries()) == 1
    assert "Plus 5 more days" in refreshed["text"]


def test_prune_expired_memory(monkeypatch, tmp_path):
    store = ConversationStore(str(tmp_path / "memory2.db"))
    monkeypatch.setattr(memory, "storage", store)
    conversation = store.create_conversation("enterprise")
    store.save_memory_entry(conversation["id"], "old entry", [0.1, 0.2])
    with store._lock:
        store._conn.execute(
            "UPDATE memory_entries SET updated_at = ? WHERE conversation_id = ?",
            ("2020-01-01T00:00:00+00:00", conversation["id"]),
        )
        store._conn.commit()
    removed = memory.prune_expired_memory()
    assert removed == 1
    assert store.list_memory_entries() == []
