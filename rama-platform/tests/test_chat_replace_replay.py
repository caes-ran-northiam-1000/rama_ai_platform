"""Replacements supersede buffered token text for reconnect recovery."""
from rama_server.routers import chat as chat_router


def test_replace_is_replayed_in_memory_and_from_jsonl(tmp_path, monkeypatch):
    request_id = "replace-replay-test"
    monkeypatch.delitem(chat_router._TOKEN_LOG, request_id, raising=False)
    monkeypatch.delitem(chat_router._V5_EVENT_LOG, request_id, raising=False)
    data_root_token = chat_router._DATA_ROOT.set(str(tmp_path))
    event_path = str(tmp_path / "v5_events" / f"{request_id}.jsonl")

    try:
        chat_router._log_token(request_id, "stale draft")
        chat_router._log_replace(request_id, "clean final")

        events, tokens = chat_router._read_replay(request_id)
        assert tokens == "clean final"
        assert events == [{"type": "replace", "text": "clean final"}]

        chat_router._TOKEN_LOG.pop(request_id)
        chat_router._V5_EVENT_LOG.pop(request_id)
        events, tokens = chat_router._read_replay(request_id)
        assert tokens == "clean final"
        assert events == [{"type": "replace", "text": "clean final"}]
    finally:
        chat_router._DATA_ROOT.reset(data_root_token)
        handle = chat_router._EVENT_HANDLES.pop(event_path, None)
        if handle is not None:
            handle.close()
