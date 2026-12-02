"""Unit tests for gutenpipe.media (SHA-256 dedup ledger & 403 retry)."""

from __future__ import annotations

from pathlib import Path

import httpx

from gutenpipe.client import ClientConfig, GutenbergClient
from gutenpipe.media import MediaLedger, resolve_local_media, upload_media


def test_upload_media_deduplicates_via_sha256_ledger(tmp_path: Path) -> None:
    img = tmp_path / "banner.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\nfake-image-bytes")
    ledger_path = tmp_path / "media.ledger.json"
    ledger = MediaLedger(ledger_path)

    upload_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal upload_calls
        upload_calls += 1
        if upload_calls == 1:
            return httpx.Response(403, text="Wordfence 403")
        return httpx.Response(
            201,
            json={"id": 555, "source_url": "https://example.com/wp-content/uploads/banner.png"},
        )

    cfg = ClientConfig(
        wp_url="https://example.com",
        wp_user="admin",
        wp_app_password="pw",
        max_retries=2,
        backoff_base=0.01,
    )
    with GutenbergClient(
        cfg,
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    ) as client:
        entry1, cached1 = upload_media(client, img, ledger=ledger)
        assert cached1 is False
        assert entry1.id == 555
        assert upload_calls == 2  # 1st was 403, 2nd succeeded

        # Second call with same file (even from a fresh MediaLedger instance) should hit cache
        ledger_reloaded = MediaLedger(ledger_path)
        entry2, cached2 = upload_media(client, img, ledger=ledger_reloaded)
        assert cached2 is True
        assert entry2.id == 555
        assert entry2.source_url == entry1.source_url
        assert upload_calls == 2  # No additional HTTP request


def test_resolve_local_media_replaces_local_img_and_skips_remote(tmp_path: Path) -> None:
    local_img = tmp_path / "assets" / "cover.png"
    local_img.parent.mkdir(parents=True)
    local_img.write_bytes(b"png-bytes")
    ledger = MediaLedger(tmp_path / "media.ledger.json")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            201,
            json={"id": 88, "source_url": "https://cdn.example.com/cover.png"},
        )

    cfg = ClientConfig(wp_url="https://example.com", wp_user="admin", wp_app_password="pw")
    content = (
        '<!-- wp:image -->\n'
        '<figure class="wp-block-image"><img src="assets/cover.png" alt="Cover"/></figure>\n'
        '<!-- /wp:image -->\n\n'
        '<!-- wp:image -->\n'
        '<figure class="wp-block-image"><img src="https://remote.example.com/a.png" alt="Remote"/></figure>\n'
        '<!-- /wp:image -->'
    )

    with GutenbergClient(cfg, transport=httpx.MockTransport(handler)) as client:
        dry_out, dry_notes = resolve_local_media(content, tmp_path, client, ledger=ledger, dry_run=True)
        assert "assets/cover.png" in dry_out
        assert any("would upload" in n for n in dry_notes)

        live_out, live_notes = resolve_local_media(content, tmp_path, client, ledger=ledger, dry_run=False)
        assert "https://cdn.example.com/cover.png" in live_out
        assert "https://remote.example.com/a.png" in live_out
        assert any("uploaded media" in n for n in live_notes)
