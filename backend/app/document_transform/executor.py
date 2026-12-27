from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass, field as dataclass_field, replace  # ruff: ignore[banned-api] - Existing use baselined at the 9.590.0 bump.
import hashlib
import json
from types import MappingProxyType
from typing import Any, Literal, NamedTuple, Protocol, assert_never, overload, override
import uuid

from loguru import logger
from pydantic import JsonValue

from app.document_transform.authored_labels import (
    AuthoredLabelRole,
    apply_authored_labels,
    plan_authored_labels,
)
from app.document_transform.brand import (
    DocsRequest,
    SarjBrandProfile,
    build_copy_mutations,
    build_copy_text_mutations,
    build_custom_header_title_requests,
    mutation_sha256,
    preserve_in_place_native_list_text_styles,
    ruled_heading_styles,
    script_font_paragraph,
)
from app.document_transform.brand_manifest import CURRENT_BRAND_MANIFEST
from app.document_transform.checkpoint_transitions import begin_copy, record_copy, verify_copy
from app.document_transform.copy_draft_state import (
    CompletedDraft,
    UnmodifiedDraft,
    confirmed_draft_mutation,
)
from app.document_transform.copy_font_defense import (
    copy_font_proofs,
    copy_preserved_font_ids,
    defend_copy_fonts,
)
from app.document_transform.custom_furniture import (
    custom_furniture_requests_safe,
    title_only_header_clear_requests,
)
from app.document_transform.docx_renderer import markdown_import_manifest, render_markdown_docx
from app.document_transform.errors import (
    BrandAssetUnavailableError,
    CustomHeaderNeedsReviewError,
    DocumentGatewayError,
    InPlaceNeedsReviewError,
    InPlaceNotAllowedError,
    InPlacePostMutationVerificationError,
    OutputConflictError,
    OutputVerificationError,
    PostprocessingSkippedError,
    SourceChangedError,
    SourceTooLargeError,
    UnsupportedSourceError,
    UnsupportedTabMetadataError,
)
from app.document_transform.gateway import (
    DocumentGateway,
    InPlaceInspection,
    InPlaceStageResult,
    MarkdownSnapshot,
    NativeDocumentSnapshot,
    OutputDraft,
    SourceSnapshot,
    TabHeader,
)
from app.document_transform.header_provenance import HeaderIdentityFinalization
from app.document_transform.header_recovery import recover_empty_header_postcondition
from app.document_transform.ir import (
    MAX_DOC_TABS,
    BlockKind,
    DocumentIR,
    TextBlock,
    parse_google_document,
    parse_markdown,
    rewrite_markdown,
)
from app.document_transform.models import PatchGenerator
from app.document_transform.naming import (
    polished_document_name,
    suggested_document_title,
    title_case_document_name,
)
from app.document_transform.native_chips.detection import SHARED_DATE_RANGE, YEAR_NOT_STATED
from app.document_transform.native_chips.flow import (
    CompletedNativeChipCheckpoint,
    legacy_protected_conversion_count,
    plan_native_chips,
)
from app.document_transform.native_code import plan_native_code_styles
from app.document_transform.native_fonts.defense import (
    apply_native_font_preservation,
    defend_native_font_requests,
    preserved_native_font_blocks,
)
from app.document_transform.native_fonts.noop import filter_redundant_native_fonts
from app.document_transform.native_fonts.proof import (
    NativeFontBlockId,
    NativeFontProof,
    NativeFontVerificationPolicy,
    NativeVisualAuthoritySelection,
    capture_native_font_proof,
    verify_native_font_proof,
)
from app.document_transform.native_footer_flow import footer_coverage_complete
from app.document_transform.native_pagination import (
    NativePaginationRule,
    apply_native_pagination,
    existing_native_pagination,
    plan_native_pagination,
)
from app.document_transform.native_paragraph_layout import (
    NativeParagraphLayout,
    apply_paragraph_layout,
    capture_paragraph_layout,
    paragraph_layout_requests_safe,
    verify_paragraph_layout,
)
from app.document_transform.native_preservation import (
    exactly_preserved_plain_blocks,
    preserved_native_findings,
)
from app.document_transform.native_table_font import (
    TableFontPlan,
    keeps_inline_code,
    plan_table_fonts,
    project_table_fonts,
    script_font_proof_document,
    table_font_proof_matches,
    table_font_requests,
)
from app.document_transform.native_terminal import plan_terminal_blank
from app.document_transform.native_visual_authority import (
    apply_visual_authority,
    visual_authority_block_ids,
)
from app.document_transform.planner import TextTransformPlanner, TransformOutcome
from app.document_transform.readability import plan_readability
from app.document_transform.readability_json import bulletless_document
from app.document_transform.readability_types import ReadabilityCheckpoint
from app.document_transform.runner import DocumentTransformRunner
from app.document_transform.schemas import (
    WRITTEN_IN_PLACE_STAGES,
    AppliedTabNaming,
    CompletedInPlaceCheckpoint,
    ContentInPlaceCheckpoint,
    CopyCheckpoint,
    CopyCheckpointPayload,
    CopyCheckpointStage,
    CopyPlan,
    CreatedCopyCheckpoint,
    CreatingCopyCheckpoint,
    DeclinedTabNaming,
    DocumentOutput,
    DocumentTransformCheckpoint,
    DocumentTransformRequest,
    DocumentTransformResult,
    DriveFileSource,
    FindingSeverity,
    HeaderInPlaceCheckpoint,
    InPlaceCheckpoint,
    InPlaceCheckpointPayload,
    InPlaceCheckpointStage,
    InPlaceMutation,
    InPlacePlan,
    MetadataInPlaceCheckpoint,
    ModelPlanningCheckpoint,
    NoopContentInPlaceCheckpoint,
    OutputStrategy,
    PlannedCopyCheckpoint,
    PlannedTabNaming,
    TabNamingState,
    TextDocumentCheckpoint,
    TextDocumentCheckpointPayload,
    TransformFinding,
    TransformMode,
    UnchangedTabNaming,
    UnplannedTabNaming,
    ValidationSummary,
    VerifiedCopyCheckpoint,
    transition_in_place,
)
from app.document_transform.tab_structure_execution import (
    MovingStructureCheckpoint,
    StructureStage,
    complete_structure,
    planned_structure_document,
    prepare_content_move,
    prepare_tab_creation,
    recover_created_tabs,
    verify_structure_content,
)
from app.document_transform.unslop import (
    UNSLOP_CATALOG_SHA256,
    UNSLOP_UPSTREAM_COMMIT,
    UNSLOP_UPSTREAM_VERSION,
)
from app.document_transform.verification import BrandVerification
from app.document_transform.versions import DOCUMENT_PIPELINE_VERSION
from app.identifiers import DocsRevisionId, DocsSegmentId, DocsTabId, FileId, ModelId, TaskId


def _table_scope_detail(plan: TableFontPlan) -> str:
    if any(table.widths for table in plan.tables):
        return (
            "Tables were restyled with Sarj typography, borders, padding and header shading; "
            "default column widths were fitted to their content, and wording and links were preserved."
        )
    return "Tables were restyled with Sarj typography, borders, padding and header shading; wording, links and column widths were preserved."


class _TableFontScope(NamedTuple):
    plan: TableFontPlan | None
    protected_sha256: str
    requests: list[dict[str, Any]]
    findings: list[TransformFinding]


PIPELINE_VERSION = DOCUMENT_PIPELINE_VERSION
REQUEST_BUILDER_VERSION = "google-docs-requests-v30"
_MAX_TABLE_STYLE_REQUESTS = 2000
IN_PLACE_REQUEST_BUILDER_VERSION = (
    f"{REQUEST_BUILDER_VERSION}-header-title-v2-table-style-v1-list-font-v1"
    "-prose-gap-v1-highlight-v1-heading-gap-v1-table-widths-v1-native-tables-v1-bold-header-v1"
    "-header-labels-v1-cell-lines-v1-inline-bold-v1-arabic-font-v1-inline-italic-v1-inline-marks-v1"
    "-merged-cell-lines-v1-whole-rows-v1-label-keep-v1-merged-cells-v1-indent-v1-ruled-headings-v1"
    "-text-colors-v1-code-block-edges-v1-small-print-v1-status-shading-v1"
    "-number-columns-v1-code-shading-v1-line-blocks-v1-arabic-headings-v1-baseline-marks-v1"
    "-ruled-body-v1-title-colour-v1-import-spacers-v1-arabic-list-items-v1"
    "-per-unit-numbers-v1-duration-numbers-v1-point-changes-v1-footnote-lists-v1"
    "-inline-code-v2-bold-paragraph-breaks-v1-chip-gap-v1-yaml-font-v1"
    "-footnote-gap-v1-final-list-gap-v1-pasted-tables-v2"
)
_MAX_OUTPUT_NAME_LENGTH = 255
_MAX_GENERATED_NAME_SUFFIXES = 16
_OUTPUT_SUFFIX = MappingProxyType(
    {
        TransformMode.FORMAT: "Sarj formatted",
        TransformMode.UNSLOP: "Unslopped",
        TransformMode.BOTH: "Sarj polished",
    }
)


class StructureInputs(NamedTuple):
    snapshot: SourceSnapshot
    expected: DocumentIR


def _structure_inputs(
    snapshot: SourceSnapshot, expected: DocumentIR, checkpoint: CopyCheckpoint
) -> StructureInputs:
    structure = checkpoint.tab_structure
    if structure is None:
        return StructureInputs(snapshot, expected)
    if (
        not isinstance(snapshot, NativeDocumentSnapshot)
        or structure.stage is not StructureStage.VERIFIED
    ):
        raise OutputVerificationError
    projected = planned_structure_document(structure, snapshot.google_document)
    mapped = parse_google_document(projected, title=expected.title)
    if len(mapped.blocks) != len(expected.blocks):
        raise OutputVerificationError
    mapped = replace(
        mapped,
        copy_font_defended=expected.copy_font_defended,
        blocks=tuple(
            replace(
                block,
                text=transformed.text,
                kind=transformed.kind,
                level=transformed.level,
                pagination_keep_with_next=transformed.pagination_keep_with_next,
                suppress_space_above=transformed.suppress_space_above,
                suppress_space_below=transformed.suppress_space_below,
                preserved_visual_authority=transformed.preserved_visual_authority,
                preserved_font_family=transformed.preserved_font_family,
            )
            for block, transformed in zip(mapped.blocks, expected.blocks, strict=True)
        ),
    )
    return StructureInputs(replace(snapshot, google_document=projected), mapped)


@dataclass(frozen=True, slots=True)
class AppliedValidation:
    protected_content_preserved: bool
    structure_preserved: bool
    supported_brand_applied: bool
    findings: tuple[TransformFinding, ...]
    revision_id: DocsRevisionId


@dataclass(frozen=True, slots=True)
class _CopyPlan:
    snapshot: SourceSnapshot
    original: DocumentIR
    outcome: TransformOutcome
    source_sha256: str
    checkpoint: CopyCheckpoint


class _CopyMutation(NamedTuple):
    draft: OutputDraft
    checkpoint: CopyCheckpoint
    requests: list[dict[str, JsonValue]]
    findings: list[TransformFinding]


class _InPlaceStage(NamedTuple):
    snapshot: NativeDocumentSnapshot
    inspection: InPlaceInspection
    checkpoint: InPlaceCheckpoint


class _InPlacePlan(NamedTuple):
    original: DocumentIR
    outcome: TransformOutcome
    pagination: tuple[NativePaginationRule, ...]
    visual_ids: tuple[str, ...]
    preserved_font_ids: tuple[str, ...]
    paragraph_layout: tuple[NativeParagraphLayout, ...]
    preserved_findings: tuple[TransformFinding, ...] | None


@dataclass(frozen=True, slots=True)
class _InitialHeaders:
    kind: Literal["headers"] = dataclass_field(default="headers", init=False)
    first_request: DocsRequest
    remaining_requests: tuple[DocsRequest, ...]


@dataclass(frozen=True, slots=True)
class _InitialContent:
    kind: Literal["content"] = dataclass_field(default="content", init=False)
    first_request: DocsRequest
    remaining_requests: tuple[DocsRequest, ...]


@dataclass(frozen=True, slots=True)
class _InitialNoop:
    kind: Literal["noop"] = dataclass_field(default="noop", init=False)


type _InitialCommands = _InitialHeaders | _InitialContent | _InitialNoop


def _initial_content(requests: Sequence[DocsRequest]) -> _InitialContent | _InitialNoop:
    if not requests:
        return _InitialNoop()
    first, *remaining = requests
    return _InitialContent(first, tuple(remaining))


class _InPlaceMutationPlan(NamedTuple):
    commands: _InitialCommands
    replacements: dict[str, str]
    table_scope: _TableFontScope
    native_font_proof: tuple[NativeFontProof, ...]
    branded: bool


class DocumentTransformCheckpointStore(Protocol):
    async def save_document_transform_checkpoint(
        self,
        task_id: TaskId,
        *,
        lease_token: uuid.UUID,
        expected_generation: int,
        checkpoint: DocumentTransformCheckpoint,
    ) -> int: ...

    async def record_resource(
        self,
        task_id: TaskId,
        *,
        lease_token: uuid.UUID,
        resource_id: FileId,
    ) -> None: ...


