from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal, Self
import uuid

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    RootModel,
    StrictBool,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from app.aliases.schemas import DocumentAliasValue
from app.document_transform.authored_labels import AuthoredLabelRole
from app.document_transform.brand_manifest import (
    CURRENT_BRAND_MANIFEST,
    CURRENT_BRAND_PROFILE_ID,
)
from app.document_transform.custom_furniture import CustomFurnitureBinding, CustomHeaderTitleTarget
from app.document_transform.header_provenance import (
    HeaderIdentityEvidence,
    HeaderIdentityFinalization,
)
from app.document_transform.ir import MAX_DOC_TABS, MAX_DOCUMENT_BLOCKS
from app.document_transform.limits import MAX_MARKDOWN_BYTES
from app.document_transform.native_chips.flow import NativeChipCheckpoint
from app.document_transform.native_date_flow import NativeDateCheckpoint
from app.document_transform.native_fonts.proof import NativeFontBlockId, NativeFontProof
from app.document_transform.native_footer_flow import NativeFooterCheckpoint
from app.document_transform.native_footnotes import FootnotePlan
from app.document_transform.native_heading_ornaments import HeadingOrnamentPlan
from app.document_transform.native_literal_lists import LiteralListPlan
from app.document_transform.native_pagination import MAX_PAGINATION_RULES, NativePaginationRule
from app.document_transform.native_paragraph_layout import NativeParagraphLayout
from app.document_transform.native_table_font import TableFontPlan
from app.document_transform.readability_types import ReadabilityCheckpoint
from app.document_transform.tab_names import TabNamingPlan
from app.document_transform.tab_structure_execution import StructureCheckpoint
from app.identifiers import (
    BrandProfileId,
    DocsRevisionId,
    FileId,
    IdempotencyKey,
    ModelId,
    ModelReviewInputHash,
    UploadId,
)


SourceKind = Literal["drive_file", "drive_file_id", "markdown", "uploaded_markdown"]
ArtifactKind = Literal["document", "presentation"]
AccessScope = Literal["inherited", "owner_only"]
TabNamingDeclinedReason = Literal["unsupported_metadata"]
_MAX_IN_PLACE_FILE_ID_LENGTH = 128


class TransformMode(StrEnum):
    FORMAT = "format"
    UNSLOP = "unslop"
    BOTH = "both"


class TransformPhase(StrEnum):
    FORMAT = "format"
    UNSLOP = "unslop"


class FindingSeverity(StrEnum):
    INFORMATIONAL = "informational"
    REVIEW = "review"


class OutputStrategy(StrEnum):
    COPY = "copy"
    IN_PLACE = "in_place"


MarkdownContent = Annotated[
    str,
    StringConstraints(min_length=1, max_length=MAX_MARKDOWN_BYTES),
]
OutputName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class StrictTransformModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DocumentTransformCapabilities(StrictTransformModel):
    copy_supported: Literal[True] = Field(default=True, alias="copy")
    in_place: bool
    presentation_copy: Literal[True] = True
    presentation_in_place: Literal[False] = False


class DriveFileSource(StrictTransformModel):
    kind: Literal["drive_file", "drive_file_id"]
    file_id: FileId = Field(description="ID of the Drive file to transform.")
    expected_modified_time: str = Field(
        description="Drive modifiedTime read before submission; rejects stale requests."
    )


class MarkdownSource(StrictTransformModel):
    kind: Literal["markdown", "uploaded_markdown"]
    content: str = Field(
        default="",
        exclude_if=lambda value: not value,
        max_length=MAX_MARKDOWN_BYTES,
        description="Inline UTF-8 Markdown, up to 512 KiB; omitted for uploads.",
    )
    upload_id: UploadId | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="ID returned by POST /document-transforms/uploads.",
    )
    name: OutputName = Field(description="Title of the new Google Doc.")
    destination_folder_id: FileId = Field(
        description="Writable Google Drive folder in which to create the document."
    )

    @field_validator("content")
    @classmethod
    def bound_utf8_content(cls, value: str) -> str:
        try:
            size = len(value.encode("utf-8", errors="strict"))
        except UnicodeEncodeError as exc:
            code = "markdown_utf8"
            msg = "Markdown must be valid UTF-8 text"
            raise PydanticCustomError(code, msg) from exc
        if size > MAX_MARKDOWN_BYTES:
            code = "markdown_bytes"
            msg = "Markdown must not exceed {limit} UTF-8 bytes"
            raise PydanticCustomError(code, msg, {"limit": MAX_MARKDOWN_BYTES})
        return value

    @model_validator(mode="after")
    def validate_markdown_source(self) -> Self:
        if self.kind == "markdown" and self.content and self.upload_id is None:
            return self
        if self.kind == "uploaded_markdown" and not self.content and self.upload_id is not None:
            return self
        code = "markdown_source"
        msg = "Inline Markdown needs content; uploaded Markdown needs upload_id only"
        raise PydanticCustomError(code, msg)


