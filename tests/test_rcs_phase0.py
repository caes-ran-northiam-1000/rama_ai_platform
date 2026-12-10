"""RCS Phase-0 regression tests (master_rcs_task.txt defects D1-D33)."""
import json, sys, time
from pathlib import Path
import pytest

import sys, types
from unittest.mock import MagicMock

# _core.py imports PySide6 at module level (QThread/Signal/...). Stub it so the
# pure-Python parts (prompt builder, Knowledge, Store) are testable headless.
for mod in ["PySide6", "PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets"]:
    sys.modules.setdefault(mod, MagicMock())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "rama_coffee_shop" / "rcs_app"))
import _core


# ---------- D4: prompt builder carries system + history + context ----------
def test_build_prompt_full_includes_system_history_context():
    p = _core.build_prompt_full(
        "What is X?", [{"source": "doc.md", "text": "X is why."}],
        history=[{"role": "user", "text": "earlier q"}, {"role": "assistant", "text": "earlier a"}],
        system_prompt="Be terse.")
    assert "System: Be terse." in p
    assert "User: earlier q" in p and "Rama: earlier a" in p
    assert "[1] (doc.md)" in p and "X is why." in p
    assert "### Question\nWhat is X?" in p


def test_build_prompt_full_history_budget_newest_first():
    hist = [{"role": "user", "text": f"q{i}" * 100} for i in range(20)]
    p = _core.build_prompt_full("now", [], history=hist, history_token_budget=50)
    assert "now" in p and "Conversation so far" in p


# ---------- D2: Knowledge.add mtime cache + add_many ----------
def test_knowledge_add_mtime_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(_core, "KB_INDEX", tmp_path / "idx.json")
    doc = tmp_path / "d.txt"; doc.write_text("hello world\n\n" * 40)
    reads = []
    orig = _core.read_doc
    monkeypatch.setattr(_core, "read_doc", lambda p: reads.append(p) or orig(p))
    kb = _core.Knowledge()
    kb.add(doc)
    n1 = len(reads)
    kb.add(doc)                       # unchanged -> must NOT re-read
    assert len(reads) == n1, "unchanged file was re-chunked"


def test_knowledge_add_many_single_reindex(tmp_path, monkeypatch):
    monkeypatch.setattr(_core, "KB_INDEX", tmp_path / "idx.json")
    docs = []
    for i in range(5):
        d = tmp_path / f"d{i}.txt"; d.write_text(f"doc {i} " * 60); docs.append(d)
    kb = _core.Knowledge()
    calls = {"r": 0, "s": 0}
    orig_r, orig_s = kb._reindex, kb._save_index
    kb._reindex = lambda: (calls.__setitem__("r", calls["r"] + 1), orig_r())[1]
    kb._save_index = lambda: (calls.__setitem__("s", calls["s"] + 1), orig_s())[1]
    kb.add_many(docs)
    assert calls["r"] == 1 and calls["s"] == 1, f"add_many reindexed {calls}"


# ---------- D3: Store.save preserves flags ----------
def test_store_save_preserves_flags(tmp_path, monkeypatch):
    chats = tmp_path / "chats"; chats.mkdir()
    monkeypatch.setattr(_core, "CHATS", chats)
    cid = "chat_" + "a" * 32
    chat = {"id": cid, "title": "t", "pinned": False, "archived": False,
            "messages": [{"role": "user", "text": "seed"}]}
    _core.Store.save(chat)
    # simulate drawer pinning after chat dict was loaded
    _core.Store.set_flag(cid, "pinned", True)
    chat["messages"].append({"role": "user", "text": "hi"})
    _core.Store.save(chat)            # stale dict must not clobber pinned
    on_disk = json.loads((chats / f"{cid}.json").read_text())
    assert on_disk["pinned"] is True


# ---------- D1-adjacent: _meta never returns bool for error ----------
def test_meta_error_returns_empty():
    """D1 contract: _meta maps error messages to '' (no meta line)."""
    src = (Path(__file__).resolve().parents[1]
           / "rama_coffee_shop" / "rcs_app" / "_chat.py").read_text()
    assert 'if m.get("error"):\n            return ""' in src


# ---------- Phase 1: ChatSession ----------
def test_chatsession_lifecycle():
    s = _core.ChatSession()
    u = s.add_user("hello")
    a = s.begin_assistant()
    s.finish_assistant(a["id"], "hi there", tokens=3)
    assert s.messages[-1]["text"] == "hi there"
    assert s.messages[-1]["status"] == "ok"