class DocumentTransformExecutor(DocumentTransformRunner):
    def __init__(
        self,
        *,
        gateway: DocumentGateway,
        generator: PatchGenerator,
        brand: SarjBrandProfile | None = None,
        logo_bytes: bytes | None = None,
        checkpoint_store: DocumentTransformCheckpointStore | None = None,
        task_id: TaskId | None = None,
        lease_token: uuid.UUID | None = None,
        checkpoint: DocumentTransformCheckpoint | None = None,
        checkpoint_generation: int = 0,
    ) -> None:
        self._gateway = gateway
        self._generator = generator
        self._planner = TextTransformPlanner(
            generator=generator,
            allow_unslop_model=generator.supports_semantic_rewrite,
        )
        self._brand = brand or SarjBrandProfile()
        self._logo_bytes = logo_bytes
        self._checkpoint_store = checkpoint_store
        self._task_id = task_id
        self._lease_token = lease_token
        try:
            self._checkpoint: TextDocumentCheckpoint | None = (
                TextDocumentCheckpointPayload.model_validate(checkpoint).root
                if checkpoint is not None
                else None
            )
        except ValueError as error:
            raise OutputConflictError from error
        self._checkpoint_generation = checkpoint_generation

    async def save_model_planning_checkpoint(self, checkpoint: ModelPlanningCheckpoint) -> int:
        if self._checkpoint is not None:
            # Model-only progress cannot overwrite a Google mutation checkpoint.
            raise OutputConflictError
        if self._checkpoint_store is None or self._task_id is None or self._lease_token is None:
            raise DocumentGatewayError
        self._checkpoint_generation = (
            await self._checkpoint_store.save_document_transform_checkpoint(
                self._task_id,
                lease_token=self._lease_token,
                expected_generation=self._checkpoint_generation,
                checkpoint=checkpoint,
            )
        )
        return self._checkpoint_generation

    @override
    async def execute(
        self,
        *,
        operation_id: uuid.UUID,
        request: DocumentTransformRequest,
    ) -> DocumentTransformResult:
        if (
            self._brand.version != CURRENT_BRAND_MANIFEST.profile_id
            or self._brand.sha256 != CURRENT_BRAND_MANIFEST.sha256
        ):
            raise UnsupportedSourceError
        if (
            self._checkpoint is not None
            and self._checkpoint.kind != "word_copy"
            and self._checkpoint.native_chips is not None
        ):
            result = self._checkpoint.native_chip_result
            if (
                result is None
                or result.operation_id != operation_id
                or result.mode != request.mode
                or result.output_strategy != request.output_strategy
                or request.mode is TransformMode.UNSLOP
            ):
                raise OutputConflictError
            await self._verify_readability_source(request, self._checkpoint)
            return await self._finish_native_chips(
                operation_id=operation_id, request=request, result=result
            )
        checkpoint = self._checkpoint
        resume_finishing = False
        if (
            isinstance(checkpoint, CompletedInPlaceCheckpoint)
            and (saved := _saved_finishing_result(checkpoint, operation_id, request)) is not None
        ):
            resume_finishing = True
            result = saved
            await self._verify_readability_source(request, checkpoint)
        elif (
            self._checkpoint is not None
            and self._checkpoint.kind != "word_copy"
            and self._checkpoint.readability is not None
        ):
            result = self._checkpoint.readability_result
            if (
                result is None
                or result.operation_id != operation_id
                or result.mode != request.mode
                or result.output_strategy != request.output_strategy
            ):
                raise OutputConflictError
            await self._verify_readability_source(request, self._checkpoint)
        elif request.output_strategy is OutputStrategy.IN_PLACE:
            result = await self._execute_in_place(operation_id=operation_id, request=request)
        else:
            result = await self._execute_copy(operation_id=operation_id, request=request)
        if not resume_finishing:
            result = await self._finish_readability(
                operation_id=operation_id, request=request, result=result
            )
        result = await self._finish_typed_structure(
            operation_id=operation_id, request=request, result=result
        )
        return await self._finish_native_chips(
            operation_id=operation_id, request=request, result=result
        )

    async def _finish_typed_structure(
        self,
        *,
        operation_id: uuid.UUID,
        request: DocumentTransformRequest,
        result: DocumentTransformResult,
    ) -> DocumentTransformResult:
        saved = self._checkpoint
        resumed = saved if isinstance(saved, CompletedInPlaceCheckpoint) else None
        footnotes_finished = resumed is not None and resumed.heading_ornaments is not None
        lists_finished = footnotes_finished or (
            resumed is not None and resumed.footnotes is not None
        )
        if not lists_finished:
            result = await self._finish_literal_lists(
                operation_id=operation_id, request=request, result=result
            )
        if not footnotes_finished:
            result = await self._finish_footnotes(
                operation_id=operation_id, request=request, result=result
            )
        return await self._finish_heading_ornaments(
            operation_id=operation_id, request=request, result=result
        )

    async def _finish_literal_lists(
        self,
        *,
        operation_id: uuid.UUID,
        request: DocumentTransformRequest,
        result: DocumentTransformResult,
    ) -> DocumentTransformResult:
        checkpoint = self._checkpoint
        provider = self._gateway.literal_list_provider
        if (
            request.mode is not TransformMode.FORMAT
            or provider is None
            or not isinstance(checkpoint, CompletedInPlaceCheckpoint)
            or result.output_revision_id is None
            or _is_complex_structure_safe_noop(checkpoint)
        ):
            return result
        plan = checkpoint.literal_lists
        if plan is None:
            if not isinstance(request.source, DriveFileSource):
                raise OutputConflictError
            if (plan := await provider.plan(request.source, result.output_revision_id)) is None:
                return result
            checkpoint = await self._save_checkpoint(
                checkpoint.model_copy(
                    update={
                        "literal_lists": plan,
                        "literal_list_result": result,
                    }
                )
            )
        if result.output.file_id != checkpoint.document_id or result.output_revision_id != (
            plan.completed_revision_id or plan.revision_id
        ):
            raise OutputConflictError
        completed = await provider.apply(checkpoint.document_id, plan, operation_id)
        if completed == plan:
            return result
        finding = TransformFinding(
            code="native_literal_lists_converted"
            if completed.completed_revision_id
            else "native_literal_lists_provider_rejected",
            detail=completed.converted_detail
            if completed.completed_revision_id
            else "Google Docs declined the native list conversion.",
            severity=FindingSeverity.INFORMATIONAL,
        )
        revision = completed.completed_revision_id or result.output_revision_id
        result = result.model_copy(
            update={
                "changed": result.changed or completed.completed_revision_id is not None,
                "output_revision_id": revision,
                "findings": [*result.findings, finding],
            }
        )
        await self._save_checkpoint(
            checkpoint.model_copy(
                update={
                    "current_revision_id": revision,
                    "literal_lists": completed,
                    "literal_list_result": result,
                }
            )
        )
        return result

    async def _finish_footnotes(
        self,
        *,
        operation_id: uuid.UUID,
        request: DocumentTransformRequest,
        result: DocumentTransformResult,
    ) -> DocumentTransformResult:
        checkpoint = self._checkpoint
        provider = self._gateway.footnote_provider
        if (
            request.mode is not TransformMode.FORMAT
            or provider is None
            or not isinstance(checkpoint, CompletedInPlaceCheckpoint)
            or result.output_revision_id is None
            or _is_complex_structure_safe_noop(checkpoint)
        ):
            return result
        plan = checkpoint.footnotes
        if plan is None:
            if not isinstance(request.source, DriveFileSource):
                raise OutputConflictError
            if (plan := await provider.plan(request.source, result.output_revision_id)) is None:
                return result
            checkpoint = await self._save_checkpoint(
                checkpoint.model_copy(update={"footnotes": plan, "footnote_result": result})
            )
        if result.output.file_id != checkpoint.document_id or result.output_revision_id != (
            plan.completed_revision_id or plan.revision_id
        ):
            raise OutputConflictError
        completed = await provider.apply(checkpoint.document_id, plan, operation_id)
        if completed == plan:
            return result
        converted = completed.declined is None
        result = result.model_copy(
            update={
                "changed": result.changed or converted,
                "output_revision_id": completed.completed_revision_id,
                "findings": [
                    *result.findings,
                    TransformFinding(
                        code="native_footnotes_converted"
                        if converted
                        else "native_footnotes_provider_rejected",
                        detail="Typed footnotes became native footnotes."
                        if converted
                        else "Google Docs declined the native footnote conversion.",
                        severity=FindingSeverity.INFORMATIONAL,
                    ),
                ],
            }
        )
        await self._save_checkpoint(
            checkpoint.model_copy(
                update={
                    "current_revision_id": completed.completed_revision_id,
                    "footnotes": completed,
                    "footnote_result": result,
                }
            )
        )
        return result

    async def _finish_heading_ornaments(
        self,
        *,
        operation_id: uuid.UUID,
        request: DocumentTransformRequest,
        result: DocumentTransformResult,
    ) -> DocumentTransformResult:
        checkpoint = self._checkpoint
        provider = self._gateway.heading_ornament_provider
        if (
            request.mode is not TransformMode.FORMAT
            or provider is None
            or not isinstance(checkpoint, CompletedInPlaceCheckpoint)
            or result.output_revision_id is None
            or _is_complex_structure_safe_noop(checkpoint)
        ):
            return result
        plan = checkpoint.heading_ornaments
        if plan is None:
            if not isinstance(request.source, DriveFileSource):
                raise OutputConflictError
            if (plan := await provider.plan(request.source, result.output_revision_id)) is None:
                return result
            checkpoint = await self._save_checkpoint(
                checkpoint.model_copy(
                    update={"heading_ornaments": plan, "heading_ornament_result": result}
                )
            )
        if result.output.file_id != checkpoint.document_id or result.output_revision_id != (
            plan.completed_revision_id or plan.revision_id
        ):
            raise OutputConflictError
        completed = await provider.apply(checkpoint.document_id, plan, operation_id)
        if completed == plan:
            return result
        removed = completed.declined is None
        revision = completed.completed_revision_id or result.output_revision_id
        result = result.model_copy(
            update={
                "changed": result.changed or removed,
                "output_revision_id": revision,
                "findings": [
                    *result.findings,
                    TransformFinding(
                        code="heading_ornaments_removed"
                        if removed
                        else "heading_ornaments_provider_rejected",
                        detail="Decorative emoji were removed from headings; the wording was kept."
                        if removed
                        else "Google Docs declined to remove decorative emoji from headings.",
                        severity=FindingSeverity.INFORMATIONAL,
                    ),
                ],
            }
        )
        await self._save_checkpoint(
            checkpoint.model_copy(
                update={
                    "current_revision_id": revision,
                    "heading_ornaments": completed,
                    "heading_ornament_result": result,
                }
            )
        )
        return result

    async def _finish_native_chips(
        self,
        *,
        operation_id: uuid.UUID,
        request: DocumentTransformRequest,
        result: DocumentTransformResult,
    ) -> DocumentTransformResult:
        checkpoint = self._checkpoint
        provider = self._gateway.native_chip_provider
        if (
            request.mode is TransformMode.UNSLOP
            or provider is None
            or checkpoint is None
            or checkpoint.kind == "word_copy"
            or self._checkpoint_store is None
        ):
            return result
        if (
            request.mode is TransformMode.FORMAT
            and request.output_strategy is OutputStrategy.IN_PLACE
        ):
            provider = self._gateway.in_place_native_chip_provider or provider
        chips = checkpoint.native_chips
        if chips is None:
            document = await provider.read(result.output.file_id)
            if document.get("revisionId") != result.output_revision_id:
                raise OutputConflictError
            chips = plan_native_chips(document, operation_id=operation_id)
            if chips is None:
                return result
            checkpoint = await self._save_readability_checkpoint(
                checkpoint.model_copy(update={"native_chips": chips, "native_chip_result": result})
            )
        await self._verify_readability_source(request, checkpoint)
        if (
            chips.document_id != result.output.file_id
            or chips.marker_name != f"sarj_native_chips_{operation_id.hex}"
            or (chips.revision_id if chips.complete else chips.source_revision_id)
            != result.output_revision_id
        ):
            raise OutputConflictError
        try:
            completed = await provider.apply(chips)
        except PostprocessingSkippedError:
            return await self._skip_postprocessing(
                operation_id=operation_id,
                checkpoint=checkpoint,
                result=result,
                stage="native_chips",
            )
        if chips.complete:
            return _legacy_chip_review_result(result, completed)
        result = _native_chip_result(result, completed)
        checkpoint = await self._record_postprocessed_result(
            operation_id=operation_id, checkpoint=checkpoint, result=result
        )
        await self._save_readability_checkpoint(
            checkpoint.model_copy(update={"native_chips": completed, "native_chip_result": result})
        )
        return result

    async def _verify_readability_source(
        self, request: DocumentTransformRequest, checkpoint: CopyCheckpoint | InPlaceCheckpoint
    ) -> None:
        if (
            checkpoint.pipeline_version != PIPELINE_VERSION
            or checkpoint.brand_profile_sha256 != self._brand.sha256
        ):
            raise OutputConflictError
        match checkpoint:
            case (
                PlannedCopyCheckpoint()
                | CreatingCopyCheckpoint()
                | CreatedCopyCheckpoint()
                | VerifiedCopyCheckpoint()
            ):
                snapshot = await self._load_source(request)
                if (
                    _source_sha256(snapshot, _copy_original(snapshot, request))
                    != checkpoint.source_sha256
                ):
                    raise OutputConflictError
                await self._require_unchanged_drive_source(request, snapshot)
            case (
                HeaderInPlaceCheckpoint()
                | ContentInPlaceCheckpoint()
                | NoopContentInPlaceCheckpoint()
                | MetadataInPlaceCheckpoint()
                | CompletedInPlaceCheckpoint()
            ):
                if (
                    not isinstance(request.source, DriveFileSource)
                    or request.source.file_id != checkpoint.document_id
                ):
                    raise OutputConflictError

    async def _finish_readability(
        self,
        *,
        operation_id: uuid.UUID,
        request: DocumentTransformRequest,
        result: DocumentTransformResult,
    ) -> DocumentTransformResult:
        checkpoint = self._checkpoint
        provider = self._gateway.readability_provider
        if (
            request.mode is TransformMode.UNSLOP
            or provider is None
            or checkpoint is None
            or checkpoint.kind == "word_copy"
            or self._checkpoint_store is None
        ):
            return result
        layout = checkpoint.readability
        if layout is None:
            document = await provider.read(result.output.file_id)
            if document.get("revisionId") != result.output_revision_id:
                raise OutputConflictError
            if provider.rollback is None:
                return await self._skip_postprocessing(
                    operation_id=operation_id,
                    checkpoint=checkpoint,
                    result=result,
                    stage="readability",
                )
            layout = await plan_readability(
                document, title=result.output.name, generator=self._generator
            )
            if layout is None:
                return result
            checkpoint = await self._save_readability_checkpoint(
                checkpoint.model_copy(update={"readability": layout, "readability_result": result})
            )
        try:
            completed = await provider.apply(document_id=result.output.file_id, checkpoint=layout)
        except PostprocessingSkippedError:
            return await self._skip_postprocessing(
                operation_id=operation_id,
                checkpoint=checkpoint,
                result=result,
                stage="readability",
            )
        if layout.complete:
            return result
        result = _readability_result(
            result,
            completed,
            model_ids=tuple(ModelId(value) for value in self._generator.model_ids),
        )
        checkpoint = await self._record_postprocessed_result(
            operation_id=operation_id, checkpoint=checkpoint, result=result
        )
        await self._save_readability_checkpoint(
            checkpoint.model_copy(update={"readability": completed, "readability_result": result})
        )
        return result

    async def _skip_postprocessing(
        self,
        *,
        operation_id: uuid.UUID,
        checkpoint: CopyCheckpoint | InPlaceCheckpoint,
        result: DocumentTransformResult,
        stage: Literal["readability", "native_chips"],
    ) -> DocumentTransformResult:
        code = f"document_{stage}_skipped"
        if not any(finding.code == code for finding in result.findings):
            label = "Readability" if stage == "readability" else "Native smart-chip finishing"
            result = result.model_copy(
                update={
                    "findings": [
                        *result.findings,
                        TransformFinding(
                            code=code,
                            detail=f"{label} was skipped to keep the verified document intact.",
                            severity=FindingSeverity.INFORMATIONAL,
                        ),
                    ]
                }
            )
        checkpoint = await self._record_postprocessed_result(
            operation_id=operation_id, checkpoint=checkpoint, result=result
        )
        checkpoint = checkpoint.model_copy(
            update={"readability": None, "readability_result": None}
            if stage == "readability"
            else {"native_chips": None, "native_chip_result": None}
        )
        await self._save_readability_checkpoint(checkpoint)
        logger.info(
            "document optional finishing skipped", stage=stage, reason="rollback_unavailable"
        )
        return result

    async def _record_postprocessed_result(
        self,
        *,
        operation_id: uuid.UUID,
        checkpoint: CopyCheckpoint | InPlaceCheckpoint,
        result: DocumentTransformResult,
    ) -> CopyCheckpoint | InPlaceCheckpoint:
        match checkpoint:
            case (
                PlannedCopyCheckpoint()
                | CreatingCopyCheckpoint()
                | CreatedCopyCheckpoint()
                | VerifiedCopyCheckpoint()
            ):
                await self._finalize_readable_copy(operation_id=operation_id, result=result)
                checkpoint = checkpoint.model_copy(
                    update={
                        "result": result,
                        "output_revision_id": result.output_revision_id,
                        "header_finalization": HeaderIdentityFinalization(
                            result_sha256=_json_sha256(result.model_dump(mode="json")),
                            verified_revision_sha256=hashlib.sha256(
                                str(result.output_revision_id).encode()
                            ).hexdigest(),
                        )
                        if result.header_identity is not None
                        else None,
                    }
                )
            case (
                HeaderInPlaceCheckpoint()
                | ContentInPlaceCheckpoint()
                | NoopContentInPlaceCheckpoint()
                | MetadataInPlaceCheckpoint()
                | CompletedInPlaceCheckpoint()
            ):
                checkpoint = checkpoint.model_copy(
                    update={"current_revision_id": result.output_revision_id}
                )
        return checkpoint

    async def _save_readability_checkpoint(
        self, checkpoint: InPlaceCheckpoint | CopyCheckpoint
    ) -> InPlaceCheckpoint | CopyCheckpoint:
        match checkpoint:
            case (
                PlannedCopyCheckpoint()
                | CreatingCopyCheckpoint()
                | CreatedCopyCheckpoint()
                | VerifiedCopyCheckpoint()
            ):
                return await self._save_copy_checkpoint(checkpoint)
            case (
                HeaderInPlaceCheckpoint()
                | ContentInPlaceCheckpoint()
                | NoopContentInPlaceCheckpoint()
                | MetadataInPlaceCheckpoint()
                | CompletedInPlaceCheckpoint()
            ):
                return await self._save_checkpoint(checkpoint)

    async def _finalize_readable_copy(
        self, *, operation_id: uuid.UUID, result: DocumentTransformResult
    ) -> None:
        draft = await self._gateway.recover_output(operation_id)
        if (
            draft is None
            or draft.output.file_id != result.output.file_id
            or result.output_revision_id is None
        ):
            raise OutputConflictError
        payload = result.model_dump(mode="json")
        result_sha256 = _json_sha256(payload)
        revision_sha256 = hashlib.sha256(result.output_revision_id.encode()).hexdigest()
        if (
            isinstance(draft.completion, CompletedDraft)
            and draft.completion.result_sha256 == result_sha256
            and draft.completion.verified_revision_sha256 == revision_sha256
        ):
            return
        await self._gateway.complete(
            operation_id=operation_id,
            draft=replace(draft, revision_id=result.output_revision_id),
            result=payload,
        )
        recovered = await self._gateway.recover_output(operation_id)
        if (
            recovered is None
            or not isinstance(recovered.completion, CompletedDraft)
            or recovered.completion.result_sha256 != result_sha256
            or recovered.completion.verified_revision_sha256 != revision_sha256
        ):
            raise OutputConflictError

    async def _execute_copy(
        self,
        *,
        operation_id: uuid.UUID,
        request: DocumentTransformRequest,
    ) -> DocumentTransformResult:
        snapshot = await self._load_source(request)
        original = _copy_original(snapshot, request)
        source_sha256 = _source_sha256(snapshot, original)
        recovered = await self._gateway.recover_output(operation_id)
        checkpoint = self._copy_checkpoint_or_none()
        snapshot = _copy_snapshot_title_policy(snapshot, checkpoint)
        if recovered is not None and recovered.output.parent_folder_id != _copy_output_parent(
            request, snapshot
        ):
            raise OutputConflictError
        plan = await self._copy_plan(
            request=request,
            snapshot=snapshot,
            original=original,
            source_sha256=source_sha256,
            checkpoint=checkpoint,
            recovered=recovered,
        )
        checkpoint, outcome = plan.checkpoint, plan.outcome
        if recovered is not None and (
            recovered.source_sha256 != source_sha256
            or (
                checkpoint.output is not None
                and recovered.output.file_id != checkpoint.output.file_id
            )
        ):
            raise OutputConflictError
        if checkpoint.stage is CopyCheckpointStage.VERIFIED:
            if recovered is None:
                raise OutputConflictError
            snapshot, original = _structure_inputs(snapshot, outcome.document, checkpoint)
            return await self._complete_verified_copy(
                operation_id=operation_id,
                request=request,
                snapshot=snapshot,
                expected=original,
                checkpoint=checkpoint,
                draft=recovered,
            )

        findings = list(outcome.findings)
        if (
            isinstance(snapshot, MarkdownSnapshot)
            and request.mode is not TransformMode.UNSLOP
            and self._logo_bytes is None
        ):
            findings.append(
                TransformFinding(
                    code="logo_unavailable",
                    detail="Typography and spacing were applied, but the Sarj logo was unavailable",
                )
            )
        _preflight_native_mutation_budget(
            request=request,
            snapshot=snapshot,
            original=original,
            transformed=outcome.document,
            brand=self._brand,
        )
        await self._require_unchanged_drive_source(request, snapshot)
        checkpoint, draft = await self._create_copy_draft(operation_id, request, plan, recovered)
        if (
            isinstance(snapshot, NativeDocumentSnapshot)
            and isinstance(request.source, DriveFileSource)
            and request.mode is not TransformMode.UNSLOP
            and self._checkpoint_store is not None
            and self._gateway.structure_provider is not None
        ):
            draft = await self._finish_copy_structure(
                checkpoint=checkpoint, draft=draft, source_id=request.source.file_id
            )
            checkpoint = self._copy_checkpoint_or_none() or checkpoint
            snapshot, original = _structure_inputs(snapshot, outcome.document, checkpoint)
            outcome = replace(outcome, document=original)
            original = _to_ir(snapshot)
        plan = _CopyPlan(snapshot, original, outcome, source_sha256, checkpoint)
        prepared = await self._prepare_copy_mutations(
            operation_id=operation_id, request=request, plan=plan, draft=draft, findings=findings
        )
        prepared_draft, checkpoint, mutations, findings = prepared
        applied = prepared_draft
        if checkpoint.native_footer is None and checkpoint.native_dates is None:
            applied = await self._gateway.apply_requests_once(
                operation_id=operation_id,
                draft=prepared_draft,
                mutation_sha256=mutation_sha256(mutations),
                requests=mutations,
                required_revision_id=prepared_draft.revision_id,
            )
        await self._require_unchanged_drive_source(request, snapshot)
        applied_validation = await self._validate_applied_output(
            request=request,
            snapshot=snapshot,
            expected=outcome.document,
            draft=applied,
            header_title=checkpoint.output_name,
        )
        applied = replace(applied, revision_id=applied_validation.revision_id)
        checkpoint, applied = await self._finish_copy_metadata(
            operation_id=operation_id,
            request=request,
            plan=plan,
            checkpoint=checkpoint,
            applied=applied,
        )
        result = await self._verified_copy_result(
            operation_id=operation_id,
            request=request,
            plan=replace(plan, checkpoint=checkpoint),
            applied=applied,
            applied_validation=applied_validation,
            findings=findings,
        )
        if not isinstance(checkpoint, CreatedCopyCheckpoint):
            raise OutputConflictError
        checkpoint = await self._save_copy_checkpoint(
            verify_copy(checkpoint, applied.output, applied.revision_id, result)
        )
        return await self._complete_verified_copy(
            operation_id=operation_id,
            request=request,
            snapshot=snapshot,
            expected=outcome.document,
            checkpoint=checkpoint,
            draft=applied,
        )

    async def _copy_plan(
        self,
        *,
        request: DocumentTransformRequest,
        snapshot: SourceSnapshot,
        original: DocumentIR,
        source_sha256: str,
        checkpoint: CopyCheckpoint | None,
        recovered: OutputDraft | None,
    ) -> _CopyPlan:
        if checkpoint is None:
            if recovered is not None:
                # Legacy/incomplete outputs without a durable plan cannot be
                # re-attested safely and must never trigger a fresh model plan.
                raise OutputConflictError
            outcome = await self._plan_copy_outcome(request, snapshot, original)
            checkpoint = await self._save_copy_checkpoint(
                _new_copy_checkpoint(
                    request=request,
                    snapshot=snapshot,
                    original=original,
                    outcome=outcome,
                    source_sha256=source_sha256,
                    model_ids=(
                        [ModelId(value) for value in self._generator.model_ids]
                        if outcome.llm_invoked
                        else []
                    ),
                    logo_sha256=(
                        hashlib.sha256(self._logo_bytes).hexdigest()
                        if self._logo_bytes is not None
                        else None
                    ),
                )
            )
        else:
            _validate_copy_checkpoint(
                checkpoint,
                request=request,
                snapshot=snapshot,
                original=original,
                source_sha256=source_sha256,
                current_logo_sha256=(
                    hashlib.sha256(self._logo_bytes).hexdigest()
                    if self._logo_bytes is not None
                    else None
                ),
            )
            outcome = _copy_checkpoint_outcome(checkpoint, original)

        return _CopyPlan(snapshot, original, outcome, source_sha256, checkpoint)

    async def _plan_copy_outcome(
        self,
        request: DocumentTransformRequest,
        snapshot: SourceSnapshot,
        original: DocumentIR,
    ) -> TransformOutcome:
        outcome = await self._planner.transform(
            apply_visual_authority(original, _copy_visual_ids(original), planner=True), request
        )
        outcome = replace(
            outcome,
            document=replace(
                outcome.document,
                blocks=tuple(
                    before if before.preserved_visual_authority else after
                    for before, after in zip(original.blocks, outcome.document.blocks, strict=True)
                ),
            ),
            findings=tuple(
                finding
                for finding in outcome.findings
                if not (
                    finding.block_id in _copy_visual_ids(original)
                    and finding.code == "google_doc_text_target_unsupported"
                )
            )
            + tuple(
                TransformFinding(
                    code="native_visual_authority_preserved",
                    block_id=block_id,
                    detail="Authored title size, color, alignment, font family, and emphasis were preserved unchanged; wording cleanup was skipped for this paragraph. Full Sarj typography was not applied.",
                    severity=FindingSeverity.INFORMATIONAL,
                )
                for block_id in _copy_visual_ids(original)
            ),
        )
        if request.mode is not TransformMode.UNSLOP:
            outcome = replace(
                outcome,
                document=apply_authored_labels(outcome.document, plan_authored_labels(original)),
            )
            outcome = replace(
                outcome,
                document=apply_native_pagination(
                    outcome.document,
                    plan_native_pagination(
                        snapshot.google_document
                        if isinstance(snapshot, NativeDocumentSnapshot)
                        else None,
                        outcome.document,
                    ),
                ),
            )
        return _copy_font_outcome(snapshot, original, outcome)

    async def _create_copy_draft(
        self,
        operation_id: uuid.UUID,
        request: DocumentTransformRequest,
        plan: _CopyPlan,
        recovered: OutputDraft | None,
    ) -> tuple[CopyCheckpoint, OutputDraft]:
        snapshot, original, outcome, source_sha256, checkpoint = (
            plan.snapshot,
            plan.original,
            plan.outcome,
            plan.source_sha256,
            plan.checkpoint,
        )
        if recovered is None:
            if checkpoint.stage is CopyCheckpointStage.CREATING:
                # The preceding create may have committed even when Drive search has
                # not indexed the operation property yet.  Never issue a second create.
                raise DocumentGatewayError(retryable=True)
            if checkpoint.stage is not CopyCheckpointStage.PLANNED:
                raise OutputConflictError
            checkpoint = await self._save_copy_checkpoint(begin_copy(checkpoint))
            draft = await self._create_output(
                operation_id=operation_id,
                request=request,
                snapshot=snapshot,
                source_sha256=source_sha256,
                original=original,
                transformed=outcome.document,
                output_name=checkpoint.output_name,
            )
            await self._record_copy_resource(draft.output.file_id)
            checkpoint = await self._save_copy_checkpoint(
                record_copy(checkpoint, draft.output, draft.revision_id)
            )
        else:
            draft = recovered
            if checkpoint.stage not in {
                CopyCheckpointStage.CREATING,
                CopyCheckpointStage.CREATED,
            }:
                raise OutputConflictError
            if checkpoint.stage is CopyCheckpointStage.CREATING:
                await self._record_copy_resource(draft.output.file_id)
                checkpoint = await self._save_copy_checkpoint(
                    record_copy(checkpoint, draft.output, draft.revision_id)
                )
        return checkpoint, draft

    async def _prepare_copy_mutations(
        self,
        *,
        operation_id: uuid.UUID,
        request: DocumentTransformRequest,
        plan: _CopyPlan,
        draft: OutputDraft,
        findings: list[TransformFinding],
    ) -> _CopyMutation:
        snapshot, original, outcome, checkpoint = (
            plan.snapshot,
            plan.original,
            plan.outcome,
            plan.checkpoint,
        )
        if checkpoint.native_dates is not None:
            draft = replace(draft, native_footer=checkpoint.native_footer)
            draft = await self._finish_copy_dates(
                operation_id=operation_id, checkpoint=checkpoint, draft=draft
            )
            checkpoint = self._copy_checkpoint_or_none() or checkpoint
            prepared_draft = draft
            mutations: list[DocsRequest] = []
        elif checkpoint.native_footer is not None:
            draft = await self._finish_copy_footer(
                operation_id=operation_id, checkpoint=checkpoint, draft=draft
            )
            checkpoint = self._copy_checkpoint_or_none() or checkpoint
            prepared_draft = draft
            mutations = []
        elif isinstance(snapshot, MarkdownSnapshot):
            prepared_draft = draft
            mutations = []
        elif request.mode is TransformMode.UNSLOP:
            prepared_draft = draft
            mutations = build_copy_text_mutations(original, outcome.document)
        else:
            return await self._prepare_branded_copy(
                operation_id=operation_id,
                plan=plan,
                draft=draft,
                findings=findings,
            )
        return _CopyMutation(prepared_draft, checkpoint, mutations, findings)

    async def _prepare_branded_copy(
        self,
        *,
        operation_id: uuid.UUID,
        plan: _CopyPlan,
        draft: OutputDraft,
        findings: list[TransformFinding],
    ) -> _CopyMutation:
        snapshot, original, outcome, _, checkpoint = (
            plan.snapshot,
            plan.original,
            plan.outcome,
            plan.source_sha256,
            plan.checkpoint,
        )
        prepared_draft = await self._gateway.prepare_brand_shell(
            operation_id=operation_id,
            draft=draft,
            managed_headers=checkpoint.managed_headers,
        )
        if (
            checkpoint.managed_headers is not None
            and isinstance(draft.mutation, UnmodifiedDraft)
            and prepared_draft.revision_id != checkpoint.output_revision_id
        ):
            raise SourceChangedError
        if checkpoint.managed_headers is None:
            # Persist positive ownership before body/header population.
            # Never infer ownership from an already-mutated recovered copy.
            checkpoint = await self._save_copy_checkpoint(
                checkpoint.model_copy(
                    update={
                        "output_revision_id": prepared_draft.revision_id,
                        "managed_headers": {}
                        if not isinstance(draft.mutation, UnmodifiedDraft)
                        else {
                            str(header.tab_id): str(header.header_id)
                            for header in prepared_draft.headers
                        },
                    }
                )
            )
        if prepared_draft.logo_uri is None:
            msg = "Brand shell did not provide a logo reference"
            raise RuntimeError(msg)
        findings = [
            *findings,
            *(
                TransformFinding(code=code, detail=_brand_warning_detail(code))
                for code in prepared_draft.brand_warnings
            ),
        ]
        mutations = build_copy_mutations(
            original,
            outcome.document,
            profile=self._brand,
            headers=prepared_draft.headers,
            logo_uri=prepared_draft.logo_uri,
            header_title=checkpoint.output_name,
            source_document=snapshot.google_document
            if isinstance(snapshot, NativeDocumentSnapshot)
            else None,
        )
        if outcome.document.copy_font_defended:
            mutations = defend_copy_fonts(
                mutations,
                document=snapshot.google_document
                if isinstance(snapshot, NativeDocumentSnapshot)
                else None,
                original=original,
                transformed=outcome.document,
                font_family=self._brand.font_family,
            )
        return _CopyMutation(prepared_draft, checkpoint, mutations, findings)

    async def _finish_copy_metadata(
        self,
        *,
        operation_id: uuid.UUID,
        request: DocumentTransformRequest,
        plan: _CopyPlan,
        checkpoint: CopyCheckpoint,
        applied: OutputDraft,
    ) -> tuple[CopyCheckpoint, OutputDraft]:
        snapshot, original = plan.snapshot, plan.original
        if (
            request.mode is not TransformMode.UNSLOP
            and checkpoint.native_footer is None
            and checkpoint.native_dates is None
        ):
            applied = await self._name_copy_tabs(
                operation_id=operation_id,
                checkpoint=checkpoint,
                draft=applied,
                source_has_native_title=any(
                    block.source_named_style == "TITLE" for block in original.blocks
                ),
            )
            checkpoint = self._copy_checkpoint_or_none() or checkpoint
            # Footer metadata follows content and tab verification. Never revisit
            # earlier mutation stages once its durable checkpoint exists.
            if (
                not isinstance(snapshot, MarkdownSnapshot)
                and self._checkpoint_store is not None
                and self._gateway.supports_native_footer
            ):
                applied = await self._finish_copy_footer(
                    operation_id=operation_id, checkpoint=checkpoint, draft=applied
                )
                checkpoint = self._copy_checkpoint_or_none() or checkpoint
        if (
            request.mode is not TransformMode.UNSLOP
            and not isinstance(snapshot, MarkdownSnapshot)
            and self._checkpoint_store is not None
            and self._gateway.supports_native_dates
        ):
            applied = await self._finish_copy_dates(
                operation_id=operation_id, checkpoint=checkpoint, draft=applied
            )
            checkpoint = self._copy_checkpoint_or_none() or checkpoint
        return checkpoint, applied

    async def _verified_copy_result(
        self,
        *,
        operation_id: uuid.UUID,
        request: DocumentTransformRequest,
        plan: _CopyPlan,
        applied: OutputDraft,
        applied_validation: AppliedValidation,
        findings: list[TransformFinding],
    ) -> DocumentTransformResult:
        checkpoint, outcome, source_sha256 = plan.checkpoint, plan.outcome, plan.source_sha256
        findings = _classify_verified_copy_planner_findings(
            findings,
            planner_finding_count=len(outcome.findings),
            protected_content_preserved=applied_validation.protected_content_preserved,
            structure_preserved=applied_validation.structure_preserved,
        )
        findings = _classify_supported_copy_brand_findings(
            findings,
            supported_brand_applied=applied_validation.supported_brand_applied,
        )
        findings.extend(applied_validation.findings)
        findings = _with_tab_naming_decline(
            findings,
            naming=checkpoint.tab_naming,
        )
        if checkpoint.native_footer is not None and checkpoint.native_footer.coverage is not None:
            findings.extend(
                TransformFinding(
                    code=f"native_footer_{reason}",
                    detail={
                        "custom_footer": "Existing custom footers were preserved on some tabs.",
                        "pageless": "Wiki footers were not added to pageless tabs.",
                        "unsupported_layout": "Wiki footers were not added where tab layout could not be safely verified.",
                    }[reason],
                    severity=FindingSeverity.INFORMATIONAL,
                )
                for reason in sorted(
                    {skip.reason for skip in checkpoint.native_footer.coverage.skipped}
                )
            )
        if checkpoint.native_dates is not None and checkpoint.native_dates.declined_reason:
            findings.append(
                TransformFinding(
                    code="native_date_provider_rejected",
                    detail="Google rejected native date conversion; dates were preserved as text.",
                    severity=FindingSeverity.INFORMATIONAL,
                )
            )
        validation = ValidationSummary(
            source_unchanged=True,
            protected_content_preserved=applied_validation.protected_content_preserved,
            structure_preserved=applied_validation.structure_preserved,
            unsafe_patch_count=sum(
                finding.severity is FindingSeverity.REVIEW
                for finding in findings[: len(outcome.findings)]
            ),
        )
        return DocumentTransformResult(
            promoted_heading_count=sum(role.level == 1 for role in checkpoint.authored_labels),
            header_identity=(
                await self._gateway.capture_header_identity(
                    draft=applied,
                    operation_id=operation_id,
                    managed_headers=checkpoint.managed_headers or {},
                    title=checkpoint.output_name,
                )
                if self._gateway.capture_header_identity is not None
                else None
            ),
            operation_id=operation_id,
            source_sha256=source_sha256,
            output=applied.output,
            mode=request.mode,
            applied_patch_count=outcome.applied_count,
            findings=findings,
            validation=validation,
            model_ids=checkpoint.model_ids,
            tool_versions={
                "unslop_catalog_sha256": UNSLOP_CATALOG_SHA256,
                "unslop_commit": UNSLOP_UPSTREAM_COMMIT,
                "unslop_version": UNSLOP_UPSTREAM_VERSION,
            },
            pipeline_version=PIPELINE_VERSION,
            needs_review=_findings_need_review(findings),
            brand_profile_id=CURRENT_BRAND_MANIFEST.profile_id,
            brand_profile_sha256=CURRENT_BRAND_MANIFEST.sha256,
            deterministic_patch_count=outcome.deterministic_count,
            model_patch_count=outcome.model_count,
            llm_invoked=outcome.llm_invoked,
            output_revision_id=applied.revision_id,
            access_scope="inherited",
        )

    async def _finish_copy_structure(
        self, *, checkpoint: CopyCheckpoint, draft: OutputDraft, source_id: FileId
    ) -> OutputDraft:
        provider = self._gateway.structure_provider
        if provider is None:
            raise OutputVerificationError
        structure = checkpoint.tab_structure
        if structure is None:
            # Do not introduce a new pre-brand stage into a partially completed
            # output, even if a later retry finds that its contents qualify.
            if (
                not isinstance(checkpoint.tab_naming, UnplannedTabNaming)
                or checkpoint.native_footer
                or checkpoint.native_dates
                or confirmed_draft_mutation(draft.mutation)
            ):
                return draft
            structure = await provider.plan(
                document_id=draft.document_id, revision_id=draft.revision_id, source_id=source_id
            )
            if structure is None:
                return draft
            checkpoint = await self._save_copy_checkpoint(
                checkpoint.model_copy(update={"tab_structure": structure})
            )
        if structure.stage is StructureStage.VERIFIED:
            return draft
        if structure.stage is StructureStage.PLANNED:
            structure, body = prepare_tab_creation(structure)
            checkpoint = await self._save_copy_checkpoint(
                checkpoint.model_copy(update={"tab_structure": structure})
            )
            await provider.write(draft.document_id, body)
        if structure.stage is StructureStage.CREATING:
            document = await provider.read(draft.document_id)
            structure = recover_created_tabs(structure, document)
            checkpoint = await self._save_copy_checkpoint(
                checkpoint.model_copy(update={"tab_structure": structure})
            )
        if structure.stage is StructureStage.CREATED:
            structure, body = prepare_content_move(structure)
            checkpoint = await self._save_copy_checkpoint(
                checkpoint.model_copy(update={"tab_structure": structure})
            )
            await provider.write(draft.document_id, body)
        document = await provider.read(draft.document_id)
        if not verify_structure_content(structure, document):
            raise OutputVerificationError
        revision = DocsRevisionId(document["revisionId"])
        if not isinstance(structure, MovingStructureCheckpoint):
            raise OutputVerificationError
        structure = complete_structure(structure, revision)
        await self._save_copy_checkpoint(checkpoint.model_copy(update={"tab_structure": structure}))
        return replace(draft, revision_id=revision)

    async def _finish_copy_dates(
        self, *, operation_id: uuid.UUID, checkpoint: CopyCheckpoint, draft: OutputDraft
    ) -> OutputDraft:
        dates = checkpoint.native_dates
        if dates is None:
            if (
                dates := await self._gateway.plan_copy_dates(draft=draft, operation_id=operation_id)
            ) is None:
                return draft
            checkpoint = await self._save_copy_checkpoint(
                checkpoint.model_copy(update={"native_dates": dates})
            )
        dates = await self._gateway.apply_copy_dates(
            document_id=draft.document_id, checkpoint=dates
        )
        if not dates.complete and dates.declined_reason is None:
            raise OutputVerificationError
        await self._save_copy_checkpoint(checkpoint.model_copy(update={"native_dates": dates}))
        return replace(draft, native_dates=dates, revision_id=dates.revision_id)

    async def _finish_copy_footer(
        self,
        *,
        operation_id: uuid.UUID,
        checkpoint: CopyCheckpoint,
        draft: OutputDraft,
    ) -> OutputDraft:
        footer = checkpoint.native_footer
        if footer is None:
            if (
                footer := await self._gateway.plan_copy_footer(
                    draft=draft, operation_id=operation_id
                )
            ) is None:
                return draft
            checkpoint = await self._save_copy_checkpoint(
                checkpoint.model_copy(update={"native_footer": footer})
            )
        # Two native batches and one persisted transition per bounded tab.
        # Legacy checkpoints never acquire coverage or additional tabs on retry.
        for _ in range(3 * MAX_DOC_TABS):
            if footer_coverage_complete(footer):
                break
            footer = await self._gateway.apply_copy_footer_stage(
                document_id=draft.document_id, checkpoint=footer
            )
            checkpoint = await self._save_copy_checkpoint(
                checkpoint.model_copy(update={"native_footer": footer})
            )
        if not footer_coverage_complete(footer):
            raise OutputVerificationError
        return replace(draft, revision_id=footer.revision_id, native_footer=footer)

    async def _name_copy_tabs(
        self,
        *,
        operation_id: uuid.UUID,
        checkpoint: CopyCheckpoint,
        draft: OutputDraft,
        source_has_native_title: bool,
    ) -> OutputDraft:
        match checkpoint.tab_naming:
            case DeclinedTabNaming() | UnchangedTabNaming():
                return draft
            case AppliedTabNaming(revision_id=revision):
                return replace(draft, revision_id=revision)
            case PlannedTabNaming(checkpoint=naming):
                pass
            case UnplannedTabNaming():
                try:
                    planned_naming = await self._gateway.plan_tab_naming(
                        document_id=draft.document_id,
                        title=checkpoint.source_title,
                        operation_id=operation_id,
                        required_revision_id=draft.revision_id,
                        prefer_document_title=any(
                            role.level == 1 for role in checkpoint.authored_labels
                        )
                        and not source_has_native_title,
                    )
                except UnsupportedTabMetadataError:
                    await self._save_copy_checkpoint(
                        _record_tab_naming(checkpoint, DeclinedTabNaming())
                    )
                    return draft
                if planned_naming is None:
                    await self._save_copy_checkpoint(
                        _record_tab_naming(
                            checkpoint, UnchangedTabNaming(revision_id=draft.revision_id)
                        )
                    )
                    return draft
                naming = planned_naming
                checkpoint = await self._save_copy_checkpoint(
                    _record_tab_naming(checkpoint, PlannedTabNaming(checkpoint=naming))
                )
            case _:
                assert_never(checkpoint.tab_naming)
        try:
            revision = await self._gateway.apply_tab_naming(
                document_id=draft.document_id,
                checkpoint=naming,
            )
        except UnsupportedTabMetadataError:
            await self._save_copy_checkpoint(_record_tab_naming(checkpoint, DeclinedTabNaming()))
            return draft
        await self._save_copy_checkpoint(
            _record_tab_naming(
                checkpoint, AppliedTabNaming(checkpoint=naming, revision_id=revision)
            )
        )
        return replace(draft, revision_id=revision)

    def _copy_checkpoint_or_none(self) -> CopyCheckpoint | None:
        checkpoint = self._checkpoint
        if checkpoint is None:
            return None
        if not isinstance(checkpoint, CopyPlan):
            raise OutputConflictError
        try:
            return CopyCheckpointPayload.model_validate(checkpoint.model_dump()).root
        except ValueError as error:
            raise OutputConflictError from error

    async def _save_copy_checkpoint[T: CopyCheckpoint](self, checkpoint: T) -> T:
        if self._checkpoint_store is None:
            self._checkpoint = checkpoint
            return checkpoint
        if self._task_id is None or self._lease_token is None:
            raise DocumentGatewayError
        self._checkpoint_generation = (
            await self._checkpoint_store.save_document_transform_checkpoint(
                self._task_id,
                lease_token=self._lease_token,
                expected_generation=self._checkpoint_generation,
                checkpoint=checkpoint,
            )
        )
        self._checkpoint = checkpoint
        return checkpoint

    async def _record_copy_resource(self, resource_id: FileId) -> None:
        if self._checkpoint_store is None:
            return
        if self._task_id is None or self._lease_token is None:
            raise DocumentGatewayError
        await self._checkpoint_store.record_resource(
            self._task_id,
            lease_token=self._lease_token,
            resource_id=resource_id,
        )

    async def _complete_verified_copy(
        self,
        *,
        operation_id: uuid.UUID,
        request: DocumentTransformRequest,
        snapshot: SourceSnapshot,
        expected: DocumentIR,
        checkpoint: CopyCheckpoint,
        draft: OutputDraft,
    ) -> DocumentTransformResult:
        result = checkpoint.result
        draft = replace(
            draft, native_footer=checkpoint.native_footer, native_dates=checkpoint.native_dates
        )
        if (
            checkpoint.stage is not CopyCheckpointStage.VERIFIED
            or checkpoint.output is None
            or checkpoint.output_revision_id is None
            or result is None
            or draft.output.file_id != checkpoint.output.file_id
        ):
            raise OutputConflictError
        await self._require_unchanged_drive_source(request, snapshot)
        verification = await self._gateway.verify_output(
            draft=draft,
            source=snapshot,
            expected=expected,
            verify_brand=request.mode is not TransformMode.UNSLOP,
            header_title=checkpoint.output_name,
        )
        revision_id = verification.revision_id
        if (
            not verification.content_preserved
            or not verification.structure_preserved
            or revision_id != checkpoint.output_revision_id
            or (
                request.mode is not TransformMode.UNSLOP
                and verification.brand is BrandVerification.NOT_REQUIRED
            )
        ):
            raise OutputVerificationError
        serialized_result = result.model_dump(mode="json")
        expected_result_sha256 = _json_sha256(serialized_result)
        expected_revision_sha256 = hashlib.sha256(revision_id.encode()).hexdigest()
        if not isinstance(draft.completion, CompletedDraft):
            await self._gateway.complete(
                operation_id=operation_id,
                draft=replace(draft, revision_id=revision_id),
                result=serialized_result,
            )
            recovered = await self._gateway.recover_output(operation_id)
            if recovered is None or recovered.output.file_id != draft.output.file_id:
                raise OutputConflictError
            draft = replace(
                recovered,
                native_footer=checkpoint.native_footer,
                native_dates=checkpoint.native_dates,
            )
        if (
            not isinstance(draft.completion, CompletedDraft)
            or draft.completion.result_sha256 != expected_result_sha256
            or draft.completion.verified_revision_sha256 != expected_revision_sha256
        ):
            raise OutputConflictError
        final_verification = await self._gateway.verify_output(
            draft=draft,
            source=snapshot,
            expected=expected,
            verify_brand=request.mode is not TransformMode.UNSLOP,
            header_title=checkpoint.output_name,
        )
        final_revision = final_verification.revision_id
        if (
            not final_verification.content_preserved
            or not final_verification.structure_preserved
            or final_revision != checkpoint.output_revision_id
            or (
                request.mode is not TransformMode.UNSLOP
                and final_verification.brand is BrandVerification.NOT_REQUIRED
            )
        ):
            raise OutputVerificationError
        if result.header_identity is not None:
            await self._save_copy_checkpoint(
                checkpoint.model_copy(
                    update={
                        "header_finalization": HeaderIdentityFinalization(
                            result_sha256=expected_result_sha256,
                            verified_revision_sha256=expected_revision_sha256,
                        )
                    }
                )
            )
        return result

    async def _execute_in_place(
        self,
        *,
        operation_id: uuid.UUID,
        request: DocumentTransformRequest,
    ) -> DocumentTransformResult:
        if not isinstance(request.source, DriveFileSource):
            raise InPlaceNotAllowedError
        if self._checkpoint_store is None or self._task_id is None or self._lease_token is None:
            raise DocumentGatewayError

        snapshot = await self._gateway.load_drive_source(request.source)
        if not isinstance(snapshot, NativeDocumentSnapshot) or snapshot.parent_folder_id is None:
            raise InPlaceNotAllowedError
        checkpoint = self._resume_in_place_checkpoint(request, request.source, snapshot)
        if checkpoint is not None and checkpoint.stage is InPlaceCheckpointStage.COMPLETE:
            await self._verify_completed_in_place(snapshot, checkpoint)
            return self._in_place_result(
                operation_id=operation_id,
                request=request,
                checkpoint=checkpoint,
                output=DocumentOutput(
                    file_id=request.source.file_id,
                    name=snapshot.title,
                    parent_folder_id=snapshot.parent_folder_id,
                    web_url=snapshot.web_url,
                ),
            )
        inspection = await self._gateway.inspect_in_place(
            snapshot=snapshot,
            title=snapshot.title,
            **(
                {"table_font_plan": checkpoint.table_font_plan}
                if checkpoint is not None and checkpoint.table_font_plan is not None
                else {}
            ),
        )
        if checkpoint is not None and checkpoint.custom_furniture != inspection.custom_furniture:
            raise InPlaceNeedsReviewError
        if checkpoint is not None and checkpoint.header_identity != inspection.header_identity:
            raise OutputConflictError
        if checkpoint is None:
            checkpoint = await self._plan_initial_in_place(
                operation_id=operation_id,
                request=request,
                snapshot=snapshot,
                inspection=inspection,
            )
            if checkpoint.stage is InPlaceCheckpointStage.COMPLETE:
                return self._in_place_result(
                    operation_id=operation_id,
                    request=request,
                    checkpoint=checkpoint,
                    output=DocumentOutput(
                        file_id=request.source.file_id,
                        name=snapshot.title,
                        parent_folder_id=snapshot.parent_folder_id,
                        web_url=snapshot.web_url,
                    ),
                )

        if (
            checkpoint.stage is InPlaceCheckpointStage.HEADERS
            and snapshot.revision_id != checkpoint.current_revision_id
            and _matches_pre_header_checkpoint(snapshot, inspection, checkpoint)
        ):
            checkpoint = await self._save_checkpoint(
                checkpoint.model_copy(update={"current_revision_id": snapshot.revision_id})
            )

        if checkpoint.stage is InPlaceCheckpointStage.HEADERS:
            snapshot, inspection, checkpoint = await self._finish_in_place_headers(
                operation_id=operation_id,
                request=request,
                snapshot=snapshot,
                inspection=inspection,
                checkpoint=checkpoint,
            )
        return await self._finish_in_place_content(
            operation_id=operation_id,
            request=request,
            snapshot=snapshot,
            inspection=inspection,
            checkpoint=checkpoint,
        )

    def _resume_in_place_checkpoint(
        self,
        request: DocumentTransformRequest,
        source: DriveFileSource,
        snapshot: NativeDocumentSnapshot,
    ) -> InPlaceCheckpoint | None:
        checkpoint = self._checkpoint
        if checkpoint is not None and checkpoint.kind != "in_place":
            raise OutputConflictError
        if checkpoint is None and snapshot.modified_time != source.expected_modified_time:
            raise SourceChangedError
        if checkpoint is not None:
            _validate_in_place_contract(checkpoint, source, snapshot)
            _validate_in_place_table_scope(checkpoint, request, snapshot)
            _validate_in_place_layout(checkpoint, snapshot)
            _validate_in_place_fonts(checkpoint, snapshot)
        return checkpoint

    async def _verify_completed_in_place(
        self,
        snapshot: NativeDocumentSnapshot,
        checkpoint: InPlaceCheckpoint,
    ) -> None:
        if snapshot.revision_id != checkpoint.current_revision_id:
            raise InPlaceNeedsReviewError
        if _is_complex_structure_safe_noop(checkpoint):
            if not _matches_complex_structure_safe_noop(
                snapshot,
                await self._gateway.inspect_in_place(snapshot=snapshot, title=snapshot.title),
                checkpoint,
            ):
                raise InPlaceNeedsReviewError
        elif checkpoint.custom_furniture:
            inspection = await self._gateway.inspect_in_place(
                snapshot=snapshot, title=snapshot.title
            )
            if inspection.custom_furniture != checkpoint.custom_furniture or (
                checkpoint.custom_header_titles_required
                and inspection.custom_header_titles_present != checkpoint.custom_header_titles
            ):
                raise InPlaceNeedsReviewError

    async def _finish_in_place_headers(
        self,
        *,
        operation_id: uuid.UUID,
        request: DocumentTransformRequest,
        snapshot: NativeDocumentSnapshot,
        inspection: InPlaceInspection,
        checkpoint: InPlaceCheckpoint,
    ) -> _InPlaceStage:
        stage_result = recover_empty_header_postcondition(
            snapshot, inspection, checkpoint, operation_id
        )
        if stage_result is None:
            stage_result = await self._apply_checkpoint_stage(checkpoint)
        stage_snapshot = NativeDocumentSnapshot(
            title=snapshot.title,
            parent_folder_id=snapshot.parent_folder_id,
            modified_time=snapshot.modified_time,
            revision_id=stage_result.revision_id,
            google_document=stage_result.document,
            web_url=snapshot.web_url,
            access=snapshot.access,
        )
        inspection = await self._verify_in_place_headers(stage_snapshot, stage_result, checkpoint)
        snapshot = stage_snapshot
        original = apply_paragraph_layout(
            apply_native_pagination(_to_ir(stage_snapshot), checkpoint.pagination),
            checkpoint.paragraph_layout,
        )
        original = apply_visual_authority(original, checkpoint.visual_authority_block_ids)
        original = apply_native_font_preservation(original, checkpoint.preserved_font_block_ids)
        transformed = original.replace_blocks(checkpoint.replacements)
        requests = self._content_requests(
            request=request,
            snapshot=stage_snapshot,
            original=original,
            transformed=transformed,
            inspection=inspection,
        )
        if checkpoint.table_font_plan is not None:
            requests.extend(table_font_requests(checkpoint.table_font_plan))
        checkpoint = transition_in_place(
            checkpoint,
            stage=InPlaceCheckpointStage.CONTENT,
            current_revision_id=stage_result.revision_id,
            marker_name=_in_place_marker(operation_id, "content", requests),
            marker_range=inspection.marker_range,
            mutation_sha256=mutation_sha256(requests),
            requests=requests,
            headers={str(header.tab_id): str(header.header_id) for header in inspection.headers},
        )
        checkpoint = await self._save_checkpoint(checkpoint)
        return _InPlaceStage(snapshot, inspection, checkpoint)

    async def _verify_in_place_headers(
        self,
        stage_snapshot: NativeDocumentSnapshot,
        stage_result: InPlaceStageResult,
        checkpoint: InPlaceCheckpoint,
    ) -> InPlaceInspection:
        try:
            inspection = await self._gateway.inspect_in_place(
                snapshot=stage_snapshot,
                title=stage_snapshot.title,
                **(
                    {"table_font_plan": checkpoint.table_font_plan}
                    if checkpoint.table_font_plan is not None
                    else {}
                ),
            )
        except InPlaceNeedsReviewError as exc:
            raise InPlacePostMutationVerificationError from exc
        header_expected = _to_ir(stage_snapshot).replace_blocks({})
        try:
            header_verification = await self._gateway.verify_in_place(
                document=stage_result.document,
                title=stage_snapshot.title,
                expected=header_expected,
                structural_sha256=checkpoint.structural_sha256,
                protected_structure_sha256=checkpoint.protected_structure_sha256,
                verify_brand=False,
                custom_furniture=checkpoint.custom_furniture,
                custom_header_titles=checkpoint.custom_header_titles,
                table_font_plan=checkpoint.table_font_plan,
            )
        except InPlaceNeedsReviewError as exc:
            raise InPlacePostMutationVerificationError from exc
        if not (header_verification.content_preserved and header_verification.structure_preserved):
            raise InPlacePostMutationVerificationError
        if checkpoint.native_font_proof is not None and not verify_native_font_proof(
            stage_result.document,
            checkpoint.native_font_proof,
            preserved_block_ids=_preserved_block_ids(checkpoint),
            diagnostic_stage="headers",
            font_policy=NativeFontVerificationPolicy(
                preserved_family_block_ids=checkpoint.preserved_font_block_ids,
            ),
        ):
            raise InPlacePostMutationVerificationError
        if not verify_paragraph_layout(
            stage_result.document, checkpoint.paragraph_layout, applied=False
        ):
            raise InPlacePostMutationVerificationError
        if (
            header_expected.semantic_sha256 != checkpoint.original_semantic_sha256
            or inspection.body_sha256 != checkpoint.body_sha256
            or inspection.header_safe_sha256 != checkpoint.header_safe_sha256
        ):
            raise InPlacePostMutationVerificationError
        if inspection.missing_header_tab_ids or inspection.unknown_header_tab_ids:
            raise InPlacePostMutationVerificationError
        if inspection.custom_furniture != checkpoint.custom_furniture:
            raise InPlacePostMutationVerificationError
        return inspection

    async def _finish_in_place_content(
        self,
        *,
        operation_id: uuid.UUID,
        request: DocumentTransformRequest,
        snapshot: NativeDocumentSnapshot,
        inspection: InPlaceInspection,
        checkpoint: InPlaceCheckpoint,
    ) -> DocumentTransformResult:
        if not isinstance(
            checkpoint,
            (ContentInPlaceCheckpoint, NoopContentInPlaceCheckpoint, MetadataInPlaceCheckpoint),
        ):
            raise DocumentGatewayError
        match checkpoint:
            case NoopContentInPlaceCheckpoint():
                checkpoint = await self._save_checkpoint(
                    transition_in_place(
                        checkpoint,
                        stage=InPlaceCheckpointStage.METADATA,
                        current_revision_id=checkpoint.current_revision_id,
                        requests=[],
                        marker_name=None,
                        marker_range=None,
                        mutation_sha256=None,
                    )
                )
                checkpoint = await self._name_in_place_tabs(
                    operation_id=operation_id,
                    request=request,
                    checkpoint=checkpoint,
                )
                checkpoint = await self._save_checkpoint(
                    transition_in_place(
                        checkpoint,
                        stage=InPlaceCheckpointStage.COMPLETE,
                        current_revision_id=checkpoint.current_revision_id,
                        requests=[],
                        marker_name=None,
                        marker_range=None,
                        mutation_sha256=None,
                    )
                )
                return self._in_place_result(
                    operation_id=operation_id,
                    request=request,
                    checkpoint=checkpoint,
                    output=inspection.output,
                )
            case ContentInPlaceCheckpoint() | MetadataInPlaceCheckpoint():
                pass
            case _:
                assert_never(checkpoint)
        before_content = apply_native_font_preservation(
            apply_visual_authority(
                apply_paragraph_layout(_to_ir(snapshot), checkpoint.paragraph_layout),
                checkpoint.visual_authority_block_ids,
            ),
            checkpoint.preserved_font_block_ids,
        )
        expected_content = apply_native_pagination(
            before_content.replace_blocks(checkpoint.replacements), checkpoint.pagination
        )
        if expected_content.semantic_sha256 != checkpoint.expected_semantic_sha256:
            raise InPlaceNeedsReviewError
        match checkpoint:
            case ContentInPlaceCheckpoint():
                stage_result = await self._apply_checkpoint_stage(checkpoint)
            case MetadataInPlaceCheckpoint():
                stage_result = InPlaceStageResult(snapshot.revision_id, snapshot.google_document)
            case _:
                assert_never(checkpoint)
        await self._verify_in_place_content(
            request=request,
            snapshot=snapshot,
            checkpoint=checkpoint,
            expected_content=expected_content,
            stage_result=stage_result,
        )
        match checkpoint:
            case ContentInPlaceCheckpoint():
                checkpoint = await self._save_checkpoint(
                    transition_in_place(
                        checkpoint,
                        stage=InPlaceCheckpointStage.METADATA,
                        current_revision_id=stage_result.revision_id,
                        requests=[],
                        marker_name=None,
                        marker_range=None,
                        mutation_sha256=None,
                    )
                )
            case MetadataInPlaceCheckpoint():
                checkpoint = checkpoint.model_copy(
                    update={"current_revision_id": stage_result.revision_id}
                )
            case _:
                assert_never(checkpoint)
        checkpoint = await self._name_in_place_tabs(
            operation_id=operation_id,
            request=request,
            checkpoint=checkpoint,
        )
        checkpoint = await self._save_checkpoint(
            transition_in_place(
                checkpoint,
                stage=InPlaceCheckpointStage.COMPLETE,
                current_revision_id=checkpoint.current_revision_id,
                requests=[],
                marker_name=None,
                marker_range=None,
                mutation_sha256=None,
            )
        )
        return self._in_place_result(
            operation_id=operation_id,
            request=request,
            checkpoint=checkpoint,
            output=inspection.output,
        )

    async def _verify_in_place_content(
        self,
        *,
        request: DocumentTransformRequest,
        snapshot: NativeDocumentSnapshot,
        checkpoint: InPlaceCheckpoint,
        expected_content: DocumentIR,
        stage_result: InPlaceStageResult,
    ) -> None:
        try:
            verification = await self._gateway.verify_in_place(
                document=stage_result.document,
                title=snapshot.title,
                expected=expected_content,
                structural_sha256=checkpoint.structural_sha256,
                protected_structure_sha256=checkpoint.protected_structure_sha256,
                verify_brand=request.mode is not TransformMode.UNSLOP,
                custom_furniture=checkpoint.custom_furniture,
                custom_header_titles=checkpoint.custom_header_titles,
                table_font_plan=checkpoint.table_font_plan,
            )
        except InPlaceNeedsReviewError as exc:
            raise InPlacePostMutationVerificationError from exc
        if checkpoint.table_font_plan is not None and not table_font_proof_matches(
            stage_result.document, checkpoint.table_font_plan, applied=True
        ):
            raise InPlacePostMutationVerificationError
        if not (
            verification.content_preserved
            and verification.structure_preserved
            and verification.brand.acceptable(required=request.mode is not TransformMode.UNSLOP)
        ):
            raise InPlacePostMutationVerificationError
        if not verify_paragraph_layout(
            stage_result.document, checkpoint.paragraph_layout, applied=True
        ):
            raise InPlacePostMutationVerificationError
        if checkpoint.native_font_proof is not None and not verify_native_font_proof(
            _font_proof_document(stage_result.document, checkpoint, applied=True),
            checkpoint.native_font_proof,
            preserved_block_ids=_preserved_block_ids(checkpoint),
            diagnostic_stage="content",
            font_policy=NativeFontVerificationPolicy(
                require_target_family=True,
                preserved_family_block_ids=checkpoint.preserved_font_block_ids,
            ),
        ):
            raise InPlacePostMutationVerificationError

    async def _name_in_place_tabs(
        self,
        *,
        operation_id: uuid.UUID,
        request: DocumentTransformRequest,
        checkpoint: InPlaceCheckpoint,
    ) -> InPlaceCheckpoint:
        if request.mode is TransformMode.UNSLOP:
            return checkpoint
        match checkpoint.tab_naming:
            case DeclinedTabNaming() | UnchangedTabNaming():
                return checkpoint
            case AppliedTabNaming(revision_id=revision):
                return checkpoint.model_copy(update={"current_revision_id": revision})
            case PlannedTabNaming(checkpoint=naming):
                pass
            case UnplannedTabNaming():
                try:
                    planned_naming = await self._gateway.plan_tab_naming(
                        document_id=checkpoint.document_id,
                        title=checkpoint.source_title,
                        operation_id=operation_id,
                        required_revision_id=checkpoint.current_revision_id,
                    )
                except UnsupportedTabMetadataError:
                    return await self._save_checkpoint(
                        _record_tab_naming(checkpoint, DeclinedTabNaming())
                    )
                if planned_naming is None:
                    return await self._save_checkpoint(
                        _record_tab_naming(
                            checkpoint,
                            UnchangedTabNaming(revision_id=checkpoint.current_revision_id),
                        )
                    )
                naming = planned_naming
                checkpoint = await self._save_checkpoint(
                    _record_tab_naming(checkpoint, PlannedTabNaming(checkpoint=naming))
                )
            case _:
                assert_never(checkpoint.tab_naming)
        try:
            revision = await self._gateway.apply_tab_naming(
                document_id=checkpoint.document_id,
                checkpoint=naming,
            )
        except UnsupportedTabMetadataError:
            return await self._save_checkpoint(_record_tab_naming(checkpoint, DeclinedTabNaming()))
        return await self._save_checkpoint(
            _record_tab_naming(
                checkpoint, AppliedTabNaming(checkpoint=naming, revision_id=revision)
            )
        )

    async def _plan_initial_in_place(
        self,
        *,
        operation_id: uuid.UUID,
        request: DocumentTransformRequest,
        snapshot: NativeDocumentSnapshot,
        inspection: InPlaceInspection,
    ) -> InPlaceCheckpoint:
        source = request.source
        if not isinstance(source, DriveFileSource):
            raise InPlaceNotAllowedError
        plan = await self._prepare_in_place_plan(request, snapshot)
        original, outcome = plan.original, plan.outcome
        pagination, visual_ids = plan.pagination, plan.visual_ids
        preserved_findings = plan.preserved_findings
        branded = request.mode is not TransformMode.UNSLOP
        _require_in_place_brand(inspection, branded=branded)
        replacements = {
            block.id: transformed.text
            for block, transformed in zip(original.blocks, outcome.document.blocks, strict=True)
            if block.text != transformed.text
        }
        if pagination and (
            replacements or (branded and not inspection.brand.acceptable(required=True))
        ):
            # Existing-only recognition is a no-op contract, not authority to
            # reinterpret a partially edited layout or move its spacer ranges.
            raise InPlaceNeedsReviewError
        commands = self._initial_in_place_requests(
            request=request,
            snapshot=snapshot,
            plan=plan,
            inspection=inspection,
            replacements=replacements,
        )
        table_scope = await self._table_font_scope(
            request=request,
            snapshot=snapshot,
            original=original,
            transformed=outcome.document,
            inspection=inspection,
        )
        match commands:
            case _InitialHeaders():
                pass
            case _InitialContent(first_request=first, remaining_requests=remaining):
                commands = _initial_content([first, *remaining, *table_scope.requests])
            case _InitialNoop():
                commands = _initial_content(table_scope.requests)
            case _:
                assert_never(commands)
        if not isinstance(commands, _InitialNoop) and inspection.marker_range is None:
            logger.info(
                "document in-place preflight checks={checks}",
                checks={"in_place_missing_marker": True},
            )
            raise InPlaceNeedsReviewError
        try:
            native_font_proof = capture_native_font_proof(
                snapshot.google_document,
                original,
                transformed=outcome.document,
                target_font_family=self._brand.font_family if branded else None,
                preserved_family_block_ids=plan.preserved_font_ids,
                visual_authority=NativeVisualAuthoritySelection(visual_ids),
            )
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as error:
            raise InPlaceNeedsReviewError from error
        if preserved_findings is None:
            return await self._complete_complex_structure_safe_noop(
                source=source,
                snapshot=snapshot,
                inspection=inspection,
                original=original,
                outcome=outcome,
                pagination=pagination,
                visual_ids=visual_ids,
                preserved_font_ids=plan.preserved_font_ids,
                branded=branded,
            )
        checkpoint = self._initial_in_place_checkpoint(
            operation_id=operation_id,
            source=source,
            snapshot=snapshot,
            inspection=inspection,
            plan=plan,
            mutations=_InPlaceMutationPlan(
                commands, replacements, table_scope, native_font_proof, branded
            ),
            preserved_findings=preserved_findings,
        )
        return await self._save_checkpoint(checkpoint)

    def _initial_in_place_checkpoint(
        self,
        *,
        operation_id: uuid.UUID,
        source: DriveFileSource,
        snapshot: NativeDocumentSnapshot,
        inspection: InPlaceInspection,
        plan: _InPlacePlan,
        mutations: _InPlaceMutationPlan,
        preserved_findings: tuple[TransformFinding, ...],
    ) -> InPlaceCheckpoint:
        original, outcome = plan.original, plan.outcome
        pagination, visual_ids = plan.pagination, plan.visual_ids
        preserved_font_ids, paragraph_layout = plan.preserved_font_ids, plan.paragraph_layout
        commands, replacements, table_scope, native_font_proof, branded = mutations
        match commands:
            case _InitialHeaders(first_request=first, remaining_requests=remaining):
                stage = InPlaceCheckpointStage.HEADERS
                requests = [first, *remaining]
            case _InitialContent(first_request=first, remaining_requests=remaining):
                stage = InPlaceCheckpointStage.CONTENT
                requests = [first, *remaining]
            case _InitialNoop():
                stage = InPlaceCheckpointStage.CONTENT
                requests = []
            case _:
                assert_never(commands)
        return InPlaceCheckpointPayload.model_validate(
            {
                "visual_authority_block_ids": tuple(NativeFontBlockId(item) for item in visual_ids),
                "preserved_font_block_ids": tuple(
                    NativeFontBlockId(item) for item in preserved_font_ids
                ),
                "paragraph_layout": paragraph_layout,
                "table_font_plan": table_scope.plan,
                "native_font_proof": native_font_proof,
                "custom_furniture": inspection.custom_furniture,
                "custom_header_titles": tuple(
                    dict.fromkeys(
                        (
                            *inspection.custom_header_titles_present,
                            *inspection.custom_header_title_targets,
                        )
                    )
                )
                if branded
                else inspection.custom_header_titles_present,
                "custom_header_title_targets": inspection.custom_header_title_targets
                if branded
                else (),
                "custom_header_titles_required": branded
                and bool(any(binding.header_ids for binding in inspection.custom_furniture)),
                "pagination": pagination,
                "header_identity": inspection.header_identity,
                "document_id": source.file_id,
                "source_title": snapshot.title,
                "source_sha256": _source_sha256(snapshot, original),
                "source_modified_time": source.expected_modified_time,
                "brand_profile_id": CURRENT_BRAND_MANIFEST.profile_id,
                "brand_profile_sha256": CURRENT_BRAND_MANIFEST.sha256,
                "pipeline_version": PIPELINE_VERSION,
                "request_builder_version": IN_PLACE_REQUEST_BUILDER_VERSION,
                "unslop_catalog_sha256": UNSLOP_CATALOG_SHA256,
                "original_semantic_sha256": original.semantic_sha256,
                "expected_semantic_sha256": outcome.document.semantic_sha256,
                "structural_sha256": inspection.structural_sha256,
                "protected_structure_sha256": table_scope.protected_sha256,
                "body_sha256": inspection.body_sha256,
                "header_safe_sha256": inspection.header_safe_sha256,
                "source_revision_id": snapshot.revision_id,
                "current_revision_id": snapshot.revision_id,
                "stage": stage,
                "marker_name": _in_place_marker(operation_id, stage.value, requests)
                if requests
                else None,
                "marker_range": inspection.marker_range if requests else None,
                "mutation_sha256": mutation_sha256(requests) if requests else None,
                "requests": requests,
                "replacements": replacements,
                "findings": _in_place_preservation_findings(
                    plan, preserved_findings, table_scope, inspection, branded=branded
                ),
                "applied_patch_count": outcome.applied_count,
                "deterministic_patch_count": outcome.deterministic_count,
                "model_patch_count": outcome.model_count,
                "llm_invoked": outcome.llm_invoked,
                "model_ids": [ModelId(value) for value in self._generator.model_ids]
                if outcome.llm_invoked
                else [],
                "headers": {
                    str(header.tab_id): str(header.header_id) for header in inspection.headers
                },
                "preserved_headers": {
                    str(header.tab_id): str(header.header_id)
                    for header in inspection.preserved_headers
                },
                "changed": bool(requests),
            }
        ).root

    async def _prepare_in_place_plan(
        self,
        request: DocumentTransformRequest,
        snapshot: NativeDocumentSnapshot,
    ) -> _InPlacePlan:
        original = _to_ir(snapshot)
        pagination = existing_native_pagination(snapshot.google_document, original)
        original = apply_native_pagination(original, pagination)
        visual_ids = (
            visual_authority_block_ids(snapshot.google_document, original)
            if request.mode is not TransformMode.UNSLOP
            else ()
        )
        original = apply_visual_authority(original, visual_ids)
        outcome = await self._planner.transform(
            apply_visual_authority(original, visual_ids, planner=True), request
        )
        outcome = _in_place_visual_outcome(original, outcome, visual_ids)
        try:
            paragraph_layout = (
                capture_paragraph_layout(snapshot.google_document, original, outcome.document)
                if request.mode is not TransformMode.UNSLOP
                else ()
            )
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as error:
            raise InPlaceNeedsReviewError from error
        original = apply_paragraph_layout(original, paragraph_layout)
        outcome = replace(
            outcome, document=apply_paragraph_layout(outcome.document, paragraph_layout)
        )
        if pagination:
            outcome = replace(
                outcome, document=apply_native_pagination(outcome.document, pagination)
            )
        preserved_font_ids = (
            preserved_native_font_blocks(
                bulletless_document(snapshot.google_document), original, outcome.document
            )
            if request.mode is not TransformMode.UNSLOP
            else ()
        )
        exact_ids = (
            exactly_preserved_plain_blocks(original, snapshot.google_document)
            if request.mode is not TransformMode.UNSLOP
            else ()
        )
        preserved_font_ids = tuple(dict.fromkeys((*preserved_font_ids, *visual_ids, *exact_ids)))
        original = apply_native_font_preservation(original, preserved_font_ids)
        outcome = replace(
            outcome, document=apply_native_font_preservation(outcome.document, preserved_font_ids)
        )
        _preflight_native_mutation_budget(
            request=request,
            snapshot=snapshot,
            original=original,
            transformed=outcome.document,
            brand=self._brand,
        )
        preserved_findings = preserved_native_findings(
            original=original,
            transformed=outcome.document,
            findings=outcome.findings,
            native_document=snapshot.google_document,
            mode=request.mode,
        )
        return _InPlacePlan(
            original,
            outcome,
            pagination,
            visual_ids,
            preserved_font_ids,
            paragraph_layout,
            preserved_findings,
        )

    def _initial_in_place_requests(
        self,
        *,
        request: DocumentTransformRequest,
        snapshot: NativeDocumentSnapshot,
        plan: _InPlacePlan,
        inspection: InPlaceInspection,
        replacements: dict[str, str],
    ) -> _InitialCommands:
        original, outcome = plan.original, plan.outcome
        branded = request.mode is not TransformMode.UNSLOP
        if branded and inspection.brand.acceptable(required=True) and not replacements:
            return _InitialNoop()
        if branded and inspection.missing_header_tab_ids:
            requests = [
                {
                    "createHeader": {
                        "type": "DEFAULT",
                        "sectionBreakLocation": {"index": 0, "tabId": tab_id},
                    }
                }
                for tab_id in inspection.missing_header_tab_ids
            ]
            first, *remaining = requests
            return _InitialHeaders(first, tuple(remaining))
        requests = self._content_requests(
            request=request,
            snapshot=snapshot,
            original=original,
            transformed=outcome.document,
            inspection=inspection,
        )
        return _initial_content(requests)

    async def _complete_complex_structure_safe_noop(
        self,
        *,
        source: DriveFileSource,
        snapshot: NativeDocumentSnapshot,
        inspection: InPlaceInspection,
        original: DocumentIR,
        outcome: TransformOutcome,
        pagination: tuple[NativePaginationRule, ...],
        visual_ids: tuple[str, ...],  # sarj-noqa: SARJ093 -- Raw id predates 9.590.0.
        preserved_font_ids: tuple[str, ...],
        branded: bool,
    ) -> InPlaceCheckpoint:
        try:
            paragraph_layout = capture_paragraph_layout(
                snapshot.google_document, original, original
            )
            native_font_proof = capture_native_font_proof(
                snapshot.google_document,
                original,
                target_font_family=self._brand.font_family if branded else None,
                transformed=original,
                preserved_family_block_ids=preserved_font_ids,
                visual_authority=NativeVisualAuthoritySelection(visual_ids),
            )
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as error:
            raise InPlaceNeedsReviewError from error
        final_snapshot = await self._gateway.load_drive_source(source)
        if not isinstance(final_snapshot, NativeDocumentSnapshot):
            raise InPlaceNeedsReviewError
        final_inspection = await self._gateway.inspect_in_place(
            snapshot=final_snapshot, title=final_snapshot.title
        )
        checkpoint = CompletedInPlaceCheckpoint(
            visual_authority_block_ids=tuple(NativeFontBlockId(item) for item in visual_ids),
            preserved_font_block_ids=tuple(NativeFontBlockId(item) for item in preserved_font_ids),
            paragraph_layout=paragraph_layout,
            native_font_proof=native_font_proof,
            custom_furniture=inspection.custom_furniture,
            custom_header_titles=inspection.custom_header_titles_present,
            custom_header_title_targets=(),
            custom_header_titles_required=branded
            and bool(any(binding.header_ids for binding in inspection.custom_furniture)),
            pagination=pagination,
            header_identity=inspection.header_identity,
            document_id=source.file_id,
            source_title=snapshot.title,
            source_sha256=_source_sha256(snapshot, original),
            source_modified_time=source.expected_modified_time,
            brand_profile_id=CURRENT_BRAND_MANIFEST.profile_id,
            brand_profile_sha256=CURRENT_BRAND_MANIFEST.sha256,
            pipeline_version=PIPELINE_VERSION,
            request_builder_version=IN_PLACE_REQUEST_BUILDER_VERSION,
            unslop_catalog_sha256=UNSLOP_CATALOG_SHA256,
            original_semantic_sha256=original.semantic_sha256,
            expected_semantic_sha256=original.semantic_sha256,
            structural_sha256=inspection.structural_sha256,
            protected_structure_sha256=inspection.protected_structure_sha256,
            body_sha256=inspection.body_sha256,
            header_safe_sha256=inspection.header_safe_sha256,
            source_revision_id=snapshot.revision_id,
            current_revision_id=snapshot.revision_id,
            stage=InPlaceCheckpointStage.COMPLETE,
            replacements={},
            findings=_complex_structure_safe_noop_findings(
                visual_ids=visual_ids,
                font_policy=NativeFontVerificationPolicy(
                    preserved_family_block_ids=preserved_font_ids
                ),
                paragraph_layout=paragraph_layout,
            ),
            applied_patch_count=0,
            deterministic_patch_count=0,
            model_patch_count=0,
            llm_invoked=outcome.llm_invoked,
            model_ids=[ModelId(value) for value in self._generator.model_ids]
            if outcome.llm_invoked
            else [],
            headers={str(header.tab_id): str(header.header_id) for header in inspection.headers},
            preserved_headers={
                str(header.tab_id): str(header.header_id) for header in inspection.preserved_headers
            },
            changed=False,
        )
        if final_inspection != inspection or not _matches_complex_structure_safe_noop(
            final_snapshot, final_inspection, checkpoint
        ):
            raise InPlaceNeedsReviewError
        logger.info(
            "document in-place preflight checks={checks}",
            checks={"in_place_complex_structure_preserved": True},
        )
        return await self._save_checkpoint(checkpoint)

    async def _table_font_scope(
        self,
        *,
        request: DocumentTransformRequest,
        snapshot: NativeDocumentSnapshot,
        original: DocumentIR,
        transformed: DocumentIR,
        inspection: InPlaceInspection,
    ) -> _TableFontScope:
        empty = _TableFontScope(None, inspection.protected_structure_sha256, [], [])
        if request.mode is not TransformMode.FORMAT:
            return empty
        preserved = empty._replace(
            findings=[
                TransformFinding(
                    code="table_font_preserved",
                    detail="Table typography and geometry were preserved unchanged because a safe, bounded table restyle could not be proved.",
                    severity=FindingSeverity.INFORMATIONAL,
                )
            ]
        )
        try:
            candidate = plan_table_fonts(
                snapshot.google_document,
                list_font_anchors(original),
                script_font_anchors(original),
                ruled_heading_styles(original, self._brand),
                authored_size_font_anchors(original),
                code_block_starts=code_block_anchors(original),
                script_list_starts=script_list_anchors(original),
            )
        except KeyError, IndexError, TypeError, ValueError, AttributeError, SourceTooLargeError:
            return preserved
        if not (
            candidate.tables
            or candidate.lists
            or candidate.paragraphs
            or candidate.headings
            or candidate.code_blocks
            or candidate.blank_spacers
        ):
            return preserved if candidate.skipped_paragraphs else empty
        if _body_edit_moves_table_indexes(original, transformed):
            return preserved
        requests = table_font_requests(candidate)
        if len(requests) > _MAX_TABLE_STYLE_REQUESTS:
            return preserved
        try:
            mutation_sha256(requests)
            planned = await self._gateway.inspect_in_place(
                snapshot=snapshot, title=snapshot.title, table_font_plan=candidate
            )
        except SourceTooLargeError, InPlaceNeedsReviewError:
            return preserved
        detail = (
            _table_scope_detail(candidate)
            if candidate.tables
            else "List items were set in the Sarj font; wording, emphasis, links and bullets were preserved."
            if candidate.lists
            else ""
        )
        if candidate.tables and candidate.lists:
            detail += " List items were set in the Sarj font."
        detail += _body_scope_detail(candidate)
        detail += _heading_scope_detail(candidate)
        if candidate.skipped_paragraphs:
            detail += " Code, non-Latin script and rich table content kept their original fonts."
        return _TableFontScope(
            candidate,
            planned.protected_structure_sha256,
            requests,
            [
                TransformFinding(
                    code="table_font_scope",
                    detail=detail.strip(),
                    severity=FindingSeverity.INFORMATIONAL,
                )
            ],
        )

    def _content_requests(
        self,
        *,
        request: DocumentTransformRequest,
        snapshot: NativeDocumentSnapshot,
        original: DocumentIR,
        transformed: DocumentIR,
        inspection: InPlaceInspection,
    ) -> list[dict[str, Any]]:
        if request.mode is TransformMode.UNSLOP:
            return build_copy_text_mutations(original, transformed)
        requests = build_copy_mutations(
            original,
            transformed,
            profile=self._brand,
            headers=inspection.headers,
            logo_uri=inspection.logo_uri,
        )
        requests[:0] = title_only_header_clear_requests(inspection.title_only_headers)
        requests.extend(
            build_custom_header_title_requests(
                snapshot.title,
                profile=self._brand,
                headers=inspection.custom_header_title_targets,
            )
        )
        preserved_tabs = {binding.tab_id for binding in inspection.custom_furniture}
        requests = filter_redundant_native_fonts(
            requests,
            document=snapshot.google_document,
            original=original,
            transformed=transformed,
            font_family=self._brand.font_family,
        )
        requests = defend_native_font_requests(
            requests,
            document=bulletless_document(snapshot.google_document),
            original=original,
            transformed=transformed,
        )
        requests = preserve_in_place_native_list_text_styles(
            requests, original=original, transformed=transformed
        )
        return [
            item
            for item in requests
            if item.get("updateDocumentStyle", {}).get("tabId") not in preserved_tabs
        ]

    async def _apply_checkpoint_stage(self, checkpoint: InPlaceCheckpoint) -> InPlaceStageResult:
        if not isinstance(checkpoint, InPlaceMutation):
            raise DocumentGatewayError
        if not paragraph_layout_requests_safe(checkpoint.requests, checkpoint.paragraph_layout):
            raise OutputConflictError
        allowed_header_requests = (
            tuple(
                build_custom_header_title_requests(
                    checkpoint.source_title,
                    profile=self._brand,
                    headers=checkpoint.custom_header_title_targets,
                )
            )
            if checkpoint.stage is InPlaceCheckpointStage.CONTENT
            else ()
        )
        if not custom_furniture_requests_safe(
            checkpoint.requests,
            checkpoint.custom_furniture,
            allowed_header_requests=allowed_header_requests,
        ):
            raise OutputConflictError
        if checkpoint.mutation_sha256 != mutation_sha256(checkpoint.requests):
            raise OutputConflictError
        return await self._gateway.apply_in_place_stage(
            document_id=checkpoint.document_id,
            required_revision_id=DocsRevisionId(checkpoint.current_revision_id),
            marker_name=checkpoint.marker_name,
            marker_range=checkpoint.marker_range,
            requests=checkpoint.requests,
        )

    async def _save_checkpoint(self, checkpoint: InPlaceCheckpoint) -> InPlaceCheckpoint:
        if self._checkpoint_store is None or self._task_id is None or self._lease_token is None:
            raise DocumentGatewayError
        self._checkpoint_generation = (
            await self._checkpoint_store.save_document_transform_checkpoint(
                self._task_id,
                lease_token=self._lease_token,
                expected_generation=self._checkpoint_generation,
                checkpoint=checkpoint,
            )
        )
        self._checkpoint = checkpoint
        return checkpoint

    @staticmethod
    def _in_place_result(
        *,
        operation_id: uuid.UUID,
        request: DocumentTransformRequest,
        checkpoint: InPlaceCheckpoint,
        output: DocumentOutput,
    ) -> DocumentTransformResult:
        findings = _with_tab_naming_decline(
            checkpoint.findings,
            naming=checkpoint.tab_naming,
        )
        return DocumentTransformResult(
            operation_id=operation_id,
            source_sha256=checkpoint.source_sha256,
            output=output,
            mode=request.mode,
            applied_patch_count=checkpoint.applied_patch_count,
            findings=findings,
            validation=ValidationSummary(
                source_unchanged=True,
                protected_content_preserved=True,
                structure_preserved=True,
                unsafe_patch_count=0,
            ),
            model_ids=checkpoint.model_ids,
            tool_versions={
                "unslop_catalog_sha256": UNSLOP_CATALOG_SHA256,
                "unslop_commit": UNSLOP_UPSTREAM_COMMIT,
                "unslop_version": UNSLOP_UPSTREAM_VERSION,
            },
            pipeline_version=PIPELINE_VERSION,
            needs_review=_findings_need_review(findings),
            brand_profile_id=CURRENT_BRAND_MANIFEST.profile_id,
            brand_profile_sha256=CURRENT_BRAND_MANIFEST.sha256,
            deterministic_patch_count=checkpoint.deterministic_patch_count,
            model_patch_count=checkpoint.model_patch_count,
            llm_invoked=checkpoint.llm_invoked,
            output_strategy=OutputStrategy.IN_PLACE,
            changed=checkpoint.changed,
            source_revision_id=checkpoint.source_revision_id,
            output_revision_id=checkpoint.current_revision_id,
        )

    async def _require_unchanged_drive_source(
        self,
        request: DocumentTransformRequest,
        snapshot: SourceSnapshot,
    ) -> None:
        if not isinstance(request.source, DriveFileSource):
            return
        unchanged = await self._gateway.source_is_unchanged(
            request.source,
            expected_modified_time=request.source.expected_modified_time,
            expected_revision_id=snapshot.revision_id
            if isinstance(snapshot, NativeDocumentSnapshot)
            else None,
            expected_parent_folder_id=snapshot.parent_folder_id,
        )
        if not unchanged:
            raise SourceChangedError

    async def _validate_applied_output(
        self,
        *,
        request: DocumentTransformRequest,
        snapshot: SourceSnapshot,
        expected: DocumentIR,
        draft: OutputDraft,
        header_title: str,
    ) -> AppliedValidation:
        verification = await self._gateway.verify_output(
            draft=draft,
            source=snapshot,
            expected=expected,
            verify_brand=request.mode is not TransformMode.UNSLOP,
            header_title=header_title,
        )
        if (
            not verification.content_preserved
            or not verification.structure_preserved
            or (
                request.mode is not TransformMode.UNSLOP
                and verification.brand is BrandVerification.NOT_REQUIRED
            )
        ):
            raise OutputVerificationError
        findings: list[TransformFinding] = []
        match verification.brand:
            case BrandVerification.MISMATCH | BrandVerification.SUPPORTED:
                findings.append(
                    TransformFinding(
                        code=(
                            "custom_furniture_preserved"
                            if (verification.brand is BrandVerification.SUPPORTED)
                            else "post_write_brand_mismatch"
                        ),
                        detail=(
                            "Supported formatting was applied while preserved authored visual treatment or custom furniture was retained. Complete Sarj branding was not applied."
                            if (verification.brand is BrandVerification.SUPPORTED)
                            else "Output did not contain the complete pinned Sarj brand treatment"
                        ),
                        severity=(
                            FindingSeverity.INFORMATIONAL
                            if (verification.brand is BrandVerification.SUPPORTED)
                            else FindingSeverity.REVIEW
                        ),
                    )
                )
            case BrandVerification.FULL | BrandVerification.NOT_REQUIRED:
                pass
            case _:
                assert_never(verification.brand)
        return AppliedValidation(
            protected_content_preserved=verification.content_preserved,
            structure_preserved=verification.structure_preserved,
            supported_brand_applied=(verification.brand is BrandVerification.SUPPORTED),
            findings=tuple(findings),
            revision_id=verification.revision_id,
        )

    async def _load_source(self, request: DocumentTransformRequest) -> SourceSnapshot:
        source = request.source
        match source:
            case DriveFileSource():
                snapshot = await self._gateway.load_drive_source(source)
                if snapshot.modified_time != source.expected_modified_time:
                    raise SourceChangedError
                return snapshot
            case _:
                pass
        return MarkdownSnapshot(
            title=source.name,
            parent_folder_id=source.destination_folder_id,
            modified_time=None,
            markdown=source.content,
        )

    async def _create_output(
        self,
        *,
        operation_id: uuid.UUID,
        request: DocumentTransformRequest,
        snapshot: SourceSnapshot,
        source_sha256: str,
        original: DocumentIR,
        transformed: DocumentIR,
        output_name: str | None = None,
    ) -> OutputDraft:
        output_name = output_name or _copy_output_name(request, original)
        imported_docx = None
        if isinstance(snapshot, MarkdownSnapshot):
            imported_docx = render_markdown_docx(
                rewrite_markdown(snapshot.markdown, original, transformed),
                title=snapshot.title,
                header_title=output_name,
                logo_bytes=self._logo_bytes,
                branded=request.mode is not TransformMode.UNSLOP,
                compact_single_paragraph=snapshot.compact_markdown,
            )
        if isinstance(request.source, DriveFileSource):
            if snapshot.media_type != "application/vnd.google-apps.document":
                return await self._gateway.create_from_drive_markdown(
                    operation_id=operation_id,
                    source=request.source,
                    source_sha256=source_sha256,
                    output_name=output_name,
                    parent_folder_id=snapshot.parent_folder_id,
                    imported_docx=imported_docx,
                )
            return await self._gateway.create_from_drive_copy(
                operation_id=operation_id,
                source=request.source,
                source_sha256=source_sha256,
                output_name=output_name,
                parent_folder_id=_copy_output_parent(request, snapshot),
            )
        return await self._gateway.create_from_markdown(
            operation_id=operation_id,
            source=request.source,
            source_sha256=source_sha256,
            output_name=output_name,
            imported_docx=imported_docx,
        )


