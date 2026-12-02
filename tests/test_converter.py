"""Unit tests for gutenpipe.converter."""

from __future__ import annotations

import pytest

from gutenpipe.converter import (
    convert_markdown,
    convert_markdown_html,
    extract_yoast_meta,
    parse_frontmatter,
)
from gutenpipe.validator import validate_gutenberg, validate_semantic_html


def test_parse_frontmatter_valid() -> None:
    md = "---\ntitle: \"آموزش پایتون\"\nslug: python-course\ntags:\n  - پایتون\n  - برنامه‌نویسی\n---\n\n## مقدمه\n"
    meta, body = parse_frontmatter(md)
    assert meta["title"] == "آموزش پایتون"
    assert meta["slug"] == "python-course"
    assert meta["tags"] == ["پایتون", "برنامه‌نویسی"]
    assert body.strip() == "## مقدمه"


def test_parse_frontmatter_empty_and_missing() -> None:
    meta_empty, body_empty = parse_frontmatter("---\n---\nHello")
    assert meta_empty == {}
    assert body_empty == "Hello"

    meta_none, body_none = parse_frontmatter("Just a paragraph.")
    assert meta_none == {}
    assert body_none == "Just a paragraph."


def test_parse_frontmatter_invalid_raises() -> None:
    with pytest.raises(ValueError, match="Invalid YAML frontmatter"):
        parse_frontmatter("---\ntitle: [unclosed\n---\nBody")

    with pytest.raises(ValueError, match="must be a mapping"):
        parse_frontmatter("---\n- just\n- a list\n---\nBody")


def test_headings_and_paragraphs() -> None:
    md = "# Title\n\n## Section\n\n### Subsection\n\nA **bold** and *italic* [link](https://example.com)."
    res = convert_markdown(md)

    assert '<!-- wp:heading {"level":1} -->' in res.content
    assert '<h1 class="wp-block-heading">Title</h1>' in res.content
    assert "<!-- wp:heading -->\n<h2 class=\"wp-block-heading\">Section</h2>\n<!-- /wp:heading -->" in res.content
    assert '<!-- wp:heading {"level":3} -->' in res.content
    assert "<!-- wp:paragraph -->\n<p>A <strong>bold</strong> and <em>italic</em> <a href=\"https://example.com\">link</a>.</p>\n<!-- /wp:paragraph -->" in res.content
    assert res.blocks_count == 4
    assert validate_gutenberg(res.content).is_valid


def test_lists_unordered_ordered_and_nested() -> None:
    md = "- First\n  - Nested\n- Second\n\n3. Third\n4. Fourth"
    res = convert_markdown(md)

    assert "<!-- wp:list -->" in res.content
    assert '<ul class="wp-block-list">' in res.content
    assert '<!-- wp:list {"ordered":true,"start":3} -->' in res.content
    assert '<ol class="wp-block-list" start="3">' in res.content
    assert validate_gutenberg(res.content).is_valid


def test_quote_code_separator_and_image() -> None:
    md = (
        "> Quoted text\n\n"
        "```python\nprint('<div>hello</div>')\n```\n\n"
        "---\n\n"
        "![Alt text](https://example.com/pic.png \"Caption\")"
    )
    res = convert_markdown(md)

    assert "<!-- wp:quote -->" in res.content
    assert '<blockquote class="wp-block-quote">' in res.content
    assert "<!-- wp:code -->" in res.content
    assert "&lt;div&gt;hello&lt;/div&gt;" in res.content
    assert "<!-- wp:separator -->" in res.content
    assert "<!-- wp:image -->" in res.content
    assert '<figcaption class="wp-element-caption">Caption</figcaption>' in res.content
    assert validate_gutenberg(res.content).is_valid


def test_table_and_raw_html_video() -> None:
    md = (
        "| Col A | Col B |\n"
        "| :--- | ---: |\n"
        "| 1 | 2 |\n\n"
        "<video controls src=\"clip.mp4\">\n"
        "  <track kind=\"subtitles\" src=\"fa.vtt\" srclang=\"fa\">\n"
        "</video>"
    )
    res = convert_markdown(md)

    assert "<!-- wp:table -->" in res.content
    assert '<figure class="wp-block-table"><table>' in res.content
    assert "<!-- wp:html -->" in res.content
    assert "<track kind=\"subtitles\"" in res.content
    assert validate_gutenberg(res.content).is_valid


def test_persian_rtl_and_zwnj_preserved() -> None:
    zwnj = "\u200c"
    md = (
        f"---\ntitle: آموزش برنامه‌{zwnj}نویسی\n---\n\n"
        f"## معرفی دوره\n\n"
        f"در این دوره می‌{zwnj}آموزیم چگونه با پایتون کار کنیم."
    )
    res = convert_markdown(md)

    assert res.metadata["title"] == f"آموزش برنامه‌{zwnj}نویسی"
    assert f"می‌{zwnj}آموزیم" in res.content
    assert "\\u200c" not in res.content
    assert validate_gutenberg(res.content).is_valid


def test_convert_markdown_html_for_tradestan_and_yoast_meta() -> None:
    md = (
        "---\n"
        "title: بررسی بروکر\n"
        "seo_title: بررسی کامل بروکر\n"
        "metadesc: توضیحات متا\n"
        "focuskw: بروکر\n"
        "---\n\n"
        "## معرفی\n\n"
        "متن **مهم** برای تریدستان.\n"
    )
    res = convert_markdown_html(md)
    assert "<!-- wp:" not in res.content
    assert "<h2>معرفی</h2>" in res.content
    assert "<strong>مهم</strong>" in res.content
    assert validate_semantic_html(res.content).is_valid

    yoast = extract_yoast_meta(res.metadata)
    assert yoast["_yoast_wpseo_title"] == "بررسی کامل بروکر"
    assert yoast["_yoast_wpseo_metadesc"] == "توضیحات متا"
    assert yoast["_yoast_wpseo_focuskw"] == "بروکر"
