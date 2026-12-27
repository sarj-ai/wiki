from copy import deepcopy
from dataclasses import dataclass
from http import HTTPStatus
import json
from types import SimpleNamespace
from typing import Self, TypedDict, Unpack, override
import uuid

from googleapiclient.http import HttpMock, HttpRequest
from pydantic import JsonValue
import pytest

from app.document_transform.errors import (
    DocumentGatewayError,
    InPlacePostMutationVerificationError,
    OutputVerificationError,
)
from app.document_transform.executor import DocumentTransformExecutor
from app.document_transform.gateway import DocumentGateway
from app.document_transform.google_gateway import GoogleDocumentGateway
from app.document_transform.native_chips.flow import (
    NativeChipCheckpoint,
    NativeChipProvider,
    PendingNativeChipCheckpoint,
    plan_native_chips,
)
from app.document_transform.readability_json import array, bodies, document_digest, obj
from app.document_transform.schemas import (
    CompletedInPlaceCheckpoint,
    DocumentTransformRequest,
    FindingSeverity,
    MarkdownSource,
    OutputStrategy,
    TransformMode,
)
from app.files.service import GoogleFilesService
from app.identifiers import FileId, TaskId
from app.models.user import User
from tests.postprocessing_support import unexpected_rollback
from tests.test_document_transform import (
    _CheckpointStore,
    _CopyCheckpointStore,
    _Gateway,
    _Generator,
    _in_place_request,
    _InPlaceGateway,
)
from tests.test_native_chip_flow import chip_elements, chip_fixture


def _executor(
    gateway: DocumentGateway,
    store: _CopyCheckpointStore | _CheckpointStore,
    task_id: TaskId,
    *,
    resume: bool = False,
) -> DocumentTransformExecutor:
    return DocumentTransformExecutor(
        gateway=gateway,
        generator=_Generator(),
        checkpoint_store=store,
        task_id=task_id,
        lease_token=uuid.uuid7(),
        checkpoint=store.checkpoints[-1] if resume else None,
        checkpoint_generation=store.generation,
    )


def _setup(strategy: OutputStrategy, mode: TransformMode):
    if strategy is OutputStrategy.COPY:
        gateway: DocumentGateway = _Gateway()
        store: _CopyCheckpointStore | _CheckpointStore = _CopyCheckpointStore()
        request = DocumentTransformRequest(
            source=MarkdownSource(
                kind="markdown",
                content="The gallery records every visit.",
                name="Native chip stage fixture",
                destination_folder_id=FileId("folder"),
            ),
            mode=mode,
        )
    else:
        gateway = _InPlaceGateway("The gallery records every visit.")
        store = _CheckpointStore(gateway.events)
        request = _in_place_request(mode)
    return gateway, store, request


@pytest.mark.parametrize("strategy", [OutputStrategy.COPY, OutputStrategy.IN_PLACE])
@pytest.mark.parametrize("mode", [TransformMode.FORMAT, TransformMode.BOTH])
@pytest.mark.parametrize("interrupt", ["before-write", "after-write"])
async def test_chip_stage_recovers_copy_and_in_place_without_duplicating_native_chips(
    strategy: OutputStrategy, mode: TransformMode, interrupt: str
) -> None:
    gateway, store, request = _setup(strategy, mode)
    task_id = TaskId(uuid.uuid7())
    executor = _executor(gateway, store, task_id)
    base = await executor.execute(operation_id=task_id, request=request)
    document = chip_fixture("before")
    document.update({"documentId": base.output.file_id, "revisionId": base.output_revision_id})
    writes = 0
    mutations = 0

    async def read(document_id: FileId) -> dict[str, JsonValue]:
        assert document_id == base.output.file_id
        return deepcopy(document)

    async def write(document_id: FileId, checkpoint: NativeChipCheckpoint) -> None:
        nonlocal writes, mutations
        assert store.checkpoints[-1].native_chips == checkpoint
        assert not checkpoint.complete
        assert document_id == base.output.file_id
        writes += 1
        if writes == 1 and interrupt == "before-write":
            raise TimeoutError
        mutations += 1
        document.clear()
        document.update(
            _chip_fixture_with_marker(
                "after",
                original="sarj_native_date_range_canary_20261112",
                marker=checkpoint.marker_name,
            )
        )
        document["documentId"] = document_id
        if writes == 1 and interrupt == "after-write":
            raise TimeoutError

    gateway.native_chip_provider = NativeChipProvider(read, write, rollback=unexpected_rollback)
    with pytest.raises(TimeoutError):
        await executor._finish_native_chips(operation_id=task_id, request=request, result=base)
    assert store.checkpoints[-1].native_chips is not None
    assert not store.checkpoints[-1].native_chips.complete
    result = await _executor(gateway, store, task_id, resume=True).execute(
        operation_id=task_id,
        request=request,
    )
    assert result.output_revision_id == "r2"
    assert result.deterministic_patch_count == base.deterministic_patch_count + 2
    assert result.validation == base.validation
    assert result.needs_review
    assert any(
        finding.code == "native_place_skipped_native_place_insertion_unsupported_by_verified_api"
        for finding in result.findings
    )
    assert mutations == 1
    assert sum(finding.code == "native_dates_converted" for finding in result.findings) == 1
    assert store.checkpoints[-1].native_chip_result == result
    assert (
        await _executor(gateway, store, task_id, resume=True).execute(
            operation_id=task_id,
            request=request,
        )
        == result
    )
    assert mutations == 1