def _native_chip_result(
    result: DocumentTransformResult, chips: CompletedNativeChipCheckpoint
) -> DocumentTransformResult:
    skipped = [
        TransformFinding(
            code=f"native_{item.kind}_skipped_{item.reason}",
            detail=(
                f"Preserved the original {item.kind} text in tab {item.tab_id}, "
                f"UTF-16 range {item.start}:{item.end}: {item.reason.replace('_', ' ')}."
            ),
            severity=FindingSeverity.INFORMATIONAL
            if item.reason in {YEAR_NOT_STATED, SHARED_DATE_RANGE}
            else FindingSeverity.REVIEW,
        )
        for item in chips.skipped
    ]
    needs_review = any(item.severity is FindingSeverity.REVIEW for item in skipped)
    converted = len(chips.spans) if chips.declined_reason is None else 0
    findings = [*result.findings, *skipped]
    if chips.declined_reason is not None:
        findings.append(
            TransformFinding(
                code="native_dates_provider_rejected",
                detail=(
                    f"Google Docs declined {len(chips.spans)} planned date conversions. "
                    "Verified that the original text and document revision were preserved."
                ),
                severity=FindingSeverity.INFORMATIONAL,
            )
        )
    if converted:
        findings.append(
            TransformFinding(
                code="native_dates_converted",
                detail=(
                    f"Converted {converted} explicit date/time spans to native Google Docs "
                    "date chips. Verified their date/time meaning and every surrounding native element."
                ),
                severity=FindingSeverity.INFORMATIONAL,
            )
        )
    result = result.model_copy(
        update={
            "findings": findings,
            "needs_review": result.needs_review or needs_review,
            "changed": result.changed or bool(converted),
            "output_revision_id": chips.revision_id,
            "applied_patch_count": result.applied_patch_count + converted,
            "deterministic_patch_count": result.deterministic_patch_count + converted,
        }
    )
    return _legacy_chip_review_result(result, chips)


