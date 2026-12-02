"""Command-line interface for gutenpipe."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from gutenpipe.client import ALLOWED_WC_FIELDS, ClientConfig, GutenbergClient, PublishError
from gutenpipe.converter import convert_markdown, convert_markdown_html, extract_yoast_meta
from gutenpipe.diff import build_unified_diff, print_colored_diff
from gutenpipe.media import MediaLedger, resolve_local_media
from gutenpipe.validator import (
    ValidationResult,
    validate_gutenberg,
    validate_semantic_html,
)

app = typer.Typer(
    name="gutenpipe",
    help="Safe Markdown/HTML-to-Gutenberg converter, validator, and publisher.",
    no_args_is_help=True,
)
err_console = Console(stderr=True)


def _print_validation_issues(result: ValidationResult) -> None:
    """Render validation issues to stderr using Rich."""
    table = Table(title="Gutenberg Validation Issues")
    table.add_column("Line", style="cyan", justify="right")
    table.add_column("Code", style="red")
    table.add_column("Message", style="white")
    for issue in result.issues:
        table.add_row(str(issue.line), issue.code, issue.message)
    err_console.print(table)


@app.command()
def convert(
    input_file: Path = typer.Argument(
        ...,
        exists=True,
        dir_okay=False,
        readable=True,
        help="Path to the input Markdown file.",
    ),
    output: Optional[Path] = typer.Option(
        None,
        "--output",
        "-o",
        help="Write Gutenberg block markup to this file instead of stdout.",
    ),
    meta_out: Optional[Path] = typer.Option(
        None,
        "--meta-out",
        help="Write extracted YAML frontmatter as UTF-8 JSON to this file.",
    ),
    skip_validate: bool = typer.Option(
        False,
        "--no-validate",
        help="Skip automatic validation of the generated output.",
    ),
    output_format: str = typer.Option(
        "gutenberg",
        "--format",
        "-f",
        help="Output format: 'gutenberg' (WordPress blocks) or 'html' (pure semantic HTML).",
    ),
) -> None:
    """Convert a Markdown file (with optional YAML frontmatter) to Gutenberg blocks or semantic HTML."""
    if output_format not in {"gutenberg", "html"}:
        err_console.print("[red]--format must be 'gutenberg' or 'html'.[/red]")
        raise typer.Exit(code=2)

    raw_text = input_file.read_text(encoding="utf-8")
    try:
        conv = (
            convert_markdown(raw_text)
            if output_format == "gutenberg"
            else convert_markdown_html(raw_text)
        )
    except ValueError as exc:
        err_console.print(f"[red]Conversion error:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    if not skip_validate:
        val = (
            validate_gutenberg(conv.content)
            if output_format == "gutenberg"
            else validate_semantic_html(conv.content)
        )
        if not val.is_valid:
            _print_validation_issues(val)
            raise typer.Exit(code=1)

    if meta_out is not None:
        meta_out.parent.mkdir(parents=True, exist_ok=True)
        meta_out.write_text(
            json.dumps(conv.metadata, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(conv.content, encoding="utf-8")
        err_console.print(
            f"[green]Converted[/green] {conv.blocks_count} block(s) -> {output}"
        )
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        typer.echo(conv.content)


@app.command()
def validate(
    input_file: Path = typer.Argument(
        ...,
        exists=True,
        dir_okay=False,
        readable=True,
        help="Path to the Gutenberg HTML file to validate.",
    ),
) -> None:
    """Validate Gutenberg block markup for wpautop corruption, balance, and HTML integrity."""
    content = input_file.read_text(encoding="utf-8")
    result = validate_gutenberg(content)

    if not result.is_valid:
        _print_validation_issues(result)
        raise typer.Exit(code=1)

    err_console.print(
        f"[green]Valid Gutenberg markup:[/green] {result.blocks_found} block(s) verified."
    )


@app.command()
def publish(
    input_file: Path = typer.Argument(
        ...,
        exists=True,
        dir_okay=False,
        readable=True,
        help="Path to the input Markdown file.",
    ),
    post_type: str = typer.Option(
        "posts",
        "--type",
        "-t",
        help="WordPress REST post type: 'posts' or 'product'.",
    ),
    item_id: Optional[int] = typer.Option(
        None,
        "--id",
        help="Existing WordPress post/product ID to update (omit to create new).",
    ),
    status: Optional[str] = typer.Option(
        None,
        "--status",
        help="Post status (e.g., 'draft', 'publish').",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Show colored diff and planned API calls without writing.",
    ),
    env_file: Optional[Path] = typer.Option(
        None,
        "--env-file",
        help="Optional path to .env file with WP_URL, WP_USER, WP_APP_PASSWORD, WC_KEY, WC_SECRET.",
    ),
    output_format: str = typer.Option(
        "gutenberg",
        "--format",
        "-f",
        help="Content format: 'gutenberg' (blocks) or 'html' (pure semantic HTML, e.g. Tradestan).",
    ),
    upload_local_media: bool = typer.Option(
        True,
        "--upload-media/--no-upload-media",
        help="Automatically upload local <img> paths via wp/v2/media with SHA-256 deduplication.",
    ),
    media_ledger: Path = typer.Option(
        Path(".gutenpipe-media-ledger.json"),
        "--media-ledger",
        help="Path to the SHA-256 media deduplication ledger JSON file.",
    ),
) -> None:
    """Convert, validate, and publish Markdown to WordPress/WooCommerce."""
    if output_format not in {"gutenberg", "html"}:
        err_console.print("[red]--format must be 'gutenberg' or 'html'.[/red]")
        raise typer.Exit(code=2)

    raw_text = input_file.read_text(encoding="utf-8")
    try:
        conv = (
            convert_markdown(raw_text)
            if output_format == "gutenberg"
            else convert_markdown_html(raw_text)
        )
    except ValueError as exc:
        err_console.print(f"[red]Conversion error:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    val = (
        validate_gutenberg(conv.content)
        if output_format == "gutenberg"
        else validate_semantic_html(conv.content)
    )
    if not val.is_valid:
        _print_validation_issues(val)
        raise typer.Exit(code=1)

    meta = dict(conv.metadata)
    title = str(meta.pop("title")) if "title" in meta else None
    post_status = status or (str(meta.pop("status")) if "status" in meta else None)

    wc_fields: dict[str, object] = {}
    if post_type == "product":
        for key in list(meta.keys()):
            if key in ALLOWED_WC_FIELDS:
                wc_fields[key] = meta.pop(key)

    wp_meta = extract_yoast_meta(meta) or None

    try:
        config = ClientConfig.from_env(env_file=env_file)
    except ValueError as exc:
        err_console.print(f"[red]Configuration error:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    try:
        with GutenbergClient(config) as client:
            final_content = conv.content
            if upload_local_media:
                ledger = MediaLedger(media_ledger)
                final_content, media_notes = resolve_local_media(
                    final_content,
                    input_file.parent,
                    client,
                    ledger=ledger,
                    dry_run=dry_run,
                )
                for note in media_notes:
                    err_console.print(f"[cyan]{note}[/cyan]")

            if dry_run:
                remote_content = ""
                if item_id is not None:
                    remote_item = client.get_wp_item(post_type, item_id)
                    raw_obj = remote_item.get("content", {})
                    if isinstance(raw_obj, dict):
                        remote_content = str(raw_obj.get("raw") or raw_obj.get("rendered") or "")
                    else:
                        remote_content = str(raw_obj or "")

                diff_text = build_unified_diff(
                    remote_content,
                    final_content,
                    from_label=f"wp/v2/{post_type}/{item_id or 'new'}",
                    to_label=str(input_file),
                )
                print_colored_diff(diff_text, console=err_console)
                if wp_meta:
                    err_console.print(f"[cyan]Dry-run wp/v2 meta:[/cyan] {wp_meta}")
                if wc_fields:
                    err_console.print(
                        f"[cyan]Dry-run wc/v3/products/{item_id or '<new>'} fields:[/cyan] {wc_fields}"
                    )
                return

            wp_resp = client.push_wp_content(
                post_type,
                content=final_content,
                item_id=item_id,
                title=title,
                status=post_status,
                meta=wp_meta,
                require_gutenberg=(output_format == "gutenberg"),
            )
            target_id = int(wp_resp.get("id", item_id or 0))
            err_console.print(
                f"[green]Published content via wp/v2/{post_type}/{target_id}[/green]"
            )

            if post_type == "product" and wc_fields and target_id:
                client.push_wc_fields(target_id, wc_fields)
                err_console.print(
                    f"[green]Updated WooCommerce fields via wc/v3/products/{target_id}[/green]"
                )
    except (PublishError, ValueError, FileNotFoundError) as exc:
        err_console.print(f"[red]Publish failed:[/red] {exc}")
        raise typer.Exit(code=1) from exc


if __name__ == "__main__":
    app()
