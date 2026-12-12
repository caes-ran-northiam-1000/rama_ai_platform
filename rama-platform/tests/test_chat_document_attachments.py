from __future__ import annotations

import json
import io
import zipfile

from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from rama_server.app import create_app
from rama_server.settings import load_settings
from conftest import register


def _pptx_bytes() -> bytes:
    parts = {
        "ppt/presentation.xml": """\
<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
 <p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst>
</p:presentation>""",
        "ppt/_rels/presentation.xml.rels": """\
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Id="rId1"
  Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
  Target="slides/slide1.xml"/>
</Relationships>""",
        "ppt/slides/slide1.xml": """\
<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
 xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
 <p:cSld><p:spTree>
  <p:sp><p:nvSpPr><p:cNvPr id="2" name="Title"/></p:nvSpPr>
   <p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>Quarterly revenue</a:t></a:r></a:p></p:txBody>
  </p:sp>
  <p:graphicFrame><a:graphic><a:graphicData>
   <a:tbl>
    <a:tr><a:tc><a:txBody><a:p><a:r><a:t>Region</a:t></a:r></a:p></a:txBody></a:tc>
     <a:tc><a:txBody><a:p><a:r><a:t>Q1</a:t></a:r></a:p></a:txBody></a:tc></a:tr>
    <a:tr><a:tc><a:txBody><a:p><a:r><a:t>North</a:t></a:r></a:p></a:txBody></a:tc>
     <a:tc><a:txBody><a:p><a:r><a:t>120</a:t></a:r></a:p></a:txBody></a:tc></a:tr>
   </a:tbl>
  </a:graphicData></a:graphic></p:graphicFrame>
 </p:spTree></p:cSld>
</p:sld>""",
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def _odf_bytes(content_xml: str, mimetype: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("mimetype", mimetype)
        archive.writestr("content.xml", content_xml)
    return buffer.getvalue()


def _zip_bytes(parts: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def _client(tmp_path):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "paths": {"users_store": "users", "data_root": "data"},
        "model": {"backend": "echo"},
        "vision": {"enabled": False},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
    }))
    settings = load_settings(config, tmp_path)
    app = create_app(settings, load_model=False, frontend_dist=tmp_path / "nodist")
    return TestClient(app)