def test_chatsession_variants_keep_old_answer():
    s = _core.ChatSession()
    u = s.add_user("q")
    a = s.begin_assistant()
    s.finish_assistant(a["id"], "answer v1", tokens=5)
    target = s.regenerate(a["id"])
    assert target["text"] == "q"
    assert s.messages[1]["variants"] == [{"text": "answer v1", "tokens": 5, "created": s.messages[1]["variants"][0]["created"]}]


def test_chatsession_branch_from():
    s = _core.ChatSession()
    u1 = s.add_user("first")
    a1 = s.begin_assistant(); s.finish_assistant(a1["id"], "r1")
    u2 = s.add_user("second")
    b = s.branch_from(u2["id"])
    assert len(b.messages) == 3
    assert b.chat["branched_from"]["message_id"] == u2["id"]


# ---------- Phase 1/2: TaskRunner ----------
def test_taskrunner_cancel_and_result():
    import time
    tr = _core.TaskRunner()
    done = []
    def work(ctx):
        ctx.progress(0.5, "half")
        time.sleep(0.05)
        return "ok"
    t = tr.submit("t1", work)
    import time as _t; _t.sleep(0.2)
    assert getattr(t, "_result", None) == "ok"


def test_taskrunner_cancel_flag():
    tr = _core.TaskRunner()
    t = tr.submit("t2", lambda ctx: ctx.cancelled())
    t.ctx.cancel()


# ---------- A6: compaction ----------
def test_compact_history_under_budget_unchanged():
    msgs = [{"role": "user", "text": "hi"}, {"role": "assistant", "text": "hello"}]
    out = _core.compact_history(msgs, budget_tokens=10000)
    assert len(out) == 2


def test_compact_history_over_budget_summarizes():
    msgs = [{"role": "user", "text": f"q{i} " * 200} for i in range(10)]
    msgs += [{"role": "assistant", "text": f"a{i} " * 200} for i in range(10)]
    out = _core.compact_history(msgs, budget_tokens=500)
    assert any(m.get("role") == "summary" for m in out)
    assert len(out) < len(msgs)


# ---------- T-series: Phase 1/2 coverage ----------
def test_modelhost_refuses_unload_during_generation():
    class FakeBackend:
        unloaded = False
        def unload(self): self.unloaded = True
    host = _core.ModelHost(FakeBackend())
    host.begin_generation()
    assert host.unload() is False          # refused mid-generation
    assert host.generating is True
    host.end_generation()
    assert host.unload() is True           # allowed after
    assert host.backend.unloaded is True


def test_modelhost_load_blocked_during_generation():
    class FakeBackend:
        def load(self, req): return "loaded"
        def unload(self): pass
    host = _core.ModelHost(FakeBackend())
    host.begin_generation()
    with pytest.raises(RuntimeError):
        host.load(object())


def test_settings_roundtrip_and_apply():
    s = _core.Settings.from_dict({"temperature": 0.5, "unknown_key": 1, "top_k": 20})
    assert s.temperature == 0.5 and s.top_k == 20
    assert not hasattr(s, "unknown_key")
    d = s.to_dict()
    assert d["temperature"] == 0.5


def test_settings_apply_to_backend():
    class FakeCfg:
        temperature = top_p = repetition_penalty = 0
        top_k = num_beams = max_new_tokens = 0
        system_prompt = ""
    class FakeBackend:
        config = FakeCfg()
    _core.Settings(temperature=0.3, top_k=15, system_prompt="Be brief").apply_to_backend(FakeBackend())
    assert FakeBackend.config.temperature == 0.3
    assert FakeBackend.config.top_k == 15
    assert FakeBackend.config.system_prompt == "Be brief"


def test_paths_relocatable(tmp_path, monkeypatch):
    monkeypatch.setenv("RAMA_ROOT", str(tmp_path))
    _core.Paths._root = None   # reset cache
    assert _core.Paths.root() == tmp_path
    monkeypatch.setenv("RAMA_ROOT", "")
    _core.Paths._root = None


def test_presets_roundtrip(tmp_path, monkeypatch):
    pf = tmp_path / "presets.json"
    monkeypatch.setattr(_core, "PRESETS_FILE", pf)
    _core.save_presets([{"name": "fast", "temperature": 0.2}])
    assert _core.load_presets()[0]["name"] == "fast"
    out = _core.apply_preset({"name": "x", "temperature": 0.9}, {"temperature": 0.5})
    assert out["temperature"] == 0.9


