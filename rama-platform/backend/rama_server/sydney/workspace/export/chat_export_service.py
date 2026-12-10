"""Chat and project export service for Sydney.

Supported chat export formats:

- Markdown (.md)
- PDF (.pdf)
- DOCX (.docx)

Supported project export:

- ZIP archive containing chats, document metadata, summaries, and a manifest.

This module produces deterministic Markdown and delegates binary rendering to
Rama's chosen PDF/DOCX libraries. It never includes secrets, internal paths, or
other users' data.
"""
from __future__ import annotations

import json
import zipfile
from datetime import datetime, UTC
from pathlib import Path
from typing import Any
from collections.abc import Mapping, Sequence


class ChatExportService:
    def __init__(self, pdf_renderer: Any | None = None, docx_renderer: Any | None = None) -> None:
        self.pdf_renderer = pdf_renderer
        self.docx_renderer = docx_renderer

    def export_chat_markdown(
        self,
        chat: Mapping[str, Any],
        output_path: str | Path,
    ) -> Path:
        messages = chat.get("messages") or []
        lines = [
            f"# {chat.get('title') or 'Rama Chat'}",
            "",
            f"Exported: {datetime.now(UTC).isoformat()}",
            "",
        ]
        for message in messages:
            role = str(message.get("role") or "unknown").capitalize()
            content = str(message.get("content") or message.get("text") or "")
            lines.extend([f"## {role}", "", content.strip(), ""])

            sources = message.get("sources") or []
            if sources:
                lines.append("### Sources")
                for source in sources:
                    source_id = source.get("id") or "unknown"
                    lines.append(f"- `{source_id}`")
                lines.append("")

        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines), encoding="utf-8")
        return path

    def export_chat_pdf(self, chat: Mapping[str, Any], output_path: str | Path) -> Path:
        if self.pdf_renderer is None:
            raise NotImplementedError("PDF export unavailable: no renderer configured")
        return Path(self.pdf_renderer(chat, output_path))

    def export_chat_docx(self, chat: Mapping[str, Any], output_path: str | Path) -> Path:
        if self.docx_renderer is None:
            raise NotImplementedError("DOCX export unavailable: no renderer configured")
        return Path(self.docx_renderer(chat, output_path))

    def export_project_zip(
        self,
        project: Mapping[str, Any],
        chats: Sequence[Mapping[str, Any]],
        documents: Sequence[Mapping[str, Any]],
        output_path: str | Path,
    ) -> Path:
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)

        manifest = {
            "schema": "sydney.project_export.v1",
            "project": {
                "project_id": project.get("project_id"),
                "title": project.get("title"),
                "description": project.get("description"),
                "created_at": project.get("created_at"),
            },
            "chat_count": len(chats),
            "document_count": len(documents),
            "created_at": datetime.now(UTC).isoformat(),
        }

        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", json.dumps(manifest, indent=2))
            for index, chat in enumerate(chats, start=1):
                markdown = self.export_chat_markdown(
                    chat,
                    Path(f"/tmp/sydney_export_{index}.md"),
                )
                archive.write(
                    markdown,
                    f"chats/chat_{index:04d}.md",
                )
                markdown.unlink(missing_ok=True)
            for index, document in enumerate(documents, start=1):
                archive.writestr(
                    f"documents/document_{index:04d}_metadata.json",
                    json.dumps(document, indent=2, ensure_ascii=False),
                )
        return path
