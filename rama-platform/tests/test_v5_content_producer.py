"""RG-00.3 — typed block producer tests."""
from __future__ import annotations

from rama_server.v5.content.producer import BlockProducer


def _feed(text: str, chunk: int = 7):
    evs = []
    p = BlockProducer(on_event=evs.append)
    for i in range(0, len(text), chunk):
        p.feed(text[i:i + chunk])
    p.finish()
    return p, evs


def test_prose_becomes_markdown_block():
    p, evs = _feed("Hello world.\n\nSecond paragraph.\n")
    types = [b.type for b in p.blocks()]
    assert types == ["markdown"]
    assert p.blocks()[0].state == "complete"
    assert "Hello world" in p.blocks()[0].text


def test_fence_becomes_typed_block():
    p, evs = _feed("Intro text.\n\n```python\nprint('hi')\n```\n\nOutro.\n")
    types = [b.type for b in p.blocks()]
    assert types == ["markdown", "code", "markdown"]
    code = p.blocks()[1]
    assert code.text == "print('hi')\n"
    assert code.data.get("lang") == "python"
    assert code.state == "complete"


def test_mermaid_and_chart_types():
    p, _ = _feed("```mermaid\ngraph TD; A-->B\n```\n\n"
                 "```chart\n{\"type\":\"bar\",\"data\":[1,2]}\n```\n")
    types = [b.type for b in p.blocks()]
    assert types == ["mermaid", "chart"]
    assert p.blocks()[0].text == "graph TD; A-->B\n"
    assert p.blocks()[1].data.get("spec", {}).get("type") == "bar"


def test_gfm_table_becomes_structured_block():
    p, _ = _feed("| Name | Age |\n|------|-----|\n| Al   | 30  |\n| Bo   | 25  |\n\nDone.\n")
    types = [b.type for b in p.blocks()]
    assert "table" in types
    t = [b for b in p.blocks() if b.type == "table"][0]
    assert t.data["columns"] == ["Name", "Age"]
    assert t.data["rows"] == [["Al", "30"], ["Bo", "25"]]


def test_unclosed_fence_is_error_not_complete():
    p, evs = _feed("Text.\n\n```python\nx = 1\n")
    fence = [b for b in p.blocks() if b.type == "code"]
    assert fence and fence[0].state == "error"
    assert any(e.type == "block.error" for e in evs)


def test_pipe_in_prose_not_table():
    p, _ = _feed("Use a | b for alternation.\n\nMore text | here.\n")
    assert all(b.type != "table" for b in p.blocks())


def test_no_duplicate_content():
    """Every source byte appears in exactly one block."""
    src = "Intro.\n\n```mermaid\ngraph TD\n```\n\n|a|b|\n|-|-|\n|1|2|\n\nEnd.\n"
    p, _ = _feed(src)
    joined = "".join(b.text for b in p.blocks())
    # fence/table payloads live in data/text exactly once
    assert joined.count("graph TD") == 1
    assert joined.count("Intro") == 1


def test_chunked_fence_across_boundaries():
    # fence opener split across feeds
    evs = []
    p = BlockProducer(on_event=evs.append)
    p.feed("Before.\n\n``")
    p.feed("`mermaid\ngraph TD\n")
    p.feed("```")
    p.feed("\nAfter.\n")
    p.finish()
    types = [b.type for b in p.blocks()]
    assert "mermaid" in types
