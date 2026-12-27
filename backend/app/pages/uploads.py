from collections.abc import Awaitable, Callable
from typing import Protocol, override

from app.document_transform.errors import SourceTooLargeError, UnsupportedSourceError
from app.document_transform.gcs_uploads import (
    SignedPut,
    UploadLimits,
    UploadNotReadyError,
    UploadUnavailableError,
    new_upload_id,
)
from app.drive.schemas import MIME_HTML
from app.files.service import MAX_HTML_BYTES
from app.identifiers import UploadId, UserId
from app.pages.errors import (
    PageContentInvalidError,
    PageUploadNotFoundError,
    PageUploadUnavailableError,
)
from app.pages.schemas import PageUpload, SignedUploadUrl


_LIMITS = UploadLimits(content_type=MIME_HTML, max_bytes=MAX_HTML_BYTES)


class PageUploads(Protocol):
    async def sign(self, owner: UserId) -> PageUpload: ...

    async def load_html(self, owner: UserId, upload_id: UploadId) -> str: ...


type _SignUpload = Callable[[str, UploadLimits], Awaitable[SignedPut]]
type _LoadUpload = Callable[[str, UploadLimits], Awaitable[str]]


class GcsPageUploads(PageUploads):
    def __init__(self, *, sign: _SignUpload, load: _LoadUpload) -> None:
        self._sign = sign
        self._load = load

    @override
    async def sign(self, owner: UserId) -> PageUpload:
        upload_id = new_upload_id()
        try:
            signed = await self._sign(_blob_name(owner, upload_id), _LIMITS)
        except UploadUnavailableError:
            raise PageUploadUnavailableError from None
        return PageUpload(
            upload_id=upload_id,
            url=SignedUploadUrl(signed.url),
            headers=signed.headers,
            expires_in_seconds=signed.expires_in_seconds,
        )

    @override
    async def load_html(self, owner: UserId, upload_id: UploadId) -> str:
        try:
            return await self._load(_blob_name(owner, upload_id), _LIMITS)
        except UploadNotReadyError:
            raise PageUploadNotFoundError from None
        except UploadUnavailableError:
            raise PageUploadUnavailableError from None
        except SourceTooLargeError, UnsupportedSourceError:
            raise PageContentInvalidError from None


def _blob_name(owner: UserId, upload_id: UploadId) -> str:
    return f"pages/{owner}/{upload_id}"