async def test_unslop_does_not_plan_or_write_native_conversions() -> None:
    gateway, store, request = _setup(OutputStrategy.COPY, TransformMode.UNSLOP)
    task_id = TaskId(uuid.uuid7())

    async def forbidden_read(_: FileId) -> dict[str, JsonValue]:
        pytest.fail("Unslop cannot plan new native chips")

    async def forbidden_write(_: FileId, __: NativeChipCheckpoint) -> None:
        pytest.fail("Unslop cannot convert native chips")

    gateway.native_chip_provider = NativeChipProvider(forbidden_read, forbidden_write)
    await _executor(gateway, store, task_id).execute(operation_id=task_id, request=request)
    assert all(checkpoint.native_chips is None for checkpoint in store.checkpoints)


class _ChipDocsFixture(GoogleDocumentGateway):
    def __init__(self, store: _CheckpointStore, task_id: TaskId, outcome: str) -> None:
        super().__init__(user=User(), files=object.__new__(GoogleFilesService), logo_uri="")
        self.store = store
        self.outcome = outcome
        self.marker_name = f"sarj_native_chips_{task_id.hex}"
        self.before = chip_fixture("before")
        self.before["documentId"] = "source"
        self.document = self.before
        self.writes: list[dict[str, JsonValue]] = []

    @override
    def _docs(self) -> Self:
        return self

    def documents(self) -> SimpleNamespace:
        return SimpleNamespace(batchUpdate=self._batch_update)

    @override
    def _get_document_sync(self, file_id: FileId) -> dict[str, JsonValue]:
        assert file_id == "source"
        checkpoint = self.store.checkpoints[-1]
        assert isinstance(checkpoint, CompletedInPlaceCheckpoint)
        if not self.writes:
            self.before["revisionId"] = checkpoint.current_revision_id
        return deepcopy(self.document)

    def _batch_update(self, **request: Unpack[_DocsBatch]) -> HttpRequest:
        assert request["documentId"] == "source"
        body = request["body"]
        self.writes.append(body)
        plan = self.store.checkpoints[-1].native_chips
        assert isinstance(plan, PendingNativeChipCheckpoint)
        payload = self._forward(body, plan) if len(self.writes) == 1 else self._inverse(body, plan)
        http = HttpMock(headers={"status": "200"})
        http.data = json.dumps(payload).encode()
        return HttpRequest(
            http,
            lambda _response, _body: payload,
            "https://example.invalid/batchUpdate",
            method="POST",
        )

    def _forward(
        self, body: dict[str, JsonValue], plan: PendingNativeChipCheckpoint
    ) -> dict[str, JsonValue]:
        assert document_digest(plan.before) == document_digest(self.before)
        assert body == {
            "writeControl": {"requiredRevisionId": self.before["revisionId"]},
            "requests": [
                {"createNamedRange": {"name": self.marker_name, "range": plan.marker_range}},
                *plan.requests,
            ],
        }
        if self.outcome == "rejected":
            raise DocumentGatewayError(http_status=HTTPStatus.BAD_REQUEST, retryable=False)
        self.document = _chip_readback(self.marker_name, self.outcome)
        if self.outcome == "unacknowledged":
            return {}
        return {
            "documentId": self.document["documentId"],
            "writeControl": {"requiredRevisionId": "r2"},
            "replies": [{"createNamedRange": {"namedRangeId": "kix.unnkkmredgem"}}],
        }

    def _inverse(
        self, body: dict[str, JsonValue], plan: PendingNativeChipCheckpoint
    ) -> dict[str, JsonValue]:
        assert body["writeControl"] == {"requiredRevisionId": "r2"}
        if self.outcome == "rollback-stale":
            raise DocumentGatewayError(http_status=HTTPStatus.BAD_REQUEST, retryable=False)
        assert isinstance(batch := body["requests"], list)
        assert batch[0] == {
            "deleteNamedRange": {
                "namedRangeId": "kix.unnkkmredgem",
                "tabsCriteria": {"tabIds": ["t.0"]},
            }
        }
        assert [item["insertText"] for item in map(obj, batch) if "insertText" in item] == [
            {"location": {"tabId": "t.0", "index": index}, "text": span.original_text}
            for index, span in zip((99, 97), plan.spans, strict=True)
        ]
        if self.outcome == "rollback":
            self.document = {**self.before, "revisionId": "restored"}
        return {}