def _legacy_chip_review_result(
    result: DocumentTransformResult, chips: CompletedNativeChipCheckpoint
) -> DocumentTransformResult:
    count = legacy_protected_conversion_count(chips)
    code = "native_legacy_protected_conversion_needs_review"
    if (
        chips.declined_reason is not None
        or not count
        or any(finding.code == code for finding in result.findings)
    ):
        return result
    return result.model_copy(
        update={
            "needs_review": True,
            "findings": [
                *result.findings,
                TransformFinding(
                    code=code,
                    detail=(
                        f"Recovered {count} already-written native conversions inside protected "
                        "quotations or code from an older chip plan. Review those spans; new "
                        "plans preserve their literal text."
                    ),
                ),
            ],
        }
    )


def _readability_result(
    result: DocumentTransformResult,
    layout: ReadabilityCheckpoint,
    *,
    model_ids: tuple[ModelId, ...],
) -> DocumentTransformResult:
    changed = len(layout.paragraphs) + len(layout.tables)
    model_count = len(layout.paragraphs)
    return result.model_copy(
        update={
            "promoted_heading_count": result.promoted_heading_count
            + sum(
                part.role.startswith("heading")
                for paragraph in layout.paragraphs
                for part in paragraph.parts
            ),
            "output_revision_id": layout.revision_id,
            "applied_patch_count": result.applied_patch_count + changed,
            "model_patch_count": result.model_patch_count + model_count,
            "deterministic_patch_count": result.deterministic_patch_count + len(layout.tables),
            "llm_invoked": result.llm_invoked or layout.model_invoked,
            "model_ids": list(dict.fromkeys([*result.model_ids, *model_ids]))
            if layout.model_invoked
            else result.model_ids,
            "changed": result.changed or bool(layout.requests),
            "needs_review": result.needs_review or layout.planning_failure_code is not None,
            "findings": [*result.findings, *_readability_findings(layout)],
        }
    )


