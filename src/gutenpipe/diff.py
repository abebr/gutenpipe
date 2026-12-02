"""Colored unified diff utilities for --dry-run publishing."""

from __future__ import annotations

import difflib
from rich.console import Console
from rich.text import Text


def build_unified_diff(
    remote_content: str,
    local_content: str,
    *,
    from_label: str = "remote",
    to_label: str = "local",
) -> str:
    """Return a unified diff string comparing remote and local Gutenberg content."""
    remote_lines = remote_content.splitlines(keepends=True)
    local_lines = local_content.splitlines(keepends=True)
    diff_lines = difflib.unified_diff(
        remote_lines,
        local_lines,
        fromfile=from_label,
        tofile=to_label,
        lineterm="",
    )
    return "\n".join(line.rstrip("\n") for line in diff_lines)


def print_colored_diff(diff_text: str, console: Console | None = None) -> None:
    """Print a unified diff with Rich color highlighting."""
    out = console or Console()
    if not diff_text.strip():
        out.print("[dim]No content changes detected.[/dim]")
        return

    for line in diff_text.splitlines():
        if line.startswith(("+++", "---")):
            out.print(Text(line, style="bold"))
        elif line.startswith("@@"):
            out.print(Text(line, style="cyan"))
        elif line.startswith("+"):
            out.print(Text(line, style="green"))
        elif line.startswith("-"):
            out.print(Text(line, style="red"))
        else:
            out.print(line)
