from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from math import isfinite
from typing import TYPE_CHECKING, Any, Literal, Protocol, override, runtime_checkable

from googleapiclient.errors import HttpError
import httplib2
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt
from tenacity import (
    RetryCallState,
    retry,
    retry_if_exception,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)
from tenacity.wait import wait_base

from app.performance import increment, provider_retry_remaining_seconds, timed


if TYPE_CHECKING:
    from googleapiclient.http import BatchHttpRequest, HttpRequest, MediaIoBaseDownload
    from pydantic import JsonValue

_RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})

_MAX_RETRY_AFTER_SECONDS = 30.0

_MIN_ATTEMPT_BUDGET = timedelta(seconds=1)


class ProviderDeadlineError(TimeoutError):
    pass


class ThrottledBatchError(Exception):
    def __init__(self, provider_error: HttpError) -> None:
        super().__init__("Google throttled part of a batch")
        self.provider_error = provider_error


@dataclass(frozen=True, slots=True)
class ContinuingDownload:
    total_size: int | None
    kind: Literal["continuing"] = field(default="continuing", init=False)


@dataclass(frozen=True, slots=True)
class CompletedDownload:
    total_size: int | None
    kind: Literal["completed"] = field(default="completed", init=False)


type DownloadChunk = ContinuingDownload | CompletedDownload


class _DownloadReply(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    done: StrictBool
    total_size: StrictInt | None = Field(ge=0)


@runtime_checkable
class _ProviderResponseFailure(Protocol):
    @property
    def resp(self) -> httplib2.Response: ...


def is_retryable_provider_status(status: int | None) -> bool:
    return status in _RETRYABLE_STATUSES


def provider_response_status(exc: BaseException) -> JsonValue:
    if not isinstance(exc, _ProviderResponseFailure):
        return None
    try:
        return exc.resp.status
    except AttributeError:
        return None


def provider_http_status(exc: HttpError) -> int | None:
    status = provider_response_status(exc)
    return status if isinstance(status, int) else None


def is_transient_provider_transport_error(exc: BaseException) -> bool:
    return not isinstance(exc, ProviderDeadlineError) and isinstance(
        exc,
        (TimeoutError, ConnectionError, httplib2.ServerNotFoundError),
    )


def _is_retryable_drive_error(exc: BaseException) -> bool:
    if isinstance(exc, HttpError):
        return is_retryable_provider_status(provider_http_status(exc))
    return is_transient_provider_transport_error(exc)


def _is_rate_limit_error(exc: BaseException) -> bool:
    return isinstance(exc, HttpError) and provider_http_status(exc) == 429


def retry_after_seconds(exc: BaseException | None) -> float | None:
    if isinstance(exc, ThrottledBatchError):
        exc = exc.provider_error
    if not isinstance(exc, HttpError):
        return None
    try:
        header_get = exc.resp.get
    except AttributeError:
        return None
    raw: object = header_get("retry-after") if callable(header_get) else None
    if not isinstance(raw, str):
        return None
    try:
        seconds = float(raw)
    except ValueError:
        return None
    if not isfinite(seconds):
        return None
    return min(max(seconds, 0.0), _MAX_RETRY_AFTER_SECONDS)


class _WaitRetryAfter(wait_base):
    def __init__(self, fallback: wait_base) -> None:
        self._fallback = fallback

    @override
    def __call__(self, retry_state: RetryCallState) -> float:
        exc = retry_state.outcome.exception() if retry_state.outcome else None
        suggested = retry_after_seconds(exc)
        delay = suggested if suggested is not None else self._fallback(retry_state)
        remaining = provider_retry_remaining_seconds()
        if remaining is None:
            return delay
        return min(delay, max(remaining - _MIN_ATTEMPT_BUDGET.total_seconds(), 0.0))


_wait_policy = _WaitRetryAfter(wait_exponential_jitter(initial=1, max=10))

drive_retry = retry(
    stop=stop_after_attempt(3),
    wait=_wait_policy,
    retry=retry_if_exception(_is_retryable_drive_error),
    reraise=True,
)

drive_throttled_batch_retry = retry(
    stop=stop_after_attempt(3),
    wait=_wait_policy,
    retry=retry_if_exception_type(ThrottledBatchError),
    reraise=True,
)

drive_mutation_retry = retry(
    stop=stop_after_attempt(3),
    wait=_wait_policy,
    retry=retry_if_exception(_is_rate_limit_error),
    reraise=True,
)


@drive_retry
def execute_with_retry(req: HttpRequest) -> Any:
    _ensure_attempt_budget()
    increment("google_request_count")
    with timed("google"):
        return req.execute()


@drive_mutation_retry
def execute_mutation(req: HttpRequest) -> Any:
    _ensure_attempt_budget()
    increment("google_request_count")
    with timed("google"):
        return req.execute()


@drive_retry
def execute_batch_with_retry(batch: BatchHttpRequest) -> None:
    _ensure_attempt_budget()
    increment("google_request_count")
    with timed("google"):
        batch.execute()


@drive_retry
def execute_download_chunk_with_retry(download: MediaIoBaseDownload) -> DownloadChunk:
    _ensure_attempt_budget()
    increment("google_request_count")
    with timed("google"):
        status, done = download.next_chunk(num_retries=0)
    try:
        total_size = status.total_size if status is not None else None
    except AttributeError as exc:
        msg = "Provider download progress is missing its total size"
        raise ValueError(msg) from exc
    reply = _DownloadReply.model_validate({"done": done, "total_size": total_size})
    return (
        CompletedDownload(reply.total_size) if reply.done else ContinuingDownload(reply.total_size)
    )


def _ensure_attempt_budget() -> None:
    remaining = provider_retry_remaining_seconds()
    if remaining is not None and remaining < _MIN_ATTEMPT_BUDGET.total_seconds():
        raise ProviderDeadlineError
