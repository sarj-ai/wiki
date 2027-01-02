from copy import deepcopy
from dataclasses import replace
import json
from typing import Any, override
import uuid

import pytest

from app.document_transform.brand import DocsRequest
from app.document_transform.custom_furniture import CustomFurnitureBinding, CustomHeaderTitleTarget
from app.document_transform.errors import (
    DocumentGatewayError,
    OutputConflictError,
)
from app.document_transform.executor import DocumentTransformExecutor
from app.document_transform.gateway import (
    InPlaceInspection,
    InPlaceStageResult,
    OutputVerification,
    SourceSnapshot,
)
from app.document_transform.google_gateway import GoogleDocumentGateway
from app.document_transform.ir import DocumentIR, parse_google_document
from app.document_transform.native_table_font import TableFontPlan
from app.document_transform.readability_json import array, integer, obj
from app.document_transform.schemas import (
    DocumentTransformCheckpoint,
    DocumentTransformRequest,
    DriveFileSource,
    OutputStrategy,
    TransformMode,
)
from app.identifiers import DocsRevisionId, FileId, TaskId
from tests.native_table_style_support import (
    ARABIC_LIST_ITEMS,
    CODE_BLOCK_EDGE,
    INLINE_CODE_STYLE,
    MANUAL_TITLE,
    MANUAL_TITLE_STYLE,
    PLAIN_YAML,
    RULE_EDGE,
    SMALL_PRINT,
    SMALL_PRINT_STYLE,
    TABLE_START,
    CellRun,
    Json,
    apply_table_requests,
    arabic_document,
    arabic_list_document,
    arabic_then_prose_document,
    as_pasted,
    body_content,
    bold_cell_text,
    bold_cells,
    cell_with_runs,
    code_block_closer_document,
    fenced_code_document,
    imported_spacer_document,
    inline_code_document,
    manual_title_document,
    paragraph_parts,
    paragraph_text,
    plain_yaml_document,
    pre_code_document,
    ruled_document,
    ruled_heading,
    run_style,
    small_print_document,
    table_rows,
    with_body_shading,
    with_cell_line_spacing,
)
from tests.test_document_transform import (
    _branded_google_document,
    _CheckpointStore,
    _Gateway,
    _Generator,
)
from tests.test_document_transform_repeat import _inspection_snapshot
from tests.test_native_table_font import _document, _paragraph, imported_document


def _table_request(request: Json) -> bool:
    update = request.get("updateTextStyle")
    return (
        "updateTableCellStyle" in request
        or "updateTableRowStyle" in request
        or (isinstance(update, dict) and integer(obj(update["range"])["startIndex"]) >= TABLE_START)
    )


def _native_gateway() -> GoogleDocumentGateway:
    native = object.__new__(GoogleDocumentGateway)
    native._logo_uri = "https://example.test/logo.png"
    return native


@pytest.mark.parametrize("change", ["text", "range", "tab"])
async def test_table_scope_declines_before_write_when_preceding_body_changes(change: str) -> None:
    document = _document()
    document.clear()
    document.update(imported_document())
    snapshot = _inspection_snapshot(document)
    native = _native_gateway()
    original = parse_google_document(document, title=snapshot.title)
    first = original.blocks[0]
    assert first.source_range is not None
    transformed = replace(
        original,
        blocks=(
            replace(
                first,
                text=first.text + " Extra." if change == "text" else first.text,
                source_range=(
                    replace(first.source_range, end_index=first.source_range.end_index + 1)
                    if change == "range"
                    else first.source_range
                ),
            ),
            *original.blocks[1:],
        ),
        tab_ids=() if change == "tab" else original.tab_ids,
    )
    scope = await DocumentTransformExecutor(
        gateway=_Gateway(snapshot),
        generator=_Generator(),
        checkpoint_store=_CheckpointStore([]),
        task_id=TaskId(uuid.uuid7()),
        lease_token=uuid.uuid7(),
    )._table_font_scope(
        request=DocumentTransformRequest(
            source=DriveFileSource(
                kind="drive_file", file_id=FileId("source"), expected_modified_time="now"
            ),
            mode=TransformMode.FORMAT,
            output_strategy=OutputStrategy.IN_PLACE,
        ),
        snapshot=snapshot,
        original=original,
        transformed=transformed,
        inspection=await native.inspect_in_place(snapshot=snapshot, title=snapshot.title),
    )
    assert scope.plan is None
    assert scope.requests == []
    assert [finding.code for finding in scope.findings] == ["table_font_preserved"]
    assert "preserved" in scope.findings[0].detail
    assert document == imported_document()