class _DocsBatch(TypedDict):
    documentId: FileId
    body: dict[str, JsonValue]


@dataclass(frozen=True, slots=True)
class _ChipFormatFixture:
    gateway: _InPlaceGateway
    store: _CheckpointStore
    google: _ChipDocsFixture


def _chip_format_fixture(outcome: str, task_id: TaskId) -> _ChipFormatFixture:
    gateway = _InPlaceGateway("The gallery records every visit.")
    store = _CheckpointStore(gateway.events)
    google = _ChipDocsFixture(store, task_id, outcome)
    gateway.native_chip_provider = google.native_chip_provider
    gateway.in_place_native_chip_provider = google.in_place_native_chip_provider
    return _ChipFormatFixture(gateway, store, google)


@pytest.mark.parametrize(
    ("outcome", "finding"),
    [("converted", "native_dates_converted"), ("rejected", "native_dates_provider_rejected")],
)
async def test_format_original_uses_registered_google_chip_provider(
    outcome: str, finding: str
) -> None:
    task_id = TaskId(uuid.uuid7())
    fixture = _chip_format_fixture(outcome, task_id)
    request = _in_place_request(TransformMode.FORMAT)
    result = await _executor(fixture.gateway, fixture.store, task_id).execute(
        operation_id=task_id, request=request
    )
    assert result.output_revision_id == fixture.google.document["revisionId"]
    assert any(item.code == finding for item in result.findings)
    assert (
        await _executor(fixture.gateway, fixture.store, task_id, resume=True).execute(
            operation_id=task_id, request=request
        )
        == result
    )
    assert len(fixture.google.writes) == 1


@pytest.mark.parametrize(
    ("outcome", "writes"),
    [
        ("rollback-mismatch", 2),
        ("rollback-stale", 2),
        ("concurrent", 1),
        ("changed-text", 1),
        ("unacknowledged", 1),
        ("unknown-node", 1),
    ],
)
async def test_format_original_holds_unverified_chip_write(outcome: str, writes: int) -> None:
    task_id = TaskId(uuid.uuid7())
    fixture = _chip_format_fixture(outcome, task_id)
    with pytest.raises(InPlacePostMutationVerificationError):
        await _executor(fixture.gateway, fixture.store, task_id).execute(
            operation_id=task_id, request=_in_place_request(TransformMode.FORMAT)
        )
    assert len(fixture.google.writes) == writes


async def test_format_original_restores_verified_date_preimage() -> None:
    task_id = TaskId(uuid.uuid7())
    fixture = _chip_format_fixture("rollback", task_id)
    with pytest.raises(OutputVerificationError):
        await _executor(fixture.gateway, fixture.store, task_id).execute(
            operation_id=task_id, request=_in_place_request(TransformMode.FORMAT)
        )
    assert len(fixture.google.writes) == 2
    assert document_digest(fixture.google.document) == document_digest(fixture.google.before)
    assert fixture.google.document["revisionId"] == "restored"


def _chip_readback(marker_name: str, outcome: str) -> dict[str, JsonValue]:
    after = _chip_fixture_with_marker(
        "after", original="sarj_native_date_range_canary_20261112", marker=marker_name
    )
    after["documentId"] = "source"
    target = next(part for part in chip_elements(after) if part.get("startIndex") == 97)
    chip = obj(target["dateElement"])
    if outcome not in {"converted", "rejected"}:
        obj(chip["dateElementProperties"])["timestamp"] = "2026-11-16T00:30:00Z"
    if outcome == "concurrent":
        after["revisionId"] = "concurrent-editor"
    if outcome == "changed-text":
        nearby = next(obj(part["textRun"]) for part in chip_elements(after) if "textRun" in part)
        nearby["content"] = str(nearby["content"]).replace("NYC", "NXC")
    if outcome == "unknown-node":
        chip["suggestedDeletionIds"] = ["suggestion"]
    return after


def _chip_fixture_with_marker(name: str, *, original: str, marker: str) -> dict[str, JsonValue]:
    document = chip_fixture(name)
    _, tab = next(bodies(document))
    ranges = obj(tab["namedRanges"])
    group = obj(ranges.pop(original))
    group["name"] = marker
    for definition in array(group["namedRanges"]):
        obj(definition)["name"] = marker
    ranges[marker] = group
    return document


