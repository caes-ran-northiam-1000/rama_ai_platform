import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import PASSWORD, make_settings, register
from rama_server.app import create_app
from rama_server.feedback import FEEDBACK_FIELDS, FeedbackStore

FIX = Path(__file__).parent / "fixtures"
MASTER, ACCESS = "master-key-0123456789", "access-key-0123456789"


def _bootstrap_keys(admin):
    r = admin.req("POST", "/api/admin/keys", json={"master_key": MASTER, "access_key": ACCESS,
                                                  "bootstrap_password": PASSWORD})
    assert r.status_code == 200, r.text


def test_admin_routes_require_role_and_access_key(client):
    admin = register(client, "admin")
    bob = register(client, "bob")
    assert bob.req("GET", "/api/admin/users").status_code == 403
    assert admin.req("GET", "/api/admin/users").status_code == 403          # keys not configured: fail closed
    assert admin.req("GET", "/api/admin/keys/status").json()["can_bootstrap"] is True
    _bootstrap_keys(admin)
    assert admin.req("GET", "/api/admin/users", headers={"X-Rama-Admin-Key": "wrong-key-000000000"}).status_code == 403
    r = admin.req("GET", "/api/admin/users", headers={"X-Rama-Admin-Key": ACCESS})
    assert r.status_code == 200 and len(r.json()["users"]) == 2
    bob_id = bob.data["user_id"]
    assert admin.req("POST", "/api/admin/users/status", headers={"X-Rama-Admin-Key": ACCESS},
                     json={"user_id": bob_id, "account_status": "disabled"}).status_code == 200
    assert bob.req("GET", "/api/account/profile").status_code == 401
    events = admin.req("GET", "/api/admin/audit", headers={"X-Rama-Admin-Key": ACCESS}).json()["events"]
    assert any(e.get("action") == "admin_keys_initialized" for e in events)


def test_models_admin_only(client):
    admin = register(client, "admin")
    bob = register(client, "bob")
    assert bob.req("POST", "/api/models/activate", json={"backend": "echo"}).status_code == 403
    assert "profile" not in bob.req("GET", "/api/models/status").json()
    assert admin.req("POST", "/api/models/activate", json={"backend": "echo", "save_as": "dev"}).status_code == 200
    assert admin.req("GET", "/api/models/profiles").json()[0]["name"] == "dev"


def test_provider_routing_health_is_admin_only_and_probeable(client):
    admin = register(client, "admin")
    member = register(client, "member")
    assert member.req("GET", "/api/models/providers/health").status_code == 403
    snapshot = admin.req("GET", "/api/models/providers/health")
    assert snapshot.status_code == 200, snapshot.text
    providers = snapshot.json()["providers"]
    assert any(row["provider_id"] == "default" for row in providers)
    default = next(row for row in providers if row["provider_id"] == "default")
    assert "text" in default["capabilities"]
    assert "estimated_cost" in default["health"]
    probe = admin.req("POST", "/api/models/providers/default/probe")
    assert probe.status_code == 200, probe.text
    assert probe.json()["ok"] is True


def test_configured_default_model_can_be_restored_by_admin(client):
    admin = register(client, "admin")
    bob = register(client, "bob")
    assert bob.req("POST", "/api/models/default").status_code == 403
    response = admin.req("POST", "/api/models/default")
    assert response.status_code == 200, response.text
    assert response.json()["backend"] == "echo"


def test_model_backend_ssrf_allowlist(client):
    admin = register(client, "admin")
    r = admin.req("POST", "/api/models/activate",
                  json={"backend": "openai", "config": {"base_url": "http://169.254.169.254/v1", "model": "x"}})
    assert r.status_code == 400
    assert "allow" in r.json()["detail"].lower()