def _readability_findings(layout: ReadabilityCheckpoint) -> list[TransformFinding]:
    findings: list[TransformFinding] = []
    if layout.requests:
        findings.append(
            TransformFinding(
                code="document_readability_improved",
                detail=f"Improved paragraph/list structure in {len(layout.paragraphs)} passages and fitted {len(layout.tables)} tables to their content. Numeric values and precision were preserved.",
                severity=FindingSeverity.INFORMATIONAL,
            )
        )
    if layout.planning_failure_code is not None:
        findings.append(
            TransformFinding(
                code=f"document_readability_incomplete_{layout.planning_failure_code}",
                detail=(
                    f"Paragraph layout could not be completed ({layout.planning_failure_code}). "
                    "Existing wording and native structure were verified; review this task before retrying."
                ),
            )
        )
    return findings


def _copy_output_name(request: DocumentTransformRequest, original: DocumentIR) -> str:
    if request.output_name is not None:
        return (
            request.output_name
            if request.mode is TransformMode.UNSLOP
            else polished_document_name(request.output_name)
        )
    title = (
        original.title
        if request.mode is TransformMode.UNSLOP
        else _strip_generated_copy_suffixes(suggested_document_title(original))
    )
    suffix = f" — {_OUTPUT_SUFFIX[request.mode]}"
    # COPY names share the request/checkpoint limit. Never truncate the source
    # metadata itself; reserve room for the review-copy suffix before persisting.
    base = title.strip()[: _MAX_OUTPUT_NAME_LENGTH - len(suffix)].rstrip()
    if request.mode is not TransformMode.UNSLOP:
        base = _strip_generated_copy_suffixes(base)
        base = polished_document_name(base)
    name = f"{base}{suffix}"
    return name if request.mode is TransformMode.UNSLOP else title_case_document_name(name)