@pytest.mark.parametrize("preserve_alignment", [False, True])
@pytest.mark.parametrize("tamper", ["bold", "family", "terminator"])
async def test_table_format_preserves_exact_styles_and_repeat_noop(
    monkeypatch: pytest.MonkeyPatch, *, preserve_alignment: bool, tamper: str
) -> None:
    document = _document()
    if preserve_alignment:
        document["tabs"][0]["documentTab"]["body"]["content"][0]["paragraph"]["paragraphStyle"][
            "alignment"
        ] = "CENTER"
    native = _native_gateway()
    gateway = _Gateway(_inspection_snapshot(document))
    store = _CheckpointStore([])
    events: list[str] = []
    operation = uuid.uuid7()
    task_id = TaskId(uuid.uuid7())

    async def load(_source: DriveFileSource) -> SourceSnapshot:
        return replace(
            _inspection_snapshot(document), revision_id=DocsRevisionId(document["revisionId"])
        )

    async def apply(**_kwargs: Any) -> InPlaceStageResult:
        events.append("unexpected_write")
        pytest.fail("Preserved table-only formatting must not dispatch provider requests")

    monkeypatch.setattr(gateway, "load_drive_source", load)
    monkeypatch.setattr(gateway, "inspect_in_place", native.inspect_in_place)
    monkeypatch.setattr(gateway, "verify_in_place", native.verify_in_place)
    monkeypatch.setattr(gateway, "apply_in_place_stage", apply)
    request = DocumentTransformRequest(
        source=DriveFileSource(
            kind="drive_file", file_id=FileId("source"), expected_modified_time="now"
        ),
        mode=TransformMode.FORMAT,
        output_strategy=OutputStrategy.IN_PLACE,
    )

    def executor(checkpoint: Any = None) -> DocumentTransformExecutor:
        return DocumentTransformExecutor(
            gateway=gateway,
            generator=_Generator(),
            checkpoint_store=store,
            task_id=task_id,
            lease_token=uuid.uuid7(),
            checkpoint=checkpoint,
            checkpoint_generation=store.generation,
        )

    before = deepcopy(document)
    result = await executor().execute(operation_id=operation, request=request)
    assert not result.changed
    assert not result.needs_review
    assert [finding.code for finding in result.findings] == (
        ["native_paragraph_layout_preserved", "table_font_preserved"]
        if preserve_alignment
        else ["table_font_preserved"]
    )
    assert all(finding.severity.value == "informational" for finding in result.findings)
    assert events == []
    assert document == before
    assert all(checkpoint.table_font_plan is None for checkpoint in store.checkpoints)
    assert (
        await executor(store.checkpoints[-1]).execute(operation_id=operation, request=request)
        == result
    )
    again = await executor().execute(operation_id=uuid.uuid7(), request=request)
    assert not again.changed
    assert not again.needs_review
    assert events == []
    previous = store.checkpoints[-1].model_copy(
        update={"request_builder_version": "google-docs-requests-v24"}
    )
    with pytest.raises(OutputConflictError):
        await executor(previous).execute(operation_id=operation, request=request)
    assert events == []
    parts = _paragraph(document)["paragraph"]["elements"]
    if tamper == "bold":
        parts[0]["textRun"]["textStyle"]["bold"] = False
    else:
        part = parts[-1] if tamper == "terminator" else parts[0]
        part["textRun"]["textStyle"]["weightedFontFamily"]["fontFamily"] = "Changed Family"
    verification = await native.verify_in_place(
        document=document,
        title=_inspection_snapshot(before).title,
        expected=parse_google_document(before, title=_inspection_snapshot(before).title),
        structural_sha256=store.checkpoints[-1].structural_sha256,
        protected_structure_sha256=store.checkpoints[-1].protected_structure_sha256,
        verify_brand=True,
    )
    assert not verification.structure_preserved


async def test_table_font_budget_preserves_table_before_any_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = _document()
    native = _native_gateway()
    gateway = _Gateway(_inspection_snapshot(document))
    monkeypatch.setattr(gateway, "inspect_in_place", native.inspect_in_place)
    monkeypatch.setattr(
        "app.document_transform.executor.table_font_requests",
        lambda _plan: [{"updateTextStyle": {}}] * 2501,
    )
    result = await DocumentTransformExecutor(
        gateway=gateway,
        generator=_Generator(),
        checkpoint_store=_CheckpointStore([]),
        task_id=TaskId(uuid.uuid7()),
        lease_token=uuid.uuid7(),
    ).execute(
        operation_id=uuid.uuid7(),
        request=DocumentTransformRequest(
            source=DriveFileSource(
                kind="drive_file", file_id=FileId("source"), expected_modified_time="now"
            ),
            mode=TransformMode.FORMAT,
            output_strategy=OutputStrategy.IN_PLACE,
        ),
    )
    assert not result.changed
    assert [finding.code for finding in result.findings] == ["table_font_preserved"]
    assert "preserved" in result.findings[0].detail
    assert document == _document()