def test_feedback_legacy_tsv_migrates_to_jsonl(tmp_path):
    path = tmp_path / "fb.tsv"
    shutil.copy(FIX / "legacy_feedback.tsv", path)
    store = FeedbackStore(path)
    before = store.read_all()
    assert before and set(FEEDBACK_FIELDS) <= set(before[0])
    assert sum(1 for r in before if not r["_valid"]) == 1   # the misaligned legacy row is detected, not used
    legacy_long = next(r for r in before if r["feedback_id"].startswith("feedback_3a24"))
    assert "\n" in legacy_long["correct_answer"] or len(legacy_long["correct_answer"]) > 200
    saved = store.append({"question": "Multi\nline\tquestion", "correct_answer": "Answer", "feedback_type": "correction",
                          "tags": ["a", "b"], "rating": 4}, "u1")
    persisted = [json.loads(line) for line in store.path.read_text(encoding="utf-8").splitlines()]
    canonical_keys = {
        "schema", "schema_version", "record_id", "title", "collection",
        "parent_record_id", "kind", "tags", "extensions", "feedback",
    }
    assert all(set(r) == canonical_keys for r in persisted)
    rows = store.read_all()
    assert len(rows) == len(before) + 1
    new = next(r for r in rows if r["feedback_id"] == saved["feedback_id"])
    assert new["question"] == "Multi\nline\tquestion" and new["tags_list"] == ["a", "b"]
    store.set_master_rating(saved["feedback_id"], "1")
    assert any(r["feedback_id"] == saved["feedback_id"] for r in store.trusted())
    assert [r["feedback_id"] for r in store.read_all()] == [r["feedback_id"] for r in rows]  # nothing dropped
    assert store.read_all()[0]["correct_answer"] == rows[0]["correct_answer"]          # untouched rows verbatim


def test_feedback_alternate_answers_roundtrip_and_legacy_rows(tmp_path):
    path = tmp_path / "feedback.jsonl"
    path.write_text(json.dumps({
        "record_type": "answer.feedback",
        "feedback_id": "legacy-feedback",
        "question": "Legacy question",
        "correct_answer": "Legacy answer",
    }) + "\n", encoding="utf-8")
    store = FeedbackStore(path)

    legacy = store.read_all()[0]
    assert legacy["correct_answer"] == "Legacy answer"
    assert json.loads(legacy["alternate_answers"]) == [{"answer": "Legacy answer", "rating": ""}]
    assert legacy["reasoning"] == ""

    saved = store.append({
        "feedback_type": "correction",
        "question": "Test question",
        "original_answer": "Original response",
        "original_rating": 2,
        "rating_scale": {"min": 0, "max": 5},
        "reasoning": "Line one explains the rating.\nLine two explains both alternatives.",
        "alternate_answers": [
            {"answer": "First acceptable answer", "rating": 5},
            {"answer": "Second acceptable answer", "rating": 0},
        ],
    }, "test-user")
    record = next(row for row in store.read_all()
                  if row["feedback_id"] == saved["feedback_id"])
    assert record["original_answer"] == "Original response"
    assert record["original_rating"] == "2"
    assert record["reasoning"] == "Line one explains the rating.\nLine two explains both alternatives."
    assert record["correct_answer"] == "First acceptable answer"
    assert record["corrected_rating"] == "5"
    assert json.loads(record["alternate_answers"]) == [
        {"answer": "First acceptable answer", "rating": "5"},
        {"answer": "Second acceptable answer", "rating": "0"},
    ]
    store.set_review(saved["feedback_id"], "accuracy", 80, 60)
    reviewed = next(row for row in store.read_all()
                    if row["feedback_id"] == saved["feedback_id"])
    assert reviewed["corrected_rating"] == "3"
    assert json.loads(reviewed["alternate_answers"])[0]["rating"] == "3"
    assert json.loads(reviewed["alternate_answers"])[1]["rating"] == "0"

    with pytest.raises(ValueError, match="at most 5"):
        store.append({
            "question": "Too many answers",
            "alternate_answers": [{"answer": f"answer {i}", "rating": 3}
                                  for i in range(6)],
        }, "test-user")


def test_feedback_trust_flows_into_retrieval(client):
    admin = register(client, "admin")
    _bootstrap_keys(admin)
    r = admin.req("POST", "/api/feedback", json={"feedback_type": "correction",
                                                "question": "What colour is the Rama test flag?",
                                                "correct_answer": "The Rama test flag is vermilion with a golden border.",
                                                "reasoning": "The two phrasings preserve the same flag colours.",
                                                "alternate_answers": [
                                                    {"answer": "The Rama test flag is vermilion with a golden border.", "rating": 5},
                                                    {"answer": "The Rama flag is golden and vermilion.", "rating": 3},
                                                ]})
    stored = admin.req("GET", "/api/admin/feedback", headers={"X-Rama-Admin-Key": ACCESS}).json()["feedback"]
    assert next(row for row in stored if row["feedback_id"] == r.json()["feedback_id"])["reasoning"] == \
        "The two phrasings preserve the same flag colours."
    fid = r.json()["feedback_id"]
    r = admin.req("POST", f"/api/admin/feedback/{fid}/trust", headers={"X-Rama-Admin-Key": ACCESS},
                  json={"master_rating": 1})
    assert r.status_code == 200, r.text
    hits = admin.req("POST", "/api/knowledge/search", json={"query": "Rama test flag colour vermilion"}).json()["results"]
    assert hits and "vermilion" in hits[0]["text"]
    alternate_hits = admin.req(
        "POST", "/api/knowledge/search",
        json={"query": "Rama flag golden and vermilion"},
    ).json()["results"]
    assert any("golden and vermilion" in hit["text"] for hit in alternate_hits)
    events = admin.req("GET", "/api/admin/audit", headers={"X-Rama-Admin-Key": ACCESS}).json()["events"]
    assert any(e.get("action") == "feedback_trusted" for e in events)