def _copy_output_parent(request: DocumentTransformRequest, snapshot: SourceSnapshot) -> FileId:
    parent = request.copy_destination_folder_id or snapshot.parent_folder_id
    if parent is None:
        raise UnsupportedSourceError
    return parent


def _strip_generated_copy_suffixes(title: str) -> str:
    title = title.strip()
    for _ in range(_MAX_GENERATED_NAME_SUFFIXES):
        suffix = next(
            (
                value
                for value in (" — Sarj formatted", " — Sarj polished")
                if title.casefold().endswith(value.casefold())
            ),
            None,
        )
        if suffix is None:
            break
        title = title[: -len(suffix)].rstrip()
    return title or "Untitled"


def _copy_font_outcome(
    snapshot: SourceSnapshot, original: DocumentIR, outcome: TransformOutcome
) -> TransformOutcome:
    if not original.copy_font_defended or not isinstance(snapshot, NativeDocumentSnapshot):
        return outcome
    preserved_ids = copy_preserved_font_ids(snapshot.google_document, original, outcome.document)
    return replace(
        outcome,
        document=apply_native_font_preservation(outcome.document, preserved_ids),
        findings=outcome.findings
        + tuple(
            TransformFinding(
                code="native_font_family_preserved",
                block_id=block_id,
                detail="Authored font family was preserved because its complete bold and weight semantics could not be safely changed.",
                severity=FindingSeverity.INFORMATIONAL,
            )
            for block_id in preserved_ids
            if block_id not in _copy_visual_ids(original)
        ),
    )


def _copy_visual_ids(document: DocumentIR) -> tuple[str, ...]:
    return tuple(block.id for block in document.blocks if block.preserved_visual_authority)


def _copy_builder_version(
    document: DocumentIR, *, compact_terminal: bool = False, native_fields: bool = False
) -> str:
    version = REQUEST_BUILDER_VERSION
    if document.source_format == "google_doc" and any(
        block.kind is BlockKind.CODE for block in document.blocks
    ):
        version = f"{version}-code-v3"
    if document.copy_font_defended:
        version = f"{version}-copy-font-v2"
    elif _copy_visual_ids(document):
        version = f"{version}-visual-v1"
    if native_fields:
        version = f"{version}-native-fields-v1"
    return f"{version}-terminal-v1" if compact_terminal else version


def _new_copy_checkpoint(
    *,
    request: DocumentTransformRequest,
    snapshot: SourceSnapshot,
    original: DocumentIR,
    outcome: TransformOutcome,
    source_sha256: str,
    model_ids: list[ModelId],
    logo_sha256: str | None,
) -> CopyCheckpoint:
    replacements = {
        before.id: after.text
        for before, after in zip(original.blocks, outcome.document.blocks, strict=True)
        if before.text != after.text
    }
    authored_labels = (
        plan_authored_labels(original) if request.mode is not TransformMode.UNSLOP else ()
    )
    pagination = (
        plan_native_pagination(
            snapshot.google_document if isinstance(snapshot, NativeDocumentSnapshot) else None,
            outcome.document,
            emit_diagnostics=True,
        )
        if request.mode is not TransformMode.UNSLOP
        else ()
    )
    output_name = _copy_output_name(request, original)
    plan_payload = _copy_plan_payload(
        output_name=output_name,
        replacements=replacements,
        authored_labels=authored_labels,
        pagination=pagination,
        findings=list(outcome.findings),
        applied_patch_count=outcome.applied_count,
        deterministic_patch_count=outcome.deterministic_count,
        model_patch_count=outcome.model_count,
        llm_invoked=outcome.llm_invoked,
        model_ids=model_ids,
        expected_semantic_sha256=outcome.document.semantic_sha256,
        logo_sha256=logo_sha256,
    )
    return PlannedCopyCheckpoint(
        compact_markdown=snapshot.compact_markdown
        if isinstance(snapshot, MarkdownSnapshot)
        else False,
        authored_labels=authored_labels,
        pagination=pagination,
        source_title=snapshot.title,
        source_sha256=source_sha256,
        source_modified_time=snapshot.modified_time,
        source_revision_id=snapshot.revision_id
        if isinstance(snapshot, NativeDocumentSnapshot)
        else None,
        source_parent_folder_id=snapshot.parent_folder_id,
        output_parent_folder_id=_copy_output_parent(request, snapshot),
        brand_profile_id=CURRENT_BRAND_MANIFEST.profile_id,
        brand_profile_sha256=CURRENT_BRAND_MANIFEST.sha256,
        pipeline_version=PIPELINE_VERSION,
        request_builder_version=_copy_builder_version(
            original,
            compact_terminal=_copy_terminal_enabled(snapshot, outcome.document, pagination),
            native_fields=isinstance(snapshot, NativeDocumentSnapshot)
            and request.mode is not TransformMode.UNSLOP,
        ),
        unslop_catalog_sha256=UNSLOP_CATALOG_SHA256,
        original_semantic_sha256=original.semantic_sha256,
        expected_semantic_sha256=outcome.document.semantic_sha256,
        plan_sha256=_json_sha256(plan_payload),
        manifest_sha256=_copy_manifest_sha256(
            snapshot,
            original,
            outcome.document,
            branded=request.mode is not TransformMode.UNSLOP,
            header_title=output_name,
        ),
        logo_sha256=logo_sha256,
        output_name=output_name,
        replacements=replacements,
        findings=list(outcome.findings),
        applied_patch_count=outcome.applied_count,
        deterministic_patch_count=outcome.deterministic_count,
        model_patch_count=outcome.model_count,
        llm_invoked=outcome.llm_invoked,
        model_ids=model_ids,
        stage=CopyCheckpointStage.PLANNED,
    )


