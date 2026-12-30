from http import HTTPStatus


class SkillError(Exception):
    http_status: HTTPStatus = HTTPStatus.INTERNAL_SERVER_ERROR
    code: str = "skill_error"
    message: str = "The skill could not be read"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)


class SkillsNotConnectedError(SkillError):
    http_status = HTTPStatus.SERVICE_UNAVAILABLE
    code = "skills_not_connected"
    message = "The Wiki is not connected to the skills repository yet"


class SkillsUnavailableError(SkillError):
    http_status = HTTPStatus.BAD_GATEWAY
    code = "skills_unavailable"
    message = "GitHub did not answer. Try again in a minute"


class SkillNotFoundError(SkillError):
    http_status = HTTPStatus.NOT_FOUND
    code = "skill_not_found"
    message = "There is no shared skill with that name"


class SkillInvalidError(SkillError):
    http_status = HTTPStatus.BAD_REQUEST
    code = "skill_invalid"
    message = "This folder is not a skill"


class SkillExistsError(SkillError):
    http_status = HTTPStatus.CONFLICT
    code = "skill_exists"
    message = "A skill with this name is already shared. Change it on GitHub instead"


class SkillAwaitingReviewError(SkillError):
    http_status = HTTPStatus.CONFLICT
    code = "skill_awaiting_review"
    message = "A skill with this name is already waiting for review"
