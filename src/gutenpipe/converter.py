"""Markdown and YAML frontmatter to native WordPress Gutenberg block converter."""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field
from typing import Any

import yaml
from markdown_it import MarkdownIt
from markdown_it.token import Token

_FRONTMATTER_RE = re.compile(
    r"^\ufeff?---[ \t]*\r?\n(.*?)\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|$)",
    re.DOTALL,
)
_EMPTY_FRONTMATTER_RE = re.compile(
    r"^\ufeff?---[ \t]*\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|$)"
)


@dataclass(slots=True)
class ConversionResult:
    """Result of converting Markdown (with optional frontmatter) to Gutenberg blocks."""

    content: str
    metadata: dict[str, Any] = field(default_factory=dict)
    blocks_count: int = 0


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Extract YAML frontmatter from Markdown text.

    Returns a tuple of ``(metadata_dict, body_markdown)``.
    Raises ``ValueError`` if frontmatter is present but malformed or not a mapping.
    """
    if _EMPTY_FRONTMATTER_RE.match(text):
        match = _EMPTY_FRONTMATTER_RE.match(text)
        assert match is not None
        return {}, text[match.end() :]

    match = _FRONTMATTER_RE.match(text)
    if not match:
        return {}, text

    raw_yaml = match.group(1)
    try:
        parsed = yaml.safe_load(raw_yaml)
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML frontmatter: {exc}") from exc

    if parsed is None:
        metadata: dict[str, Any] = {}
    elif isinstance(parsed, dict):
        metadata = parsed
    else:
        raise ValueError("YAML frontmatter must be a mapping (key: value pairs).")

    return metadata, text[match.end() :]


def _json_attrs(attrs: dict[str, Any]) -> str:
    """Serialize Gutenberg block attributes preserving UTF-8 / Persian / ZWNJ."""
    return json.dumps(attrs, ensure_ascii=False, separators=(",", ":"))


def _wrap_block(block_name: str, inner_html: str, attrs: dict[str, Any] | None = None) -> str:
    """Wrap inner HTML in discrete Gutenberg block open/close comments."""
    attr_part = f" {_json_attrs(attrs)}" if attrs else ""
    return f"<!-- wp:{block_name}{attr_part} -->\n{inner_html}\n<!-- /wp:{block_name} -->"


def _create_md_parser() -> MarkdownIt:
    """Create a configured markdown-it-py parser with tables and strikethrough."""
    return (
        MarkdownIt("commonmark", {"html": True, "typographer": False})
        .enable("table")
        .enable("strikethrough")
    )


def _find_matching_close(tokens: list[Token], start_idx: int, open_type: str, close_type: str) -> int:
    """Find the index of the matching closing token for a nested block."""
    depth = 0
    for idx in range(start_idx, len(tokens)):
        if tokens[idx].type == open_type:
            depth += 1
        elif tokens[idx].type == close_type:
            depth -= 1
            if depth == 0:
                return idx
    raise ValueError(f"Unclosed token {open_type} at index {start_idx}")


def _extract_single_image(inline_token: Token) -> Token | None:
    """Return the image token if an inline token contains only a single image."""
    children = inline_token.children or []
    meaningful = [
        tok
        for tok in children
        if not (tok.type in {"text", "softbreak"} and not tok.content.strip())
    ]
    if len(meaningful) == 1 and meaningful[0].type == "image":
        return meaningful[0]
    return None


def _render_inline(md: MarkdownIt, inline_token: Token) -> str:
    """Render an inline token's children to HTML."""
    if not inline_token.children:
        return ""
    return md.renderer.renderInline(inline_token.children, md.options, {})


def _render_image_block(img_token: Token) -> str:
    """Serialize a standalone image token into a native wp:image block."""
    src = html.escape(str(img_token.attrGet("src") or ""), quote=True)
    alt = html.escape(img_token.content or "", quote=True)
    title = img_token.attrGet("title")
    img_tag = f'<img src="{src}" alt="{alt}"/>'
    if title:
        caption = html.escape(str(title), quote=False)
        inner = f'<figure class="wp-block-image">{img_tag}<figcaption class="wp-element-caption">{caption}</figcaption></figure>'
    else:
        inner = f'<figure class="wp-block-image">{img_tag}</figure>'
    return _wrap_block("image", inner)


