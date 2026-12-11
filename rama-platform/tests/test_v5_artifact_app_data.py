from rama_server.v5.artifact_store import ArtifactStore


def test_app_data_is_owner_scoped_filtered_and_hidden_from_general_listing(tmp_path):
    store = ArtifactStore(tmp_path)
    paste = {
        "id": "rama-app-pastetome-paste-1",
        "title": "Code snippet",
        "kind": "document",
        "content": "print('hello')",
        "spec": {
            "ramaAppId": "pastetome",
            "ramaItemId": "paste-1",
            "ramaAppData": {"content": "<p>print('hello')</p>"},
        },
    }
    store.upsert(paste, "user-a")
    store.upsert({
        **paste,
        "id": "ordinary-artifact",
        "title": "Regular artifact",
        "spec": {},
    }, "user-a")
    store.upsert({**paste, "id": "other-user-artifact"}, "user-b")

    general = store.list("user-a")
    app_records = store.list("user-a", app_id="pastetome")

    assert {item["id"] for item in general} == {
        "rama-app-pastetome-paste-1",
        "ordinary-artifact",
    }
    saved_paste = next(item for item in general if item["id"] == "rama-app-pastetome-paste-1")
    assert "ramaAppId" in saved_paste["spec"]
    assert "ramaAppData" not in saved_paste["spec"]
    assert len(app_records) == 1
    assert app_records[0]["spec"]["ramaAppData"] == {"content": "<p>print('hello')</p>"}
    assert store.list("user-b", app_id="pastetome")[0]["id"] == "other-user-artifact"


def test_app_data_listing_supports_stable_pagination(tmp_path):
    store = ArtifactStore(tmp_path)
    for index in range(3):
        store.upsert({
            "id": f"rama-app-presentations-deck-{index}",
            "title": f"Deck {index}",
            "kind": "document",
            "content": "Saved in My Presentations.",
            "updatedAt": f"2026-12-12T00:00:0{index}Z",
            "spec": {"ramaAppId": "presentations", "ramaItemId": f"deck-{index}",
                     "ramaAppData": {"deckId": f"deck-{index}"}},
        }, "user-a")

    first_page = store.list("user-a", limit=2, app_id="presentations", offset=0)
    second_page = store.list("user-a", limit=2, app_id="presentations", offset=2)

    assert [item["id"] for item in first_page] == [
        "rama-app-presentations-deck-2",
        "rama-app-presentations-deck-1",
    ]
    assert [item["id"] for item in second_page] == ["rama-app-presentations-deck-0"]
