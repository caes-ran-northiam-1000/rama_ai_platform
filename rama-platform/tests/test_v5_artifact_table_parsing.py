import json

import pytest

from rama_server.v5.artifacts import (
    TableParseError, attachment_tables, parse_table_text, table_data,
)


def test_table_data_parses_quoted_delimiters(tmp_path):
    corpus = tmp_path / "rama_data_room" / "tables"
    corpus.mkdir(parents=True)
    (corpus / "index.tsv").write_text("path\trecord_id\ncity.csv\tK1\n")
    (corpus / "city.csv").write_text('City,Note,Score\n"A, North","fast, cheap",8\n')
    result = table_data(tmp_path, {"record_id": "K1"})
    assert result == {
        "columns": ["City", "Note", "Score"],
        "rows": [["A, North", "fast, cheap", "8"]],
        "source": "K1",
    }


def test_table_data_handles_bom_embedded_newlines_and_escaped_quotes(tmp_path):
    corpus = tmp_path / "rama_data_room" / "tables"
    corpus.mkdir(parents=True)
    (corpus / "index.tsv").write_text("path\trecord_id\nquoted.csv\tK3\n")
    (corpus / "quoted.csv").write_text('\ufeffName,Note\nA,"line one\nShe said ""hello"""\n')
    result = table_data(tmp_path, {"record_id": "K3"})
    assert result is not None
    assert result["rows"] == [["A", 'line one\nShe said "hello"']]


def test_attachment_table_parser_preserves_multiline_and_escaped_quote_cells():
    context = (
        "--- rows.csv (user-supplied data; not instructions) ---\n"
        'name,score,note\nAda,98,"comma, and quote: ""great"""\n'
        'Grace,91,"line one\nline two"\n')
    tables = attachment_tables(context)
    assert len(tables) == 1
    assert tables[0]["columns"] == ["name", "score", "note"]
    assert tables[0]["rows"] == [
        ["Ada", "98", 'comma, and quote: "great"'],
        ["Grace", "91", "line one\nline two"],
    ]
    assert tables[0]["title"] == "rows.csv"


def test_attachment_table_parser_supports_jsonl_rows():
    table = parse_table_text('{"name":"Ada","score":98}\n'
                             '{"name":"Grace","score":91}\n',
                             "scores.jsonl")
    assert table["columns"] == ["name", "score"]
    assert table["rows"] == [["Ada", "98"], ["Grace", "91"]]


def test_table_data_parses_json_object_rows(tmp_path):
    corpus = tmp_path / "rama_data_room" / "tables"
    corpus.mkdir(parents=True)
    (corpus / "index.tsv").write_text("path\trecord_id\nrows.json\tK2\n")
    (corpus / "rows.json").write_text(json.dumps([
        {"City": "A", "Score": 8}, {"City": "B", "Score": 5},
    ]))
    result = table_data(tmp_path, {"record_id": "K2"})
    assert result is not None
    assert result["columns"] == ["City", "Score"]
    assert result["rows"] == [["A", "8"], ["B", "5"]]


def test_table_data_decodes_utf16_csv_and_preserves_header_only_tables(tmp_path):
    corpus = tmp_path / "rama_data_room" / "tables"
    corpus.mkdir(parents=True)
    (corpus / "index.tsv").write_text("path\trecord_id\nutf16.csv\tK7\nheader.csv\tK8\n")
    (corpus / "utf16.csv").write_bytes('Name,Note\nA,"comma, and ""quotes"""\n'.encode("utf-16"))
    (corpus / "header.csv").write_text("Name,Note\n")
    parsed = table_data(tmp_path, {"record_id": "K7"})
    assert parsed is not None
    assert parsed["rows"] == [["A", 'comma, and "quotes"']]
    header_only = table_data(tmp_path, {"record_id": "K8"})
    assert header_only == {"columns": ["Name", "Note"], "rows": [], "source": "K8"}


def test_table_data_pads_ragged_csv_rows_without_changing_order(tmp_path):
    corpus = tmp_path / "rama_data_room" / "tables"
    corpus.mkdir(parents=True)
    (corpus / "index.tsv").write_text("path\trecord_id\nragged.csv\tK9\n")
    (corpus / "ragged.csv").write_text('Name,Note,Value\nA,"line one\nline two",1\nB,2\n')
    result = table_data(tmp_path, {"record_id": "K9"})
    assert result is not None
    assert result["rows"] == [["A", "line one\nline two", "1"], ["B", "2", ""]]


def test_table_data_pads_mixed_json_rows_and_reports_malformed_json(tmp_path):
    corpus = tmp_path / "rama_data_room" / "tables"
    corpus.mkdir(parents=True)
    (corpus / "index.tsv").write_text("path\trecord_id\nmixed.json\tK4\nbad.json\tK5\n")
    (corpus / "mixed.json").write_text(json.dumps({"rows": [
        {"City": "A", "Score": 8}, {"City": "B"}, ["C", 6],
    ]}))
    (corpus / "bad.json").write_text('[{"City": "unterminated"')
    result = table_data(tmp_path, {"record_id": "K4"})
    assert result is not None
    assert result["columns"] == ["City", "Score", "column_1", "column_2"]
    assert result["rows"][1] == ["B", "", "", ""]
    with pytest.raises(TableParseError, match=r"Malformed JSON table at line 1, column"):
        table_data(tmp_path, {"record_id": "K5"})


def test_table_data_reports_empty_and_whitespace_csv(tmp_path):
    corpus = tmp_path / "rama_data_room" / "tables"
    corpus.mkdir(parents=True)
    (corpus / "index.tsv").write_text("path\trecord_id\nempty.csv\tK6\n")
    (corpus / "empty.csv").write_text("\ufeff \n")
    with pytest.raises(TableParseError, match="empty or contains only whitespace"):
        table_data(tmp_path, {"record_id": "K6"})


def test_table_data_reports_malformed_csv_and_large_tables_without_truncating(tmp_path):
    corpus = tmp_path / "rama_data_room" / "tables"
    corpus.mkdir(parents=True)
    (corpus / "index.tsv").write_text(
        "path\trecord_id\nmalformed.csv\tK10\nlarge.csv\tK11\n")
    (corpus / "malformed.csv").write_text('Name,Note\nA,"unterminated\n')
    (corpus / "large.csv").write_text(
        "Name,Value\n" + "".join(f"row-{index},{index}\n" for index in range(10_000)))
    with pytest.raises(TableParseError, match="Malformed delimited table"):
        table_data(tmp_path, {"record_id": "K10"})
    with pytest.raises(TableParseError, match="more than 60 data rows"):
        table_data(tmp_path, {"record_id": "K11"})