def _render_list_inner(md: MarkdownIt, tokens: list[Token], start_idx: int, end_idx: int) -> str:
    """Render the inner HTML of a bullet or ordered list."""
    open_tok = tokens[start_idx]
    tag = open_tok.tag  # "ul" or "ol"
    attrs_str = ' class="wp-block-list"'
    if tag == "ol":
        start_val = open_tok.attrGet("start")
        if start_val is not None and str(start_val) != "1":
            attrs_str += f' start="{html.escape(str(start_val), quote=True)}"'

    parts: list[str] = [f"<{tag}{attrs_str}>"]
    idx = start_idx + 1
    while idx < end_idx:
        tok = tokens[idx]
        if tok.type == "list_item_open":
            li_end = _find_matching_close(tokens, idx, "list_item_open", "list_item_close")
            li_parts: list[str] = []
            sub_idx = idx + 1
            while sub_idx < li_end:
                sub_tok = tokens[sub_idx]
                if sub_tok.type == "paragraph_open":
                    p_end = _find_matching_close(tokens, sub_idx, "paragraph_open", "paragraph_close")
                    inline_tok = tokens[sub_idx + 1] if sub_idx + 1 < p_end else None
                    if inline_tok and inline_tok.type == "inline":
                        rendered = _render_inline(md, inline_tok)
                        if sub_tok.hidden:
                            li_parts.append(rendered)
                        else:
                            li_parts.append(f"<p>{rendered}</p>")
                    sub_idx = p_end + 1
                elif sub_tok.type in {"bullet_list_open", "ordered_list_open"}:
                    nested_close = (
                        "bullet_list_close"
                        if sub_tok.type == "bullet_list_open"
                        else "ordered_list_close"
                    )
                    nested_end = _find_matching_close(tokens, sub_idx, sub_tok.type, nested_close)
                    li_parts.append(_render_list_inner(md, tokens, sub_idx, nested_end))
                    sub_idx = nested_end + 1
                elif sub_tok.type == "inline":
                    li_parts.append(_render_inline(md, sub_tok))
                    sub_idx += 1
                else:
                    sub_idx += 1
            parts.append(f"<li>{''.join(li_parts)}</li>")
            idx = li_end + 1
        else:
            idx += 1
    parts.append(f"</{tag}>")
    return "\n".join(parts)


def _render_table_inner(md: MarkdownIt, tokens: list[Token], start_idx: int, end_idx: int) -> str:
    """Render a markdown-it table token range into a Gutenberg wp:table figure."""
    html_parts: list[str] = ['<figure class="wp-block-table"><table>']
    idx = start_idx + 1
    while idx < end_idx:
        tok = tokens[idx]
        if tok.type in {"thead_open", "tbody_open", "tr_open"}:
            html_parts.append(f"<{tok.tag}>")
        elif tok.type in {"thead_close", "tbody_close", "tr_close"}:
            html_parts.append(f"</{tok.tag}>")
        elif tok.type in {"th_open", "td_open"}:
            style = tok.attrGet("style")
            if style:
                html_parts.append(f'<{tok.tag} style="{html.escape(str(style), quote=True)}">')
            else:
                html_parts.append(f"<{tok.tag}>")
        elif tok.type in {"th_close", "td_close"}:
            html_parts.append(f"</{tok.tag}>")
        elif tok.type == "inline":
            html_parts.append(_render_inline(md, tok))
        idx += 1
    html_parts.append("</table></figure>")
    return "".join(html_parts)


