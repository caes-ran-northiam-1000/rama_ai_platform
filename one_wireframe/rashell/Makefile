.PHONY: test lint typecheck dist

PYTHON ?= python3

test:
	$(PYTHON) -m pytest

lint:
	$(PYTHON) -m ruff check src/rashell/actions/__init__.py src/rashell/chrome/workspace_pill.py src/rashell/concurrency/__init__.py src/rashell/core/prefs.py src/rashell/diagnostics/__init__.py src/rashell/dialogs/__init__.py src/rashell/mvvm/__init__.py src/rashell/navigation/__init__.py src/rashell/persistence/__init__.py src/rashell/platform/native.py src/rashell/plugins/__init__.py src/rashell/settings/appearance.py src/rashell/shell/main_window.py src/rashell/shell/widget_shell.py tests scripts

typecheck:
	$(PYTHON) -m mypy

dist:
	$(PYTHON) -m build
	$(PYTHON) scripts/check_manifest.py
