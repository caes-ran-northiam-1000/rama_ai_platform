from conftest import register


def _key(u, scopes):
    r = u.req("POST", "/api/account/api-keys", json={"name": "test", "scopes": scopes})
    assert r.status_code == 200, r.text
    assert r.json()["key"].startswith("rk_")
    return r.json()


def test_api_key_lifecycle_and_scopes(client):
    u = register(client, "alice")
    k = _key(u, ["knowledge:read"])
    client.cookies.clear()
    auth = {"Authorization": f"Bearer {k['key']}"}
    assert client.get("/api/knowledge/collections", headers=auth).status_code == 200
    assert client.get("/v1/models", headers=auth).status_code == 403            # lacks chat scope
    assert client.get("/api/account/api-keys", headers=auth).status_code == 403  # session-only route
    assert client.get("/v1/models", headers={"Authorization": "Bearer rk_bogus"}).status_code == 401
    listed = u.req("GET", "/api/account/api-keys").json()
    assert listed[0]["key_id"] == k["key_id"] and "key" not in listed[0]
    assert u.req("DELETE", f"/api/account/api-keys/{k['key_id']}").status_code == 200
    client.cookies.clear()
    assert client.get("/api/knowledge/collections", headers=auth).status_code == 401


def test_session_token_is_not_a_bearer_credential(client):
    u = register(client, "alice")
    client.cookies.clear()
    assert client.get("/v1/models", headers={"Authorization": f"Bearer {u.cookie}"}).status_code == 401


def test_member_cannot_create_admin_key(client):
    register(client, "admin")
    bob = register(client, "bob")
    assert bob.req("POST", "/api/account/api-keys", json={"name": "x", "scopes": ["admin"]}).status_code == 403


def test_openai_chat_completions(client):
    u = register(client, "alice")
    k = _key(u, ["chat"])
    client.cookies.clear()
    auth = {"Authorization": f"Bearer {k['key']}"}
    r = client.post("/v1/chat/completions", headers=auth,
                    json={"model": "rama", "messages": [{"role": "user", "content": "Hello there friend"}]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["object"] == "chat.completion"
    assert "Hello there friend" in body["choices"][0]["message"]["content"]

    with client.stream("POST", "/v1/chat/completions", headers=auth,
                       json={"messages": [{"role": "user", "content": "stream please"}], "stream": True}) as s:
        text = "".join(s.iter_text())
    assert text.rstrip().endswith("data: [DONE]")
    assert "chat.completion.chunk" in text


def test_openai_embeddings(client):
    u = register(client, "alice")
    k = _key(u, ["chat"])
    client.cookies.clear()
    r = client.post("/v1/embeddings", headers={"Authorization": f"Bearer {k['key']}"}, json={"input": ["a b", "c"]})
    assert r.status_code == 200, r.text
    assert len(r.json()["data"]) == 2
