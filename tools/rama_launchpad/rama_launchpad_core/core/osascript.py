"""Safe construction of AppleScript snippets (no Qt, no subprocess here)."""
from __future__ import annotations
import shlex


def applescript_string(text: str) -> str:
    """Return an AppleScript expression that evaluates to ``text`` exactly.

    Backslashes and double quotes are escaped; newlines become ``linefeed`` so a
    multi-line value can never break out of the string literal.
    """
    parts = str(text).split("\n")
    quoted = ['"' + p.replace("\\", "\\\\").replace('"', '\\"') + '"' for p in parts]
    return " & linefeed & ".join(quoted)


def terminal_do_script(command: str | list[str]) -> str:
    """AppleScript that runs ``command`` in a new Terminal window.

    A list is shell-quoted first, so arguments with spaces or quotes survive.
    """
    shell_line = command if isinstance(command, str) else " ".join(shlex.quote(a) for a in command)
    return f'tell application "Terminal" to activate\ntell application "Terminal" to do script {applescript_string(shell_line)}'
