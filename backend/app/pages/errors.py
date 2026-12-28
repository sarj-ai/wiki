class PageError(Exception):
    message: str = "Page operation failed"

    def __init__(self) -> None:
        super().__init__(self.message)


class PageNotFoundError(PageError):
    message = "You have no published page with that ID"


class PageUploadNotFoundError(PageError):
    message = "Upload the HTML file to the signed URL first, then publish it"


class PageContentInvalidError(PageError):
    message = "The upload must be a non-empty UTF-8 HTML file of at most 5 MiB"


class PageUploadUnavailableError(PageError):
    message = "Page uploads are unavailable right now"


class PageSharingRejectedError(PageError):
    message = (
        "Google refused to share the page with at least one address, so access may be partly "
        "updated. Check the addresses and that your organization allows this sharing, then set "
        "who can open the page again"
    )


class PageAudienceUnnamedError(PageError):
    message = "Name at least one person or group, or choose only_me to close the page"


class PageAudienceIncompleteError(PageError):
    message = (
        "Google Drive stopped responding, so access may be partly updated. "
        "Set the same audience again to finish"
    )


class PageSharingUnmanagedError(PageError):
    message = (
        "This page is in a shared drive, or you can no longer share it, so the Wiki cannot "
        "change who opens it. Review the page's sharing in Google Drive"
    )


class PageAudienceNotAppliedError(PageError):
    message = (
        "Google Drive would not remove some existing access, so the change stopped there. "
        "Review the page's sharing in Google Drive"
    )
