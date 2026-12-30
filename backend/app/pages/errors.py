from http import HTTPStatus


class PageError(Exception):
    http_status: HTTPStatus = HTTPStatus.INTERNAL_SERVER_ERROR
    code: str = "artifact_error"
    message: str = "Artifact operation failed"

    def __init__(self) -> None:
        super().__init__(self.message)


class PageNotFoundError(PageError):
    http_status = HTTPStatus.NOT_FOUND
    code = "artifact_not_found"
    message = "You have no published artifact with that ID"


class PageUploadNotFoundError(PageError):
    http_status = HTTPStatus.NOT_FOUND
    code = "artifact_upload_not_found"
    message = "Upload the HTML file to the signed URL first, then publish it"


class PageContentInvalidError(PageError):
    http_status = HTTPStatus.BAD_REQUEST
    code = "artifact_content_invalid"
    message = "The upload must be a non-empty UTF-8 HTML file of at most 5 MiB"


class PageUploadUnavailableError(PageError):
    http_status = HTTPStatus.SERVICE_UNAVAILABLE
    code = "artifact_upload_unavailable"
    message = "Artifact uploads are unavailable right now"


class PageSharingRejectedError(PageError):
    http_status = HTTPStatus.BAD_REQUEST
    code = "artifact_sharing_rejected"
    message = (
        "Google refused to share the artifact with at least one address, so access may be partly "
        "updated. Check the addresses and that your organization allows this sharing, then set "
        "who can open the artifact again"
    )


class PageAudienceUnnamedError(PageError):
    http_status = HTTPStatus.BAD_REQUEST
    code = "artifact_audience_unnamed"
    message = "Name at least one person or group, or choose only_me to close the artifact"


class PageAudienceIncompleteError(PageError):
    http_status = HTTPStatus.BAD_GATEWAY
    code = "artifact_audience_incomplete"
    message = (
        "Google Drive stopped responding, so access may be partly updated. "
        "Set the same audience again to finish"
    )


class PageSharingUnmanagedError(PageError):
    http_status = HTTPStatus.CONFLICT
    code = "artifact_sharing_unmanaged"
    message = (
        "This artifact is in a shared drive, or you can no longer share it, so the Wiki cannot "
        "change who opens it. Review the artifact's sharing in Google Drive"
    )


class PageSharingChangedError(PageError):
    http_status = HTTPStatus.PRECONDITION_FAILED
    code = "artifact_sharing_changed"
    message = (
        "Access is no longer what you were shown, or cannot be changed here, so nothing changed. "
        "Check who can open the artifact now and try again"
    )


class PageAudienceNotAppliedError(PageError):
    http_status = HTTPStatus.CONFLICT
    code = "artifact_audience_not_applied"
    message = (
        "Google Drive would not change some existing access, so the change stopped there. "
        "Review the artifact's sharing in Google Drive"
    )