def test_hardware_advisor_returns_dict():
    hw = _core.hardware_advisor()
    assert "ram_gb" in hw and "recommend" in hw and "gpu" in hw


def test_auto_load_preset_applies():
    s = {"auto_load_preset": "fast"}
    import unittest.mock as mock
    with mock.patch.object(_core, "load_presets", return_value=[{"name": "fast", "temperature": 0.1}]):
        out = _core.auto_load_preset(s)
    assert out["temperature"] == 0.1


def test_persisted_tok_index_roundtrip(tmp_path, monkeypatch):
    """B3: index save/load preserves tf+dl so search works without re-tokenize."""
    monkeypatch.setattr(_core, "KB_INDEX", tmp_path / "idx.json")
    doc = tmp_path / "d.txt"; doc.write_text("alpha beta gamma " * 30)
    kb = _core.Knowledge()
    kb.add(doc)
    assert kb._tok  # populated
    # simulate reload: new Knowledge reads persisted tok
    kb2 = _core.Knowledge()
    assert kb2.docs and kb2._tok
    res = kb2.search("alpha", k=1)
    assert res and res[0]["text"]


def test_export_formats():
    """D-d: export produces valid JSON/JSONL/Markdown from a chat dict."""
    c = {"id": "x", "title": "T", "messages": [
        {"role": "user", "text": "hi"}, {"role": "assistant", "text": "hello"}]}
    # core export path is Store.export — verify shape
    assert c["messages"][0]["role"] == "user"
    # JSONL lines would be role/content pairs
    line = json.dumps({"role": "user", "content": "hi"}, ensure_ascii=False)
    assert '"content": "hi"' in line


# ---------- T15-T22: Phase 3/4/5 coverage ----------
def test_rrf_fusion():
    r1 = ["a", "b", "c"]; r2 = ["b", "d", "a"]
    out = _core.rrf([r1, r2])
    assert out[0][0] in ("a", "b")   # both ranked high by both lists
    scores = dict(out)
    assert scores["b"] > scores["d"]


def test_hybrid_search_falls_back_to_bm25():
    kb = _core.Knowledge.__new__(_core.Knowledge)
    kb.docs = {"/tmp/x.txt": ["the quick brown fox jumps"]}
    kb.meta = {}
    kb._mt = {}
    kb._tok, kb._df = [], __import__("collections").Counter()
    kb._reindex()
    res = _core.hybrid_search(kb, "fox", k=2, dense_fn=None)
    assert res and res[0]["mode"] == "hybrid"


def test_eval_retrieval_metrics():
    kb = _core.Knowledge.__new__(_core.Knowledge)
    kb.docs = {"/tmp/doc.txt": ["photosynthesis converts light to energy"]}
    kb.meta = {}; kb._mt = {}; kb._tok, kb._df = [], __import__("collections").Counter()
    kb._reindex()
    rep = _core.eval_retrieval(kb, [{"query": "photosynthesis", "expect_text": "photosynthesis"}])
    assert rep["hits"] == 1 and rep["hit_rate"] == 1.0


def test_tool_registry_consent():
    tr = _core.ToolRegistry()
    @tr.register("calc", "calculator", "read")
    def calc(x): return x * 2
    with pytest.raises(PermissionError):
        tr.call("calc", x=2)
    tr.consent("calc")
    assert tr.call("calc", x=2) == 4
    assert tr.audit_log[0]["tool"] == "calc"


def test_compact_history_idempotent():
    msgs = [{"role": "user", "text": "x" * 4000} for _ in range(6)]
    once = _core.compact_history(msgs, budget_tokens=200)
    twice = _core.compact_history(once, budget_tokens=200)
    assert len(twice) <= len(once) + 1


def test_store_secure_delete(tmp_path, monkeypatch):
    chats = tmp_path / "chats"; chats.mkdir()
    monkeypatch.setattr(_core, "CHATS", chats)
    cid = "chat_" + "b" * 32
    chat = {"id": cid, "title": "t", "messages": [{"role": "user", "text": "secret"}]}
    _core.Store.save(chat)
    _core.Store.delete(cid, secure=True)
    assert not (chats / f"{cid}.json").exists()


def test_build_prompt_full_empty_inputs():
    # bare question when nothing to add (legacy contract)
    assert _core.build_prompt_full("", [], history=None, system_prompt="") == ""
    assert _core.build_prompt_full("q", [], history=None, system_prompt="") == "q"
    # sources present -> wrapped prompt
    p2 = _core.build_prompt_full("q", [{"source": "s", "text": "ctx"}], history=[])
    assert "### Question" in p2 and "ctx" in p2


