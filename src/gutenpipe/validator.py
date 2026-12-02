"""Integrity validator for WordPress Gutenberg block markup."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

_WPAUTOP_RE = re.compile(
    r"<p>\s*<!--\s*/?wp:[^>]*-->|<!--\s*/?wp:[^>]*-->\s*</p>",
    re.IGNORECASE,
)

_BLOCK_COMMENT_RE = re.compile(
    r"<!--\s*(/?)wp:([a-z0-9-]+(?:/[a-z0-9-]+)?)(?:\s+(\{.*?\}))?\s*(/?)-->",
    re.DOTALL,
)

_CODE_SPAN_OR_BLOCK_RE = re.compile(
    r"<!--\s*wp:code\b.*?<!--\s*/wp:code\s*-->|<pre\b[^>]*>.*?</pre>|<code\b[^>]*>.*?</code>",
    re.DOTALL | re.IGNORECASE,
)

_VIDEO_OR_TRACK_RE = re.compile(
    r"<(/?)(video|track)\b[^>]*>",
    re.IGNORECASE,
)

_MD_HEADING_RE = re.compile(r"(?:^|<p>\s*)#{1,6}\s+\S", re.MULTILINE)
_MD_BOLD_RE = re.compile(r"\*\*[^\s*][^*\n]*?\*\*")
_MD_LINK_RE = re.compile(r"\[[^\]\n]+\]\((?:https?://|/)[^)\s]+\)")
_MD_FENCE_RE = re.compile(r"(?:^|<p>\s*)```", re.MULTILINE)
_MD_LIST_IN_P_RE = re.compile(r"<p>\s*[-*+]\s+\S", re.IGNORECASE)


@dataclass(slots=True)
class ValidationIssue:
    """A single validation error or warning found in Gutenberg markup."""

    code: str
    message: str
    line: int = 1
    severity: str = "error"


@dataclass(slots=True)
class ValidationResult:
    """Aggregate result of validating Gutenberg markup."""

    is_valid: bool
    issues: list[ValidationIssue] = field(default_factory=list)
    blocks_found: int = 0


def _line_number_at(text: str, pos: int) -> int:
    """Return 1-based line number for character offset ``pos``."""
    return text.count("\n", 0, pos) + 1


def _strip_code_regions(text: str) -> str:
    """Replace code blocks/spans with spaces of equal newline count to preserve line numbers."""
    def _repl(match: re.Match[str]) -> str:
        return "\n" * match.group(0).count("\n")

    return _CODE_SPAN_OR_BLOCK_RE.sub(_repl, text)


def _check_wpautop_corruption(text: str) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    for match in _WPAUTOP_RE.finditer(text):
        issues.append(
            ValidationIssue(
                code="WPAUTOP_WRAPPED_COMMENT",
                message="Gutenberg block comment is wrapped in <p>...</p> tags (wpautop corruption).",
                line=_line_number_at(text, match.start()),
            )
        )
    return issues


def _check_block_balance(text: str) -> tuple[list[ValidationIssue], int]:
    issues: list[ValidationIssue] = []
    stack: list[tuple[str, int]] = []
    blocks_found = 0

    for match in _BLOCK_COMMENT_RE.finditer(text):
        is_closing = bool(match.group(1))
        block_name = match.group(2)
        raw_attrs = match.group(3)
        is_self_closing = bool(match.group(4))
        line = _line_number_at(text, match.start())

        if is_closing and is_self_closing:
            issues.append(
                ValidationIssue(
                    code="MALFORMED_BLOCK_COMMENT",
                    message=f"Block comment <!-- /wp:{block_name} /--> cannot be both closing and self-closing.",
                    line=line,
                )
            )
            continue

        if raw_attrs:
            try:
                parsed_attrs = json.loads(raw_attrs)
                if not isinstance(parsed_attrs, dict):
                    raise ValueError("Block attributes JSON must be an object.")
            except (json.JSONDecodeError, ValueError) as exc:
                issues.append(
                    ValidationIssue(
                        code="INVALID_BLOCK_ATTRS",
                        message=f"Invalid JSON attributes in <!-- wp:{block_name} -->: {exc}",
                        line=line,
                    )
                )

        if is_closing:
            if not stack:
                issues.append(
                    ValidationIssue(
                        code="UNEXPECTED_CLOSING_BLOCK",
                        message=f"Unexpected closing comment <!-- /wp:{block_name} --> with no matching opening block.",
                        line=line,
                    )
                )
            elif stack[-1][0] != block_name:
                expected_name, opened_line = stack[-1]
                issues.append(
                    ValidationIssue(
                        code="MISMATCHED_CLOSING_BLOCK",
                        message=(
                            f"Mismatched closing comment <!-- /wp:{block_name} -->; "
                            f"expected <!-- /wp:{expected_name} --> (opened at line {opened_line})."
                        ),
                        line=line,
                    )
                )
                stack.pop()
            else:
                stack.pop()
        elif is_self_closing:
            blocks_found += 1
        else:
            blocks_found += 1
            stack.append((block_name, line))

    for block_name, opened_line in stack:
        issues.append(
            ValidationIssue(
                code="UNCLOSED_BLOCK",
                message=f"Unclosed Gutenberg block <!-- wp:{block_name} --> opened at line {opened_line}.",
                line=opened_line,
            )
        )

    if text.strip() and blocks_found == 0 and not issues:
        issues.append(
            ValidationIssue(
                code="NO_GUTENBERG_BLOCKS",
                message="Non-empty content contains no Gutenberg block comments (raw HTML/text is disallowed).",
                line=1,
            )
        )

    return issues, blocks_found


def _check_track_outside_video(text_no_code: str) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    video_depth = 0
    for match in _VIDEO_OR_TRACK_RE.finditer(text_no_code):
        is_closing = bool(match.group(1))
        tag = match.group(2).lower()
        if tag == "video":
            if is_closing:
                video_depth = max(0, video_depth - 1)
            else:
                video_depth += 1
        elif tag == "track" and not is_closing and video_depth == 0:
            issues.append(
                ValidationIssue(
                    code="TRACK_OUTSIDE_VIDEO",
                    message="<track> tag must be placed inside a <video>...</video> element.",
                    line=_line_number_at(text_no_code, match.start()),
                )
            )
    return issues


def _check_markdown_leaks(text_no_code: str) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    # Strip HTML comments so block comments don't interfere with ^ anchors
    stripped = re.sub(
        r"<!--.*?-->",
        lambda m: "\n" * m.group(0).count("\n"),
        text_no_code,
        flags=re.DOTALL,
    )

    checks: tuple[tuple[re.Pattern[str], str, str], ...] = (
        (_MD_HEADING_RE, "LEAKED_MARKDOWN_HEADING", "Raw Markdown heading syntax (# ...) leaked into output."),
        (_MD_BOLD_RE, "LEAKED_MARKDOWN_BOLD", "Raw Markdown bold syntax (**...**) leaked into output."),
        (_MD_LINK_RE, "LEAKED_MARKDOWN_LINK", "Raw Markdown link syntax ([text](url)) leaked into output."),
        (_MD_FENCE_RE, "LEAKED_MARKDOWN_FENCE", "Raw Markdown code fence (```) leaked into output."),
        (_MD_LIST_IN_P_RE, "LEAKED_MARKDOWN_LIST", "Raw Markdown list item (- / * / +) leaked inside <p> tag."),
    )

    for pattern, code, message in checks:
        for match in pattern.finditer(stripped):
            issues.append(
                ValidationIssue(
                    code=code,
                    message=message,
                    line=_line_number_at(stripped, match.start()),
                )
            )
    return issues


def validate_gutenberg(content: str) -> ValidationResult:
    """Validate Gutenberg block markup for structural and HTML integrity."""
    issues: list[ValidationIssue] = []
    issues.extend(_check_wpautop_corruption(content))

    balance_issues, blocks_found = _check_block_balance(content)
    issues.extend(balance_issues)

    text_no_code = _strip_code_regions(content)
    issues.extend(_check_track_outside_video(text_no_code))
    issues.extend(_check_markdown_leaks(text_no_code))

    issues.sort(key=lambda item: item.line)
    has_errors = any(issue.severity == "error" for issue in issues)
    return ValidationResult(
        is_valid=not has_errors,
        issues=issues,
        blocks_found=blocks_found,
    )


def validate_semantic_html(content: str) -> ValidationResult:
    """Validate pure semantic HTML for leaked Markdown and misplaced <track> tags."""
    text_no_code = _strip_code_regions(content)
    issues: list[ValidationIssue] = []
    issues.extend(_check_track_outside_video(text_no_code))
    issues.extend(_check_markdown_leaks(text_no_code))
    issues.sort(key=lambda item: item.line)
    has_errors = any(issue.severity == "error" for issue in issues)
    return ValidationResult(
        is_valid=not has_errors,
        issues=issues,
        blocks_found=0,
    )
