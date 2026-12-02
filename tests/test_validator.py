"""Unit tests for gutenpipe.validator."""

from __future__ import annotations

from gutenpipe.validator import validate_gutenberg


def test_valid_gutenberg_with_self_closing_and_persian() -> None:
    content = (
        "<!-- wp:heading -->\n"
        '<h2 class="wp-block-heading">آموزش برنامه‌نویسی</h2>\n'
        "<!-- /wp:heading -->\n\n"
        '<!-- wp:spacer {"height":"40px"} /-->\n\n'
        "<!-- wp:paragraph -->\n"
        "<p>این یک متن فارسی با نیم‌فاصله است.</p>\n"
        "<!-- /wp:paragraph -->"
    )
    res = validate_gutenberg(content)
    assert res.is_valid is True
    assert res.issues == []
    assert res.blocks_found == 3


def test_detects_wpautop_wrapped_comments() -> None:
    bad = (
        "<p><!-- wp:paragraph --></p>\n"
        "<p>Corrupted content</p>\n"
        "<p><!-- /wp:paragraph --></p>"
    )
    res = validate_gutenberg(bad)
    assert res.is_valid is False
    codes = {issue.code for issue in res.issues}
    assert "WPAUTOP_WRAPPED_COMMENT" in codes


def test_detects_unbalanced_and_mismatched_blocks() -> None:
    unclosed = "<!-- wp:paragraph -->\n<p>Missing close</p>"
    res1 = validate_gutenberg(unclosed)
    assert not res1.is_valid
    assert any(i.code == "UNCLOSED_BLOCK" for i in res1.issues)

    unexpected = "<p>Orphan</p>\n<!-- /wp:paragraph -->"
    res2 = validate_gutenberg(unexpected)
    assert not res2.is_valid
    assert any(i.code == "UNEXPECTED_CLOSING_BLOCK" for i in res2.issues)

    mismatched = "<!-- wp:heading -->\n<h2>Hi</h2>\n<!-- /wp:paragraph -->"
    res3 = validate_gutenberg(mismatched)
    assert not res3.is_valid
    assert any(i.code == "MISMATCHED_CLOSING_BLOCK" for i in res3.issues)


def test_detects_invalid_block_json_attrs() -> None:
    bad_json = '<!-- wp:heading {"level": bad} -->\n<h3>Hi</h3>\n<!-- /wp:heading -->'
    res = validate_gutenberg(bad_json)
    assert not res.is_valid
    assert any(i.code == "INVALID_BLOCK_ATTRS" for i in res.issues)


def test_detects_track_outside_video_but_allows_inside() -> None:
    valid_video = (
        "<!-- wp:html -->\n"
        '<video src="demo.mp4"><track kind="subtitles" src="fa.vtt"></video>\n'
        "<!-- /wp:html -->"
    )
    assert validate_gutenberg(valid_video).is_valid

    invalid_track = (
        "<!-- wp:html -->\n"
        '<video src="demo.mp4"></video><track kind="subtitles" src="fa.vtt">\n'
        "<!-- /wp:html -->"
    )
    res = validate_gutenberg(invalid_track)
    assert not res.is_valid
    assert any(i.code == "TRACK_OUTSIDE_VIDEO" for i in res.issues)


def test_detects_markdown_leaks_and_ignores_code_blocks() -> None:
    leaked = (
        "<!-- wp:paragraph -->\n"
        "<p>## Not converted and **bold** and [site](https://example.com)</p>\n"
        "<!-- /wp:paragraph -->"
    )
    res = validate_gutenberg(leaked)
    assert not res.is_valid
    codes = {i.code for i in res.issues}
    assert "LEAKED_MARKDOWN_HEADING" in codes
    assert "LEAKED_MARKDOWN_BOLD" in codes
    assert "LEAKED_MARKDOWN_LINK" in codes

    safe_code = (
        "<!-- wp:code -->\n"
        '<pre class="wp-block-code"><code># Heading\n**bold** [link](https://example.com)\n&lt;track src="x.vtt"&gt;</code></pre>\n'
        "<!-- /wp:code -->"
    )
    assert validate_gutenberg(safe_code).is_valid


def test_rejects_raw_html_without_blocks() -> None:
    raw = "<h2>Raw HTML without Gutenberg comments</h2><p>Hello</p>"
    res = validate_gutenberg(raw)
    assert not res.is_valid
    assert any(i.code == "NO_GUTENBERG_BLOCKS" for i in res.issues)