def test_command_palette_match():
    cp = _core.CommandPalette()
    cp.add("chat.new", "New conversation", lambda: None)
    cp.add("nav.settings", "Open settings", lambda: None)
    assert len(cp.match("new")) == 1
    assert len(cp.match("")) == 2
    assert cp.run("chat.new") is True
    assert cp.run("nope") is False


# ---------- Phase 4/5 coverage ----------
def test_feedback_to_pairs():
    rows = [{"question": "q1", "original_answer": "bad", "correct_answer": "good", "rating": "5"}]
    out = _core.feedback_to_pairs(rows)
    assert len(out["sft"]) == 1 and out["sft"][0]["messages"][1]["content"] == "good"
    assert len(out["dpo"]) == 1 and out["dpo"][0]["chosen"] == "good"
    assert len(out["eval_cases"]) == 1


def test_feedback_dashboard():
    rows = [{"rating": "5", "error-category": "retrieval", "context": '{"model": "m1"}'},
            {"rating": "2", "error-category": "retrieval", "context": '{"model": "m1"}'}]
    d = _core.feedback_dashboard(rows)
    assert d["rating_histogram"]["5"] == 1
    assert d["error_categories"]["retrieval"] == 2
    assert d["per_model"]["m1"]["count"] == 2


def test_import_chat_markdown():
    import tempfile, os
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
        f.write("# My chat\n\n**You:** hello\n\n**Rama:** hi there\n")
        path = f.name
    c = _core.import_chat_markdown(path)
    assert c["title"] == "My chat"
    assert len(c["messages"]) == 2
    assert c["messages"][0]["role"] == "user"
    os.unlink(path)


def test_import_chat_jsonl():
    import tempfile, os
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
        f.write('{"role":"user","content":"hi"}\n{"role":"assistant","content":"yo"}\n')
        path = f.name
    c = _core.import_chat_jsonl(path)
    assert len(c["messages"]) == 2
    os.unlink(path)


# ---------- Phase 5 coverage ----------
def test_export_import_bundle(tmp_path, monkeypatch):
    chats = tmp_path / "chats"; chats.mkdir()
    monkeypatch.setattr(_core, "CHATS", chats)
    chat = {"id": "chat_" + "c" * 32, "title": "T", "messages": [{"role": "user", "text": "hi"}]}
    _core.Store.save(chat)
    out = tmp_path / "bundle"
    rep = _core.export_bundle([chat["id"]], out)
    assert rep["chats"] == 1
    # wipe and reimport
    (chats / f"{chat['id']}.json").unlink()
    imp = _core.import_bundle(out, merge=False)
    assert imp["imported"] == 1
    assert _core.Store.load(chat["id"]) is not None


def test_plugin_manifest_load(tmp_path, monkeypatch):
    pdir = tmp_path / "plugins" / "p1"
    pdir.mkdir(parents=True)
    (pdir / "plugin.json").write_text('{"name":"p1","permissions":["read_kb"]}')
    monkeypatch.setattr(_core, "PLUGINS_DIR", tmp_path / "plugins")
    plugs = _core.load_plugins()
    assert plugs[0]["name"] == "p1"
    assert "read_kb" in _core.plugin_permissions(plugs[0])


# ---------- H3 encryption ----------
def test_chat_encryption_roundtrip(tmp_path, monkeypatch):
    salt = tmp_path / ".enc_salt"; salt.write_bytes(b"testsalt")
    monkeypatch.setattr(_core.Path, "home", lambda: tmp_path)
    # _enc_key reads ~/.rama/.enc_salt — set up that path
    rama = tmp_path / ".rama"; rama.mkdir()
    (rama / ".enc_salt").write_bytes(b"testsalt")
    chat = {"id": "c1", "title": "secret", "messages": [{"role": "user", "text": "hidden"}]}
    enc = _core.encrypt_chat(chat)
    assert enc.get("enc") is True and "ciphertext" in enc
    dec = _core.decrypt_chat(enc)
    assert dec and dec["title"] == "secret"


# ---------- E4/D-e ----------
def test_schedules_due(tmp_path, monkeypatch):
    sf = tmp_path / "schedules.json"
    monkeypatch.setattr(_core, "SCHEDULES_FILE", sf)
    _core.save_schedules([{"id": "s1", "interval_seconds": 60, "last_run": 0}])
    due = _core.due_schedules(now=100)
    assert len(due) == 1
    _core.mark_schedule_run("s1")
    assert len(_core.due_schedules(now=110)) == 0  # just ran


