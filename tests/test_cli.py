"""CLI tests for gutenpipe convert and validate commands."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from gutenpipe.cli import app

runner = CliRunner()


def test_cli_convert_with_meta_and_validate(tmp_path: Path) -> None:
    md_file = tmp_path / "post.md"
    out_file = tmp_path / "post.gutenberg.html"
    meta_file = tmp_path / "post.meta.json"

    md_file.write_text(
        "---\ntitle: تست فارسی\n---\n\n## تیتر دوم\n\nمتن با نیم‌فاصله می‌نویسم.\n",
        encoding="utf-8",
    )

    conv_res = runner.invoke(
        app,
        ["convert", str(md_file), "-o", str(out_file), "--meta-out", str(meta_file)],
    )
    assert conv_res.exit_code == 0, conv_res.output
    assert out_file.exists()
    assert meta_file.exists()

    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    assert meta["title"] == "تست فارسی"
    assert "می‌نویسم" in out_file.read_text(encoding="utf-8")

    val_res = runner.invoke(app, ["validate", str(out_file)])
    assert val_res.exit_code == 0, val_res.output


def test_cli_validate_fails_on_corrupted_file(tmp_path: Path) -> None:
    bad_file = tmp_path / "bad.html"
    bad_file.write_text("<p><!-- wp:paragraph --></p><p>Broken</p>", encoding="utf-8")

    res = runner.invoke(app, ["validate", str(bad_file)])
    assert res.exit_code == 1


def test_cli_convert_semantic_html_format(tmp_path: Path) -> None:
    md_file = tmp_path / "tradestan.md"
    out_file = tmp_path / "tradestan.html"
    md_file.write_text("## تحلیل\n\nمتن **فارسی**.\n", encoding="utf-8")

    res = runner.invoke(
        app,
        ["convert", str(md_file), "--format", "html", "-o", str(out_file)],
    )
    assert res.exit_code == 0, res.output
    html_out = out_file.read_text(encoding="utf-8")
    assert "<!-- wp:" not in html_out
    assert "<h2>تحلیل</h2>" in html_out
    assert "<strong>فارسی</strong>" in html_out