def test_chat_document_extraction_is_authenticated_local_and_ephemeral(tmp_path):
    pdf_path = tmp_path / "brief.pdf"
    pdf = canvas.Canvas(str(pdf_path))
    pdf.drawString(72, 720, "Rama document context acceptance marker 9382")
    pdf.save()

    with _client(tmp_path) as client:
        user = register(client, "docchat")
        response = user.req(
            "POST", "/api/media/document-text",
            files={"file": ("brief.pdf", pdf_path.read_bytes(), "application/pdf")},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "ok"
        assert "acceptance marker 9382" in body["text"]
        assert body["filename"] == "brief.pdf"
        assert body["kind"] == "pdf"
        assert body["persisted"] is False


def test_chat_document_extraction_rejects_mismatched_format(tmp_path):
    with _client(tmp_path) as client:
        user = register(client, "docinvalid")
        response = user.req(
            "POST", "/api/media/document-text",
            files={"file": ("spoof.pdf", b"not a PDF", "application/pdf")},
        )
        assert response.status_code == 200
        assert response.json()["status"] == "error"
        assert "does not match" in response.json()["error"]


def test_chat_document_extraction_reads_pptx_slide_text_and_tables(tmp_path):
    with _client(tmp_path) as client:
        user = register(client, "pptxchat")
        response = user.req(
            "POST", "/api/media/document-text",
            files={"file": (
                "quarterly.pptx", _pptx_bytes(),
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            )},
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "ok"
        assert body["kind"] == "pptx"
        assert "# Slide 1" in body["text"]
        assert "Quarterly revenue" in body["text"]
        assert "| Region | Q1 |" in body["text"]
        assert "| North | 120 |" in body["text"]


def test_chat_document_extraction_reads_odf_text_spreadsheets_and_slides(tmp_path):
    odt = _odf_bytes("""\
<office:document-content
 xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
 <office:body><office:text>
  <text:h text:outline-level="1">OpenDocument notes</text:h>
  <text:p>ODT text marker 4801.</text:p>
 </office:text></office:body>
</office:document-content>""", "application/vnd.oasis.opendocument.text")
    ods = _odf_bytes("""\
<office:document-content
 xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
 xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0">
 <office:body><office:spreadsheet>
  <table:table table:name="Forecast">
   <table:table-row>
    <table:table-cell><text:p>Month</text:p></table:table-cell>
    <table:table-cell><text:p>Revenue</text:p></table:table-cell>
   </table:table-row>
   <table:table-row>
    <table:table-cell><text:p>June</text:p></table:table-cell>
    <table:table-cell office:value="120"><text:p>120</text:p></table:table-cell>
   </table:table-row>
  </table:table>
 </office:spreadsheet></office:body>
</office:document-content>""", "application/vnd.oasis.opendocument.spreadsheet")
    odp = _odf_bytes("""\
<office:document-content
 xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
 xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0">
 <office:body><office:presentation>
  <draw:page><draw:frame><draw:text-box>
   <text:h text:outline-level="1">OpenDocument slide</text:h>
   <text:p>ODP text marker 4802.</text:p>
  </draw:text-box></draw:frame></draw:page>
 </office:presentation></office:body>
</office:document-content>""", "application/vnd.oasis.opendocument.presentation")

    with _client(tmp_path) as client:
        user = register(client, "odfchat")
        for filename, data, kind, marker in (
            ("notes.odt", odt, "odt", "ODT text marker 4801"),
            ("forecast.ods", ods, "ods", "| June | 120 |"),
            ("slides.odp", odp, "odp", "ODP text marker 4802"),
        ):
            response = user.req(
                "POST", "/api/media/document-text",
                files={"file": (filename, data, "application/octet-stream")},
            )
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["status"] == "ok", body
            assert body["kind"] == kind
            assert marker in body["text"]
            if kind == "odp":
                assert body["text"].index("OpenDocument slide") < body["text"].index(marker)


def test_chat_document_extraction_rejects_mismatched_and_unsafe_odf(tmp_path):
    unsafe_xml = """\
<!DOCTYPE office:document-content [<!ENTITY injected "unsafe text">]>
<office:document-content
 xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
 <office:body><office:text><text:p>&injected;</text:p></office:text></office:body>
</office:document-content>"""
    invalid_documents = (
        (_odf_bytes("<document/>", "application/vnd.oasis.opendocument.spreadsheet"),
         "package type does not match"),
        (_odf_bytes(unsafe_xml, "application/vnd.oasis.opendocument.text"),
         "unsafe XML"),
    )

    with _client(tmp_path) as client:
        user = register(client, "odfinvalid")
        for data, error in invalid_documents:
            response = user.req(
                "POST", "/api/media/document-text",
                files={"file": ("invalid.odt", data, "application/octet-stream")},
            )
            assert response.status_code == 200, response.text
            assert response.json()["status"] == "error"
            assert error in response.json()["error"]


def test_chat_document_extraction_reads_supported_files_from_zip(tmp_path):
    odt = _odf_bytes("""\
<office:document-content
 xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
 <office:body><office:text><text:p>Archived ODT marker 5730.</text:p></office:text></office:body>
</office:document-content>""", "application/vnd.oasis.opendocument.text")
    archive = _zip_bytes({
        "notes/readme.md": b"Archived Markdown marker 5729.",
        "docs/summary.odt": odt,
        "../../escaped.md": b"Traversal entry marker 5731.",
    })

    with _client(tmp_path) as client:
        user = register(client, "zipchat")
        response = user.req(
            "POST", "/api/media/document-text",
            files={"file": ("bundle.zip", archive, "application/zip")},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "ok", body
        assert body["kind"] == "zip"
        assert "Archived Markdown marker 5729" in body["text"]
        assert "Archived ODT marker 5730" in body["text"]
        assert "Traversal entry marker 5731" in body["text"]
        assert not (tmp_path / "escaped.md").exists()