async def test_already_written_legacy_quoted_conversions_recover_with_review_and_exactly_once_counts() -> (
    None
):
    gateway, store, request = _setup(OutputStrategy.COPY, TransformMode.FORMAT)
    task_id = TaskId(uuid.uuid7())
    executor = _executor(gateway, store, task_id)
    base = await executor.execute(operation_id=task_id, request=request)
    before = chip_fixture("table_style_before")
    before.update({"documentId": base.output.file_id, "revisionId": base.output_revision_id})
    legacy = plan_native_chips(before, operation_id=task_id, planner_version=1)
    assert legacy is not None
    payload = legacy.model_dump()
    payload.pop("planner_version")
    legacy = PendingNativeChipCheckpoint.model_validate(payload)
    assert legacy.planner_version == 1
    after = _chip_fixture_with_marker(
        "table_style_after",
        original="sarj_native_chips_00000000000000000000000000000002",
        marker=legacy.marker_name,
    )
    after["documentId"] = base.output.file_id

    async def read(_: FileId) -> dict[str, JsonValue]:
        return deepcopy(after)

    async def forbidden_write(_: FileId, __: NativeChipCheckpoint) -> None:
        pytest.fail("Already-written legacy chip conversion cannot be repeated")

    gateway.native_chip_provider = NativeChipProvider(read, forbidden_write)
    await executor._save_readability_checkpoint(
        store.checkpoints[-1].model_copy(
            update={
                "native_chips": legacy,
                "native_chip_result": base,
            }
        )
    )
    result = await executor._finish_native_chips(operation_id=task_id, request=request, result=base)
    assert result.needs_review
    assert result.applied_patch_count == base.applied_patch_count + 4
    assert (
        sum(
            finding.code == "native_legacy_protected_conversion_needs_review"
            for finding in result.findings
        )
        == 1
    )
    assert (
        await _executor(gateway, store, task_id, resume=True).execute(
            operation_id=task_id,
            request=request,
        )
        == result
    )


def _one_paragraph_document(text: str) -> dict[str, JsonValue]:
    end = 1 + len(text) + 1
    return {
        "title": "Roadmap",
        "tabs": [
            {
                "tabProperties": {"tabId": "t.0", "index": 0},
                "documentTab": {
                    "body": {
                        "content": [
                            {"endIndex": 1, "sectionBreak": {"sectionStyle": {}}},
                            {
                                "startIndex": 1,
                                "endIndex": end,
                                "paragraph": {
                                    "elements": [
                                        {
                                            "startIndex": 1,
                                            "endIndex": end,
                                            "textRun": {"content": f"{text}\n", "textStyle": {}},
                                        }
                                    ],
                                    "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"},
                                },
                            },
                        ]
                    }
                },
            }
        ],
    }


@pytest.mark.parametrize(
    ("text", "code", "needs_review"),
    [
        pytest.param(
            "Billing ships May 15.",
            "native_date_skipped_year_not_stated",
            False,
            id="year-not-stated",
        ),
        pytest.param(
            "Billing ships 13 to 15 May 2026.",
            "native_date_skipped_date_range_shares_month_or_year",
            False,
            id="shared-range",
        ),
        pytest.param(
            "Billing ships February 30.",
            "native_date_skipped_ambiguous_or_invalid_date",
            True,
            id="invalid-date",
        ),
        pytest.param(
            "Billing ships Sunday, November 14, 2026.",
            "native_date_skipped_weekday_date_conflict",
            True,
            id="weekday-conflict",
        ),
    ],
)
async def test_a_date_the_author_left_incomplete_is_kept_without_review(
    text: str, code: str, *, needs_review: bool
) -> None:
    gateway, store, request = _setup(OutputStrategy.IN_PLACE, TransformMode.FORMAT)
    task_id = TaskId(uuid.uuid7())
    base = await _executor(gateway, store, task_id).execute(operation_id=task_id, request=request)
    gateway, store, request = _setup(OutputStrategy.IN_PLACE, TransformMode.FORMAT)
    task_id = TaskId(uuid.uuid7())
    document = _one_paragraph_document(text)

    async def read(document_id: FileId) -> dict[str, JsonValue]:
        return {
            **deepcopy(document),
            "documentId": document_id,
            "revisionId": base.output_revision_id,
        }

    async def forbidden_write(_: FileId, __: NativeChipCheckpoint) -> None:
        pytest.fail("A skipped date is never written")

    gateway.native_chip_provider = NativeChipProvider(read, forbidden_write)
    result = await _executor(gateway, store, task_id).execute(operation_id=task_id, request=request)
    (finding,) = (finding for finding in result.findings if finding.code.startswith("native_date"))
    assert finding.code == code
    assert (finding.severity is FindingSeverity.REVIEW) is needs_review
    assert result.needs_review is (base.needs_review or needs_review)
