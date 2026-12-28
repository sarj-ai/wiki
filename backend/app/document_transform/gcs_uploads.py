from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from functools import cache
from importlib import import_module
import secrets
from threading import Lock
from typing import Protocol
import uuid

from google.api_core.exceptions import GoogleAPICallError, NotFound
import google.auth
from google.auth.credentials import TokenState
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from pydantic import PositiveInt

from app.config import settings
from app.document_transform.errors import SourceTooLargeError, UnsupportedSourceError
from app.document_transform.limits import MAX_MARKDOWN_BYTES
from app.document_transform.schemas import MarkdownSource, MarkdownUpload
from app.identifiers import UploadId


_SIGNED_URL_LIFETIME = timedelta(minutes=10)
_CONTENT_TYPE = "text/markdown"
_SIGNING_CREDENTIALS_LOCK = Lock()


class _StorageBlob(Protocol):
    size: int | None
    generation: int | str | None

    def generate_signed_url(self, **kwargs: object) -> str: ...

    def reload(self) -> None: ...

    def download_as_bytes(self, **kwargs: object) -> bytes: ...


class _SigningCredentials(Protocol):
    token: str | None

    @property
    def token_state(self) -> TokenState: ...

    def refresh(self, request: Request) -> None: ...


class _StorageBucket(Protocol):
    def blob(self, _blob_name: str, /) -> _StorageBlob: ...


class _StorageClient(Protocol):
    def bucket(self, _bucket_name: str, /) -> _StorageBucket: ...


@dataclass(frozen=True, slots=True)
class UploadLimits:
    content_type: str
    max_bytes: PositiveInt


@dataclass(frozen=True, slots=True)
class SignedPut:
    url: str
    headers: Mapping[str, str]
    expires_in_seconds: PositiveInt


@dataclass(frozen=True, slots=True)
class _SigningConfiguration:
    bucket: str
    signer: str


_MARKDOWN_LIMITS = UploadLimits(content_type=_CONTENT_TYPE, max_bytes=MAX_MARKDOWN_BYTES)


class UploadUnavailableError(Exception):
    pass


class UploadNotReadyError(Exception):
    pass


def _blob_name(owner: uuid.UUID, upload_id: UploadId) -> str:
    return f"markdown/{owner}/{upload_id}"


def _client() -> _StorageClient:
    factory: Callable[[], _StorageClient] = import_module("google.cloud.storage").Client
    return factory()


@cache
def _signing_credentials() -> _SigningCredentials:
    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    return credentials


async def sign_markdown_upload(owner: uuid.UUID) -> MarkdownUpload:
    configuration = _signing_configuration()
    return await asyncio.to_thread(
        _sign, configuration.bucket, configuration.signer, owner, new_upload_id()
    )


async def sign_upload(blob_name: str, limits: UploadLimits) -> SignedPut:
    configuration = _signing_configuration()
    return await asyncio.to_thread(
        _sign_put, configuration.bucket, configuration.signer, blob_name, limits
    )


def _signing_configuration() -> _SigningConfiguration:
    bucket = settings.DOCUMENT.TRANSFORM_UPLOAD_BUCKET
    signer = settings.DOCUMENT.TRANSFORM_UPLOAD_SIGNER
    if not bucket or not signer:
        raise UploadUnavailableError
    return _SigningConfiguration(bucket=bucket, signer=signer)


def new_upload_id() -> UploadId:
    return _upload_uuid(secrets.token_hex(16))


def _upload_uuid(entropy_hex: str) -> UploadId:
    return UploadId(uuid.UUID(hex=entropy_hex, version=4))


def _sign(bucket: str, signer: str, owner: uuid.UUID, upload_id: UploadId) -> MarkdownUpload:
    signed = _sign_put(bucket, signer, _blob_name(owner, upload_id), _MARKDOWN_LIMITS)
    return MarkdownUpload(
        upload_id=upload_id,
        url=signed.url,
        headers=dict(signed.headers),
        expires_in_seconds=signed.expires_in_seconds,
    )


def _sign_put(bucket: str, signer: str, blob_name: str, limits: UploadLimits) -> SignedPut:
    try:
        token = _signing_token()
    except GoogleAuthError as exc:
        raise UploadUnavailableError from exc
    headers = {
        "Content-Type": limits.content_type,
        "x-goog-content-length-range": f"1,{limits.max_bytes}",
        "x-goog-if-generation-match": "0",
    }
    try:
        url = (
            _client()
            .bucket(bucket)
            .blob(blob_name)
            .generate_signed_url(
                version="v4",
                expiration=_SIGNED_URL_LIFETIME,
                method="PUT",
                content_type=limits.content_type,
                headers={key: value for key, value in headers.items() if key != "Content-Type"},
                service_account_email=signer,
                access_token=token,
            )
        )
    except (GoogleAPICallError, GoogleAuthError) as exc:
        raise UploadUnavailableError from exc
    return SignedPut(
        url=url,
        headers=headers,
        expires_in_seconds=int(_SIGNED_URL_LIFETIME.total_seconds()),
    )


def _signing_token() -> str:
    # ADC discovery and metadata-server refresh are shared across uploads.
    # Serialize refresh because google-auth mutates the credentials in place.
    with _SIGNING_CREDENTIALS_LOCK:
        credentials = _signing_credentials()
        if credentials.token_state is not TokenState.FRESH:
            credentials.refresh(Request())
        if not credentials.token:
            raise UploadUnavailableError
        return credentials.token


async def load_upload(blob_name: str, limits: UploadLimits) -> str:
    bucket = settings.DOCUMENT.TRANSFORM_UPLOAD_BUCKET
    if not bucket:
        raise UploadUnavailableError
    return await asyncio.to_thread(_load_text, bucket, blob_name, limits)


async def load_markdown_upload(owner: uuid.UUID, source: MarkdownSource) -> MarkdownSource:
    bucket = settings.DOCUMENT.TRANSFORM_UPLOAD_BUCKET
    if not bucket:
        raise UploadUnavailableError
    return await asyncio.to_thread(_load, bucket, owner, source)


def _load(bucket: str, owner: uuid.UUID, source: MarkdownSource) -> MarkdownSource:
    if source.kind != "uploaded_markdown" or source.upload_id is None:
        msg = "An uploaded Markdown reference is required"
        raise ValueError(msg)
    return MarkdownSource(
        kind="markdown",
        content=_load_text(bucket, _blob_name(owner, source.upload_id), _MARKDOWN_LIMITS),
        name=source.name,
        destination_folder_id=source.destination_folder_id,
    )


def _load_text(bucket: str, blob_name: str, limits: UploadLimits) -> str:
    try:
        blob = _client().bucket(bucket).blob(blob_name)
        blob.reload()
    except NotFound as exc:
        raise UploadNotReadyError from exc
    except (GoogleAPICallError, GoogleAuthError) as exc:
        raise UploadUnavailableError from exc
    if not blob.size:
        raise UnsupportedSourceError
    if blob.size > limits.max_bytes:
        raise SourceTooLargeError
    if blob.generation is None:
        raise UploadUnavailableError
    try:
        data = blob.download_as_bytes(if_generation_match=int(blob.generation), raw_download=True)
    except (GoogleAPICallError, GoogleAuthError) as exc:
        raise UploadUnavailableError from exc
    if len(data) > limits.max_bytes:
        raise SourceTooLargeError
    try:
        return data.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError as exc:
        raise UnsupportedSourceError from exc
