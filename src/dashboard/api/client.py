"""Base async HTTP client with timeout, retry, and circuit breaker."""

import asyncio
import logging
import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Optional

import httpx

logger = logging.getLogger(__name__)

MAX_RETRY_AFTER_SECONDS = 300.0


def parse_retry_after(
    value: Optional[str], now: Optional[datetime] = None
) -> Optional[float]:
    """Parse a Retry-After header into delay seconds.

    Supports numeric seconds and HTTP-date values. Returns None for missing,
    negative, non-finite or unparseable values so callers fall back to normal
    exponential backoff. Delays are capped at MAX_RETRY_AFTER_SECONDS.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None

    try:
        seconds = float(text)
    except ValueError:
        pass
    else:
        if not math.isfinite(seconds) or seconds < 0:
            return None
        return min(seconds, MAX_RETRY_AFTER_SECONDS)

    try:
        retry_at = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if retry_at.tzinfo is None:
        retry_at = retry_at.replace(tzinfo=timezone.utc)
    reference = now or datetime.now(timezone.utc)
    delay = (retry_at - reference).total_seconds()
    return min(max(delay, 0.0), MAX_RETRY_AFTER_SECONDS)


class CircuitBreakerOpenError(Exception):
    """Raised when the circuit breaker is open and calls are blocked."""


@dataclass
class CircuitBreakerState:
    failures: int = 0
    last_failure_time: Optional[float] = None
    is_open: bool = False


class HttpClient:
    """Async HTTP client with per-instance timeout, retry, and circuit breaker."""

    def __init__(
        self,
        base_url: str,
        timeout_seconds: float = 10.0,
        max_retries: int = 3,
        backoff_base_seconds: float = 1.0,
        circuit_breaker_threshold: int = 3,
        circuit_breaker_reset_seconds: float = 30.0,
    ) -> None:
        self._base_url = base_url
        self._timeout = timeout_seconds
        self._max_retries = max_retries
        self._backoff_base = backoff_base_seconds
        self._cb_threshold = circuit_breaker_threshold
        self._cb_reset = circuit_breaker_reset_seconds
        self._cb = CircuitBreakerState()
        self._client: Optional[httpx.AsyncClient] = None

    async def __aenter__(self) -> "HttpClient":
        self._client = httpx.AsyncClient(base_url=self._base_url, timeout=self._timeout)
        return self

    async def __aexit__(self, *args) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _check_circuit_breaker(self) -> None:
        if not self._cb.is_open:
            return
        if self._cb.last_failure_time is None:
            return
        elapsed = time.monotonic() - self._cb.last_failure_time
        if elapsed >= self._cb_reset:
            self._cb.is_open = False
            self._cb.failures = 0
            self._cb.last_failure_time = None
        else:
            raise CircuitBreakerOpenError(
                f"Circuit breaker open for {self._base_url}. "
                f"Retry in {self._cb_reset - elapsed:.1f}s."
            )

    def _record_success(self) -> None:
        self._cb.failures = 0
        self._cb.is_open = False
        self._cb.last_failure_time = None

    def _record_failure(self, is_auth_error: bool = False) -> None:
        """Record a failure. Auth errors (401) don't count toward circuit breaker."""
        if is_auth_error:
            logger.warning("Auth error (401) — not counting toward circuit breaker")
            return
        self._cb.failures += 1
        self._cb.last_failure_time = time.monotonic()
        if self._cb.failures >= self._cb_threshold:
            self._cb.is_open = True
            logger.warning(
                "Circuit breaker opened for %s after %d consecutive failures",
                self._base_url,
                self._cb.failures,
            )

    async def get_json(
        self,
        path: str,
        params: Optional[dict] = None,
        headers: Optional[dict] = None,
    ) -> dict:
        """GET a JSON endpoint with retry and circuit breaker.

        - 401 responses are never retried (auth errors won't resolve on retry).
        - 429 responses respect the Retry-After header if present.
        - Circuit breaker only counts non-auth failures.
        """
        self._check_circuit_breaker()

        last_error: Optional[Exception] = None
        for attempt in range(self._max_retries + 1):
            try:
                assert self._client is not None
                response = await self._client.get(
                    path, params=params, headers=headers
                )
                response.raise_for_status()
                self._record_success()
                return response.json()
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                last_error = exc

                # 401: never retry, don't count toward circuit breaker
                if status == 401:
                    logger.warning("HTTP 401 for %s%s — not retrying", self._base_url, path)
                    self._record_failure(is_auth_error=True)
                    raise exc

                # 429: respect Retry-After header if present
                if status == 429:
                    retry_after = parse_retry_after(
                        exc.response.headers.get("Retry-After")
                    )
                    wait = (
                        retry_after
                        if retry_after is not None
                        else self._backoff_base * (2 ** attempt)
                    )
                    logger.warning(
                        "HTTP 429 for %s%s — waiting %.1fs (attempt %d/%d)",
                        self._base_url, path, wait, attempt + 1, self._max_retries + 1,
                    )
                    self._record_failure()
                    if attempt < self._max_retries:
                        await asyncio.sleep(wait)
                    continue

                # Other HTTP errors: retry with backoff
                logger.warning(
                    "HTTP %d for %s%s (attempt %d/%d)",
                    status, self._base_url, path, attempt + 1, self._max_retries + 1,
                )
                self._record_failure()
                if attempt < self._max_retries:
                    wait = self._backoff_base * (2 ** attempt)
                    await asyncio.sleep(wait)
                else:
                    break

            except httpx.RequestError as exc:
                last_error = exc
                logger.warning(
                    "Request error for %s%s: %s (attempt %d/%d)",
                    self._base_url, path, exc, attempt + 1, self._max_retries + 1,
                )
                self._record_failure()
                if attempt < self._max_retries:
                    wait = self._backoff_base * (2 ** attempt)
                    await asyncio.sleep(wait)
                else:
                    break

        assert last_error is not None
        raise last_error