@pytest.mark.parametrize("imported", [False, True])
@pytest.mark.parametrize("outage", [False, True])
async def test_table_plan_survives_header_stage_without_replanning(
    monkeypatch: pytest.MonkeyPatch, *, outage: bool, imported: bool
) -> None:
    document = _document()
    if imported:
        document.clear()
        document.update(imported_document())
    tab = document["tabs"][0]["documentTab"]
    tab["headers"] = {}
    tab["documentStyle"].pop("defaultHeaderId")
    native = _native_gateway()
    gateway = _Gateway(_inspection_snapshot(document))
    store = _CheckpointStore([])
    events: list[str] = []
    operation = uuid.uuid7()
    task_id = TaskId(uuid.uuid7())

    async def load(_source: DriveFileSource) -> SourceSnapshot:
        return replace(
            _inspection_snapshot(document), revision_id=DocsRevisionId(document["revisionId"])
        )

    async def apply(
        *,
        document_id: FileId,
        required_revision_id: DocsRevisionId,
        marker_name: str,
        marker_range: DocsRequest,
        requests: list[DocsRequest],
    ) -> InPlaceStageResult:
        assert document_id == FileId("source")
        assert required_revision_id
        assert marker_name
        assert marker_range
        assert (store.checkpoints[-1].table_font_plan is not None) is imported
        if "createHeader" in requests[0]:
            if not events:
                tab["headers"] = {"header-a": {"content": []}}
                tab["documentStyle"]["defaultHeaderId"] = "header-a"
                document["revisionId"] = "headers"
                events.append("headers")
                if outage:
                    raise DocumentGatewayError
        else:
            table_requests = [request for request in requests if _table_request(request)]
            assert bool(table_requests) is imported
            formatted = deepcopy(document)
            formatted.clear()
            formatted.update(apply_table_requests(document, table_requests))
            formatted["tabs"][0]["documentTab"]["headers"] = deepcopy(
                _branded_google_document()["tabs"][0]["documentTab"]["headers"]
            )
            document.clear()
            document.update(formatted)
            document["revisionId"] = "formatted"
            events.append("content")
        return InPlaceStageResult(DocsRevisionId(document["revisionId"]), deepcopy(document))

    monkeypatch.setattr(gateway, "load_drive_source", load)
    monkeypatch.setattr(gateway, "inspect_in_place", native.inspect_in_place)
    monkeypatch.setattr(gateway, "verify_in_place", native.verify_in_place)
    monkeypatch.setattr(gateway, "apply_in_place_stage", apply)
    request = DocumentTransformRequest(
        source=DriveFileSource(
            kind="drive_file", file_id=FileId("source"), expected_modified_time="now"
        ),
        mode=TransformMode.FORMAT,
        output_strategy=OutputStrategy.IN_PLACE,
    )

    def executor(checkpoint: Any = None) -> DocumentTransformExecutor:
        return DocumentTransformExecutor(
            gateway=gateway,
            generator=_Generator(),
            checkpoint_store=store,
            task_id=task_id,
            lease_token=uuid.uuid7(),
            checkpoint=checkpoint,
            checkpoint_generation=store.generation,
        )

    if outage:
        with pytest.raises(DocumentGatewayError):
            await executor().execute(operation_id=operation, request=request)
    result = await executor(store.checkpoints[-1] if outage else None).execute(
        operation_id=operation, request=request
    )
    assert result.changed
    assert result.validation.structure_preserved
    assert events == ["headers", "content"]
    assert all(
        checkpoint.table_font_plan == store.checkpoints[0].table_font_plan
        for checkpoint in store.checkpoints
    )


async def test_table_over_budget_scope_is_declined_before_header_creation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = _document()
    tab = document["tabs"][0]["documentTab"]
    tab["headers"] = {}
    tab["documentStyle"].pop("defaultHeaderId")
    native = _native_gateway()
    gateway = _Gateway(_inspection_snapshot(document))
    store = _CheckpointStore([])
    monkeypatch.setattr(gateway, "inspect_in_place", native.inspect_in_place)
    monkeypatch.setattr(
        "app.document_transform.executor.table_font_requests",
        lambda _plan: [{"updateTextStyle": {}}] * 2501,
    )

    async def before_write(**kwargs: Any) -> InPlaceStageResult:
        assert store.checkpoints[-1].table_font_plan is None
        assert [finding.code for finding in store.checkpoints[-1].findings] == [
            "table_font_preserved"
        ]
        assert all("createHeader" in request for request in kwargs["requests"])
        raise DocumentGatewayError

    monkeypatch.setattr(gateway, "apply_in_place_stage", before_write)
    with pytest.raises(DocumentGatewayError):
        await DocumentTransformExecutor(
            gateway=gateway,
            generator=_Generator(),
            checkpoint_store=store,
            task_id=TaskId(uuid.uuid7()),
            lease_token=uuid.uuid7(),
        ).execute(
            operation_id=uuid.uuid7(),
            request=DocumentTransformRequest(
                source=DriveFileSource(
                    kind="drive_file", file_id=FileId("source"), expected_modified_time="now"
                ),
                mode=TransformMode.FORMAT,
                output_strategy=OutputStrategy.IN_PLACE,
            ),
        )
    assert not tab["headers"]


