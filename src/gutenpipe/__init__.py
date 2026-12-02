"""gutenpipe: Safe Markdown/HTML-to-Gutenberg converter, validator, and publisher."""

from gutenpipe.client import ClientConfig, GutenbergClient, PublishError
from gutenpipe.converter import (
    ConversionResult,
    convert_markdown,
    convert_markdown_html,
    extract_yoast_meta,
    parse_frontmatter,
)
from gutenpipe.diff import build_unified_diff
from gutenpipe.media import (
    MediaEntry,
    MediaLedger,
    compute_sha256,
    resolve_local_media,
    upload_media,
)
from gutenpipe.validator import (
    ValidationIssue,
    ValidationResult,
    validate_gutenberg,
    validate_semantic_html,
)

__all__ = [
    "ClientConfig",
    "ConversionResult",
    "GutenbergClient",
    "MediaEntry",
    "MediaLedger",
    "PublishError",
    "ValidationIssue",
    "ValidationResult",
    "build_unified_diff",
    "compute_sha256",
    "convert_markdown",
    "convert_markdown_html",
    "extract_yoast_meta",
    "parse_frontmatter",
    "resolve_local_media",
    "upload_media",
    "validate_gutenberg",
    "validate_semantic_html",
]

__version__ = "0.1.0"
