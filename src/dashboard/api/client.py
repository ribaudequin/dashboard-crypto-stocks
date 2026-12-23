"""Base async HTTP client with timeout, retry, and circuit breaker."""

import asyncio
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

import httpx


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

    def _record_failure(self) -> None:
        self._cb.failures += 1
        self._cb.last_failure_time = time.monotonic()
        if self._cb.failures >= self._cb_threshold:
            self._cb.is_open = True

    async def get_json(
        self,
        path: str,
        params: Optional[dict] = None,
        headers: Optional[dict] = None,
    ) -> dict:
        """GET a JSON endpoint with retry and circuit breaker."""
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
            except (httpx.HTTPStatusError, httpx.RequestError) as exc:
                last_error = exc
                self._record_failure()
                if attempt < self._max_retries:
                    wait = self._backoff_base * (2 ** attempt)
                    await asyncio.sleep(wait)
                else:
                    break

        assert last_error is not None
        raise last_error
