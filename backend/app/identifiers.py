from typing import Annotated, NewType
import uuid

from pydantic import RootModel, StringConstraints


NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]


# NewType prevents cross-resource swaps without changing runtime values; opaque Google IDs remain validated at boundaries.
FileId = NewType("FileId", str)
PickerClientId = NewType("PickerClientId", str)
DriveId = NewType("DriveId", str)
GoogleUserId = NewType("GoogleUserId", str)
UserId = NewType("UserId", uuid.UUID)
AuthSessionId = NewType("AuthSessionId", uuid.UUID)
AuthSessionFamilyId = NewType("AuthSessionFamilyId", uuid.UUID)
TokenId = NewType("TokenId", uuid.UUID)
TaskId = NewType("TaskId", uuid.UUID)
IdempotencyKey = NewType("IdempotencyKey", uuid.UUID)
UploadId = NewType("UploadId", uuid.UUID)
DrivePermissionId = NewType("DrivePermissionId", str)
DriveEmailAddress = NewType("DriveEmailAddress", str)
DocsRevisionId = NewType("DocsRevisionId", str)
DocsNamedRangeId = NewType("DocsNamedRangeId", str)
DocsTabId = NewType("DocsTabId", str)
DocsSegmentId = NewType("DocsSegmentId", str)
BrandProfileId = NewType("BrandProfileId", str)
ModelId = NewType("ModelId", str)
ModelReviewInputHash = NewType("ModelReviewInputHash", str)
ModelRequestHash = NewType("ModelRequestHash", str)
ModelCallId = NewType("ModelCallId", uuid.UUID)
ModelBatchJobId = NewType("ModelBatchJobId", uuid.UUID)
VertexBatchJobName = NewType("VertexBatchJobName", str)


class _FileIdValue(RootModel[FileId], frozen=True): ...


class _DriveIdValue(RootModel[DriveId], frozen=True): ...


def root_folder_id(drive_id: DriveId) -> FileId:
    return _FileIdValue.model_validate(drive_id).root


def personal_drive_id(root_folder: FileId) -> DriveId:
    return _DriveIdValue.model_validate(root_folder).root
