def test_studio_resources_feature_off_returns_not_found(client):
    response = client.get("/api/v5/studio/resources")

    assert response.status_code == 404