class _TableStyleGateway(_Gateway):
    def __init__(self, document: Json) -> None:
        super().__init__(_inspection_snapshot(document))
        self.document = document
        self.native = _native_gateway()
        self.writes: list[list[DocsRequest]] = []

    @override
    async def load_drive_source(self, source: DriveFileSource) -> SourceSnapshot:
        assert source.file_id == FileId("source")
        return replace(
            _inspection_snapshot(self.document),
            revision_id=DocsRevisionId(str(self.document["revisionId"])),
        )

    @override
    async def inspect_in_place(
        self,
        *,
        snapshot: SourceSnapshot,
        title: str,
        table_font_plan: TableFontPlan | None = None,
    ) -> InPlaceInspection:
        return await self.native.inspect_in_place(
            snapshot=snapshot, title=title, table_font_plan=table_font_plan
        )

    @override
    async def verify_in_place(
        self,
        *,
        document: DocsRequest,
        title: str,
        expected: DocumentIR,
        structural_sha256: str,
        protected_structure_sha256: str,
        verify_brand: bool,
        custom_furniture: tuple[CustomFurnitureBinding, ...] = (),
        custom_header_titles: tuple[CustomHeaderTitleTarget, ...] = (),
        table_font_plan: TableFontPlan | None = None,
    ) -> OutputVerification:
        return await self.native.verify_in_place(
            document=document,
            title=title,
            expected=expected,
            structural_sha256=structural_sha256,
            protected_structure_sha256=protected_structure_sha256,
            verify_brand=verify_brand,
            custom_furniture=custom_furniture,
            custom_header_titles=custom_header_titles,
            table_font_plan=table_font_plan,
        )

    @override
    async def apply_in_place_stage(
        self,
        *,
        document_id: FileId,
        required_revision_id: DocsRevisionId,
        marker_name: str,
        marker_range: DocsRequest,
        requests: list[DocsRequest],
    ) -> InPlaceStageResult:
        assert document_id == FileId("source")
        assert required_revision_id == self.document["revisionId"]
        assert marker_name
        assert marker_range
        assert all(
            set(request)
            <= {
                "updateDocumentStyle",
                "updateTableCellStyle",
                "updateTableRowStyle",
                "updateTableColumnProperties",
                "updateTextStyle",
                "updateParagraphStyle",
            }
            for request in requests
        )
        formatted = apply_table_requests(self.document, requests)
        self.document.clear()
        self.document.update(formatted)
        revision = DocsRevisionId(f"formatted-{len(self.writes)}")
        self.document["revisionId"] = revision
        self.writes.append(requests)
        return InPlaceStageResult(revision, deepcopy(self.document))


