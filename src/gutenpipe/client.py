"""Strict WordPress (wp/v2) and WooCommerce (wc/v3) REST API client."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import httpx
from dotenv import load_dotenv

from gutenpipe.validator import validate_gutenberg, validate_semantic_html

ALLOWED_WC_FIELDS: frozenset[str] = frozenset(
    {
        "price",
        "regular_price",
        "sale_price",
        "downloads",
        "sku",
        "categories",
        "downloadable",
        "virtual",
        "stock_status",
        "manage_stock",
        "stock_quantity",
    }
)

FORBIDDEN_WC_FIELDS: frozenset[str] = frozenset(
    {
        "description",
        "short_description",
        "content",
    }
)

RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({403, 429, 500, 502, 503, 504})


class PublishError(RuntimeError):
    """Raised when a WordPress or WooCommerce REST operation fails."""


@dataclass(slots=True)
class ClientConfig:
    """Configuration loaded from environment variables or .env."""

    wp_url: str
    wp_user: str
    wp_app_password: str
    wc_key: str | None = None
    wc_secret: str | None = None
    proxy: str | None = None
    trust_env: bool = False
    timeout: float = 30.0
    max_retries: int = 3
    backoff_base: float = 1.0

    @classmethod
    def from_env(cls, env_file: Path | None = None) -> ClientConfig:
        """Load credentials from environment variables (and optional .env file)."""
        if env_file is not None:
            load_dotenv(dotenv_path=env_file, encoding="utf-8-sig", override=False)
        else:
            load_dotenv(encoding="utf-8-sig", override=False)

        wp_url = os.getenv("WP_URL", "").strip().rstrip("/")
        wp_user = os.getenv("WP_USER", "").strip()
        wp_app_password = os.getenv("WP_APP_PASSWORD", "").strip()
        wc_key = os.getenv("WC_KEY", "").strip() or None
        wc_secret = os.getenv("WC_SECRET", "").strip() or None
        proxy = os.getenv("WP_PROXY", "").strip() or None

        missing = [
            name
            for name, val in (
                ("WP_URL", wp_url),
                ("WP_USER", wp_user),
                ("WP_APP_PASSWORD", wp_app_password),
            )
            if not val
        ]
        if missing:
            raise ValueError(
                f"Missing required environment variable(s): {', '.join(missing)}"
            )

        return cls(
            wp_url=wp_url,
            wp_user=wp_user,
            wp_app_password=wp_app_password,
            wc_key=wc_key,
            wc_secret=wc_secret,
            proxy=proxy,
        )


class GutenbergClient:
    """WordPress & WooCommerce REST client enforcing wp/v2 vs wc/v3 separation."""

    def __init__(
        self,
        config: ClientConfig,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config
        self._sleep = sleep_fn
        client_kwargs: dict[str, Any] = {
            "base_url": config.wp_url,
            "timeout": config.timeout,
            "trust_env": config.trust_env,
        }
        if transport is not None:
            client_kwargs["transport"] = transport
        elif config.proxy:
            client_kwargs["proxy"] = config.proxy
        self._client = httpx.Client(**client_kwargs)

    def close(self) -> None:
        """Close the underlying HTTPX client."""
        self._client.close()

    def __enter__(self) -> GutenbergClient:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def _request_with_retry(
        self,
        method: str,
        path: str,
        *,
        auth: tuple[str, str],
        json_payload: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """Execute an HTTP request with exponential backoff on 403/429/5xx."""
        req_headers = dict(headers or {})
        content_bytes: bytes | None = None
        if json_payload is not None:
            content_bytes = json.dumps(json_payload, ensure_ascii=False).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json; charset=utf-8")

        last_exc: Exception | None = None
        for attempt in range(self.config.max_retries + 1):
            try:
                response = self._client.request(
                    method,
                    path,
                    auth=auth,
                    content=content_bytes,
                    files=files,
                    headers=req_headers,
                )
            except httpx.TransportError as exc:
                last_exc = exc
                if attempt < self.config.max_retries:
                    self._sleep(self.config.backoff_base * (2**attempt))
                    continue
                raise PublishError(f"Network error calling {path}: {exc}") from exc

            if response.status_code in RETRYABLE_STATUS_CODES and attempt < self.config.max_retries:
                retry_after = response.headers.get("Retry-After")
                delay = (
                    float(retry_after)
                    if retry_after and retry_after.isdigit()
                    else self.config.backoff_base * (2**attempt)
                )
                self._sleep(delay)
                continue

            if response.status_code >= 400:
                raise PublishError(
                    f"REST API error {response.status_code} on {method} {path}: {response.text[:300]}"
                )
            return response

        raise PublishError(f"Exhausted retries on {method} {path}: {last_exc}")

    def get_wp_item(self, post_type: str, item_id: int) -> dict[str, Any]:
        """Fetch an existing post or product via wp/v2 (with raw content if edit context)."""
        endpoint = f"/wp-json/wp/v2/{post_type}/{item_id}?context=edit"
        resp = self._request_with_retry(
            "GET",
            endpoint,
            auth=(self.config.wp_user, self.config.wp_app_password),
        )
        return resp.json()

    def push_wp_content(
        self,
        post_type: str,
        *,
        content: str,
        item_id: int | None = None,
        title: str | None = None,
        status: str | None = None,
        meta: dict[str, Any] | None = None,
        require_gutenberg: bool = True,
    ) -> dict[str, Any]:
        """Create or update content and meta strictly via wp/v2."""
        validation = (
            validate_gutenberg(content)
            if require_gutenberg
            else validate_semantic_html(content)
        )
        if not validation.is_valid:
            first = validation.issues[0]
            kind = "Gutenberg markup" if require_gutenberg else "semantic HTML"
            raise ValueError(
                f"Refusing to publish invalid {kind} (line {first.line}: {first.code}): {first.message}"
            )

        payload: dict[str, Any] = {"content": content}
        if title is not None:
            payload["title"] = title
        if status is not None:
            payload["status"] = status
        if meta:
            payload["meta"] = meta

        endpoint = (
            f"/wp-json/wp/v2/{post_type}/{item_id}"
            if item_id is not None
            else f"/wp-json/wp/v2/{post_type}"
        )
        resp = self._request_with_retry(
            "POST",
            endpoint,
            auth=(self.config.wp_user, self.config.wp_app_password),
            json_payload=payload,
        )
        return resp.json()

    def push_wc_fields(self, product_id: int, fields: dict[str, Any]) -> dict[str, Any]:
        """Update pure WooCommerce product fields strictly via wc/v3.

        Raises ValueError if forbidden content fields (like 'description') or
        non-allowlisted fields are passed, or if WC credentials are missing.
        """
        if not self.config.wc_key or not self.config.wc_secret:
            raise ValueError("WC_KEY and WC_SECRET are required to update WooCommerce fields.")

        forbidden_present = sorted(set(fields.keys()) & FORBIDDEN_WC_FIELDS)
        if forbidden_present:
            raise ValueError(
                f"Forbidden field(s) for wc/v3 ({', '.join(forbidden_present)}). "
                "Content/description MUST go through wp/v2 to prevent wpautop() corruption."
            )

        unknown = sorted(set(fields.keys()) - ALLOWED_WC_FIELDS)
        if unknown:
            raise ValueError(
                f"Unsupported WooCommerce field(s) for wc/v3: {', '.join(unknown)}"
            )

        if not fields:
            return {}

        endpoint = f"/wp-json/wc/v3/products/{product_id}"
        resp = self._request_with_retry(
            "POST",
            endpoint,
            auth=(self.config.wc_key, self.config.wc_secret),
            json_payload=fields,
        )
        return resp.json()