def _serialize_tokens(md: MarkdownIt, tokens: list[Token], start_idx: int, end_idx: int) -> list[str]:
    """Serialize a slice of markdown-it AST tokens into discrete Gutenberg blocks."""
    blocks: list[str] = []
    idx = start_idx

    while idx < end_idx:
        tok = tokens[idx]

        if tok.type == "heading_open":
            close_idx = _find_matching_close(tokens, idx, "heading_open", "heading_close")
            level = int(tok.tag[1])
            inline_tok = tokens[idx + 1] if idx + 1 < close_idx else None
            inner_text = _render_inline(md, inline_tok) if inline_tok else ""
            attrs = {"level": level} if level != 2 else None
            inner_html = f'<{tok.tag} class="wp-block-heading">{inner_text}</{tok.tag}>'
            blocks.append(_wrap_block("heading", inner_html, attrs))
            idx = close_idx + 1

        elif tok.type == "paragraph_open":
            close_idx = _find_matching_close(tokens, idx, "paragraph_open", "paragraph_close")
            inline_tok = tokens[idx + 1] if idx + 1 < close_idx else None
            if inline_tok and inline_tok.type == "inline":
                single_img = _extract_single_image(inline_tok)
                if single_img is not None:
                    blocks.append(_render_image_block(single_img))
                else:
                    inner_text = _render_inline(md, inline_tok)
                    if inner_text.strip():
                        blocks.append(_wrap_block("paragraph", f"<p>{inner_text}</p>"))
            idx = close_idx + 1

        elif tok.type in {"bullet_list_open", "ordered_list_open"}:
            close_type = (
                "bullet_list_close" if tok.type == "bullet_list_open" else "ordered_list_close"
            )
            close_idx = _find_matching_close(tokens, idx, tok.type, close_type)
            list_html = _render_list_inner(md, tokens, idx, close_idx)
            attrs: dict[str, Any] | None = None
            if tok.type == "ordered_list_open":
                attrs = {"ordered": True}
                start_val = tok.attrGet("start")
                if start_val is not None and str(start_val) != "1":
                    attrs["start"] = int(str(start_val))
            blocks.append(_wrap_block("list", list_html, attrs))
            idx = close_idx + 1

        elif tok.type == "blockquote_open":
            close_idx = _find_matching_close(tokens, idx, "blockquote_open", "blockquote_close")
            inner_blocks = _serialize_tokens(md, tokens, idx + 1, close_idx)
            inner_content = "\n\n".join(inner_blocks)
            quote_html = f'<blockquote class="wp-block-quote">\n{inner_content}\n</blockquote>'
            blocks.append(_wrap_block("quote", quote_html))
            idx = close_idx + 1

        elif tok.type in {"fence", "code_block"}:
            code_text = html.escape(tok.content.rstrip("\n"), quote=False)
            lang = tok.info.strip().split()[0] if tok.type == "fence" and tok.info.strip() else ""
            if lang:
                lang_attr = f' class="language-{html.escape(lang, quote=True)}"'
            else:
                lang_attr = ""
            code_html = f'<pre class="wp-block-code"><code{lang_attr}>{code_text}</code></pre>'
            blocks.append(_wrap_block("code", code_html))
            idx += 1

        elif tok.type == "table_open":
            close_idx = _find_matching_close(tokens, idx, "table_open", "table_close")
            table_html = _render_table_inner(md, tokens, idx, close_idx)
            blocks.append(_wrap_block("table", table_html))
            idx = close_idx + 1

        elif tok.type == "hr":
            hr_html = '<hr class="wp-block-separator has-alpha-channel-opacity"/>'
            blocks.append(_wrap_block("separator", hr_html))
            idx += 1

        elif tok.type == "html_block":
            raw_html = tok.content.strip()
            if raw_html:
                blocks.append(_wrap_block("html", raw_html))
            idx += 1

        else:
            idx += 1

    return blocks


def convert_markdown(text: str) -> ConversionResult:
    """Convert Markdown text (with optional YAML frontmatter) into Gutenberg blocks."""
    metadata, body = parse_frontmatter(text)
    md = _create_md_parser()
    tokens = md.parse(body)
    blocks = _serialize_tokens(md, tokens, 0, len(tokens))
    content = "\n\n".join(blocks)
    return ConversionResult(
        content=content,
        metadata=metadata,
        blocks_count=len(blocks),
    )


_YOAST_KEY_MAP: dict[str, str] = {
    "seo_title": "_yoast_wpseo_title",
    "metadesc": "_yoast_wpseo_metadesc",
    "seo_description": "_yoast_wpseo_metadesc",
    "focuskw": "_yoast_wpseo_focuskw",
    "focus_keyword": "_yoast_wpseo_focuskw",
    "canonical": "_yoast_wpseo_canonical",
}


def extract_yoast_meta(metadata: dict[str, Any]) -> dict[str, Any]:
    """Map friendly frontmatter SEO keys to Yoast _yoast_wpseo_* meta fields."""
    yoast_meta: dict[str, Any] = {}
    for src_key, target_key in _YOAST_KEY_MAP.items():
        if src_key in metadata and metadata[src_key] not in (None, ""):
            yoast_meta[target_key] = str(metadata[src_key])

    explicit_meta = metadata.get("meta")
    if isinstance(explicit_meta, dict):
        yoast_meta.update(explicit_meta)
    return yoast_meta


def convert_markdown_html(text: str) -> ConversionResult:
    """Convert Markdown text (with optional YAML frontmatter) into pure semantic HTML.

    Intended for CMS templates (such as Tradestan) that do not use Gutenberg
    block comments and require clean semantic HTML without raw Markdown leaks.
    """
    metadata, body = parse_frontmatter(text)
    md = _create_md_parser()
    rendered = md.render(body).strip()
    return ConversionResult(
        content=rendered,
        metadata=metadata,
        blocks_count=0,
    )