@pytest.mark.parametrize(
    "document",
    [
        pytest.param(imported_document(), id="imported"),
        pytest.param(imported_document(padding_pt=5), id="docs-default-padding"),
        pytest.param(
            bold_cells(imported_document(header_rows=0, padding_pt=5), (0,), (0, 1)),
            id="docs-bold-first-row",
        ),
        pytest.param(
            with_cell_line_spacing(imported_document(padding_pt=5), 100),
            id="docs-single-line-cells",
        ),
        pytest.param(arabic_document(imported_document), id="arabic"),
        pytest.param(arabic_then_prose_document(imported_document), id="arabic-then-prose"),
        pytest.param(arabic_list_document(imported_document), id="arabic-list"),
        pytest.param(with_body_shading(imported_document(padding_pt=5)), id="status-shading"),
        pytest.param(
            as_pasted(bold_cells(imported_document(header_rows=0), (0,), (0, 1)), (45.75, 34.5)),
            id="web-paste",
        ),
        pytest.param(
            as_pasted(
                bold_cell_text(bold_cells(imported_document(header_rows=0), (0,), (0, 1)), 1, 0),
                (45.75, 34.5),
            ),
            id="web-paste-bold-label",
        ),
        pytest.param(
            as_pasted(
                cell_with_runs(
                    bold_cells(imported_document(header_rows=0), (0,), (0, 1)),
                    1,
                    0,
                    CellRun("Al"),
                    CellRun("pha", {"bold": True}),
                ),
                (45.75, 34.5),
            ),
            id="web-paste-bold-cell-end",
        ),
    ],
)
async def test_imported_table_is_restyled_in_place_verified_and_repeat_noop(
    document: Json,
) -> None:
    gateway = _TableStyleGateway(document)
    writes = gateway.writes
    store = _CheckpointStore([])
    operation = uuid.uuid7()
    task_id = TaskId(uuid.uuid7())
    request = DocumentTransformRequest(
        source=DriveFileSource(
            kind="drive_file", file_id=FileId("source"), expected_modified_time="now"
        ),
        mode=TransformMode.FORMAT,
        output_strategy=OutputStrategy.IN_PLACE,
    )

    def executor(
        checkpoint: DocumentTransformCheckpoint | None = None,
    ) -> DocumentTransformExecutor:
        return DocumentTransformExecutor(
            gateway=gateway,
            generator=_Generator(),
            checkpoint_store=store,
            task_id=task_id,
            lease_token=uuid.uuid7(),
            checkpoint=checkpoint,
            checkpoint_generation=store.generation,
        )

    def cell_text() -> list[str]:
        return [
            paragraph_text(obj(array(obj(cell)["content"])[0]))
            for row in table_rows(document)
            for cell in array(row["tableCells"])
        ]

    source_text = cell_text()
    result = await executor().execute(operation_id=operation, request=request)
    assert result.changed
    assert not result.needs_review
    assert result.validation.structure_preserved
    assert "table_font_scope" in [finding.code for finding in result.findings]
    assert len(writes) == 1
    plan = store.checkpoints[-1].table_font_plan
    assert plan is not None
    assert any(
        "updateParagraphStyle" in write and _touches(write, TABLE_START) for write in writes[0]
    ) == (
        any(target.line_spacing for target in plan.targets)
        or any(paragraph.layout for paragraph in plan.paragraphs)
    )
    assert cell_text() == source_text
    assert (
        await executor(store.checkpoints[-1]).execute(operation_id=operation, request=request)
        == result
    )
    assert len(writes) == 1
    again = await executor().execute(operation_id=uuid.uuid7(), request=request)
    assert not again.changed
    assert not again.needs_review
    assert len(writes) == 1


@pytest.mark.parametrize(
    ("source", "finding"),
    [
        pytest.param(
            ruled_document(_branded_google_document(), edge=RULE_EDGE),
            "horizontal rule",
            id="rule",
        ),
        pytest.param(
            ruled_document(_branded_google_document(), edge=CODE_BLOCK_EDGE),
            "horizontal rule",
            id="code-block",
        ),
        pytest.param(
            ruled_document(_branded_google_document(), text="الخطوات الأساسية", prefixed=False),
            "Arabic headings",
            id="arabic",
        ),
        pytest.param(
            ruled_document(
                _branded_google_document(),
                named="NORMAL_TEXT",
                run_style={"fontSize": {"magnitude": 8, "unit": "PT"}},
            ),
            "Paragraphs that share a line",
            id="ruled-body",
        ),
    ],
)
async def test_ruled_heading_is_formatted_in_place_verified_and_repeat_noop(
    source: Json, finding: str
) -> None:
    document = deepcopy(source)
    gateway = _TableStyleGateway(document)
    store = _CheckpointStore([])
    request = DocumentTransformRequest(
        source=DriveFileSource(
            kind="drive_file", file_id=FileId("source"), expected_modified_time="now"
        ),
        mode=TransformMode.FORMAT,
        output_strategy=OutputStrategy.IN_PLACE,
    )

    def executor() -> DocumentTransformExecutor:
        return DocumentTransformExecutor(
            gateway=gateway,
            generator=_Generator(),
            checkpoint_store=store,
            task_id=TaskId(uuid.uuid7()),
            lease_token=uuid.uuid7(),
            checkpoint_generation=store.generation,
        )

    result = await executor().execute(operation_id=uuid.uuid7(), request=request)
    assert (result.changed, result.needs_review) == (True, False)
    assert any(finding in item.detail for item in result.findings)
    before, after = ruled_heading(source), ruled_heading(document)
    kept = ("direction", "alignment", "namedStyleType")
    assert [obj(after["paragraphStyle"]).get(key) for key in kept] == [
        obj(before["paragraphStyle"]).get(key) for key in kept
    ]
    edge_kept = array(after["elements"])[0] == array(before["elements"])[0]
    assert edge_kept or len(array(before["elements"])) == 1
    again = await executor().execute(operation_id=uuid.uuid7(), request=request)
    assert (again.changed, again.needs_review, len(gateway.writes)) == (False, False, 1)


def _touches(request: Json, start: int) -> bool:
    body = obj(next(iter(request.values())))
    target = body.get("range")
    return isinstance(target, dict) and integer(obj(target)["endIndex"]) > start


