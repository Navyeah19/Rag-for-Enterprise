"""Conversation titles must describe the first user message, not placeholders."""

import pytest

from backend.services.storage_service import (
    ConversationStore,
    derive_conversation_title,
    is_generic_conversation_title,
)


@pytest.fixture()
def store(tmp_path):
    return ConversationStore(str(tmp_path / "titles.db"))


def _first_user_message(store, conversation_id):
    return next(m for m in store.get_messages(conversation_id) if m["role"] == "user")


def test_derive_title_keeps_short_question_and_normalizes_whitespace():
    assert (
        derive_conversation_title("  What is our   company leave policy?  ")
        == "What is our company leave policy?"
    )
    assert derive_conversation_title("Explain the employee handbook") == (
        "Explain the employee handbook"
    )
    assert derive_conversation_title("Compare annual and sick leave") == (
        "Compare annual and sick leave"
    )
    assert derive_conversation_title("Summarize project milestones") == (
        "Summarize project milestones"
    )


def test_derive_title_truncates_long_questions_on_a_word_boundary():
    title = derive_conversation_title(
        "Please explain in detail how the annual leave policy works for employees "
        "who joined partway through the year and how carryover is handled",
        max_length=60,
    )
    assert len(title) <= 61
    assert title.endswith("…")
    assert not title.endswith(" …")
    assert len(title.rstrip("…").split()[-1]) > 1


def test_generic_title_detection_covers_placeholders_and_connector_labels():
    for title in ["New Chat", "  untitled ", "Enterprise chat", "Google Drive import 2026-01-01"]:
        assert is_generic_conversation_title(title)
    assert not is_generic_conversation_title("What is our company leave policy?")


def test_auto_title_uses_first_message_without_reordering_history(store):
    conversation = store.create_conversation("enterprise", user_id="user-1")
    original_updated = conversation["updated_at"]

    updated = store.apply_auto_title(
        conversation["id"], derive_conversation_title("Explain the employee handbook")
    )

    assert updated["title"] == "Explain the employee handbook"
    assert updated["updated_at"] == original_updated
    assert updated["metadata"]["title_source"] == "auto"
    assert updated["id"] == conversation["id"]


def test_auto_title_does_not_overwrite_a_manual_rename(store):
    conversation = store.create_conversation("enterprise")
    store.rename_conversation(conversation["id"], "My private notes")

    updated = store.apply_auto_title(conversation["id"], "What is our leave policy?")

    assert updated["title"] == "My private notes"
    assert updated["metadata"]["title_source"] == "manual"


def test_backfill_migrates_only_placeholder_titles_and_preserves_data(store):
    generic = store.create_conversation("enterprise")
    user_message = store.add_message(generic["id"], "user", "What is our company leave policy?")
    store.add_message(generic["id"], "assistant", "Twenty days per year.")
    updated_before = store.get_conversation(generic["id"])["updated_at"]

    titled = store.create_conversation("enterprise", title="Quarterly budget review")
    store.add_message(titled["id"], "user", "Summarize the quarterly budget")

    manual = store.create_conversation("enterprise")
    store.rename_conversation(manual["id"], "New Chat")
    store.add_message(manual["id"], "user", "Compare annual and sick leave")

    empty = store.create_conversation("enterprise")

    migrated = store.backfill_conversation_titles()

    assert migrated == 1
    migrated_conversation = store.get_conversation(generic["id"])
    assert migrated_conversation["title"] == "What is our company leave policy?"
    assert migrated_conversation["metadata"]["title_source"] == "auto"
    assert migrated_conversation["updated_at"] == updated_before
    messages = store.get_messages(generic["id"])
    assert [m["id"] for m in messages][0] == user_message["id"]
    assert len(messages) == 2

    assert store.get_conversation(titled["id"])["title"] == "Quarterly budget review"
    # A manually chosen placeholder title is still respected.
    assert store.get_conversation(manual["id"])["title"] == "New Chat"
    assert store.get_conversation(manual["id"])["metadata"]["title_source"] == "manual"
    assert store.get_conversation(empty["id"])["title"] == "New Chat"


def test_backfill_skips_conversations_without_a_user_message(store):
    conversation = store.create_conversation("enterprise")
    store.add_message(conversation["id"], "assistant", "Welcome")

    assert store.backfill_conversation_titles() == 0
    assert store.get_conversation(conversation["id"])["title"] == "New Chat"