class MarkdownUpload(StrictTransformModel):
    upload_id: UploadId
    url: str
    method: Literal["PUT"] = "PUT"
    headers: dict[str, str]
    expires_in_seconds: int


TransformSource = Annotated[DriveFileSource | MarkdownSource, Field(discriminator="kind")]


class DocumentTransformRequest(StrictTransformModel):
    source: TransformSource = Field(
        description="Inline Markdown, a signed GCS upload reference, or a Drive file."
    )
    mode: TransformMode = Field(
        description="format applies document styling without changing wording; unslop aggressively shortens prose with fact-preservation review; both runs Unslop and then Format."
    )
    output_name: OutputName | None = Field(
        default=None, description="Optional name for a Drive file copy; Markdown uses source.name."
    )
    output_strategy: OutputStrategy = Field(
        default=OutputStrategy.COPY,
        description="copy creates a sibling; in_place is available only for eligible native Google Docs.",
    )
    copy_destination_folder_id: FileId | None = Field(
        default=None, description="Optional destination for a Drive file copy."
    )

    @model_validator(mode="after")
    def validate_output_strategy(self) -> Self:
        if (
            isinstance(self.source, DriveFileSource)
            and self.source.kind == "drive_file_id"
            and self.output_strategy is OutputStrategy.COPY
            and self.copy_destination_folder_id is None
        ):
            msg = "Document-ID copies require an explicitly resolved destination"
            raise ValueError(msg)
        if self.copy_destination_folder_id is not None and (
            self.output_strategy is not OutputStrategy.COPY
            or not isinstance(self.source, DriveFileSource)
        ):
            code = "copy_destination_source"
            msg = "copy_destination_folder_id is allowed only for Drive file copies"
            raise PydanticCustomError(code, msg)
        if self.output_strategy is OutputStrategy.COPY:
            return self
        if not isinstance(self.source, DriveFileSource):
            code = "in_place_source"
            msg = "In-place transformation requires a native Google Doc source"
            raise PydanticCustomError(code, msg)
        if not 1 <= len(self.source.file_id) <= _MAX_IN_PLACE_FILE_ID_LENGTH:
            code = "in_place_file_id"
            msg = "In-place Google Drive file_id must be between 1 and 128 characters"
            raise PydanticCustomError(code, msg)
        if self.output_name is not None:
            code = "in_place_output_name"
            msg = "output_name is not allowed for in-place transformation"
            raise PydanticCustomError(code, msg)
        return self