def _copy_terminal_enabled(
    snapshot: SourceSnapshot, document: DocumentIR, pagination: tuple[NativePaginationRule, ...]
) -> bool:
    if not pagination or not isinstance(snapshot, NativeDocumentSnapshot):
        return False
    terminal = plan_terminal_blank(snapshot.google_document, document)
    return terminal is not None and any(
        rule.block_id == terminal.block_id and rule.below_spacer_sha256 == terminal.spacer_sha256
        for rule in pagination
    )


def _validate_copy_checkpoint(
    checkpoint: CopyCheckpoint,
    *,
    request: DocumentTransformRequest,
    snapshot: SourceSnapshot,
    original: DocumentIR,
    source_sha256: str,
    current_logo_sha256: str | None,
) -> None:
    expected_contract = (
        snapshot.compact_markdown if isinstance(snapshot, MarkdownSnapshot) else False,
        snapshot.title,
        source_sha256,
        snapshot.modified_time,
        snapshot.revision_id if isinstance(snapshot, NativeDocumentSnapshot) else None,
        snapshot.parent_folder_id,
        _copy_output_parent(request, snapshot),
        CURRENT_BRAND_MANIFEST.profile_id,
        CURRENT_BRAND_MANIFEST.sha256,
        PIPELINE_VERSION,
        _copy_builder_version(
            original,
            compact_terminal=checkpoint.request_builder_version.endswith("-terminal-v1"),
            native_fields="-native-fields-v1" in checkpoint.request_builder_version,
        ),
        UNSLOP_CATALOG_SHA256,
        original.semantic_sha256,
        _copy_output_name(request, original),
        current_logo_sha256,
    )
    checkpoint_contract = (
        checkpoint.compact_markdown,
        checkpoint.source_title,
        checkpoint.source_sha256,
        checkpoint.source_modified_time,
        checkpoint.source_revision_id,
        checkpoint.source_parent_folder_id,
        checkpoint.output_parent_folder_id or checkpoint.source_parent_folder_id,
        checkpoint.brand_profile_id,
        checkpoint.brand_profile_sha256,
        checkpoint.pipeline_version,
        checkpoint.request_builder_version,
        checkpoint.unslop_catalog_sha256,
        checkpoint.original_semantic_sha256,
        checkpoint.output_name,
        checkpoint.logo_sha256,
    )
    if checkpoint_contract != expected_contract:
        raise OutputConflictError
    transformed = _copy_checkpoint_document(checkpoint, request, snapshot, original)
    plan_payload = _copy_plan_payload(
        output_name=checkpoint.output_name,
        replacements=checkpoint.replacements,
        authored_labels=checkpoint.authored_labels,
        pagination=checkpoint.pagination,
        findings=checkpoint.findings,
        applied_patch_count=checkpoint.applied_patch_count,
        deterministic_patch_count=checkpoint.deterministic_patch_count,
        model_patch_count=checkpoint.model_patch_count,
        llm_invoked=checkpoint.llm_invoked,
        model_ids=checkpoint.model_ids,
        expected_semantic_sha256=checkpoint.expected_semantic_sha256,
        logo_sha256=checkpoint.logo_sha256,
    )
    if checkpoint.plan_sha256 != _json_sha256(plan_payload):
        raise OutputConflictError
    if checkpoint.manifest_sha256 != _copy_manifest_sha256(
        snapshot,
        original,
        transformed,
        branded=request.mode is not TransformMode.UNSLOP,
        header_title=checkpoint.output_name,
    ):
        raise OutputConflictError


def _copy_snapshot_title_policy(
    snapshot: SourceSnapshot, checkpoint: CopyCheckpoint | None
) -> SourceSnapshot:
    if not isinstance(snapshot, MarkdownSnapshot):
        return snapshot
    return replace(
        snapshot,
        compact_markdown=checkpoint.compact_markdown if checkpoint is not None else True,
    )


def _copy_original(snapshot: SourceSnapshot, request: DocumentTransformRequest) -> DocumentIR:
    original = _to_ir(snapshot)
    original = apply_visual_authority(
        original,
        visual_authority_block_ids(snapshot.google_document, original)
        if request.mode is not TransformMode.UNSLOP and isinstance(snapshot, NativeDocumentSnapshot)
        else (),
    )
    return replace(
        original,
        copy_font_defended=request.mode is not TransformMode.UNSLOP
        and any(
            block.requires_font_only_format and block.font_style_ranges for block in original.blocks
        ),
    )


def _copy_checkpoint_document(
    checkpoint: CopyCheckpoint,
    request: DocumentTransformRequest,
    snapshot: SourceSnapshot,
    original: DocumentIR,
) -> DocumentIR:
    compact_terminal = checkpoint.request_builder_version.endswith("-terminal-v1")
    native_fields = "-native-fields-v1" in checkpoint.request_builder_version
    if (native_fields or compact_terminal) and (
        request.mode is TransformMode.UNSLOP or not isinstance(snapshot, NativeDocumentSnapshot)
    ):
        raise OutputConflictError
    if not set(_copy_visual_ids(original)).isdisjoint(checkpoint.replacements) or tuple(
        finding.block_id
        for finding in checkpoint.findings
        if finding.code == "native_visual_authority_preserved"
    ) != _copy_visual_ids(original):
        raise OutputConflictError
    if checkpoint.authored_labels != (
        plan_authored_labels(original) if request.mode is not TransformMode.UNSLOP else ()
    ):
        raise OutputConflictError
    transformed = apply_authored_labels(
        original.replace_blocks(checkpoint.replacements), checkpoint.authored_labels
    )
    if compact_terminal != _copy_terminal_enabled(snapshot, transformed, checkpoint.pagination):
        raise OutputConflictError
    if checkpoint.pagination != (
        plan_native_pagination(
            snapshot.google_document if isinstance(snapshot, NativeDocumentSnapshot) else None,
            transformed,
            compact_terminal=compact_terminal,
            native_fields=native_fields,
        )
        if request.mode is not TransformMode.UNSLOP
        else ()
    ):
        raise OutputConflictError
    transformed = apply_native_pagination(transformed, checkpoint.pagination)
    transformed = _copy_checkpoint_fonts(checkpoint, snapshot, original, transformed)
    if transformed.semantic_sha256 != checkpoint.expected_semantic_sha256:
        raise OutputConflictError
    return transformed


def _copy_checkpoint_fonts(
    checkpoint: CopyCheckpoint,
    snapshot: SourceSnapshot,
    original: DocumentIR,
    transformed: DocumentIR,
) -> DocumentIR:
    if not original.copy_font_defended or not isinstance(snapshot, NativeDocumentSnapshot):
        return transformed
    preserved_ids = copy_preserved_font_ids(snapshot.google_document, original, transformed)
    if tuple(
        finding.block_id
        for finding in checkpoint.findings
        if finding.code == "native_font_family_preserved"
    ) != tuple(
        block_id for block_id in preserved_ids if block_id not in _copy_visual_ids(original)
    ):
        raise OutputConflictError
    return apply_native_font_preservation(transformed, preserved_ids)


def _copy_checkpoint_outcome(
    checkpoint: CopyCheckpoint,
    original: DocumentIR,
) -> TransformOutcome:
    document = apply_native_pagination(
        apply_authored_labels(
            original.replace_blocks(checkpoint.replacements), checkpoint.authored_labels
        ),
        checkpoint.pagination,
    )
    if original.copy_font_defended:
        preserved = {
            finding.block_id
            for finding in checkpoint.findings
            if finding.code == "native_font_family_preserved"
        } | set(_copy_visual_ids(original))
        document = apply_native_font_preservation(
            document, tuple(block.id for block in original.blocks if block.id in preserved)
        )
    return TransformOutcome(
        document=document,
        findings=tuple(checkpoint.findings),
        applied_count=checkpoint.applied_patch_count,
        deterministic_count=checkpoint.deterministic_patch_count,
        model_count=checkpoint.model_patch_count,
        llm_invoked=checkpoint.llm_invoked,
    )


def _copy_plan_payload(
    *,
    output_name: str,
    replacements: dict[str, str],
    authored_labels: tuple[AuthoredLabelRole, ...],
    pagination: tuple[NativePaginationRule, ...],
    findings: list[TransformFinding],
    applied_patch_count: int,
    deterministic_patch_count: int,
    model_patch_count: int,
    llm_invoked: bool,
    model_ids: list[ModelId],
    expected_semantic_sha256: str,
    logo_sha256: str | None,
) -> dict[str, Any]:
    return {
        "output_name": output_name,
        "replacements": replacements,
        "authored_labels": [role.model_dump(mode="json") for role in authored_labels],
        "pagination": [rule.model_dump(mode="json") for rule in pagination],
        "findings": [finding.model_dump(mode="json") for finding in findings],
        "applied_patch_count": applied_patch_count,
        "deterministic_patch_count": deterministic_patch_count,
        "model_patch_count": model_patch_count,
        "llm_invoked": llm_invoked,
        "model_ids": list(model_ids),
        "expected_semantic_sha256": expected_semantic_sha256,
        "logo_sha256": logo_sha256,
    }