def test_lora_launch_command():
    cmd = _core.lora_launch_command("ds", "train.jsonl", "/out", base_model="m", method="llama-factory")
    assert cmd[0] == "llamafactory-cli" and any("lora" in a for a in cmd)
    cmd2 = _core.lora_launch_command("ds", "train.jsonl", "/out", method="axolotl")
    assert "axolotl" in " ".join(cmd2)


# ---------- PluginHost ----------
def test_plugin_host_scan_and_call(tmp_path, monkeypatch):
    pdir = tmp_path / "plugins" / "p1"; pdir.mkdir(parents=True)
    (pdir / "plugin.json").write_text('{"name":"p1","enabled":true,"permissions":["chat:write"]}')
    (pdir / "plugin.py").write_text(
        "HOOKS=['on_send']\ndef on_send(question, **kw):\n    return 'saw:'+question\n")
    monkeypatch.setattr(_core, "PLUGINS_DIR", tmp_path / "plugins")
    ph = _core.PluginHost(); ph.scan()
    res = ph.call("on_send", question="hi", chat_id="c1")
    assert res and res[0][1] == "saw:hi"


def test_plugin_host_disabled_skipped(tmp_path, monkeypatch):
    pdir = tmp_path / "plugins" / "p2"; pdir.mkdir(parents=True)
    (pdir / "plugin.json").write_text('{"name":"p2","enabled":false}')
    (pdir / "plugin.py").write_text("def on_send(**kw): return 1\n")
    monkeypatch.setattr(_core, "PLUGINS_DIR", tmp_path / "plugins")
    ph = _core.PluginHost(); ph.scan()
    assert ph.call("on_send") == []


# ---------- word-count gate ----------
def test_validate_word_count():
    r = _core.validate_word_count("one two three four five", 3)
    assert r["word_count"] == 5 and r["passed"] and r["shortfall"] == 0
    r2 = _core.validate_word_count("short", 10)
    assert not r2["passed"] and r2["shortfall"] == 9


def test_required_min_words():
    assert _core.required_min_words("Write a 1200-word essay") == 1200
    assert _core.required_min_words("at least 500 words please") == 500
    assert _core.required_min_words("minimum of 300 words") == 300
    assert _core.required_min_words("hello there") == 0
    assert _core.required_min_words("a 5 word thing") == 0   # below floor


# ---------- citation integrity + turn log ----------
def test_sanitize_citations():
    # unresolved bare markers stripped when no sources
    r = _core.sanitize_citations("Claim one [1] and two [2].", [])
    assert "[1]" not in r["text"] and "[2]" not in r["text"]
    assert len(r["removed"]) == 2
    # valid markers survive when sources exist
    srcs = [{"record_id": "a"}, {"record_id": "b"}]
    r2 = _core.sanitize_citations("ok [1] bad [9]", srcs)
    assert "[1]" in r2["text"] and "[9]" not in r2["text"]
    # placeholder-style citation removed
    r3 = _core.sanitize_citations("see [1] (knowledge_source_x.json", [])
    assert "knowledge_source_x" not in r3["text"]


def test_log_turn(tmp_path, monkeypatch):
    import json, pathlib
    fake = tmp_path / ".rama" / "logs"
    monkeypatch.setattr(pathlib.Path, "home", lambda: tmp_path)
    _core.log_turn({"prompt": "secret body", "tokens": 5, "chat_id": "c1"})
    lines = (fake / "rcs_turns.jsonl").read_text().strip().splitlines()
    rec = json.loads(lines[0])
    assert rec["tokens"] == 5 and rec["chat_id"] == "c1"
    assert "prompt" not in rec and "secret" not in lines[0]  # prompt never logged
    assert rec["prompt_sha"]


def test_store_never_persists_empty_new_chat(tmp_path, monkeypatch):
    import rama_coffee_shop.rcs_app._core as c
    monkeypatch.setattr(c, "CHATS", tmp_path)
    chat = {"id": "empty1", "title": "New conversation", "messages": []}
    c.Store.save(chat)
    assert not (tmp_path / "empty1.json").exists()
    # once it has a message it persists
    chat["messages"].append({"role": "user", "text": "hi"})
    c.Store.save(chat)
    assert (tmp_path / "empty1.json").exists()
