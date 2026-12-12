import base64

from conftest import register, sse_events


def test_upload_persists_message_reference_and_conversation_delete_cleans_file(client):
    user = register(client, "attachmentowner")
    response = user.req(
        "POST", "/api/chat/attachments",
        files={"file": ("meeting.md", b"# Meeting\n\nDecisions and next steps.", "text/markdown")},
    )
    assert response.status_code == 201, response.text
    attachment = response.json()["attachment"]
    assert attachment["name"] == "meeting.md"
    listed = user.req("GET", "/api/chat/attachments")
    assert listed.status_code == 200
    assert listed.json()["attachments"] == [{
        **attachment, "conversation_ids": [],
    }]

    streamed = user.req("POST", "/api/chat/stream", json={
        "question": "Summarize the attached meeting notes.",
        "use_knowledge": False,
        "attachment_ids": [attachment["id"]],
    })
    assert streamed.status_code == 200, streamed.text
    saved = next(event for event in sse_events(streamed.text) if event["type"] == "saved")
    conversation_id = saved["conversation_id"]
    listed = user.req("GET", "/api/chat/attachments")
    assert listed.status_code == 200
    assert listed.json()["attachments"][0]["conversation_ids"] == [conversation_id]
    conversation = user.req(
        "GET", f"/api/conversations/{conversation_id}?tree=true").json()
    user_message = next(item for item in conversation["messages"] if item["role"] == "user")
    assert user_message["data"]["attachments"] == [attachment]
    export = user.req("GET", "/api/account/export")
    assert export.status_code == 200, export.text
    exported = next(
        item for item in export.json()["attachments"]
        if item["attachment_id"] == attachment["id"])
    assert exported["original_base64"] == base64.b64encode(
        b"# Meeting\n\nDecisions and next steps.").decode("ascii")

    deleted = user.req("DELETE", f"/api/conversations/{conversation_id}")
    assert deleted.status_code == 200, deleted.text
    assert user.req(
        "GET", f"/api/chat/attachments/{attachment['id']}").status_code == 404


def test_attachment_metadata_and_content_are_owner_scoped(client):
    owner = register(client, "attachmentowner2")
    response = owner.req(
        "POST", "/api/chat/attachments",
        files={"file": ("private.txt", b"private content", "text/plain")},
    )
    assert response.status_code == 201, response.text
    attachment_id = response.json()["attachment"]["id"]

    other = register(client, "attachmentother")
    assert other.req(
        "GET", f"/api/chat/attachments/{attachment_id}").status_code == 404
    assert other.req(
        "GET", f"/api/chat/attachments/{attachment_id}/content").status_code == 404

    content = owner.req(
        "GET", f"/api/chat/attachments/{attachment_id}/content")
    assert content.status_code == 200
    assert content.content == b"private content"
    assert content.headers["content-disposition"].startswith("attachment;")


def test_attachment_listing_is_owner_scoped_and_paginated(client):
    owner = register(client, "attachmentlistowner")
    ids = []
    for name in ("first.txt", "second.txt"):
        response = owner.req(
            "POST", "/api/chat/attachments",
            files={"file": (name, name.encode(), "text/plain")},
        )
        assert response.status_code == 201, response.text
        ids.append(response.json()["attachment"]["id"])

    page = owner.req("GET", "/api/chat/attachments?limit=1&offset=0")
    assert page.status_code == 200, page.text
    assert page.json()["count"] == 2
    assert len(page.json()["attachments"]) == 1
    assert page.json()["attachments"][0]["id"] in ids

    other = register(client, "attachmentlistother")
    response = other.req("GET", "/api/chat/attachments")
    assert response.status_code == 200
    assert response.json()["count"] == 0
    assert response.json()["attachments"] == []