def _copy_manifest_sha256(
    snapshot: SourceSnapshot,
    original: DocumentIR,
    transformed: DocumentIR,
    *,
    branded: bool,
    header_title: str,
) -> str:
    if isinstance(snapshot, MarkdownSnapshot):
        rendered = rewrite_markdown(snapshot.markdown, original, transformed)
        manifest: object = asdict(
            markdown_import_manifest(
                rendered,
                title=snapshot.title,
                branded=branded,
                header_title=header_title,
                compact_single_paragraph=snapshot.compact_markdown,
            )
        )
    else:
        manifest = {
            "expected_semantic_sha256": transformed.semantic_sha256,
            "source_format": transformed.source_format,
            "tab_ids": list(transformed.tab_ids),
            "branded": branded,
            "header_title": header_title if branded else None,
        }
        if transformed.copy_font_defended:
            manifest = {
                **manifest,
                "copy_font_proofs": [
                    proof.model_dump(mode="json")
                    # Bind authored source styles even when the output deliberately
                    # normalizes their weight. Output verification owns that projection.
                    for proof in copy_font_proofs(
                        snapshot.google_document, replace(transformed, copy_font_defended=False)
                    )
                ],
            }
        if branded:
            code_plan = plan_native_code_styles(snapshot.google_document, original, transformed)
            if code_plan.paragraphs:
                manifest["native_code_plan_sha256"] = code_plan.sha256
    return hashlib.sha256(
        json.dumps(manifest, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()


def _json_sha256(value: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()


def _to_ir(snapshot: SourceSnapshot) -> DocumentIR:
    match snapshot:
        case NativeDocumentSnapshot():
            if snapshot.google_document.get("revisionId") != snapshot.revision_id:
                raise SourceChangedError
            return parse_google_document(snapshot.google_document, title=snapshot.title)
        case MarkdownSnapshot():
            return parse_markdown(snapshot.markdown, title=snapshot.title)
        case _:
            assert_never(snapshot)


def _in_place_marker(
    operation_id: uuid.UUID,
    stage: str,
    requests: list[dict[str, Any]],
) -> str:
    digest = mutation_sha256(requests)[:20]
    return f"sarj-transform-{operation_id.hex}-{stage}-{digest}"


def _matches_pre_header_checkpoint(
    snapshot: NativeDocumentSnapshot,
    inspection: InPlaceInspection,
    checkpoint: InPlaceCheckpoint,
) -> bool:
    requested_tab_ids = _header_request_tab_ids(list(checkpoint.requests))
    if requested_tab_ids is None:
        return False
    current_headers = {str(header.tab_id): str(header.header_id) for header in inspection.headers}
    return (
        _to_ir(snapshot).semantic_sha256 == checkpoint.original_semantic_sha256
        and inspection.structural_sha256 == checkpoint.structural_sha256
        and inspection.protected_structure_sha256 == checkpoint.protected_structure_sha256
        and inspection.body_sha256 == checkpoint.body_sha256
        and inspection.header_safe_sha256 == checkpoint.header_safe_sha256
        and inspection.custom_furniture == checkpoint.custom_furniture
        and not inspection.unknown_header_tab_ids
        and tuple(str(tab_id) for tab_id in inspection.missing_header_tab_ids) == requested_tab_ids
        and current_headers == checkpoint.headers
        and {str(header.tab_id): str(header.header_id) for header in inspection.preserved_headers}
        == checkpoint.preserved_headers
        and inspection.marker_range == checkpoint.marker_range
    )


def _saved_finishing_result(
    checkpoint: CompletedInPlaceCheckpoint,
    operation_id: uuid.UUID,
    request: DocumentTransformRequest,
) -> DocumentTransformResult | None:
    if checkpoint.heading_ornaments is not None:
        result = checkpoint.heading_ornament_result
    elif checkpoint.footnotes is not None:
        result = checkpoint.footnote_result
    elif checkpoint.literal_lists is not None:
        result = checkpoint.literal_list_result
    else:
        return None
    if (
        result is None
        or result.operation_id != operation_id
        or result.mode != request.mode
        or result.output_strategy != request.output_strategy
        or request.mode is not TransformMode.FORMAT
    ):
        raise OutputConflictError
    return result


def _is_complex_structure_safe_noop(checkpoint: InPlaceCheckpoint) -> bool:
    return (
        checkpoint.stage is InPlaceCheckpointStage.COMPLETE
        and checkpoint.changed is False
        and not checkpoint.replacements
        and checkpoint.marker_name is None
        and checkpoint.marker_range is None
        and checkpoint.mutation_sha256 is None
        and checkpoint.table_font_plan is None
        and isinstance(checkpoint.tab_naming, UnplannedTabNaming)
        and checkpoint.applied_patch_count == 0
        and checkpoint.deterministic_patch_count == 0
        and checkpoint.model_patch_count == 0
        and checkpoint.expected_semantic_sha256 == checkpoint.original_semantic_sha256
        and checkpoint.findings
        == _complex_structure_safe_noop_findings(
            visual_ids=checkpoint.visual_authority_block_ids,
            font_policy=NativeFontVerificationPolicy(
                preserved_family_block_ids=checkpoint.preserved_font_block_ids
            ),
            paragraph_layout=checkpoint.paragraph_layout,
        )
    )


def _complex_structure_safe_noop_findings(
    *,
    visual_ids: tuple[str, ...],
    font_policy: NativeFontVerificationPolicy,
    paragraph_layout: tuple[NativeParagraphLayout, ...],
) -> list[TransformFinding]:
    return [
        TransformFinding(
            code="complex_native_structure_preserved",
            detail=(
                "Complex rich text and protected native structure were preserved unchanged "
                "because a safe in-place transformation could not be proved."
            ),
            severity=FindingSeverity.REVIEW,
        ),
        *[
            TransformFinding(
                code="native_visual_authority_preserved",
                block_id=block_id,
                detail="Authored visual styling was preserved unchanged.",
                severity=FindingSeverity.INFORMATIONAL,
            )
            for block_id in visual_ids
        ],
        *[
            TransformFinding(
                code="native_font_family_preserved",
                block_id=block_id,
                detail="This paragraph's authored font family was preserved unchanged.",
                severity=FindingSeverity.INFORMATIONAL,
            )
            for block_id in font_policy.preserved_family_block_ids
        ],
        *[
            TransformFinding(
                code="native_paragraph_layout_preserved",
                block_id=item.block_id,
                detail="This paragraph's authored layout was preserved unchanged.",
                severity=FindingSeverity.INFORMATIONAL,
            )
            for item in paragraph_layout
        ],
    ]


def _matches_complex_structure_safe_noop(
    snapshot: NativeDocumentSnapshot,
    inspection: InPlaceInspection,
    checkpoint: InPlaceCheckpoint,
) -> bool:
    if not _is_complex_structure_safe_noop(checkpoint):
        return False
    document = _to_ir(snapshot)
    return (
        snapshot.title == checkpoint.source_title
        and snapshot.modified_time == checkpoint.source_modified_time
        and snapshot.revision_id == checkpoint.source_revision_id
        and snapshot.revision_id == checkpoint.current_revision_id
        and _source_sha256(snapshot, document) == checkpoint.source_sha256
        and document.semantic_sha256 == checkpoint.original_semantic_sha256
        and existing_native_pagination(snapshot.google_document, document) == checkpoint.pagination
        and inspection.structural_sha256 == checkpoint.structural_sha256
        and inspection.protected_structure_sha256 == checkpoint.protected_structure_sha256
        and inspection.body_sha256 == checkpoint.body_sha256
        and inspection.header_safe_sha256 == checkpoint.header_safe_sha256
        and inspection.custom_furniture == checkpoint.custom_furniture
        and inspection.header_identity == checkpoint.header_identity
        and not inspection.missing_header_tab_ids
        and not inspection.unknown_header_tab_ids
        and {str(header.tab_id): str(header.header_id) for header in inspection.headers}
        == checkpoint.headers
        and {str(header.tab_id): str(header.header_id) for header in inspection.preserved_headers}
        == checkpoint.preserved_headers
        and verify_paragraph_layout(
            snapshot.google_document, checkpoint.paragraph_layout, applied=False
        )
        and checkpoint.native_font_proof is not None
        and verify_native_font_proof(
            snapshot.google_document,
            checkpoint.native_font_proof,
            preserved_block_ids=_preserved_block_ids(checkpoint),
            font_policy=NativeFontVerificationPolicy(
                preserved_family_block_ids=checkpoint.preserved_font_block_ids,
            ),
        )
    )


def _header_request_tab_ids(requests: list[dict[str, Any]]) -> tuple[str, ...] | None:
    tab_ids: list[str] = []
    for request in requests:
        if set(request) != {"createHeader"}:
            return None
        creation = request.get("createHeader")
        if not isinstance(creation, dict) or creation.get("type") != "DEFAULT":
            return None
        location = creation.get("sectionBreakLocation")
        if not isinstance(location, dict) or location.get("index") != 0:
            return None
        tab_id = location.get("tabId")
        if not isinstance(tab_id, str) or not tab_id or tab_id in tab_ids:
            return None
        tab_ids.append(tab_id)
    return tuple(tab_ids) if tab_ids else None


def _source_sha256(snapshot: SourceSnapshot, document: DocumentIR) -> str:
    stable: dict[str, Any] = {
        "ir": document.text_sha256,
        "media_type": snapshot.media_type,
        "modified_time": snapshot.modified_time,
        "revision_id": snapshot.revision_id
        if isinstance(snapshot, NativeDocumentSnapshot)
        else None,
    }
    return hashlib.sha256(
        json.dumps(stable, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _preflight_native_mutation_budget(
    *,
    request: DocumentTransformRequest,
    snapshot: SourceSnapshot,
    original: DocumentIR,
    transformed: DocumentIR,
    brand: SarjBrandProfile,
    extra_requests: tuple[dict[str, Any], ...] = (),
) -> None:
    if snapshot.media_type != "application/vnd.google-apps.document":
        return
    if request.mode is TransformMode.UNSLOP:
        requests = build_copy_text_mutations(original, transformed)
    else:
        headers = tuple(
            TabHeader(
                tab_id=tab_id,
                header_id=DocsSegmentId("preflight-header-segment"),
            )
            for tab_id in transformed.tab_ids
        )
        requests = build_copy_mutations(
            original,
            transformed,
            profile=brand,
            headers=headers,
            logo_uri="https://assets.sarj.ai/preflight-logo.png",
            header_title=(
                _copy_output_name(request, original)
                if request.output_strategy is OutputStrategy.COPY
                else None
            ),
            source_document=(
                snapshot.google_document if request.output_strategy is OutputStrategy.COPY else None
            ),
        )
    if request.output_strategy is OutputStrategy.COPY and transformed.copy_font_defended:
        requests = defend_copy_fonts(
            requests,
            document=snapshot.google_document,
            original=original,
            transformed=transformed,
            font_family=brand.font_family,
        )
    if (
        request.output_strategy is OutputStrategy.IN_PLACE
        and request.mode is not TransformMode.UNSLOP
    ):
        requests = defend_native_font_requests(
            requests,
            document=bulletless_document(snapshot.google_document),
            original=original,
            transformed=transformed,
        )
        requests = preserve_in_place_native_list_text_styles(
            requests, original=original, transformed=transformed
        )
    mutation_sha256(requests + list(extra_requests))


def _brand_warning_detail(code: str) -> str:
    if code == "logo_unavailable":
        return "Typography and spacing were applied, but the logo URL was not publicly readable"
    return "Existing header preserved for review"


def _findings_need_review(findings: list[TransformFinding]) -> bool:
    return any(finding.severity is FindingSeverity.REVIEW for finding in findings)


@overload
def _record_tab_naming(checkpoint: CopyCheckpoint, naming: TabNamingState) -> CopyCheckpoint: ...


@overload
def _record_tab_naming(
    checkpoint: InPlaceCheckpoint, naming: TabNamingState
) -> InPlaceCheckpoint: ...


def _record_tab_naming(
    checkpoint: CopyCheckpoint | InPlaceCheckpoint, naming: TabNamingState
) -> CopyCheckpoint | InPlaceCheckpoint:
    match checkpoint.tab_naming:
        case UnplannedTabNaming():
            valid = isinstance(naming, (PlannedTabNaming, UnchangedTabNaming, DeclinedTabNaming))
        case PlannedTabNaming():
            valid = isinstance(naming, (AppliedTabNaming, DeclinedTabNaming))
        case AppliedTabNaming() | UnchangedTabNaming() | DeclinedTabNaming():
            valid = False
        case _:
            assert_never(checkpoint.tab_naming)
    if not valid:
        message = "Invalid tab naming transition"
        raise ValueError(message)
    payload = {**checkpoint.model_dump(), "tab_naming": naming.model_dump()}
    match checkpoint:
        case InPlacePlan():
            match naming:
                case AppliedTabNaming(revision_id=revision):
                    payload["current_revision_id"] = revision
                    payload["changed"] = True
                case PlannedTabNaming():
                    payload["changed"] = True
                case DeclinedTabNaming():
                    payload["changed"] = (
                        checkpoint.current_revision_id != checkpoint.source_revision_id
                    )
                case UnchangedTabNaming() | UnplannedTabNaming():
                    pass
                case _:
                    assert_never(naming)
            return InPlaceCheckpointPayload.model_validate(payload).root
        case CopyPlan():
            return CopyCheckpointPayload.model_validate(payload).root
        case _:
            assert_never(checkpoint)


def _with_tab_naming_decline(
    findings: list[TransformFinding], *, naming: TabNamingState
) -> list[TransformFinding]:
    match naming:
        case UnplannedTabNaming() | PlannedTabNaming() | AppliedTabNaming() | UnchangedTabNaming():
            return findings
        case DeclinedTabNaming():
            if any(finding.code == "tab_naming_preserved" for finding in findings):
                return findings
        case _:
            assert_never(naming)
    return [
        *findings,
        TransformFinding(
            code="tab_naming_preserved",
            detail=(
                "Tab names and icons were preserved because this document's tab metadata "
                "could not be safely renamed."
            ),
            severity=FindingSeverity.INFORMATIONAL,
        ),
    ]


def _classify_verified_copy_planner_findings(
    findings: list[TransformFinding],
    *,
    planner_finding_count: int,
    protected_content_preserved: bool,
    structure_preserved: bool,
) -> list[TransformFinding]:
    planner_findings = findings[:planner_finding_count]
    if protected_content_preserved and structure_preserved:
        planner_findings = [
            finding.model_copy(update={"severity": FindingSeverity.INFORMATIONAL})
            if finding.code == "google_doc_text_target_unsupported"
            else finding
            for finding in planner_findings
        ]
    return planner_findings + findings[planner_finding_count:]


def _classify_supported_copy_brand_findings(
    findings: list[TransformFinding], *, supported_brand_applied: bool
) -> list[TransformFinding]:
    if not supported_brand_applied:
        return findings
    return [
        finding.model_copy(update={"severity": FindingSeverity.INFORMATIONAL})
        if finding.code.startswith("header_conflict:")
        else finding
        for finding in findings
    ]


def _preserved_block_ids(checkpoint: InPlaceCheckpoint) -> tuple[str, ...]:
    return tuple(
        finding.block_id or ""
        for finding in checkpoint.findings
        if finding.code == "native_rich_text_preserved"
    )


def _validate_in_place_contract(
    checkpoint: InPlaceCheckpoint,
    source: DriveFileSource,
    snapshot: NativeDocumentSnapshot,
) -> None:
    if checkpoint.document_id != source.file_id:
        raise OutputConflictError
    if checkpoint.pagination != existing_native_pagination(
        snapshot.google_document, _to_ir(snapshot)
    ):
        raise InPlaceNeedsReviewError
    checkpoint_contract = (
        checkpoint.source_title,
        checkpoint.source_modified_time,
        checkpoint.brand_profile_id,
        checkpoint.brand_profile_sha256,
        checkpoint.pipeline_version,
        checkpoint.request_builder_version,
        checkpoint.unslop_catalog_sha256,
    )
    current_contract = (
        snapshot.title,
        source.expected_modified_time,
        CURRENT_BRAND_MANIFEST.profile_id,
        CURRENT_BRAND_MANIFEST.sha256,
        PIPELINE_VERSION,
        IN_PLACE_REQUEST_BUILDER_VERSION,
        UNSLOP_CATALOG_SHA256,
    )
    if checkpoint_contract != current_contract:
        raise OutputConflictError


def _validate_in_place_table_scope(
    checkpoint: InPlaceCheckpoint,
    request: DocumentTransformRequest,
    snapshot: NativeDocumentSnapshot,
) -> None:
    if checkpoint.table_font_plan is not None:
        if request.mode is not TransformMode.FORMAT or checkpoint.replacements:
            raise InPlaceNeedsReviewError
        if (
            project_table_fonts(
                snapshot.google_document,
                checkpoint.table_font_plan,
                applied=checkpoint.stage in WRITTEN_IN_PLACE_STAGES,
            )
            is None
        ):
            raise InPlaceNeedsReviewError
    elif any(finding.code == "table_font_scope" for finding in checkpoint.findings):
        raise InPlaceNeedsReviewError


def _validate_in_place_layout(
    checkpoint: InPlaceCheckpoint, snapshot: NativeDocumentSnapshot
) -> None:
    if _claims_complex_structure_safe_noop(checkpoint) and not _is_complex_structure_safe_noop(
        checkpoint
    ):
        raise InPlaceNeedsReviewError
    if {item.block_id for item in checkpoint.paragraph_layout} != {
        finding.block_id
        for finding in checkpoint.findings
        if finding.code == "native_paragraph_layout_preserved"
    } or not verify_paragraph_layout(
        snapshot.google_document,
        checkpoint.paragraph_layout,
        applied=(
            not _is_complex_structure_safe_noop(checkpoint)
            if checkpoint.stage in WRITTEN_IN_PLACE_STAGES
            else None
        ),
    ):
        raise InPlaceNeedsReviewError


def _claims_complex_structure_safe_noop(checkpoint: InPlaceCheckpoint) -> bool:
    return any(
        finding.code == "complex_native_structure_preserved" for finding in checkpoint.findings
    )


def _validate_in_place_fonts(
    checkpoint: InPlaceCheckpoint, snapshot: NativeDocumentSnapshot
) -> None:
    if checkpoint.native_font_proof is None and (
        checkpoint.preserved_font_block_ids
        or any(finding.code == "native_rich_text_preserved" for finding in checkpoint.findings)
    ):
        raise InPlaceNeedsReviewError
    if set(checkpoint.preserved_font_block_ids) != {
        finding.block_id
        for finding in checkpoint.findings
        if finding.code == "native_font_family_preserved"
    }:
        raise InPlaceNeedsReviewError
    _validate_in_place_visuals(checkpoint)
    if checkpoint.native_font_proof is not None and not verify_native_font_proof(
        _font_proof_document(
            snapshot.google_document,
            checkpoint,
            applied=checkpoint.stage in WRITTEN_IN_PLACE_STAGES,
        ),
        checkpoint.native_font_proof,
        preserved_block_ids=_preserved_block_ids(checkpoint),
        diagnostic_stage="resume",
        font_policy=NativeFontVerificationPolicy(
            require_target_family=(
                checkpoint.stage in WRITTEN_IN_PLACE_STAGES
                and not _is_complex_structure_safe_noop(checkpoint)
            ),
            preserved_family_block_ids=checkpoint.preserved_font_block_ids,
        ),
    ):
        raise InPlaceNeedsReviewError


def _validate_in_place_visuals(checkpoint: InPlaceCheckpoint) -> None:
    if len(checkpoint.visual_authority_block_ids) != len(
        set(checkpoint.visual_authority_block_ids)
    ):
        raise InPlaceNeedsReviewError
    if (
        set(checkpoint.visual_authority_block_ids)
        != {
            finding.block_id
            for finding in checkpoint.findings
            if finding.code == "native_visual_authority_preserved"
        }
        or set(checkpoint.visual_authority_block_ids)
        != {
            proof.block_id for proof in checkpoint.native_font_proof or () if proof.visual_authority
        }
        or not set(checkpoint.visual_authority_block_ids).isdisjoint(checkpoint.replacements)
    ):
        raise InPlaceNeedsReviewError


def _in_place_visual_outcome(
    original: DocumentIR,
    outcome: TransformOutcome,
    visual_ids: tuple[str, ...],
) -> TransformOutcome:
    return replace(
        outcome,
        document=replace(
            outcome.document,
            blocks=tuple(
                source_block if block.id in visual_ids else block
                for source_block, block in zip(
                    original.blocks, outcome.document.blocks, strict=True
                )
            ),
        ),
        findings=tuple(
            finding
            for finding in outcome.findings
            if not (
                finding.block_id in visual_ids
                and finding.code == "google_doc_text_target_unsupported"
            )
        ),
    )


def _require_in_place_brand(inspection: InPlaceInspection, *, branded: bool) -> None:
    if branded and inspection.unknown_header_tab_ids:
        logger.info(
            "document in-place preflight checks={checks}",
            checks={
                "in_place_unknown_header": True,
            },
        )
        raise CustomHeaderNeedsReviewError
    if branded and not inspection.logo_uri:
        logger.info(
            "document in-place preflight checks={checks}",
            checks={"in_place_missing_logo": True},
        )
        raise BrandAssetUnavailableError


def _in_place_preservation_findings(
    plan: _InPlacePlan,
    preserved_findings: tuple[TransformFinding, ...],
    table_scope: _TableFontScope,
    inspection: InPlaceInspection,
    *,
    branded: bool,
) -> list[TransformFinding]:
    visual_ids, preserved_font_ids, paragraph_layout = (
        plan.visual_ids,
        plan.preserved_font_ids,
        plan.paragraph_layout,
    )
    restyled = _sarj_font_paragraph_ids(plan.original, table_scope.plan)
    coloured = _sarj_title_colour_ids(plan.original, table_scope.plan)
    return (
        list(preserved_findings)
        + [
            TransformFinding(
                code="native_visual_authority_preserved",
                block_id=block_id,
                detail=_visual_authority_detail(
                    restyled=block_id in restyled, coloured=block_id in coloured
                ),
                severity=FindingSeverity.INFORMATIONAL,
            )
            for block_id in visual_ids
        ]
        + [
            TransformFinding(
                code="native_font_family_preserved",
                block_id=block_id,
                detail="This paragraph's authored styling was kept apart from the Sarj font change described below."
                if block_id in restyled
                else "This paragraph's font family and authored styling were preserved unchanged because a safe, bounded font change could not be proved.",
                severity=FindingSeverity.INFORMATIONAL,
            )
            for block_id in preserved_font_ids
        ]
        + [
            TransformFinding(
                code="native_paragraph_layout_preserved",
                block_id=item.block_id,
                detail="Authored non-start paragraph alignment, spacing, and layout were preserved; supported typography was checked. Full Sarj paragraph layout was not applied.",
                severity=FindingSeverity.INFORMATIONAL,
            )
            for item in paragraph_layout
        ]
        + table_scope.findings
        + (
            [
                TransformFinding(
                    code="custom_furniture_preserved",
                    detail="Supported body formatting was applied; custom headers, footers, and page geometry were preserved. Full Sarj branding was not applied.",
                    severity=FindingSeverity.INFORMATIONAL,
                )
            ]
            if branded
            and inspection.custom_furniture
            and inspection.brand is not BrandVerification.FULL
            else []
        )
    )


def script_font_anchors(document: DocumentIR) -> frozenset[tuple[DocsTabId, int]]:
    return frozenset(
        (block.source_range.tab_id, block.source_range.start_index)
        for block in document.blocks
        if block.source_range is not None
        and block.source_range.segment_id is None
        and (script_font_paragraph(block) or _inline_code_candidate(block))
        and not block.preserved_visual_authority
        and block.preserved_paragraph_style_sha256 is None
    )


def _inline_code_candidate(block: TextBlock) -> bool:
    return (
        block.kind is BlockKind.PARAGRAPH
        and block.preserved_font_family
        and block.native_bullet_json is None
    )


def _heading_scope_detail(plan: TableFontPlan) -> str:
    prefixed = {heading.prefixed for heading in plan.headings if not heading.body}
    detail = ""
    if any(heading.body for heading in plan.headings):
        detail += " Paragraphs that share a line with a horizontal rule or the end of a code block were set in the Sarj font; the rule, size and layout were kept."
    if True in prefixed:
        detail += " Headings that share a line with a horizontal rule or the end of a code block were set in the Sarj heading style; the rule and code block were kept."
    if False in prefixed:
        detail += " Arabic headings were set in the Sarj heading style in Tajawal; their direction and alignment were kept."
    return detail


def _body_scope_detail(plan: TableFontPlan) -> str:
    sentences = [
        sentence
        for planned, sentence in (
            (
                any(
                    not item.layout and item.color is None and not keeps_inline_code(item)
                    for item in plan.paragraphs
                ),
                " Small print and other lines with an authored size were set in the Sarj font; their size, colour and alignment were kept.",
            ),
            (
                any(item.color is not None for item in plan.paragraphs),
                " Titles set by hand in a large size took the Sarj heading colour.",
            ),
            (
                bool(plan.blank_spacers),
                " Empty lines left by a markdown import were made smaller; no text was removed.",
            ),
            (
                bool(plan.code_blocks),
                " Code blocks were shaded and kept on one page; their text and font were kept."
                if not any(block.restore_font for block in plan.code_blocks)
                else " Code blocks were shaded and kept on one page; YAML that had lost its monospace font was set in Courier New. Their text and indentation were kept.",
            ),
            (
                any(map(keeps_inline_code, plan.paragraphs))
                or any(map(keeps_inline_code, plan.lists)),
                " Lines with inline code were set in the Sarj font; the code kept its own font and colour.",
            ),
            (
                any(
                    item.source_element is not None and not keeps_inline_code(item)
                    for item in plan.lists
                ),
                " Arabic list items were set in Tajawal with list spacing; their bullets and direction were preserved.",
            ),
            (
                _sets_arabic_font(plan),
                " Arabic text was set in Tajawal with body line spacing; its direction and alignment were preserved.",
            ),
        )
        if planned
    ]
    return "".join(sentences)


def _sets_arabic_font(plan: TableFontPlan) -> bool:
    return any(paragraph.layout for paragraph in plan.paragraphs) or any(
        run.family is not None for target in plan.targets for run in target.runs
    )


def _sarj_font_paragraph_ids(document: DocumentIR, plan: TableFontPlan | None) -> frozenset[str]:
    return _paragraph_ids_at(
        document,
        frozenset((target.tab_id, target.start) for target in (plan.paragraphs if plan else ()))
        | frozenset(
            (item.tab_id, item.start)
            for item in (plan.lists if plan else ())
            if item.source_element is not None
        ),
    )


def _sarj_title_colour_ids(document: DocumentIR, plan: TableFontPlan | None) -> frozenset[str]:
    return _paragraph_ids_at(
        document,
        frozenset(
            (target.tab_id, target.start)
            for target in (plan.paragraphs if plan else ())
            if target.color is not None
        ),
    )


def _paragraph_ids_at(
    document: DocumentIR, starts: frozenset[tuple[DocsTabId, int]]
) -> frozenset[str]:
    return frozenset(
        block.id
        for block in document.blocks
        if block.source_range is not None
        and block.source_range.segment_id is None
        and (block.source_range.tab_id, block.source_range.start_index) in starts
    )


def _visual_authority_detail(*, restyled: bool, coloured: bool) -> str:
    if coloured:
        return "Authored title size, alignment, and emphasis were preserved and the title was set in the Sarj font and heading colour; wording cleanup was skipped for this paragraph. Full Sarj typography was not applied."
    if restyled:
        return "Authored title size, color, alignment, and emphasis were preserved and the text was set in the Sarj font; wording cleanup was skipped for this paragraph. Full Sarj typography was not applied."
    return "Authored title size, color, alignment, font family, and emphasis were preserved unchanged; wording cleanup was skipped for this paragraph. Full Sarj typography was not applied."


def authored_size_font_anchors(document: DocumentIR) -> frozenset[tuple[DocsTabId, int]]:
    return frozenset(
        (block.source_range.tab_id, block.source_range.start_index)
        for block in document.blocks
        if block.source_range is not None
        and block.source_range.segment_id is None
        and block.kind is BlockKind.PARAGRAPH
        and block.preserved_visual_authority
        and block.native_bullet_json is None
    )


def code_block_anchors(document: DocumentIR) -> frozenset[tuple[DocsTabId, int]]:
    return frozenset(
        (block.source_range.tab_id, block.source_range.start_index)
        for block in document.blocks
        if block.source_range is not None
        and block.source_range.segment_id is None
        and block.kind is BlockKind.CODE
        and not block.editable
        and not block.preserved_visual_authority
        and block.native_bullet_json is None
    )


def _font_proof_document(
    document: dict[str, JsonValue], checkpoint: InPlaceCheckpoint, *, applied: bool
) -> dict[str, JsonValue]:
    plan = checkpoint.table_font_plan
    return document if plan is None else script_font_proof_document(document, plan, applied=applied)


def list_font_anchors(document: DocumentIR) -> frozenset[tuple[DocsTabId, int]]:
    return frozenset(
        (block.source_range.tab_id, block.source_range.start_index)
        for block in document.blocks
        if block.source_range is not None
        and block.source_range.segment_id is None
        and block.native_bullet_json is not None
        and (block.editable or bool(block.font_style_ranges))
        and not block.preserved_font_family
        and not block.preserved_visual_authority
        and block.preserved_paragraph_style_sha256 is None
    )


def script_list_anchors(document: DocumentIR) -> frozenset[tuple[DocsTabId, int]]:
    return frozenset(
        (block.source_range.tab_id, block.source_range.start_index)
        for block in document.blocks
        if block.source_range is not None
        and block.source_range.segment_id is None
        and block.native_bullet_json is not None
        and block.preserved_font_family
        and not block.preserved_visual_authority
        and block.preserved_paragraph_style_sha256 is None
    )


def _body_edit_moves_table_indexes(original: DocumentIR, transformed: DocumentIR) -> bool:
    return original.tab_ids != transformed.tab_ids or [
        (block.id, block.text, block.source_range) for block in original.blocks
    ] != [(block.id, block.text, block.source_range) for block in transformed.blocks]