async def test_code_block_paragraphs_get_no_format_writes() -> None:
    source = code_block_closer_document(_branded_google_document())
    document = deepcopy(source)
    gateway = _TableStyleGateway(document)
    store = _CheckpointStore([])
    result = await DocumentTransformExecutor(
        gateway=gateway,
        generator=_Generator(),
        checkpoint_store=store,
        task_id=TaskId(uuid.uuid7()),
        lease_token=uuid.uuid7(),
        checkpoint_generation=store.generation,
    ).execute(
        operation_id=uuid.uuid7(),
        request=DocumentTransformRequest(
            source=DriveFileSource(
                kind="drive_file", file_id=FileId("source"), expected_modified_time="now"
            ),
            mode=TransformMode.FORMAT,
            output_strategy=OutputStrategy.IN_PLACE,
        ),
    )
    assert not result.needs_review
    assert not any(_touches(request, 11) for batch in gateway.writes for request in batch)
    assert (
        obj(obj(array(document["tabs"])[0])["documentTab"])["body"]
        == obj(obj(array(source["tabs"])[0])["documentTab"])["body"]
    )


def _small_print_runs(document: Json) -> list[Json]:
    element = obj(body_content(document)[-1])
    return [obj(obj(part)["textRun"]) for part in array(obj(element["paragraph"])["elements"])]


async def test_small_print_gets_only_the_sarj_family_and_is_not_rewritten() -> None:
    source = small_print_document(imported_document)
    document = deepcopy(source)
    gateway = _TableStyleGateway(document)
    store = _CheckpointStore([])
    request = DocumentTransformRequest(
        source=DriveFileSource(
            kind="drive_file", file_id=FileId("source"), expected_modified_time="now"
        ),
        mode=TransformMode.FORMAT,
        output_strategy=OutputStrategy.IN_PLACE,
    )

    def executor() -> DocumentTransformExecutor:
        return DocumentTransformExecutor(
            gateway=gateway,
            generator=_Generator(),
            checkpoint_store=store,
            task_id=TaskId(uuid.uuid7()),
            lease_token=uuid.uuid7(),
            checkpoint_generation=store.generation,
        )

    result = await executor().execute(operation_id=uuid.uuid7(), request=request)
    assert (result.changed, result.needs_review) == (True, False)
    assert any("Small print" in finding.detail for finding in result.findings)
    assert not any("could not be proved" in finding.detail for finding in result.findings)
    family = {"fontFamily": "Nunito", "weight": 400}
    assert _small_print_runs(document)[0] == {
        "content": f"{SMALL_PRINT}\n",
        "textStyle": {**SMALL_PRINT_STYLE, "weightedFontFamily": family},
    }
    small_print = obj(obj(body_content(document)[-1])["paragraph"])
    assert (
        small_print["paragraphStyle"]
        == obj(obj(body_content(source)[-1])["paragraph"])["paragraphStyle"]
    )
    again = await executor().execute(operation_id=uuid.uuid7(), request=request)
    assert (again.changed, again.needs_review, len(gateway.writes)) == (False, False, 1)


def _in_place_executor(
    gateway: _TableStyleGateway, store: _CheckpointStore
) -> DocumentTransformExecutor:
    return DocumentTransformExecutor(
        gateway=gateway,
        generator=_Generator(),
        checkpoint_store=store,
        task_id=TaskId(uuid.uuid7()),
        lease_token=uuid.uuid7(),
        checkpoint_generation=store.generation,
    )


_IN_PLACE_FORMAT = DocumentTransformRequest(
    source=DriveFileSource(
        kind="drive_file", file_id=FileId("source"), expected_modified_time="now"
    ),
    mode=TransformMode.FORMAT,
    output_strategy=OutputStrategy.IN_PLACE,
)


async def test_manual_title_takes_the_sarj_heading_colour_and_keeps_its_size() -> None:
    source = manual_title_document(imported_document)
    document = deepcopy(source)
    gateway = _TableStyleGateway(document)
    store = _CheckpointStore([])

    result = await _in_place_executor(gateway, store).execute(
        operation_id=uuid.uuid7(), request=_IN_PLACE_FORMAT
    )
    assert (result.changed, result.needs_review) == (True, False)
    assert any("Titles set by hand" in finding.detail for finding in result.findings)
    purple = {"color": {"rgbColor": {"red": 0x39 / 255, "green": 0x28 / 255, "blue": 0x68 / 255}}}
    runs = _small_print_runs(document)
    assert runs[0] == {
        "content": f"{MANUAL_TITLE}\n",
        "textStyle": {
            **MANUAL_TITLE_STYLE,
            "weightedFontFamily": {"fontFamily": "Nunito", "weight": 400},
            "foregroundColor": purple,
        },
    }
    title = obj(obj(body_content(document)[-1])["paragraph"])
    assert (
        title["paragraphStyle"] == obj(obj(body_content(source)[-1])["paragraph"])["paragraphStyle"]
    )
    again = await _in_place_executor(gateway, store).execute(
        operation_id=uuid.uuid7(), request=_IN_PLACE_FORMAT
    )
    assert (again.changed, again.needs_review, len(gateway.writes)) == (False, False, 1)


