"""Unit tests for gutenpipe.client (wp/v2 vs wc/v3 separation, validation, retries)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from gutenpipe.client import ClientConfig, GutenbergClient, PublishError


def _make_config() -> ClientConfig:
    return ClientConfig(
        wp_url="https://example.com",
        wp_user="admin",
        wp_app_password="app-password",
        wc_key="ck_test",
        wc_secret="cs_test",
        max_retries=2,
        backoff_base=0.01,
    )


def test_push_wp_content_uses_wp_v2_and_preserves_persian_utf8() -> None:
    captured: list[tuple[str, str, bytes]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append((request.method, request.url.path, request.content))
        return httpx.Response(200, json={"id": 42, "status": "draft"})

    content = "<!-- wp:paragraph -->\n<p>آموزش برنامه‌نویسی با پایتون</p>\n<!-- /wp:paragraph -->"
    with GutenbergClient(
        _make_config(),
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    ) as client:
        resp = client.push_wp_content(
            "product",
            item_id=42,
            content=content,
            title="دوره پایتون",
            status="draft",
            meta={"_yoast_wpseo_focuskw": "پایتون"},
        )

    assert resp["id"] == 42
    assert len(captured) == 1
    method, path, raw_body = captured[0]
    assert method == "POST"
    assert path == "/wp-json/wp/v2/product/42"
    body_text = raw_body.decode("utf-8")
    assert "برنامه‌نویسی" in body_text
    assert "\\u200c" not in body_text
    parsed = json.loads(body_text)
    assert parsed["meta"]["_yoast_wpseo_focuskw"] == "پایتون"


def test_push_wp_content_rejects_invalid_gutenberg_before_network() -> None:
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={})

    bad_content = "<p><!-- wp:paragraph --></p><p>Broken</p>"
    with GutenbergClient(
        _make_config(),
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    ) as client:
        with pytest.raises(ValueError, match="Refusing to publish invalid Gutenberg markup"):
            client.push_wp_content("posts", content=bad_content)

    assert called is False


def test_push_wc_fields_forbids_description_and_allows_product_fields() -> None:
    captured: list[tuple[str, dict[str, object]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append((request.url.path, json.loads(request.content.decode("utf-8"))))
        return httpx.Response(200, json={"id": 99, "price": "490000"})

    with GutenbergClient(
        _make_config(),
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    ) as client:
        with pytest.raises(ValueError, match="Forbidden field"):
            client.push_wc_fields(99, {"price": "490000", "description": "<p>Leak</p>"})

        with pytest.raises(ValueError, match="Unsupported WooCommerce field"):
            client.push_wc_fields(99, {"unknown_field": 123})

        res = client.push_wc_fields(
            99,
            {"price": "490000", "regular_price": "590000", "virtual": True, "downloadable": True},
        )

    assert res["id"] == 99
    assert len(captured) == 1
    assert captured[0][0] == "/wp-json/wc/v3/products/99"
    assert captured[0][1]["price"] == "490000"


def test_retries_on_403_and_429_then_succeeds() -> None:
    attempts = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(403, text="Wordfence block")
        if attempts == 2:
            return httpx.Response(429, headers={"Retry-After": "2"}, text="Rate limited")
        return httpx.Response(200, json={"id": 7})

    content = "<!-- wp:paragraph -->\n<p>OK</p>\n<!-- /wp:paragraph -->"
    with GutenbergClient(
        _make_config(),
        transport=httpx.MockTransport(handler),
        sleep_fn=sleeps.append,
    ) as client:
        res = client.push_wp_content("posts", item_id=7, content=content)

    assert res["id"] == 7
    assert attempts == 3
    assert sleeps == [0.01, 2.0]


def test_raises_publish_error_after_exhausting_retries() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="Forbidden")

    content = "<!-- wp:paragraph -->\n<p>OK</p>\n<!-- /wp:paragraph -->"
    with GutenbergClient(
        _make_config(),
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    ) as client:
        with pytest.raises(PublishError, match="403"):
            client.push_wp_content("posts", item_id=7, content=content)


def test_client_config_from_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("WP_URL", "WP_USER", "WP_APP_PASSWORD", "WC_KEY", "WC_SECRET"):
        monkeypatch.delenv(key, raising=False)

    env_path = tmp_path / ".env"
    env_path.write_bytes(
        b"\xef\xbb\xbf"
        + (
            "WP_URL=https://bestamooz.com/\n"
            "WP_USER=bot\n"
            "WP_APP_PASSWORD=secret\n"
            "WC_KEY=ck_1\n"
            "WC_SECRET=cs_1\n"
        ).encode("utf-8")
    )
    cfg = ClientConfig.from_env(env_file=env_path)
    assert cfg.wp_url == "https://bestamooz.com"
    assert cfg.wp_user == "bot"
    assert cfg.wc_key == "ck_1"
