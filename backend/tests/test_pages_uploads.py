from __future__ import annotations

import uuid

import pytest

from app.document_transform.errors import SourceTooLargeError, UnsupportedSourceError
from app.document_transform.gcs_uploads import (
    SignedPut,
    UploadLimits,
    UploadNotReadyError,
    UploadUnavailableError,
)
from app.identifiers import UploadId, UserId
from app.pages.errors import (
    PageContentInvalidError,
    PageError,
    PageUploadNotFoundError,
    PageUploadUnavailableError,
)
from app.pages.uploads import GcsPageUploads


_OWNER = UserId(uuid.uuid7())
_UPLOAD = UploadId(uuid.uuid7())
_PAGE_LIMITS = UploadLimits(content_type="text/html", max_bytes=5 * 1024 * 1024)
_SIGNED = SignedPut(
    url="https://storage.googleapis.com/bucket/pages/a?X-Goog-Credential=a%40b%2F20261227",
    headers={"Content-Type": "text/html"},
    expires_in_seconds=600,
)


async def _unexpected_sign(_name: str, _limits: UploadLimits) -> SignedPut:
    pytest.fail("Loading must not sign")


async def _unexpected_load(_name: str, _limits: UploadLimits) -> str:
    pytest.fail("Signing must not load")


async def test_signed_url_is_private_to_the_owner_and_unchanged() -> None:
    signed_names: list[str] = []

    async def sign(name: str, limits: UploadLimits) -> SignedPut:
        assert limits == _PAGE_LIMITS
        signed_names.append(name)
        return _SIGNED

    upload = await GcsPageUploads(sign=sign, load=_unexpected_load).sign(_OWNER)

    assert signed_names == [f"pages/{_OWNER}/{upload.upload_id}"]
    assert upload.model_dump(mode="json")["url"] == _SIGNED.url
    assert upload.headers == _SIGNED.headers


async def test_load_reads_only_the_owners_upload() -> None:
    async def load(name: str, limits: UploadLimits) -> str:
        assert name == f"pages/{_OWNER}/{_UPLOAD}"
        assert limits == _PAGE_LIMITS
        return "<p>page</p>"

    uploads = GcsPageUploads(sign=_unexpected_sign, load=load)
    assert await uploads.load_html(_OWNER, _UPLOAD) == "<p>page</p>"


@pytest.mark.parametrize(
    ("failure", "reported"),
    [
        (UploadNotReadyError(), PageUploadNotFoundError),
        (UploadUnavailableError(), PageUploadUnavailableError),
        (SourceTooLargeError(), PageContentInvalidError),
        (UnsupportedSourceError(), PageContentInvalidError),
    ],
)
async def test_unusable_uploads_say_what_is_wrong(
    failure: Exception, reported: type[PageError]
) -> None:
    async def load(_name: str, _limits: UploadLimits) -> str:
        raise failure

    with pytest.raises(reported):
        await GcsPageUploads(sign=_unexpected_sign, load=load).load_html(_OWNER, _UPLOAD)