async def test_manual_title_finding_says_the_colour_changed() -> None:
    gateway = _TableStyleGateway(deepcopy(manual_title_document(imported_document)))

    result = await _in_place_executor(gateway, _CheckpointStore([])).execute(
        operation_id=uuid.uuid7(), request=_IN_PLACE_FORMAT
    )
    notes = [
        finding.detail
        for finding in result.findings
        if finding.code == "native_visual_authority_preserved"
    ]
    assert notes
    assert all("Sarj font and heading colour" in note for note in notes)
    assert not any("color" in note for note in notes)


def _arabic_items(document: Json) -> list[Json]:
    return [
        obj(obj(element)["paragraph"])
        for element in body_content(document)
        if "bullet" in obj(obj(element).get("paragraph", {}))
    ]


async def test_arabic_list_items_take_tajawal_and_keep_their_bullets() -> None:
    source = arabic_list_document(imported_document)
    document = deepcopy(source)
    gateway = _TableStyleGateway(document)

    result = await _in_place_executor(gateway, _CheckpointStore([])).execute(
        operation_id=uuid.uuid7(), request=_IN_PLACE_FORMAT
    )
    assert (result.changed, result.needs_review) == (True, False)
    assert any("Arabic list items" in finding.detail for finding in result.findings)
    items = _arabic_items(document)
    assert [paragraph_text({"paragraph": item}) for item in items] == [
        f"{text}\n" for text in ARABIC_LIST_ITEMS
    ]
    assert {
        json.dumps(obj(obj(part)["textRun"])["textStyle"], sort_keys=True)
        for item in items
        for part in array(item["elements"])
        if obj(obj(part)["textRun"])["content"] != "\n"
    } == {json.dumps({"weightedFontFamily": {"fontFamily": "Tajawal", "weight": 400}})}
    assert [item["bullet"] for item in items] == [item["bullet"] for item in _arabic_items(source)]
    assert [obj(item["paragraphStyle"])["spaceBelow"] for item in items] == [
        {"magnitude": 2, "unit": "PT"},
        {"magnitude": 6, "unit": "PT"},
    ]


def _runs_by_text(document: Json) -> dict[str, Json]:
    return {
        str(obj(obj(part)["textRun"])["content"]).removesuffix("\n"): obj(
            obj(obj(part)["textRun"])["textStyle"]
        )
        for element in body_content(document)
        for part in array(obj(obj(element).get("paragraph", {})).get("elements", []))
        if "textRun" in obj(part)
    }


async def test_inline_code_lines_take_the_sarj_font_and_keep_their_code() -> None:
    source = inline_code_document(imported_document)
    document = deepcopy(source)
    gateway = _TableStyleGateway(document)
    store = _CheckpointStore([])

    result = await _in_place_executor(gateway, store).execute(
        operation_id=uuid.uuid7(), request=_IN_PLACE_FORMAT
    )
    assert (result.changed, result.needs_review) == (True, False)
    assert any("inline code" in finding.detail for finding in result.findings)
    assert not any("Arabic list items" in finding.detail for finding in result.findings)
    runs = _runs_by_text(document)
    nunito: Json = {"fontFamily": "Nunito", "weight": 400}
    assert [runs[text].get("weightedFontFamily") for text in ("Use ", " instead of ", ".")] == [
        nunito
    ] * 3
    assert [runs[text] for text in ("speech_rate", "voice_speed", "call.ended")] == [
        INLINE_CODE_STYLE
    ] * 3
    assert runs["New "]["weightedFontFamily"] == nunito
    assert [
        obj(obj(element).get("paragraph", {})).get("bullet") for element in body_content(document)
    ][-2:] == [{"listId": "kix.list.code", "textStyle": {}}, None]
    again = await _in_place_executor(gateway, store).execute(
        operation_id=uuid.uuid7(), request=_IN_PLACE_FORMAT
    )
    assert (again.changed, again.needs_review, len(gateway.writes)) == (False, False, 1)


