# gutenpipe

Safe Markdown/HTML-to-Gutenberg converter, block integrity validator, and WordPress/WooCommerce REST publisher (`Python 3.10+`).

## Core Guarantees

- **Native Gutenberg Blocks Only:** Parses Markdown via `markdown-it-py` AST and serializes discrete Gutenberg blocks (`wp:heading`, `wp:paragraph`, `wp:list`, `wp:quote`, `wp:code`, `wp:image`, `wp:table`, and `wp:html` fallback only for raw HTML/embeds).
- **Strict Block Validation:** Detects `<p><!-- wp:... --></p>` `wpautop()` corruption, unbalanced block comments, leaked raw Markdown syntax, and misplaced `<track>` tags outside `<video>...</video>`.
- **Full UTF-8 / RTL / Persian Support:** Preserves Persian characters and ZWNJ (`\u200c`) without ASCII escaping.
- **REST Endpoint Separation (Phase 2):** Enforces `wp/v2` for content/SEO meta and `wc/v3` strictly for pure WooCommerce product fields (never `description`).

## Installation

```bash
pip install -e ".[dev]"
```

## CLI Usage (Phase 1)

```bash
# Convert Markdown with optional YAML frontmatter to Gutenberg block markup
gutenpipe convert article.md -o article.gutenberg.html

# Validate Gutenberg block markup
gutenpipe validate article.gutenberg.html
```

## Running Tests

```bash
pytest
```