GoogleDocumentId = Annotated[
    FileId, StringConstraints(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
]


class DocumentIdPolishRequest(StrictTransformModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    file_id: GoogleDocumentId = Field(description="Native Google document ID, without a URL.")
    mode: TransformMode = Field(
        default=TransformMode.BOTH, description="both runs Unslop then Format."
    )
    output_strategy: OutputStrategy = Field(
        default=OutputStrategy.COPY,
        description="Create a copy by default. In-place editing must be explicitly requested and eligible.",
    )
    output_name: OutputName | None = Field(
        default=None, description="Optional title for the new copy; not allowed for in-place edits."
    )
    copy_destination_folder_id: GoogleDocumentId | None = Field(
        default=None,
        description="Writable folder in the Wiki workspace; defaults to My Drive for copies.",
    )
    idempotency_key: IdempotencyKey = Field(
        default_factory=lambda: IdempotencyKey(uuid.uuid7()),
        description="UUID for retry recovery. Generate it before submitting, or retain the returned generated key.",
    )

    @model_validator(mode="after")
    def validate_in_place_options(self) -> Self:
        if self.output_strategy is OutputStrategy.IN_PLACE and (
            self.output_name is not None or self.copy_destination_folder_id is not None
        ):
            msg = "In-place polishing cannot rename or choose a copy destination"
            raise ValueError(msg)
        return self


class TextPatch(StrictTransformModel):
    block_id: str
    expected_sha256: str
    replacement: Annotated[str, StringConstraints(max_length=524_288)]
    rationale: Annotated[str, StringConstraints(strip_whitespace=True, max_length=240)] = ""

    @field_validator("replacement")
    @classmethod
    def reject_nul(cls, value: str) -> str:
        if "\x00" in value:
            msg = "replacement cannot contain NUL"
            raise ValueError(msg)
        return value


class PatchEnvelope(StrictTransformModel):
    patches: list[TextPatch] = Field(max_length=100)


class TextPatchReview(StrictTransformModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    block_id: str
    expected_sha256: str
    replacement_sha256: str
    equivalent: StrictBool
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=20, max_length=400)]


class PatchReviewEnvelope(StrictTransformModel):
    reviews: list[TextPatchReview] = Field(max_length=100)


class TransformFinding(StrictTransformModel):
    code: str
    block_id: str | None = None
    detail: str
    severity: FindingSeverity = Field(
        default=FindingSeverity.REVIEW,
        exclude_if=lambda value: value is FindingSeverity.REVIEW,
    )


class ValidationSummary(StrictTransformModel):
    source_unchanged: bool
    protected_content_preserved: bool
    structure_preserved: bool
    unsafe_patch_count: int = Field(ge=0)


class DocumentOutput(StrictTransformModel):
    file_id: FileId
    name: str
    parent_folder_id: FileId
    web_url: str | None = None
    media_type: str = "application/vnd.google-apps.document"

    @property
    def id(self) -> FileId:
        return self.file_id


class DocumentTransformResult(StrictTransformModel):
    promoted_heading_count: int = Field(default=0, ge=0, le=MAX_DOCUMENT_BLOCKS)
    header_identity: HeaderIdentityEvidence | None = None
    operation_id: uuid.UUID
    source_sha256: str
    output: DocumentOutput
    mode: TransformMode
    applied_patch_count: int = Field(ge=0)
    findings: list[TransformFinding]
    validation: ValidationSummary
    model_ids: list[ModelId]
    tool_versions: dict[str, str]
    pipeline_version: str
    needs_review: bool
    brand_profile_id: BrandProfileId = CURRENT_BRAND_PROFILE_ID
    brand_profile_sha256: str = CURRENT_BRAND_MANIFEST.sha256
    deterministic_patch_count: int = Field(default=0, ge=0)
    model_patch_count: int = Field(default=0, ge=0)
    llm_invoked: bool = False
    output_strategy: OutputStrategy = OutputStrategy.COPY
    changed: bool = True
    source_revision_id: DocsRevisionId | None = None
    output_revision_id: DocsRevisionId | None = None
    artifact_kind: ArtifactKind = "document"
    access_scope: AccessScope = "inherited"
    short_link_alias: DocumentAliasValue | None = None
    short_link_status: Literal["ready", "unavailable"] | None = None

    @property
    def file(self) -> DocumentOutput:
        return self.output


class CurrentDocumentPolish(StrictTransformModel):
    result: DocumentTransformResult | None


class TabNamingCheckpoint(StrictTransformModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")
    plan: TabNamingPlan
    revision_id: DocsRevisionId
    marker_name: str
    marker_range: dict[str, JsonValue]
    invariant_sha256: str
    invariant_version: Literal["stable-images-v2"] | None = None


class UnplannedTabNaming(StrictTransformModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")
    kind: Literal["unplanned"] = "unplanned"


class PlannedTabNaming(StrictTransformModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")
    kind: Literal["planned"] = "planned"
    checkpoint: TabNamingCheckpoint


class AppliedTabNaming(StrictTransformModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")
    kind: Literal["applied"] = "applied"
    checkpoint: TabNamingCheckpoint
    revision_id: DocsRevisionId = Field(min_length=1)


class UnchangedTabNaming(StrictTransformModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")
    kind: Literal["unchanged"] = "unchanged"
    revision_id: DocsRevisionId = Field(min_length=1)


class DeclinedTabNaming(StrictTransformModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")
    kind: Literal["declined"] = "declined"
    reason: TabNamingDeclinedReason = "unsupported_metadata"


TabNamingState = Annotated[
    UnplannedTabNaming
    | PlannedTabNaming
    | AppliedTabNaming
    | UnchangedTabNaming
    | DeclinedTabNaming,
    Field(discriminator="kind"),
]


TerminalTabNaming = Annotated[
    UnplannedTabNaming | AppliedTabNaming | UnchangedTabNaming | DeclinedTabNaming,
    Field(discriminator="kind"),
]


class TabNamingStateModel(StrictTransformModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")

    @model_validator(mode="before")
    @classmethod
    def decode_legacy_tab_naming(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value
        payload = dict(value)
        naming = payload.get("tab_naming")
        reason = payload.pop("tab_naming_declined_reason", None)
        if reason is not None:
            if naming is not None or reason != "unsupported_metadata":
                message = "Invalid legacy tab naming decision"
                raise ValueError(message)
            payload["tab_naming"] = {"kind": "declined", "reason": reason}
        elif naming is None:
            payload["tab_naming"] = {"kind": "unplanned"}
        elif isinstance(naming, dict) and "kind" not in naming:
            if payload.get("stage") in {"complete", "verified"}:
                revision = payload.get("current_revision_id", payload.get("output_revision_id"))
                payload["tab_naming"] = {
                    "kind": "applied",
                    "checkpoint": naming,
                    "revision_id": revision,
                }
            else:
                payload["tab_naming"] = {"kind": "planned", "checkpoint": naming}
        return payload


class InPlaceCheckpointStage(StrEnum):
    HEADERS = "headers"
    CONTENT = "content"
    METADATA = "metadata"
    COMPLETE = "complete"


WRITTEN_IN_PLACE_STAGES = frozenset(
    {InPlaceCheckpointStage.METADATA, InPlaceCheckpointStage.COMPLETE}
)


class InPlacePlan(TabNamingStateModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")

    readability: ReadabilityCheckpoint | None = None
    readability_result: DocumentTransformResult | None = None
    native_chips: NativeChipCheckpoint | None = None
    native_chip_result: DocumentTransformResult | None = None
    literal_lists: LiteralListPlan | None = None
    literal_list_result: DocumentTransformResult | None = None
    footnotes: FootnotePlan | None = None
    footnote_result: DocumentTransformResult | None = None
    heading_ornaments: HeadingOrnamentPlan | None = None
    heading_ornament_result: DocumentTransformResult | None = None
    visual_authority_block_ids: tuple[
        Annotated[NativeFontBlockId, StringConstraints(pattern=r"^b[0-9]+$", max_length=12)], ...
    ] = Field(default=(), max_length=MAX_DOCUMENT_BLOCKS)
    preserved_font_block_ids: tuple[
        Annotated[NativeFontBlockId, StringConstraints(pattern=r"^b[0-9]+$", max_length=12)], ...
    ] = Field(default=(), max_length=MAX_DOCUMENT_BLOCKS)
    paragraph_layout: tuple[NativeParagraphLayout, ...] = Field(
        default=(), max_length=MAX_DOCUMENT_BLOCKS
    )
    table_font_plan: TableFontPlan | None = None
    native_font_proof: tuple[NativeFontProof, ...] | None = Field(
        default=None, max_length=MAX_DOCUMENT_BLOCKS
    )
    custom_furniture: tuple[CustomFurnitureBinding, ...] = Field(
        default=(), max_length=MAX_DOC_TABS
    )
    custom_header_titles: tuple[CustomHeaderTitleTarget, ...] = Field(
        default=(), max_length=MAX_DOC_TABS * 3
    )
    custom_header_title_targets: tuple[CustomHeaderTitleTarget, ...] = Field(
        default=(), max_length=MAX_DOC_TABS * 3
    )
    custom_header_titles_required: bool = False
    pagination: tuple[NativePaginationRule, ...] = Field(
        default=(), max_length=MAX_PAGINATION_RULES
    )
    header_identity: HeaderIdentityEvidence | None = None
    version: Literal[2] = 2
    kind: Literal["in_place"] = "in_place"
    document_id: FileId
    source_title: str
    source_sha256: str
    source_modified_time: str
    brand_profile_id: BrandProfileId
    brand_profile_sha256: str
    pipeline_version: str
    request_builder_version: str
    unslop_catalog_sha256: str
    original_semantic_sha256: str
    expected_semantic_sha256: str
    structural_sha256: str
    protected_structure_sha256: str
    body_sha256: str
    header_safe_sha256: str
    source_revision_id: DocsRevisionId
    current_revision_id: DocsRevisionId
    replacements: dict[str, str]
    findings: list[TransformFinding]
    applied_patch_count: int = Field(ge=0)
    deterministic_patch_count: int = Field(ge=0)
    model_patch_count: int = Field(ge=0)
    llm_invoked: bool
    model_ids: list[ModelId]
    headers: dict[str, str] = Field(default_factory=dict)
    preserved_headers: dict[str, str] = Field(default_factory=dict)
    changed: bool

    @model_validator(mode="after")
    def validate_tab_naming_state(self) -> Self:
        titles = {(item.tab_id, item.header_id) for item in self.custom_header_titles}
        targets = {(item.tab_id, item.header_id) for item in self.custom_header_title_targets}
        furniture_headers = {
            (binding.tab_id, header_id)
            for binding in self.custom_furniture
            for header_id in binding.header_ids
        }
        if len(titles) != len(self.custom_header_titles) or len(targets) != len(
            self.custom_header_title_targets
        ):
            msg = "custom header title bindings must be unique"
            raise ValueError(msg)
        if not targets <= titles:
            msg = "custom header title targets must belong to the verified title set"
            raise ValueError(msg)
        if not titles <= furniture_headers:
            msg = "custom header title proofs must belong to preserved custom headers"
            raise ValueError(msg)
        if self.custom_header_titles_required and titles != furniture_headers:
            msg = "every preserved custom header must have a verified native title"
            raise ValueError(msg)
        if not self.custom_header_titles_required and targets:
            msg = "unbranded transforms cannot create custom header titles"
            raise ValueError(msg)
        return self


class InPlaceMutation(InPlacePlan):
    tab_naming: UnplannedTabNaming = Field(default_factory=UnplannedTabNaming)
    marker_name: str
    marker_range: dict[str, JsonValue]
    mutation_sha256: str
    requests: list[dict[str, JsonValue]] = Field(min_length=1)


class HeaderInPlaceCheckpoint(InPlaceMutation):
    stage: Literal[InPlaceCheckpointStage.HEADERS] = InPlaceCheckpointStage.HEADERS


class ContentInPlaceCheckpoint(InPlaceMutation):
    stage: Literal[InPlaceCheckpointStage.CONTENT] = InPlaceCheckpointStage.CONTENT


class NonmutatingInPlacePlan(InPlacePlan):
    marker_name: None = None
    marker_range: None = None
    mutation_sha256: None = None
    requests: tuple[()] = ()

    @model_validator(mode="before")
    @classmethod
    def normalize_unused_markers(cls, value: object) -> object:
        if (
            isinstance(value, dict)
            and value.get("stage") in {"content", "complete"}
            and value.get("requests") == []
        ):
            return {**value, "marker_name": None, "marker_range": None, "mutation_sha256": None}
        return value


class NoopContentInPlaceCheckpoint(NonmutatingInPlacePlan):
    tab_naming: UnplannedTabNaming = Field(default_factory=UnplannedTabNaming)
    stage: Literal[InPlaceCheckpointStage.CONTENT] = InPlaceCheckpointStage.CONTENT


class MetadataInPlaceCheckpoint(NonmutatingInPlacePlan):
    tab_naming: TabNamingState = Field(default_factory=UnplannedTabNaming)
    stage: Literal[InPlaceCheckpointStage.METADATA] = InPlaceCheckpointStage.METADATA


class CompletedInPlaceCheckpoint(NonmutatingInPlacePlan):
    tab_naming: TerminalTabNaming = Field(default_factory=UnplannedTabNaming)
    stage: Literal[InPlaceCheckpointStage.COMPLETE] = InPlaceCheckpointStage.COMPLETE


InPlaceCheckpoint = (
    HeaderInPlaceCheckpoint
    | ContentInPlaceCheckpoint
    | NoopContentInPlaceCheckpoint
    | MetadataInPlaceCheckpoint
    | CompletedInPlaceCheckpoint
)


class InPlaceCheckpointPayload(RootModel[InPlaceCheckpoint]):
    @model_validator(mode="before")
    @classmethod
    def normalize_nonmutating_plan(cls, value: object) -> object:
        # The previous executor persisted naming only after verifying content.
        # Decode that exact legacy receipt into the explicit post-content phase.
        if isinstance(value, dict) and value.get("stage") == "content":
            naming = value.get("tab_naming")
            legacy_planned = isinstance(naming, dict) and "kind" not in naming
            legacy_declined = value.get("tab_naming_declined_reason") == "unsupported_metadata"
            if legacy_planned or legacy_declined:
                value = {
                    **value,
                    "stage": "metadata",
                    "requests": [],
                    "marker_name": None,
                    "marker_range": None,
                    "mutation_sha256": None,
                }
        # Old checkpoints retained unused markers after a no-op content plan.
        # They never authorized a write. Normalize only that exact harmless shape.
        if (
            isinstance(value, dict)
            and value.get("stage") in {"content", "complete"}
            and value.get("requests") == []
        ):
            return {**value, "marker_name": None, "marker_range": None, "mutation_sha256": None}
        return value


def transition_in_place(
    checkpoint: InPlaceCheckpoint,
    *,
    stage: InPlaceCheckpointStage,
    current_revision_id: DocsRevisionId,
    requests: list[dict[str, JsonValue]],
    marker_name: str | None,
    marker_range: dict[str, JsonValue] | None,
    mutation_sha256: str | None,
    headers: dict[str, str] | None = None,
) -> InPlaceCheckpoint:
    allowed = {
        InPlaceCheckpointStage.HEADERS: {InPlaceCheckpointStage.CONTENT},
        InPlaceCheckpointStage.CONTENT: {InPlaceCheckpointStage.METADATA},
        InPlaceCheckpointStage.METADATA: {InPlaceCheckpointStage.COMPLETE},
        InPlaceCheckpointStage.COMPLETE: set(),
    }
    if stage not in allowed[checkpoint.stage]:
        message = "Invalid in-place checkpoint transition"
        raise ValueError(message)  # sarj-noqa: SARJ542 -- Guard predates 9.590.0.
    payload = {
        **checkpoint.model_dump(),
        "stage": stage,
        "current_revision_id": current_revision_id,
        "requests": requests,
        "marker_name": marker_name,
        "marker_range": marker_range,
        "mutation_sha256": mutation_sha256,
    }
    if headers is not None:
        payload["headers"] = headers
    return InPlaceCheckpointPayload.model_validate(payload).root


class CopyCheckpointStage(StrEnum):
    PLANNED = "planned"
    CREATING = "creating"
    CREATED = "created"
    VERIFIED = "verified"


class CopyPlan(TabNamingStateModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")

    # Absent in saved plans: retain their exact generated-title manifest.
    compact_markdown: StrictBool = False
    readability: ReadabilityCheckpoint | None = None
    readability_result: DocumentTransformResult | None = None
    native_chips: NativeChipCheckpoint | None = None
    native_chip_result: DocumentTransformResult | None = None
    pagination: tuple[NativePaginationRule, ...] = Field(
        default=(), max_length=MAX_PAGINATION_RULES
    )
    authored_labels: tuple[AuthoredLabelRole, ...] = Field(default=(), max_length=100)
    header_finalization: HeaderIdentityFinalization | None = None
    managed_headers: dict[str, str] | None = None
    """Durable copy plan and output attestation.

    A ``creating`` checkpoint is deliberately ambiguous: retries may recover its
    output, but must never issue another create whose first outcome is unknown.
    """

    version: Literal[1] = 1
    kind: Literal["copy"] = "copy"
    source_title: str
    source_sha256: str
    source_modified_time: str | None
    source_revision_id: DocsRevisionId | None
    source_parent_folder_id: FileId | None
    output_parent_folder_id: FileId | None = None
    brand_profile_id: BrandProfileId
    brand_profile_sha256: str
    pipeline_version: str
    request_builder_version: str
    unslop_catalog_sha256: str
    original_semantic_sha256: str
    expected_semantic_sha256: str
    plan_sha256: str
    manifest_sha256: str
    logo_sha256: str | None
    output_name: OutputName
    replacements: dict[str, str]
    findings: list[TransformFinding]
    applied_patch_count: int = Field(ge=0)
    deterministic_patch_count: int = Field(ge=0)
    model_patch_count: int = Field(ge=0)
    llm_invoked: bool
    model_ids: list[ModelId]
    native_footer: NativeFooterCheckpoint | None = None
    native_dates: NativeDateCheckpoint | None = None
    tab_structure: StructureCheckpoint | None = None

    @model_validator(mode="after")
    def require_copy_parent(self) -> Self:
        if self.source_parent_folder_id is None and self.output_parent_folder_id is None:
            message = "A copy plan requires a known output destination"
            raise ValueError(message)
        return self


class UncreatedCopyPlan(CopyPlan):
    tab_naming: UnplannedTabNaming = Field(default_factory=UnplannedTabNaming)
    output: None = None
    output_revision_id: None = None
    result: None = None


class PlannedCopyCheckpoint(UncreatedCopyPlan):
    stage: Literal[CopyCheckpointStage.PLANNED] = CopyCheckpointStage.PLANNED


class CreatingCopyCheckpoint(UncreatedCopyPlan):
    stage: Literal[CopyCheckpointStage.CREATING] = CopyCheckpointStage.CREATING


class CreatedCopyPlan(CopyPlan):
    output: DocumentOutput
    output_revision_id: DocsRevisionId

    @model_validator(mode="after")
    def validate_destination(self) -> Self:
        if (
            self.output_parent_folder_id is not None
            and self.output.parent_folder_id != self.output_parent_folder_id
        ):
            message = "copy checkpoint output must remain in its planned destination"
            raise ValueError(message)
        return self


class CreatedCopyCheckpoint(CreatedCopyPlan):
    tab_naming: TabNamingState = Field(default_factory=UnplannedTabNaming)
    stage: Literal[CopyCheckpointStage.CREATED] = CopyCheckpointStage.CREATED
    result: None = None


class VerifiedCopyCheckpoint(CreatedCopyPlan):
    tab_naming: TerminalTabNaming = Field(default_factory=UnplannedTabNaming)
    stage: Literal[CopyCheckpointStage.VERIFIED] = CopyCheckpointStage.VERIFIED
    result: DocumentTransformResult


CopyCheckpoint = Annotated[
    PlannedCopyCheckpoint | CreatingCopyCheckpoint | CreatedCopyCheckpoint | VerifiedCopyCheckpoint,
    Field(discriminator="stage"),
]


class CopyCheckpointPayload(RootModel[CopyCheckpoint]):
    pass


class WordCopyPlan(StrictTransformModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal[1] = 1
    kind: Literal["word_copy"] = "word_copy"
    request_sha256: str
    source_binding: dict[str, str]
    source_sha256: str
    output_sha256: str
    transformer_version: str
    target_font: str
    output_name: OutputName
    reserved_output_id: FileId
    changed_run_count: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_stage(
        self,
    ) -> Self:
        if not self.reserved_output_id or self.reserved_output_id == self.source_binding.get("id"):
            message = "Word copy requires a distinct reserved output ID"
            raise ValueError(message)
        return self


class UncreatedWordPlan(WordCopyPlan):
    output: None = None
    result: None = None


class PlannedWordCheckpoint(UncreatedWordPlan):
    stage: Literal[CopyCheckpointStage.PLANNED] = CopyCheckpointStage.PLANNED


class CreatingWordCheckpoint(UncreatedWordPlan):
    stage: Literal[CopyCheckpointStage.CREATING] = CopyCheckpointStage.CREATING


class CreatedWordPlan(WordCopyPlan):
    output: DocumentOutput

    @model_validator(mode="after")
    def validate_output_identity(self) -> Self:
        if self.output.file_id != self.reserved_output_id:
            message = "Word output does not match its reserved file ID"
            raise ValueError(message)
        return self


class CreatedWordCheckpoint(CreatedWordPlan):
    stage: Literal[CopyCheckpointStage.CREATED] = CopyCheckpointStage.CREATED
    result: None = None


class VerifiedWordCheckpoint(CreatedWordPlan):
    stage: Literal[CopyCheckpointStage.VERIFIED] = CopyCheckpointStage.VERIFIED
    result: DocumentTransformResult


WordCopyCheckpoint = Annotated[
    PlannedWordCheckpoint | CreatingWordCheckpoint | CreatedWordCheckpoint | VerifiedWordCheckpoint,
    Field(discriminator="stage"),
]


class WordCheckpointPayload(RootModel[WordCopyCheckpoint]):
    pass


class PresentationCopyPlan(StrictTransformModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal[1] = 1
    kind: Literal["presentation_copy"] = "presentation_copy"
    request_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    source_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    output_name: OutputName


class PlannedPresentationCheckpoint(PresentationCopyPlan):
    stage: Literal[CopyCheckpointStage.PLANNED] = CopyCheckpointStage.PLANNED
    output: None = None
    result: None = None


class CreatingPresentationCheckpoint(PresentationCopyPlan):
    stage: Literal[CopyCheckpointStage.CREATING] = CopyCheckpointStage.CREATING
    output: None = None
    result: None = None


class CreatedPresentationCheckpoint(PresentationCopyPlan):
    stage: Literal[CopyCheckpointStage.CREATED] = CopyCheckpointStage.CREATED
    output: DocumentOutput
    result: None = None


class VerifiedPresentationCheckpoint(PresentationCopyPlan):
    stage: Literal[CopyCheckpointStage.VERIFIED] = CopyCheckpointStage.VERIFIED
    output: DocumentOutput
    result: DocumentTransformResult

    @model_validator(mode="after")
    def matching_result(self) -> Self:
        if self.result.output != self.output or self.result.source_sha256 != self.source_sha256:
            message = "Presentation result does not match its checkpoint"
            raise ValueError(message)
        return self


PresentationCopyCheckpoint = Annotated[
    PlannedPresentationCheckpoint
    | CreatingPresentationCheckpoint
    | CreatedPresentationCheckpoint
    | VerifiedPresentationCheckpoint,
    Field(discriminator="stage"),
]


class PresentationCheckpointPayload(RootModel[PresentationCopyCheckpoint]):
    pass


type TextDocumentCheckpoint = InPlaceCheckpoint | CopyCheckpoint | WordCopyCheckpoint


class TextDocumentCheckpointPayload(RootModel[TextDocumentCheckpoint]):
    pass


class _ModelReviewBatchIdentity(StrictTransformModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    input_sha256: ModelReviewInputHash = Field(pattern=r"^[a-f0-9]{64}$")
    attempt_count: int = Field(strict=True, ge=1, le=3)


class ModelReviewAttemptCheckpoint(_ModelReviewBatchIdentity):
    status: Literal["attempted"] = "attempted"


class ModelReviewBackoffCheckpoint(_ModelReviewBatchIdentity):
    status: Literal["backoff"] = "backoff"
    retry_not_before: AwareDatetime


class ModelReviewCompletedCheckpoint(_ModelReviewBatchIdentity):
    status: Literal["completed"] = "completed"
    reviews: tuple[TextPatchReview, ...] = Field(min_length=1, max_length=100)


class _LegacyModelReviewBatchCheckpoint(_ModelReviewBatchIdentity):
    retry_not_before: AwareDatetime | None = None
    reviews: tuple[TextPatchReview, ...] = Field(default=(), max_length=100)


class _LegacyModelReviewBatches(RootModel[tuple[_LegacyModelReviewBatchCheckpoint, ...]]):
    root: tuple[_LegacyModelReviewBatchCheckpoint, ...] = Field(max_length=MAX_DOCUMENT_BLOCKS)


def _decode_model_review_batch(
    legacy: _LegacyModelReviewBatchCheckpoint,
) -> ModelReviewBatchCheckpoint:
    if legacy.reviews:
        return ModelReviewCompletedCheckpoint(
            input_sha256=legacy.input_sha256,
            attempt_count=legacy.attempt_count,
            reviews=legacy.reviews,
        )
    if legacy.retry_not_before is not None:
        return ModelReviewBackoffCheckpoint(
            input_sha256=legacy.input_sha256,
            attempt_count=legacy.attempt_count,
            retry_not_before=legacy.retry_not_before,
        )
    return ModelReviewAttemptCheckpoint(
        input_sha256=legacy.input_sha256, attempt_count=legacy.attempt_count
    )


type ModelReviewBatchCheckpoint = Annotated[
    ModelReviewAttemptCheckpoint | ModelReviewBackoffCheckpoint | ModelReviewCompletedCheckpoint,
    Field(discriminator="status"),
]


class ModelPlanningCheckpoint(StrictTransformModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[2] = 2
    kind: Literal["model_planning"] = "model_planning"
    stage: Literal["review_pending"] = "review_pending"
    request_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    document_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    pipeline_version: str
    catalog_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    model_ids: tuple[ModelId, ...] = Field(min_length=1, max_length=3)
    proposals: tuple[TextPatch, ...] = Field(max_length=MAX_DOCUMENT_BLOCKS)
    review_batches: tuple[ModelReviewBatchCheckpoint, ...] = Field(
        default=(), max_length=MAX_DOCUMENT_BLOCKS
    )

    @model_validator(mode="before")
    @classmethod
    def decode_legacy_review_batches(cls, value: object) -> object:
        if isinstance(value, dict):
            version = value.get("version")
            if type(version) is int and version == 1:
                batches = _LegacyModelReviewBatches.model_validate(value.get("review_batches", ()))
                return {
                    **value,
                    "version": 2,
                    "review_batches": tuple(
                        _decode_model_review_batch(batch) for batch in batches.root
                    ),
                }
        return value

    @field_validator("review_batches")
    @classmethod
    def unique_review_inputs(
        cls, batches: tuple[ModelReviewBatchCheckpoint, ...]
    ) -> tuple[ModelReviewBatchCheckpoint, ...]:
        if len({batch.input_sha256 for batch in batches}) != len(batches):
            msg = "Review checkpoint inputs must be unique"
            raise ValueError(msg)
        return batches


DocumentTransformCheckpoint = (
    TextDocumentCheckpoint | PresentationCopyCheckpoint | ModelPlanningCheckpoint
)
