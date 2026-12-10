"""V5 universal source intake (WP-13) — five distinct lifecycle actions.

browse / inspect / capture / import / index are SEPARATE operations and are
never collapsed into one ``processed`` flag (blueprint §2.1/§6.4). Each maps
to its own flag (``v5.source_intake`` master + ``v5.intake_capture`` /
``v5.intake_import`` / ``v5.intake_index``) enforced at the router layer.
"""
