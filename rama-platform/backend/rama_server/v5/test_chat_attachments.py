import pytest

from rama_server.v5 import chat_attachments
from rama_server.v5.chat_attachments import (
    AttachmentNotFound, ChatAttachmentStore,
)


class FakeAccounts:
    def __init__(self, root):
        self.root = root

    def _user_directory(self, user_id):
        directory = self.root / user_id
        directory.mkdir(parents=True, exist_ok=True)
        return directory


def test_original_is_owner_scoped_and_deleted_after_last_conversation(tmp_path):
    accounts = FakeAccounts(tmp_path)
    store = ChatAttachmentStore(accounts)
    attachment = store.create("usr_" + "a" * 32, "../report.pdf", b"%PDF-1.7")

    assert attachment["name"] == "report.pdf"
    assert attachment["media_type"] == "application/pdf"
    assert store.read("usr_" + "a" * 32, attachment["id"])[1] == b"%PDF-1.7"
    with pytest.raises(AttachmentNotFound):
        store.get("usr_" + "b" * 32, attachment["id"])

    store.link_to_conversation("usr_" + "a" * 32, attachment["id"], "chat_one")
    with pytest.raises(ValueError, match="used in a conversation"):
        store.delete_unlinked("usr_" + "a" * 32, attachment["id"])
    store.unlink_conversation(
        "usr_" + "a" * 32, [attachment["id"]], "chat_one")
    with pytest.raises(AttachmentNotFound):
        store.get("usr_" + "a" * 32, attachment["id"])


def test_extract_text_is_cached_for_user_export(tmp_path):
    store = ChatAttachmentStore(FakeAccounts(tmp_path))
    attachment = store.create(
        "usr_" + "a" * 32, "notes.md", b"# Meeting notes\n\nA useful summary.")

    result = store.extract_text("usr_" + "a" * 32, attachment["id"])

    assert result["status"] == "ok"
    assert result["persisted"] is True
    assert "A useful summary." in store.cached_text(
        "usr_" + "a" * 32, attachment["id"])


def test_per_user_storage_limit_is_enforced(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_attachments, "USER_ATTACHMENT_MAX_BYTES", 3)
    store = ChatAttachmentStore(FakeAccounts(tmp_path))
    store.create("usr_" + "a" * 32, "one.txt", b"12")

    with pytest.raises(ValueError, match="storage for this account is full"):
        store.create("usr_" + "a" * 32, "two.txt", b"34")
