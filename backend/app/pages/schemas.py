from collections.abc import Mapping
from enum import StrEnum
from typing import Annotated, Literal, NewType

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    StringConstraints,
)

from app.config import settings
from app.identifiers import DrivePermissionId, FileId, UploadId


MAX_NAMED_PEOPLE = 20
MAX_NAMED_GROUPS = 5
MAX_GRANTS_ADDED = 20
MAX_ROLES_CHANGED = 20
MAX_GRANTS_REMOVED = 100
SignedUploadUrl = NewType("SignedUploadUrl", str)


def _require_organization_address(value: str) -> str:
    local_part, separator, domain = value.partition("@")
    if not local_part or not separator or domain != settings.ALLOWED_DOMAIN:
        msg = "Artifacts can only be shared with addresses in your organization"
        raise ValueError(msg)
    return value


def _require_distinct(values: tuple[str, ...]) -> tuple[str, ...]:
    if len(set(values)) != len(values):
        msg = "Name each person or group once"
        raise ValueError(msg)
    return values


GoogleAccountEmail = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$"
    ),
]
OrganizationEmail = Annotated[GoogleAccountEmail, AfterValidator(_require_organization_address)]
DistinctOrganizationEmails = Annotated[
    tuple[OrganizationEmail, ...], AfterValidator(_require_distinct)
]
PageTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class _PageModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class PageRole(StrEnum):
    VIEW = "view"
    COMMENT = "comment"
    EDIT = "edit"


class OnlyMeAudience(_PageModel):
    kind: Literal["only_me"]


class NamedAudience(_PageModel):
    kind: Literal["named"]
    people: DistinctOrganizationEmails = Field(default=(), max_length=MAX_NAMED_PEOPLE)
    groups: DistinctOrganizationEmails = Field(
        default=(), max_length=MAX_NAMED_GROUPS, description="Google Group addresses."
    )
    allow_comments: bool = Field(default=True, strict=True)


class OrganizationAudience(_PageModel):
    kind: Literal["organization"] = Field(
        description="Everyone signed in with an account in the user's organization. Not public."
    )
    allow_comments: bool = Field(default=True, strict=True)


type PageAudience = Annotated[
    OnlyMeAudience | NamedAudience | OrganizationAudience, Field(discriminator="kind")
]


class PageMember(_PageModel):
    email: GoogleAccountEmail
    role: PageRole


class PageAccess(_PageModel):
    people: tuple[PageMember, ...] = ()
    groups: tuple[PageMember, ...] = ()
    organization: PageRole | None = Field(
        default=None,
        description=(
            "Set when everyone signed in with an organization account can open the artifact. "
            "This is not public access."
        ),
    )
    has_other_access: bool = Field(
        default=False,
        description=(
            "Others may be able to open the artifact: access was granted directly in Google Drive, "
            "or the artifact is in a shared drive whose access the Wiki cannot read."
        ),
    )
    can_be_changed: bool = Field(
        default=True,
        description=(
            "False when the artifact is in a shared drive or someone else owns the file now. Its "
            "sharing can then be changed only in Google Drive."
        ),
    )


class DriveAccess(_PageModel):
    permission_id: DrivePermissionId
    role: PageRole
    comes_from_folder: bool = Field(
        default=False,
        description=(
            "The artifact's Google Drive folder gives at least part of this access, so it can only "
            "be changed in Google Drive."
        ),
    )
    is_searchable: bool = Field(
        default=False, description="They can find the artifact by searching, without its link."
    )
    expires_at: str | None = None


class InviteeKind(StrEnum):
    PERSON = "person"
    GROUP = "group"


class PersonOrGroupAccess(DriveAccess):
    kind: InviteeKind
    name: str | None
    email: GoogleAccountEmail | None
    is_outside_organization: bool | None = Field(
        description="Null when Google gives no address to tell by, as for an audience admins made."
    )
    can_change_role: bool = Field(
        description="False for an address outside the organization and for access from a folder."
    )


class OrganizationAccess(DriveAccess):
    can_change_role: bool


class OutsideAudience(StrEnum):
    ANYONE_WITH_LINK = "anyone_with_link"
    DOMAIN = "domain"


class OutsideAccess(DriveAccess):
    audience: OutsideAudience
    domain: str | None = Field(description="Set when everyone in another domain has access.")


class PageDetails(_PageModel):
    page_id: FileId
    title: str
    modified_time: str | None
    access: PageAccess


class PageOwner(_PageModel):
    email: GoogleAccountEmail
    name: str | None


class PageSharing(_PageModel):
    can_be_changed: bool = Field(
        default=True, description="False when only Google Drive can change the artifact's sharing."
    )
    owner: PageOwner | None = None
    people_and_groups: tuple[PersonOrGroupAccess, ...] = ()
    organization: OrganizationAccess | None = Field(
        default=None, description="Everyone signed in with an account in the organization."
    )
    opened_outside: tuple[OutsideAccess, ...] = Field(
        default=(),
        description=(
            "Public links and other domains, set in Google Drive. The Wiki can remove this access "
            "but never adds it."
        ),
    )


class NewGrant(_PageModel):
    email: OrganizationEmail = Field(description="A person or a Google Group.")
    role: PageRole


class RoleChange(_PageModel):
    permission_id: DrivePermissionId
    shown_role: PageRole = Field(description="The role the change was based on.")
    role: PageRole


def _require_distinct_addresses(grants: tuple[NewGrant, ...]) -> tuple[NewGrant, ...]:
    _require_distinct(tuple(grant.email for grant in grants))
    return grants


DistinctNewGrants = Annotated[tuple[NewGrant, ...], AfterValidator(_require_distinct_addresses)]


class SharingChanges(_PageModel):
    add: DistinctNewGrants = Field(default=(), max_length=MAX_GRANTS_ADDED)
    open_to_organization: PageRole | None = None
    change_roles: tuple[RoleChange, ...] = Field(default=(), max_length=MAX_ROLES_CHANGED)
    remove: tuple[DrivePermissionId, ...] = Field(default=(), max_length=MAX_GRANTS_REMOVED)


class VisiblePage(_PageModel):
    page_id: FileId
    title: str
    modified_time: str | None
    owner: PageOwner
    is_mine: bool
    access: PageAccess | None = Field(
        description="Who can open the artifact. Only its publisher is told; null for everyone else."
    )


class VisiblePages(_PageModel):
    pages: tuple[VisiblePage, ...]
    leaves_out_older_pages: bool = Field(
        description="The Wiki has more artifacts than it checks, so the oldest ones are not listed."
    )


class PageUpload(_PageModel):
    upload_id: UploadId
    url: SignedUploadUrl = Field(description="Send the file here with an HTTP PUT request.")
    headers: Mapping[str, str] = Field(description="Send exactly these headers with the file.")
    expires_in_seconds: PositiveInt
