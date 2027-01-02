from fastapi import HTTPException, Response
from pydantic import SecretStr
import pytest

from app.auth.router import get_drive_access
from app.auth.schemas import PickerRequired
from app.auth.service import DRIVE_SCOPES, permits_wiki_drive
from app.config import settings
from app.files.schemas import FileResponse
from app.files.service import FilesService
from app.identifiers import FileId
from app.models.user import User
from tests.support import autospec, recorded_awaits


@pytest.mark.parametrize(
    "scope",
    [
        None,
        "",
        *DRIVE_SCOPES,
        "https://www.googleapis.com/auth/drive",
        " ".join((*DRIVE_SCOPES, "https://www.googleapis.com/auth/drive")),
        " ".join((*DRIVE_SCOPES, "https://mail.google.com/")),
    ],
)
def test_reject_unrelated_broad_or_incomplete_grants(scope: str | None) -> None:
    assert not permits_wiki_drive(scope)


def test_google_expanded_identity_scopes_are_allowed() -> None:
    assert permits_wiki_drive(
        " ".join(
            (
                "openid",
                "https://www.googleapis.com/auth/userinfo.email",
                "https://www.googleapis.com/auth/userinfo.profile",
                *DRIVE_SCOPES,
            )
        )
    )


def _files(*, authorized: bool) -> FilesService:
    item = FileResponse(
        id=FileId("requested"),
        name="Test",
        mime_type="text/plain",
        parent_folder_id=None,
        drive_id=None,
        modified_time=None,
        is_app_authorized=authorized,
        can_edit=True,
    )
    return autospec(FilesService, **{"get.return_value": item})


async def test_google_edit_capability_alone_does_not_authorize_wiki() -> None:
    files = _files(authorized=False)
    response = Response()
    user = User(email="member@example.org", scoped_drive_grant=True)
    config = settings.model_copy(
        update={
            "GOOGLE_CLIENT_ID": "123-client.apps.googleusercontent.com",
            "DRIVE_PICKER_KEY": SecretStr("test-key"),
        }
    )
    access = (await get_drive_access(FileId("requested"), response, user, files, config)).root
    recorded_awaits(files.get).assert_awaited_once_with("requested")
    assert response.headers["Cache-Control"] == "private, no-store"
    assert isinstance(access, PickerRequired)
    assert access.app_id == "123"
    assert access.login_hint == user.email
    assert access.developer_key == "test-key"


async def test_missing_picker_configuration_does_not_bypass_grant() -> None:
    user = User(email="member@example.org", scoped_drive_grant=True)
    config = settings.model_copy(update={"DRIVE_PICKER_KEY": None})
    with pytest.raises(HTTPException) as error:
        await get_drive_access(
            FileId("requested"), Response(), user, _files(authorized=False), config
        )
    assert error.value.status_code == 503


async def test_authorized_item_omits_picker_configuration() -> None:
    user = User(email="member@example.org", scoped_drive_grant=True)
    access = await get_drive_access(
        FileId("requested"), Response(), user, _files(authorized=True), settings
    )
    assert access.model_dump(exclude_none=True) == {"authorized": True}