def test_legacy_corpus_imported_and_eval_benchmark(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    shutil.copy(FIX / "knowledge_source_architecture.jsonl", corpus)
    settings = make_settings(tmp_path)
    settings.knowledge_paths = [corpus]
    with TestClient(create_app(settings, frontend_dist=tmp_path / "nodist", import_corpus=True)) as c:
        admin = register(c, "admin")
        cols = admin.req("GET", "/api/knowledge/collections").json()
        rama = next(x for x in cols if x["name"] == "Rama corpus")
        assert rama["chunks"] > 0
        r = admin.req("POST", "/api/eval/retrieval", json={"collection_ids": [rama["collection_id"]], "auto_cases": 20})
        assert r.status_code == 200, r.text
        s = r.json()["summary"]
        assert s["cases"] > 0 and 0 <= s["mrr"] <= 1 and s["hit"] >= 0.5
        retrieval_detail = admin.req("GET", f"/api/eval/runs/{r.json()['run_id']}").json()["details"]["cases"][0]
        assert retrieval_detail["relevant"]
        assert retrieval_detail["top"][0]["rank"] == 1
        assert "score" in retrieval_detail["top"][0]
        assert "target_match" in retrieval_detail["top"][0]
        assert len(retrieval_detail["top"][0]["snippet"]) <= 4000
        r = admin.req("POST", "/api/eval/answers", json={"collection_ids": [rama["collection_id"]],
                                                        "cases": [{"question": "How did Gothic architecture differ from classical?",
                                                                   "expected_answer": "Gothic architecture emphasized pointed arches."}]})
        assert r.status_code == 200, r.text
        answer_detail = admin.req("GET", f"/api/eval/runs/{r.json()['run_id']}").json()["details"]["cases"][0]
        assert answer_detail["expected_answer"] == "Gothic architecture emphasized pointed arches."
        assert isinstance(answer_detail["answer"], str)
        assert len(admin.req("GET", "/api/eval/runs").json()) == 2
        m = admin.req("GET", "/api/eval/metrics").json()
        assert "requests" in m and "feedback" in m
        assert "grounded_samples" in m["requests"] and "contract_samples" in m["requests"]
        assert "contract_passes" in m["requests"] and "contract_failures" in m["requests"]
        bob = register(c, "bob")
        assert bob.req("GET", "/api/eval/metrics").status_code == 403
    # restart: import is idempotent
    with TestClient(create_app(settings, frontend_dist=tmp_path / "nodist", import_corpus=True)) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": PASSWORD})
        cols = [x for x in c.get("/api/knowledge/collections").json() if x["name"] == "Rama corpus"]
        assert len(cols) == 1 and cols[0]["documents"] == 1


def test_account_export_memory_and_delete(client):
    register(client, "admin")
    u = register(client, "alice")
    assert u.req("PATCH", "/api/account/preferences", json={"memory_enabled": True}).status_code == 200
    assert u.req("POST", "/api/account/memory", json={"content": "I prefer metric units."}).status_code == 200
    assert u.req("GET", "/api/account/memory").json()["entries"]
    exp = u.req("GET", "/api/account/export").json()
    assert "api_keys" in exp
    r = u.req("POST", "/api/account/delete", json={"password": PASSWORD, "confirmation": "alice"})
    assert r.status_code == 200, r.text


def test_default_model_profile_loads_on_startup(tmp_path):
    from fastapi.testclient import TestClient

    from conftest import make_settings
    from rama_server.app import create_app
    from rama_server.platform_db import PlatformDB
    s = make_settings(tmp_path)
    PlatformDB(s.data_root / "platform.sqlite3").save_profile("Echo default", "echo", {}, is_default=True)
    with TestClient(create_app(s, import_corpus=False)) as c:
        assert c.app.state.models.status()["backend"] == "echo"
        assert c.app.state.models.status()["last_error"] is None
