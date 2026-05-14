import asyncio
import logging
from typing import Awaitable, Callable, TypeVar

import httpx

logger = logging.getLogger(__name__)

T = TypeVar("T")


class RetryableServiceError(Exception):
    pass


class NonRetryableServiceError(Exception):
    pass


def classify_exception(exc: Exception) -> tuple[bool, str]:
    if isinstance(exc, asyncio.TimeoutError):
        return True, "TIMEOUT"
    if isinstance(exc, httpx.TimeoutException):
        return True, "TIMEOUT"
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if status == 429 or status >= 500:
            return True, f"HTTP_{status}"
        return False, f"HTTP_{status}"
    if isinstance(exc, RetryableServiceError):
        return True, "RETRYABLE_SERVICE_ERROR"
    if isinstance(exc, NonRetryableServiceError):
        return False, "NON_RETRYABLE_SERVICE_ERROR"
    return False, "UNCLASSIFIED"


def run_with_retries(
    fn: Callable[[], T],
    *,
    operation: str,
    max_retries: int = 3,
    base_delay_seconds: float = 2.0,
) -> T:
    last_exc: Exception | None = None
    for attempt in range(max_retries):
        try:
            return fn()
        except Exception as exc:
            retryable, code = classify_exception(exc)
            last_exc = exc
            if not retryable or attempt == max_retries - 1:
                break
            delay = base_delay_seconds * (2**attempt)
            logger.warning(
                "Retrying %s after %s (attempt %s/%s, delay=%ss)",
                operation,
                code,
                attempt + 1,
                max_retries,
                delay,
            )
            import time

            time.sleep(delay)
    raise last_exc or RuntimeError(f"{operation} failed")


async def run_with_retries_async(
    fn: Callable[[], Awaitable[T]],
    *,
    operation: str,
    max_retries: int = 3,
    base_delay_seconds: float = 2.0,
) -> T:
    last_exc: Exception | None = None
    for attempt in range(max_retries):
        try:
            return await fn()
        except Exception as exc:
            retryable, code = classify_exception(exc)
            last_exc = exc
            if not retryable or attempt == max_retries - 1:
                break
            delay = base_delay_seconds * (2**attempt)
            logger.warning(
                "Retrying %s after %s (attempt %s/%s, delay=%ss)",
                operation,
                code,
                attempt + 1,
                max_retries,
                delay,
            )
            await asyncio.sleep(delay)
    raise last_exc or RuntimeError(f"{operation} failed")
