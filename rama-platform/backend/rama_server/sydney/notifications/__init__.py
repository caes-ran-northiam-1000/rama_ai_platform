"""Sydney in-app notifications (v1).

Minimal, REAL notification store: SQLite-backed per-user notification rows
plus a public ``emit_notification`` helper other modules can call. No
email/push in v1 — in-app list + read endpoints only.

Flag: ``sydney_notifications_v1`` (default OFF → all endpoints 404 and the
emit helper is a no-op).

Emit wiring status (v1):
- The emit call sites live in files owned by other workstreams
  (``sydney/workspace/canvas/routers/canvas.py`` for canvas comments,
  ``sydney/platform_hardening/sydney_workers.py`` for job
  complete/fail). They are intentionally NOT modified here; the intended
  call is::

      from rama_server.sydney.notifications.service import emit_notification
      emit_notification(app_state, user_id=..., kind="canvas.comment",
                        title=..., body=..., link=...)

  ``emit_notification`` is best-effort: it never raises and returns
  ``None`` when the flag is off or the store is unavailable.
- ``notify_canvas_comment`` below encodes the canvas-comment rule
  (notify the project owner only when the commenter is a different user).
  Note: the canvas is currently strictly user-scoped
  (``ProjectService.get_project`` requires an owner match), so in v1 the
  commenter IS the owner and this helper no-ops — it is provided for the
  day canvas gains shared/org access.
- Job complete/fail notifications are skipped in v1: the worker loop
  (``sydney_workers.py``) is outside this module's file ownership and job
  payloads only carry ``user_id`` for a subset of kinds.
- Export-ready notifications are skipped: exports are synchronous today,
  there is no async completion event to hook.
"""
