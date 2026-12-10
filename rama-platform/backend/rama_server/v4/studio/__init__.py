"""v4 document & publication studio.

Services:

- :class:`ReportService` (``reports.py``) — structured mission/research
  reports (goal, plan, evidence summary, cited claims, conflicts,
  uncertainty, sources appendix) rendered to Markdown + optional DOCX/PDF
  and persisted as ``v4_reports`` / ``v4_report_files`` rows.
- :class:`PublishService` (``publish.py``) — versioned, permalink-style
  publications with ``private|workspace|org`` visibility and changelog.
- ``templates.py`` — report templates + MISSION_TEMPLATE evidence-standard
  presets.
- ``jobs.py`` — ``v4.report_generate`` job contract + ``make_handler``.
- ``routers.py`` — optional ``/api/v4/studio/*`` FastAPI surface (mount via
  ``app.include_router(studio_router)``; gated by ``v4_core_v1``).
"""
from . import jobs, publish, reports, routers, templates
from .publish import PublishService
from .reports import ReportService, render_docx, render_markdown, render_pdf
from .templates import REPORT_TEMPLATES, get_template, list_templates

__all__ = [
    "ReportService",
    "PublishService",
    "REPORT_TEMPLATES",
    "get_template",
    "list_templates",
    "render_markdown",
    "render_docx",
    "render_pdf",
    "jobs",
    "publish",
    "reports",
    "routers",
    "templates",
]
