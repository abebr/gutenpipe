"""Unit tests for gutenpipe.diff and CLI publish --dry-run."""

from __future__ import annotations

from io import StringIO
from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

from gutenpipe.cli import app
from gutenpipe.diff import build_unified_diff, print_colored_diff

runner = CliRunner()


def test_build_and_print_unified_diff() -> None:
    remote = "<!-- wp:paragraph -->\n<p>Old text</p>\n<!-- /wp:paragraph -->\n"
    local = "<!-- wp:paragraph -->\n<p>New text</p>\n<!-- /wp:paragraph -->\n"

    diff = build_unified_diff(remote, local, from_label="remote", to_label="local")
    assert "-<p>Old text</p>" in diff
    assert "+<p>New text</p>" in diff

    buf = StringIO()
    console = Console(file=buf, force_terminal=False)
    print_colored_diff(diff, console=console)
    output = buf.getvalue()
    assert "-<p>Old text</p>" in output
    assert "+<p>New text</p>" in output


def test_cli_publish_dry_run_new_product(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WP_URL", "https://example.com")
    monkeypatch.setenv("WP_USER", "admin")
    monkeypatch.setenv("WP_APP_PASSWORD", "app-pw")
    monkeypatch.setenv("WC_KEY", "ck_test")
    monkeypatch.setenv("WC_SECRET", "cs_test")

    md_file = tmp_path / "course.md"
    md_file.write_text(
        "---\n"
        "title: دوره پایتون\n"
        "price: '490000'\n"
        "virtual: true\n"
        "---\n\n"
        "## سرفصل‌ها\n\n"
        "توضیحات دوره.\n",
        encoding="utf-8",
    )

    res = runner.invoke(
        app,
        ["publish", str(md_file), "--type", "product", "--dry-run"],
    )
    assert res.exit_code == 0, res.output
    assert "wp:heading" in res.output
    assert "Dry-run wc/v3/products/<new> fields:" in res.output
    assert "490000" in res.output