async def test_imported_blank_line_is_shrunk_and_kept() -> None:
    source = imported_spacer_document(imported_document)
    document = deepcopy(source)
    gateway = _TableStyleGateway(document)
    store = _CheckpointStore([])

    result = await _in_place_executor(gateway, store).execute(
        operation_id=uuid.uuid7(), request=_IN_PLACE_FORMAT
    )
    assert (result.changed, result.needs_review) == (True, False)
    assert any("Empty lines" in finding.detail for finding in result.findings)
    spacer = obj(body_content(document)[-2])
    assert obj(spacer["paragraph"])["elements"] == [
        {
            "startIndex": spacer["startIndex"],
            "endIndex": spacer["endIndex"],
            "textRun": {"content": "\n", "textStyle": {"fontSize": {"magnitude": 1, "unit": "PT"}}},
        }
    ]
    assert (
        obj(spacer["paragraph"])["paragraphStyle"]
        == obj(obj(body_content(source)[-2])["paragraph"])["paragraphStyle"]
    )
    again = await _in_place_executor(gateway, store).execute(
        operation_id=uuid.uuid7(), request=_IN_PLACE_FORMAT
    )
    assert (again.changed, again.needs_review, len(gateway.writes)) == (False, False, 1)


async def test_preformatted_code_is_shaded_kept_together_and_not_rewritten() -> None:
    source = pre_code_document(imported_document)
    document = deepcopy(source)
    gateway = _TableStyleGateway(document)
    store = _CheckpointStore([])
    request = DocumentTransformRequest(
        source=DriveFileSource(
            kind="drive_file", file_id=FileId("source"), expected_modified_time="now"
        ),
        mode=TransformMode.FORMAT,
        output_strategy=OutputStrategy.IN_PLACE,
    )

    def executor() -> DocumentTransformExecutor:
        return DocumentTransformExecutor(
            gateway=gateway,
            generator=_Generator(),
            checkpoint_store=store,
            task_id=TaskId(uuid.uuid7()),
            lease_token=uuid.uuid7(),
            checkpoint_generation=store.generation,
        )

    result = await executor().execute(operation_id=uuid.uuid7(), request=request)
    assert (result.changed, result.needs_review) == (True, False)
    assert any("Code blocks were shaded" in finding.detail for finding in result.findings)
    code = obj(obj(body_content(document)[-1])["paragraph"])
    assert code["elements"] == obj(obj(body_content(source)[-1])["paragraph"])["elements"]
    assert obj(code["paragraphStyle"])["keepLinesTogether"] is True
    again = await executor().execute(operation_id=uuid.uuid7(), request=request)
    assert (again.changed, again.needs_review, len(gateway.writes)) == (False, False, 1)


async def test_format_restores_yaml_once_and_leaves_its_text_alone() -> None:
    source = plain_yaml_document(imported_document)
    document = deepcopy(source)
    gateway = _TableStyleGateway(document)
    store = _CheckpointStore([])

    result = await _in_place_executor(gateway, store).execute(
        operation_id=uuid.uuid7(), request=_IN_PLACE_FORMAT
    )
    assert (result.changed, result.needs_review) == (True, False)
    assert any("set in Courier New" in finding.detail for finding in result.findings)
    yaml, prose = map(obj, body_content(document)[-2:])
    assert paragraph_text(yaml) == PLAIN_YAML + "\n"
    assert run_style(paragraph_parts(yaml)[0])["weightedFontFamily"] == {
        "fontFamily": "Courier New",
        "weight": 400,
    }
    closing = run_style(paragraph_parts(prose)[0])
    assert obj(closing["weightedFontFamily"])["fontFamily"] == "Nunito"

    again = await _in_place_executor(gateway, store).execute(
        operation_id=uuid.uuid7(), request=_IN_PLACE_FORMAT
    )
    assert (again.changed, again.needs_review, len(gateway.writes)) == (False, False, 1)


async def test_format_sets_fenced_code_once_and_keeps_formatting_what_follows() -> None:
    lines = ("```toml", "[queue]", "", "  wait = 35", "```", "~~~\vrun --now\v~~~")
    source = fenced_code_document(imported_document, lines)
    document = deepcopy(source)
    gateway = _TableStyleGateway(document)
    store = _CheckpointStore([])

    result = await _in_place_executor(gateway, store).execute(
        operation_id=uuid.uuid7(), request=_IN_PLACE_FORMAT
    )
    assert (result.changed, result.needs_review) == (True, False)
    assert any("set in Courier New" in finding.detail for finding in result.findings)
    *code, closing = map(obj, body_content(document)[-len(lines) - 1 :])
    assert [paragraph_text(line) for line in code] == [f"{line}\n" for line in lines]
    assert {
        str(obj(run_style(part)["weightedFontFamily"])["fontFamily"])
        for line in code
        for part in paragraph_parts(line)
    } == {"Courier New"}
    assert obj(run_style(paragraph_parts(closing)[0])["weightedFontFamily"])["fontFamily"] == (
        "Nunito"
    )

    again = await _in_place_executor(gateway, store).execute(
        operation_id=uuid.uuid7(), request=_IN_PLACE_FORMAT
    )
    assert (again.changed, again.needs_review, len(gateway.writes)) == (False, False, 1)
