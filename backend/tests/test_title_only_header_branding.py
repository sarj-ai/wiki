from copy import deepcopy
from dataclasses import replace
from typing import NamedTuple, override
import uuid

from pydantic import JsonValue
import pytest

from app.document_transform.brand import SarjBrandProfile, build_copy_mutations
from app.document_transform.brand_manifest import CURRENT_BRAND_MANIFEST, HEADER_TITLE_SEPARATOR
from app.document_transform.custom_furniture import (
    TitleOnlyHeader,
    title_only_header_clear_requests,
)
from app.document_transform.errors import DocumentGatewayError
from app.document_transform.executor import (
    DocumentTransformCheckpointStore,
    DocumentTransformExecutor,
)
from app.document_transform.gateway import (
    InPlaceInspection,
    InPlaceStageResult,
    NativeDocumentSnapshot,
    SourceSnapshot,
)
from app.document_transform.google_gateway import GoogleDocumentGateway
from app.document_transform.ir import (
    BlockKind,
    DocumentIR,
    ParagraphIndent,
    TextHighlight,
    parse_google_document,
)
from app.document_transform.models import PatchGenerator
from app.document_transform.native_chips.flow import NativeChipCheckpoint, NativeChipProvider
from app.document_transform.readability_json import array, integer, obj
from app.document_transform.schemas import (
    DocumentTransformCheckpoint,
    DocumentTransformRequest,
    DocumentTransformResult,
    DriveFileSource,
    OutputStrategy,
    TabNamingCheckpoint,
    TextPatch,
    TransformMode,
    TransformPhase,
)
from app.document_transform.source_access import NativeSourceAccess, PersonalDrive
from app.document_transform.verification import BrandVerification
from app.files.service import GoogleFilesService
from app.identifiers import DocsRevisionId, DocsSegmentId, DocsTabId, FileId, TaskId
from tests.bulk_round6_support import BulkDrive, bulk_user
from tests.postprocessing_support import unexpected_rollback


type JsonObject = dict[str, JsonValue]

_TITLE = "Decision"
_GREY = 115 / 255
_INK = 10 / 255
_HEADER = (DocsTabId("tab-a"), DocsSegmentId("header-a"))


def _rgb(level: float) -> JsonObject:
    return {"color": {"rgbColor": {"red": level, "green": level, "blue": level}}}


def _authored_style() -> JsonObject:
    return {
        "weightedFontFamily": {"fontFamily": "Arial"},
        "fontSize": {"magnitude": 11, "unit": "PT"},
    }


def _authored(text: str, style: JsonObject | None = None) -> JsonObject:
    return {"textRun": {"content": text, "textStyle": style or _authored_style()}}


def _brand_title_run() -> JsonObject:
    return {
        "textRun": {
            "content": f"{_TITLE}{HEADER_TITLE_SEPARATOR}",
            "textStyle": {
                "weightedFontFamily": {"fontFamily": "Nunito"},
                "fontSize": {"magnitude": 9, "unit": "PT"},
                "foregroundColor": _rgb(_GREY),
                "bold": True,
            },
        }
    }


def _logo() -> JsonObject:
    return {
        "inlineObjectProperties": {
            "embeddedObject": {
                "imageProperties": {"sourceUri": CURRENT_BRAND_MANIFEST.assets.logo_uri},
                "size": {
                    "width": {"magnitude": 52, "unit": "PT"},
                    "height": {"magnitude": 28, "unit": "PT"},
                },
            }
        }
    }


def _margin() -> JsonObject:
    return {"magnitude": 72, "unit": "PT"}


def _body() -> JsonObject:
    return {
        "content": [
            {
                "startIndex": 1,
                "endIndex": 11,
                "paragraph": {
                    "paragraphStyle": {
                        "namedStyleType": "NORMAL_TEXT",
                        "alignment": "JUSTIFIED",
                        "lineSpacing": 115,
                        "spaceAbove": {"magnitude": 0, "unit": "PT"},
                        "spaceBelow": {"magnitude": 6, "unit": "PT"},
                        "keepWithNext": False,
                    },
                    "elements": [
                        {
                            "startIndex": 1,
                            "endIndex": 11,
                            "textRun": {
                                "content": "Approved.\n",
                                "textStyle": {
                                    "weightedFontFamily": {"fontFamily": "Nunito"},
                                    "fontSize": {"magnitude": 11, "unit": "PT"},
                                    "foregroundColor": _rgb(_INK),
                                },
                            },
                        }
                    ],
                },
            }
        ]
    }


def _document(header_elements: list[JsonValue]) -> JsonObject:
    header: JsonObject = {
        "content": [
            {
                "paragraph": {
                    "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"},
                    "elements": header_elements,
                }
            }
        ]
    }
    named_text: JsonObject = {
        "fontSize": {"magnitude": 11, "unit": "PT"},
        "foregroundColor": _rgb(_INK),
    }
    tab: JsonObject = {
        "namedStyles": {"styles": [{"namedStyleType": "NORMAL_TEXT", "textStyle": named_text}]},
        "inlineObjects": {"logo-1": _logo()},
        "documentStyle": {
            "marginLeft": _margin(),
            "marginRight": _margin(),
            "marginTop": _margin(),
            "marginBottom": _margin(),
            "defaultHeaderId": "header-a",
        },
        "headers": {"header-a": header},
        "body": _body(),
    }
    return {
        "documentId": "source",
        "revisionId": "revision-1",
        "tabs": [{"tabProperties": {"tabId": "tab-a"}, "documentTab": tab, "childTabs": []}],
    }


def _title_only(text: str) -> JsonObject:
    return _document([_authored(text)])


def _post_first_pass() -> JsonObject:
    return _document([_brand_title_run(), _authored(f"{_TITLE}\n")])


def _tab(document: JsonObject) -> JsonObject:
    return obj(obj(array(document["tabs"])[0])["documentTab"])


def _header_paragraph(document: JsonObject) -> JsonObject:
    header = obj(obj(_tab(document)["headers"])["header-a"])
    return obj(obj(array(header["content"])[0])["paragraph"])


def _with_footer(document: JsonObject) -> JsonObject:
    tab = _tab(document)
    obj(tab["documentStyle"])["defaultFooterId"] = "footer-a"
    tab["footers"] = {"footer-a": {"content": [{"paragraph": {"elements": [_authored("\n")]}}]}}
    return document


def _with_first_page_header(document: JsonObject) -> JsonObject:
    tab = _tab(document)
    headers = obj(tab["headers"])
    obj(tab["documentStyle"])["firstPageHeaderId"] = "header-first"
    headers["header-first"] = deepcopy(headers["header-a"])
    return document


def _with_second_paragraph(document: JsonObject) -> JsonObject:
    content = array(obj(obj(_tab(document)["headers"])["header-a"])["content"])
    content.append(deepcopy(content[0]))
    return document


def _gateway() -> GoogleDocumentGateway:
    return GoogleDocumentGateway(
        user=bulk_user(),
        files=GoogleFilesService(user=bulk_user(), drive=BulkDrive()),
        logo_uri=CURRENT_BRAND_MANIFEST.assets.logo_uri,
    )


def _snapshot(document: JsonObject, *, title: str = _TITLE) -> NativeDocumentSnapshot:
    revision = document["revisionId"]
    assert isinstance(revision, str)
    return NativeDocumentSnapshot(
        title=title,
        parent_folder_id=FileId("folder"),
        modified_time="now",
        revision_id=DocsRevisionId(revision),
        google_document=document,
        access=NativeSourceAccess(owned_by_me=True, can_edit=True, location=PersonalDrive()),
    )


async def _inspect(document: JsonObject, *, title: str = _TITLE) -> InPlaceInspection:
    return await _gateway().inspect_in_place(snapshot=_snapshot(document, title=title), title=title)


def _segment_id(request: JsonValue) -> str | None:
    for body in obj(request).values():
        if not isinstance(body, dict):
            continue
        for field in ("endOfSegmentLocation", "range", "location"):
            location = body.get(field)
            if isinstance(location, dict) and isinstance(segment := location.get("segmentId"), str):
                return segment
    return None


def _apply_header_requests(document: JsonObject, requests: list[JsonValue]) -> None:
    paragraph = _header_paragraph(document)
    elements = array(paragraph["elements"])
    for raw in requests:
        request = obj(raw)
        if "deleteContentRange" in request:
            span = obj(obj(request["deleteContentRange"])["range"])
            text = "".join(str(obj(obj(item)["textRun"])["content"]) for item in elements)
            assert (span["startIndex"], span["endIndex"]) == (0, len(text) - 1)
            newline = obj(obj(elements[-1])["textRun"])
            kept: JsonObject = {"content": "\n", "textStyle": newline.get("textStyle", {})}
            elements[:] = [{"textRun": kept}]
        elif "insertText" in request:
            newline = obj(obj(elements[-1])["textRun"])
            inserted: JsonObject = {
                "content": obj(request["insertText"])["text"],
                "textStyle": deepcopy(newline.get("textStyle", {})),
            }
            elements.insert(len(elements) - 1, {"textRun": inserted})
        elif "insertInlineImage" in request:
            image: JsonObject = {"inlineObjectElement": {"inlineObjectId": "logo-1"}}
            elements.insert(len(elements) - 1, image)
        elif "updateParagraphStyle" in request:
            update = obj(obj(request["updateParagraphStyle"])["paragraphStyle"])
            obj(paragraph["paragraphStyle"]).update(update)
        elif "updateTextStyle" in request:
            update = obj(obj(request["updateTextStyle"])["textStyle"])
            for element in elements[:-1]:
                run = obj(element).get("textRun")
                if isinstance(run, dict):
                    obj(run["textStyle"]).update(update)


def _brand_requests(document: JsonObject, inspection: InPlaceInspection) -> list[JsonValue]:
    ir = parse_google_document(document, title=_TITLE)
    shell = build_copy_mutations(
        ir,
        ir,
        profile=SarjBrandProfile(),
        headers=inspection.headers,
        logo_uri=CURRENT_BRAND_MANIFEST.assets.logo_uri,
    )
    requests: list[JsonValue] = [*title_only_header_clear_requests(inspection.title_only_headers)]
    for request in shell:
        value: JsonValue = request
        if _segment_id(value) == "header-a":
            requests.append(value)
    return requests


@pytest.mark.parametrize(
    ("document", "end_index"),
    [
        pytest.param(_title_only(f"{_TITLE}\n"), 8, id="title-only"),
        pytest.param(_title_only(" \tDECISION \u00a0\n"), 12, id="case-and-whitespace"),
        pytest.param(_post_first_pass(), 21, id="post-first-pass-doubled"),
    ],
)
async def test_title_only_header_is_classified_for_replacement(
    document: JsonObject, end_index: int
) -> None:
    inspection = await _inspect(document)

    assert not inspection.custom_furniture
    assert not inspection.custom_header_title_targets
    assert not inspection.unknown_header_tab_ids
    assert inspection.brand is BrandVerification.MISMATCH
    assert [(item.tab_id, item.header_id) for item in inspection.headers] == [_HEADER]
    assert inspection.title_only_headers == (
        TitleOnlyHeader(tab_id=_HEADER[0], header_id=_HEADER[1], terminal_newline_index=end_index),
    )


@pytest.mark.parametrize(
    "document",
    [
        pytest.param(_title_only(f"{_TITLE}\n"), id="title-only"),
        pytest.param(_title_only(" \tDECISION \u00a0\n"), id="case-and-whitespace"),
        pytest.param(_post_first_pass(), id="post-first-pass-doubled"),
    ],
)
async def test_title_only_header_is_replaced_by_the_sarj_brand(document: JsonObject) -> None:
    inspection = await _inspect(document)
    before = deepcopy(document)
    _apply_header_requests(document, _brand_requests(document, inspection))

    after = await _inspect(document)
    assert after.brand is BrandVerification.FULL
    assert not after.custom_furniture
    assert not after.title_only_headers
    verification = await _gateway().verify_in_place(
        document=document,
        title=_TITLE,
        expected=parse_google_document(before, title=_TITLE),
        structural_sha256=inspection.structural_sha256,
        protected_structure_sha256=inspection.protected_structure_sha256,
        verify_brand=True,
    )
    assert verification.content_preserved
    assert verification.structure_preserved
    assert verification.brand is BrandVerification.FULL


def _with_body_size(document: JsonObject, named_size: int | None) -> JsonObject:
    tab = _tab(document)
    named = obj(obj(array(obj(tab["namedStyles"])["styles"])[0])["textStyle"])
    named.pop("fontSize", None)
    if named_size is not None:
        named["fontSize"] = {"magnitude": named_size, "unit": "PT"}
    paragraph = obj(obj(array(obj(tab["body"])["content"])[0])["paragraph"])
    run = obj(obj(array(paragraph["elements"])[0])["textRun"])
    run["textStyle"] = {
        key: value for key, value in obj(run["textStyle"]).items() if key != "fontSize"
    }
    return document


@pytest.mark.parametrize(
    ("named_size", "expected"),
    [
        pytest.param(None, BrandVerification.FULL, id="docs-default-11pt"),
        pytest.param(11, BrandVerification.FULL, id="named-11pt"),
        pytest.param(10, BrandVerification.MISMATCH, id="named-10pt"),
    ],
)
async def test_body_size_inherited_by_readback_is_checked_through_its_style_chain(
    named_size: int | None, expected: BrandVerification
) -> None:
    document = _with_body_size(_title_only(f"{_TITLE}\n"), named_size)
    inspection = await _inspect(document)
    before = deepcopy(document)
    _apply_header_requests(document, _brand_requests(document, inspection))

    verification = await _gateway().verify_in_place(
        document=document,
        title=_TITLE,
        expected=parse_google_document(before, title=_TITLE),
        structural_sha256=inspection.structural_sha256,
        protected_structure_sha256=inspection.protected_structure_sha256,
        verify_brand=True,
    )

    assert verification.brand is expected


async def test_case_variant_title_only_header_matches_the_document_title() -> None:
    inspection = await _inspect(_title_only("Mobile APP PRD\n"), title="Mobile App PRD")

    assert not inspection.custom_furniture
    assert [item.terminal_newline_index for item in inspection.title_only_headers] == [14]


async def test_title_only_header_requires_a_nonblank_document_title() -> None:
    inspection = await _inspect(_title_only("Untitled\n"), title="  ")

    assert inspection.custom_furniture
    assert not inspection.title_only_headers


def _linked_title() -> JsonObject:
    style = _authored_style()
    style["link"] = {"url": "https://example.test"}
    return _document([_authored(f"{_TITLE}\n", style)])


@pytest.mark.parametrize(
    "document",
    [
        pytest.param(_title_only("Decision draft\n"), id="extra-text"),
        pytest.param(_title_only("Confidential\n"), id="other-text"),
        pytest.param(_title_only("DecisionDecision\n"), id="unseparated-repeat"),
        pytest.param(
            _document(
                [
                    _authored(f"{_TITLE} "),
                    {"inlineObjectElement": {"inlineObjectId": "logo-1"}},
                    _authored("\n"),
                ]
            ),
            id="image",
        ),
        pytest.param(
            _document(
                [_authored(f"{_TITLE} "), {"autoText": {"type": "PAGE_NUMBER"}}, _authored("\n")]
            ),
            id="page-number",
        ),
        pytest.param(_linked_title(), id="link"),
        pytest.param(_with_footer(_title_only(f"{_TITLE}\n")), id="footer"),
        pytest.param(_with_footer(_post_first_pass()), id="doubled-with-footer"),
        pytest.param(_with_first_page_header(_title_only(f"{_TITLE}\n")), id="first-page-header"),
        pytest.param(_with_second_paragraph(_title_only(f"{_TITLE}\n")), id="two-paragraphs"),
    ],
)
async def test_other_custom_headers_remain_preserved_custom_furniture(
    document: JsonObject,
) -> None:
    before = deepcopy(document)
    inspection = await _inspect(document)

    assert inspection.custom_furniture
    assert not inspection.title_only_headers
    assert not inspection.headers
    assert inspection.brand is not BrandVerification.FULL
    assert document == before


class _Store(DocumentTransformCheckpointStore):
    def __init__(self) -> None:
        self.generation = 0
        self.checkpoints: list[DocumentTransformCheckpoint] = []

    @override
    async def save_document_transform_checkpoint(
        self,
        task_id: TaskId,
        *,
        lease_token: uuid.UUID,
        expected_generation: int,
        checkpoint: DocumentTransformCheckpoint,
    ) -> int:
        assert expected_generation == self.generation
        self.checkpoints.append(checkpoint)
        self.generation += 1
        return self.generation

    @override
    async def record_resource(
        self, task_id: TaskId, *, lease_token: uuid.UUID, resource_id: FileId
    ) -> None:
        return None


class _NoPatches(PatchGenerator):
    @property
    @override
    def model_ids(self) -> tuple[str, ...]:
        return ("test-model",)

    @override
    async def generate(self, document: DocumentIR, *, phase: TransformPhase) -> list[TextPatch]:
        return []


def _prefix_brand_title_to_preserved_header(document: JsonObject) -> None:
    array(_header_paragraph(document)["elements"]).insert(0, _brand_title_run())


def _header_segment_requests(requests: list[dict[str, JsonValue]]) -> list[JsonValue]:
    header: list[JsonValue] = []
    for request in requests:
        value: JsonValue = request
        if _segment_id(value) == "header-a":
            header.append(value)
    return header


class _InMemoryInPlaceDocs(GoogleDocumentGateway):
    def __init__(self, document: JsonObject, *, outage: bool) -> None:
        super().__init__(
            user=bulk_user(),
            files=GoogleFilesService(user=bulk_user(), drive=BulkDrive()),
            logo_uri=CURRENT_BRAND_MANIFEST.assets.logo_uri,
        )
        self.readability_provider = None
        self.native_chip_provider = None
        self.document = document
        self.outage = outage
        self.header_requests: list[JsonValue] = []
        self.writes = 0

    @override
    async def load_drive_source(self, source: DriveFileSource) -> SourceSnapshot:
        return _snapshot(self.document)

    @override
    async def plan_tab_naming(
        self,
        *,
        document_id: FileId,
        title: str,
        operation_id: uuid.UUID,
        required_revision_id: DocsRevisionId,
        prefer_document_title: bool = False,
    ) -> TabNamingCheckpoint | None:
        return None

    @override
    async def apply_in_place_stage(
        self,
        *,
        document_id: FileId,
        required_revision_id: DocsRevisionId,
        marker_name: str,
        marker_range: dict[str, JsonValue],
        requests: list[dict[str, JsonValue]],
    ) -> InPlaceStageResult:
        if self.writes == 0:
            assert required_revision_id == self.document["revisionId"]
            self.header_requests = _header_segment_requests(requests)
            if any("deleteContentRange" in obj(item) for item in self.header_requests):
                _apply_header_requests(self.document, self.header_requests)
            else:
                _prefix_brand_title_to_preserved_header(self.document)
            self.document["revisionId"] = "formatted"
            self.writes += 1
            if self.outage:
                raise DocumentGatewayError
        return InPlaceStageResult(
            DocsRevisionId(str(self.document["revisionId"])), deepcopy(self.document)
        )


_FORMAT_ORIGINAL = DocumentTransformRequest(
    source=DriveFileSource(
        kind="drive_file", file_id=FileId("source"), expected_modified_time="now"
    ),
    mode=TransformMode.FORMAT,
    output_strategy=OutputStrategy.IN_PLACE,
)


async def _run_format(gateway: GoogleDocumentGateway) -> DocumentTransformResult:
    task_id = TaskId(uuid.uuid7())
    return await DocumentTransformExecutor(
        gateway=gateway,
        generator=_NoPatches(),
        checkpoint_store=_Store(),
        task_id=task_id,
        lease_token=uuid.uuid7(),
        checkpoint=None,
        checkpoint_generation=0,
    ).execute(operation_id=task_id, request=_FORMAT_ORIGINAL)


class _InPlaceRun(NamedTuple):
    gateway: _InMemoryInPlaceDocs
    first: DocumentTransformResult
    repeat: DocumentTransformResult
    after: InPlaceInspection


async def _format_in_place(document: JsonObject, *, outage: bool) -> _InPlaceRun:
    gateway = _InMemoryInPlaceDocs(document, outage=outage)
    store = _Store()
    task_id = TaskId(uuid.uuid7())

    def executor(
        checkpoint: DocumentTransformCheckpoint | None = None,
    ) -> DocumentTransformExecutor:
        return DocumentTransformExecutor(
            gateway=gateway,
            generator=_NoPatches(),
            checkpoint_store=store,
            task_id=task_id,
            lease_token=uuid.uuid7(),
            checkpoint=checkpoint,
            checkpoint_generation=store.generation,
        )

    resume: DocumentTransformCheckpoint | None = None
    if outage:
        with pytest.raises(DocumentGatewayError):
            await executor().execute(operation_id=task_id, request=_FORMAT_ORIGINAL)
        resume = store.checkpoints[-1]
    first = await executor(resume).execute(operation_id=task_id, request=_FORMAT_ORIGINAL)
    repeat = await executor().execute(operation_id=uuid.uuid7(), request=_FORMAT_ORIGINAL)
    return _InPlaceRun(gateway, first, repeat, await _inspect(gateway.document))


_OUTAGE = pytest.mark.parametrize("outage", [False, True], ids=["direct", "commit-then-outage"])


@_OUTAGE
@pytest.mark.parametrize(
    "header",
    [
        pytest.param(f"{_TITLE}\n", id="title-only"),
        pytest.param("DECISION\n", id="case-variant"),
        pytest.param(None, id="post-first-pass-doubled"),
    ],
)
async def test_in_place_format_brands_title_only_header(
    *, header: str | None, outage: bool
) -> None:
    run = await _format_in_place(
        _post_first_pass() if header is None else _title_only(header), outage=outage
    )

    assert "deleteContentRange" in obj(run.gateway.header_requests[0])
    assert run.first.changed
    assert not run.first.needs_review
    assert "custom_furniture_preserved" not in {finding.code for finding in run.first.findings}
    assert run.after.brand is BrandVerification.FULL
    assert not run.after.custom_furniture
    assert not run.repeat.changed
    assert run.gateway.writes == 1


@_OUTAGE
async def test_in_place_format_still_preserves_custom_header(*, outage: bool) -> None:
    run = await _format_in_place(_title_only(f"{_TITLE} draft\n"), outage=outage)

    assert not any("deleteContentRange" in obj(item) for item in run.gateway.header_requests)
    assert [finding.code for finding in run.first.findings] == ["custom_furniture_preserved"]
    assert run.after.brand is BrandVerification.SUPPORTED
    assert run.after.custom_furniture
    assert not run.repeat.changed
    assert run.gateway.writes == 1


_DATE_TEXT = "Collection is on December 22, 2026.\n"
_AFTER_DATE = "The taller tray fits in the second drawer.\n"


def _earlier_title_run(*, branded: bool = True) -> JsonObject:
    element = _brand_title_run()
    run = obj(element["textRun"])
    run["content"] = f"Draft decision{HEADER_TITLE_SEPARATOR}"
    if not branded:
        run["textStyle"] = _authored_style()
    return element


@pytest.mark.parametrize(
    "suffix",
    [
        pytest.param(
            [{"inlineObjectElement": {"inlineObjectId": "logo-1"}}, _authored("\n")], id="logo"
        ),
        pytest.param([_authored("Confidential\n")], id="authored-header"),
    ],
)
async def test_renamed_document_keeps_one_header_title(suffix: list[JsonValue]) -> None:
    document = _document([_earlier_title_run(), *suffix])
    before = deepcopy(document)

    inspection = await _inspect(document)
    result = await _run_format(_InMemoryInPlaceDocs(document, outage=False))

    assert not inspection.custom_header_title_targets
    assert inspection.brand is BrandVerification.SUPPORTED
    assert not result.changed
    assert not result.needs_review
    assert document == before


async def test_title_kept_after_a_rename_cannot_change_during_format() -> None:
    document = _document([_earlier_title_run(), _authored("Confidential\n")])
    inspection = await _inspect(document)
    expected = parse_google_document(document, title=_TITLE)
    run = obj(obj(array(_header_paragraph(document)["elements"])[0])["textRun"])
    run["content"] = f"Another title{HEADER_TITLE_SEPARATOR}"

    verification = await _gateway().verify_in_place(
        document=document,
        title=_TITLE,
        expected=expected,
        structural_sha256=inspection.structural_sha256,
        protected_structure_sha256=inspection.protected_structure_sha256,
        verify_brand=True,
        custom_furniture=inspection.custom_furniture,
        custom_header_titles=inspection.custom_header_titles_present,
    )

    assert not verification.structure_preserved
    assert verification.brand is BrandVerification.MISMATCH


async def test_authored_text_before_a_tab_still_receives_the_title() -> None:
    inspection = await _inspect(
        _document([_earlier_title_run(branded=False), _authored("Confidential\n")])
    )

    assert [(item.tab_id, item.header_id) for item in inspection.custom_header_title_targets] == [
        _HEADER
    ]


def _unformatted_date_body() -> JsonObject:
    content: list[JsonValue] = []
    start = 1
    for text in (_DATE_TEXT, _AFTER_DATE):
        end = start + len(text)
        run: JsonObject = {"startIndex": start, "endIndex": end, **_authored(text)}
        content.append(
            {
                "startIndex": start,
                "endIndex": end,
                "paragraph": {
                    "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"},
                    "elements": [run],
                },
            }
        )
        start = end
    return {"content": content}


def _apply_body_styles(document: JsonObject, requests: list[dict[str, JsonValue]]) -> None:
    for request in requests:
        for operation, target in (
            ("updateParagraphStyle", "paragraphStyle"),
            ("updateTextStyle", "textStyle"),
        ):
            if operation not in request or _segment_id(request) is not None:
                continue
            update = obj(request[operation])
            for value in array(obj(_tab(document)["body"])["content"]):
                node = obj(value)
                if node["startIndex"] != obj(update["range"])["startIndex"]:
                    continue
                paragraph = obj(node["paragraph"])
                run = obj(obj(array(paragraph["elements"])[0])["textRun"])
                owner = paragraph if operation == "updateParagraphStyle" else run
                obj(owner[target]).update(obj(update[target]))


def _insert_date_chip(document: JsonObject, checkpoint: NativeChipCheckpoint) -> None:
    (span,) = checkpoint.spans
    dated, after = (obj(item) for item in array(obj(_tab(document)["body"])["content"]))
    paragraph = obj(dated["paragraph"])
    run = obj(obj(array(paragraph["elements"])[0])["textRun"])
    removed = span.end - span.start - 1
    end = integer(dated["endIndex"]) - removed
    insert = next(obj(item["insertDate"]) for item in checkpoint.requests if "insertDate" in item)
    chip: JsonObject = {
        "dateId": "date-1",
        "textStyle": run["textStyle"],
        "dateElementProperties": {
            **obj(insert["dateElementProperties"]),
            "displayText": "2026-12-22",
        },
    }
    before: JsonObject = {**run, "content": _DATE_TEXT[: span.start - 1]}
    rest: JsonObject = {**run, "content": _DATE_TEXT[span.end - 1 :]}
    paragraph["elements"] = [
        {"startIndex": 1, "endIndex": span.start, "textRun": before},
        {"startIndex": span.start, "endIndex": span.start + 1, "dateElement": chip},
        {"startIndex": span.start + 1, "endIndex": end, "textRun": rest},
    ]
    dated["endIndex"] = end
    for node in (after, obj(array(obj(after["paragraph"])["elements"])[0])):
        node["startIndex"] = integer(node["startIndex"]) - removed
        node["endIndex"] = integer(node["endIndex"]) - removed
    marker: JsonObject = {
        "namedRangeId": "range-1",
        "name": checkpoint.marker_name,
        "ranges": [
            {
                "tabId": "tab-a",
                "startIndex": integer(after["endIndex"]) - 1,
                "endIndex": after["endIndex"],
            }
        ],
    }
    _tab(document)["namedRanges"] = {
        checkpoint.marker_name: {"name": checkpoint.marker_name, "namedRanges": [marker]}
    }


class _DateChipDocs(_InMemoryInPlaceDocs):
    def __init__(self, document: JsonObject) -> None:
        super().__init__(document, outage=False)
        self.native_chip_provider = NativeChipProvider(self._read_chips, self._write_chips)
        self.in_place_native_chip_provider = NativeChipProvider(
            self._read_chips, self._write_chips, rollback=unexpected_rollback
        )

    async def _read_chips(self, document_id: FileId) -> JsonObject:
        return deepcopy(self.document)

    async def _write_chips(self, document_id: FileId, checkpoint: NativeChipCheckpoint) -> None:
        _insert_date_chip(self.document, checkpoint)
        self.document["revisionId"] = "chipped"

    @override
    async def apply_in_place_stage(
        self,
        *,
        document_id: FileId,
        required_revision_id: DocsRevisionId,
        marker_name: str,
        marker_range: dict[str, JsonValue],
        requests: list[dict[str, JsonValue]],
    ) -> InPlaceStageResult:
        _apply_body_styles(self.document, requests)
        return await super().apply_in_place_stage(
            document_id=document_id,
            required_revision_id=required_revision_id,
            marker_name=marker_name,
            marker_range=marker_range,
            requests=requests,
        )


async def test_format_leaves_a_converted_date_paragraph_alone_after_a_new_revision() -> None:
    document = _title_only(f"{_TITLE}\n")
    _tab(document)["body"] = _unformatted_date_body()
    gateway = _DateChipDocs(document)

    first = await _run_format(gateway)
    assert "native_dates_converted" in {finding.code for finding in first.findings}
    gateway.document["revisionId"] = "no-op-edit"
    formatted = deepcopy(gateway.document)
    repeat = await _run_format(gateway)

    assert not repeat.changed
    assert gateway.writes == 1
    assert gateway.document == formatted


def _branded_body_run(text: str, start: int, *, bold: bool) -> JsonObject:
    style: JsonObject = {
        "weightedFontFamily": {"fontFamily": "Nunito"},
        "fontSize": {"magnitude": 11, "unit": "PT"},
        "foregroundColor": _rgb(_INK),
    }
    if bold:
        style["bold"] = True
    return {
        "startIndex": start,
        "endIndex": start + len(text),
        "textRun": {"content": text, "textStyle": style},
    }


def _with_label(document: JsonObject, *, bold: bool) -> JsonObject:
    paragraph = obj(obj(array(obj(_tab(document)["body"])["content"])[0])["paragraph"])
    paragraph["elements"] = [
        _branded_body_run("Why:", 1, bold=bold),
        _branded_body_run(" fine\n", 5, bold=False),
    ]
    return document


@pytest.mark.parametrize(
    ("source_bold", "output_bold", "expected"),
    [
        pytest.param(True, True, BrandVerification.FULL, id="label-kept"),
        pytest.param(True, False, BrandVerification.MISMATCH, id="label-flattened"),
        pytest.param(False, True, BrandVerification.MISMATCH, id="unplanned-bold"),
    ],
)
async def test_leading_bold_label_must_read_back_exactly_as_planned(
    source_bold: bool, output_bold: bool, expected: BrandVerification
) -> None:
    source = _with_label(_title_only(f"{_TITLE}\n"), bold=source_bold)
    inspection = await _inspect(source)
    output = deepcopy(source)
    _apply_header_requests(output, _brand_requests(source, inspection))
    output = _with_label(output, bold=output_bold)

    verification = await _gateway().verify_in_place(
        document=output,
        title=_TITLE,
        expected=parse_google_document(source, title=_TITLE),
        structural_sha256=inspection.structural_sha256,
        protected_structure_sha256=inspection.protected_structure_sha256,
        verify_brand=True,
    )

    assert verification.content_preserved
    assert verification.brand is expected


_INLINE_TEXT = ("We go with ", "Ashby", " now\n")


def _with_runs(document: JsonObject, bolds: tuple[bool, ...]) -> JsonObject:
    element = obj(array(obj(_tab(document)["body"])["content"])[0])
    elements: list[JsonValue] = []
    start = 1
    for text, bold in zip(_INLINE_TEXT, bolds, strict=True):
        elements.append(_branded_body_run(text, start, bold=bold))
        start += len(text)
    obj(element["paragraph"])["elements"] = elements
    element["endIndex"] = start
    return document


@pytest.mark.parametrize(
    ("output_bold", "expected"),
    [
        pytest.param((False, True, False), BrandVerification.FULL, id="kept"),
        pytest.param((False, False, False), BrandVerification.MISMATCH, id="flattened"),
        pytest.param((False, True, True), BrandVerification.MISMATCH, id="widened"),
        pytest.param((True, True, False), BrandVerification.MISMATCH, id="unplanned-bold"),
    ],
)
async def test_bold_inside_a_sentence_must_read_back_exactly_as_authored(
    output_bold: tuple[bool, ...], expected: BrandVerification
) -> None:
    source = _with_runs(_title_only(f"{_TITLE}\n"), (False, True, False))
    inspection = await _inspect(source)
    output = deepcopy(source)
    _apply_header_requests(output, _brand_requests(source, inspection))
    output = _with_runs(output, output_bold)

    verification = await _gateway().verify_in_place(
        document=output,
        title=_TITLE,
        expected=parse_google_document(source, title=_TITLE),
        structural_sha256=inspection.structural_sha256,
        protected_structure_sha256=inspection.protected_structure_sha256,
        verify_brand=True,
    )

    assert verification.content_preserved
    assert verification.brand is expected


def _with_marked_runs(
    document: JsonObject, italics: tuple[bool, ...], key: str = "italic"
) -> JsonObject:
    _with_runs(document, (False, False, False))
    paragraph = obj(obj(array(obj(_tab(document)["body"])["content"])[0])["paragraph"])
    for part, italic in zip(array(paragraph["elements"]), italics, strict=True):
        if italic:
            obj(obj(obj(part)["textRun"])["textStyle"])[key] = True
    return document


@pytest.mark.parametrize(
    ("output_italic", "expected"),
    [
        pytest.param((False, True, False), BrandVerification.FULL, id="kept"),
        pytest.param((False, False, False), BrandVerification.MISMATCH, id="lost"),
        pytest.param((False, True, True), BrandVerification.MISMATCH, id="widened"),
        pytest.param((True, True, False), BrandVerification.MISMATCH, id="unplanned-italic"),
    ],
)
@pytest.mark.parametrize("key", ["italic", "underline", "strikethrough"])
async def test_inline_mark_inside_a_sentence_must_read_back_exactly_as_authored(
    output_italic: tuple[bool, ...], expected: BrandVerification, key: str
) -> None:
    source = _with_marked_runs(_title_only(f"{_TITLE}\n"), (False, True, False), key)
    inspection = await _inspect(source)
    output = deepcopy(source)
    _apply_header_requests(output, _brand_requests(source, inspection))
    output = _with_marked_runs(output, output_italic, key)

    verification = await _gateway().verify_in_place(
        document=output,
        title=_TITLE,
        expected=parse_google_document(source, title=_TITLE),
        structural_sha256=inspection.structural_sha256,
        protected_structure_sha256=inspection.protected_structure_sha256,
        verify_brand=True,
    )

    assert verification.content_preserved
    assert verification.brand is expected


def _with_baseline_runs(document: JsonObject, offsets: tuple[str | None, ...]) -> JsonObject:
    _with_runs(document, (False, False, False))
    paragraph = obj(obj(array(obj(_tab(document)["body"])["content"])[0])["paragraph"])
    for part, offset in zip(array(paragraph["elements"]), offsets, strict=True):
        if offset is not None:
            obj(obj(obj(part)["textRun"])["textStyle"])["baselineOffset"] = offset
    return document


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        pytest.param((None, "SUPERSCRIPT", None), BrandVerification.FULL, id="kept"),
        pytest.param((None, "NONE", None), BrandVerification.MISMATCH, id="lost"),
        pytest.param((None, "SUBSCRIPT", None), BrandVerification.MISMATCH, id="flipped"),
        pytest.param(
            (None, "SUPERSCRIPT", "SUPERSCRIPT"), BrandVerification.MISMATCH, id="widened"
        ),
        pytest.param(
            ("SUBSCRIPT", "SUPERSCRIPT", None), BrandVerification.MISMATCH, id="unplanned"
        ),
    ],
)
async def test_footnote_marker_must_read_back_with_its_authored_baseline(
    output: tuple[str | None, ...], expected: BrandVerification
) -> None:
    source = _with_baseline_runs(_title_only(f"{_TITLE}\n"), (None, "SUPERSCRIPT", None))
    inspection = await _inspect(source)
    output_document = deepcopy(source)
    _apply_header_requests(output_document, _brand_requests(source, inspection))
    output_document = _with_baseline_runs(output_document, output)

    verification = await _gateway().verify_in_place(
        document=output_document,
        title=_TITLE,
        expected=parse_google_document(source, title=_TITLE),
        structural_sha256=inspection.structural_sha256,
        protected_structure_sha256=inspection.protected_structure_sha256,
        verify_brand=True,
    )

    assert verification.content_preserved
    assert verification.brand is expected


def _with_whole_bold_line(
    document: JsonObject, text: str, *, bold: bool, keep_with_next: bool = False
) -> JsonObject:
    paragraph = obj(obj(array(obj(_tab(document)["body"])["content"])[0])["paragraph"])
    paragraph["elements"] = [_branded_body_run(f"{text}\n", 1, bold=bold)]
    style = obj(paragraph["paragraphStyle"])
    style["keepWithNext"] = keep_with_next
    if keep_with_next:
        style["keepLinesTogether"] = True
    return document


@pytest.mark.parametrize(
    ("text", "output_bold", "keep_with_next", "expected"),
    [
        pytest.param("Candidate", True, True, BrandVerification.FULL, id="title-kept"),
        pytest.param("Candidate", False, True, BrandVerification.MISMATCH, id="title-flattened"),
        pytest.param("Candidate", True, False, BrandVerification.MISMATCH, id="title-orphanable"),
        pytest.param("Decision:", True, True, BrandVerification.FULL, id="label-kept"),
        pytest.param("Decision:", True, False, BrandVerification.MISMATCH, id="label-orphanable"),
        pytest.param(
            "Approved.", False, False, BrandVerification.MISMATCH, id="sentence-flattened"
        ),
        pytest.param("Approved.", True, False, BrandVerification.FULL, id="sentence-kept"),
        pytest.param("Approved.", True, True, BrandVerification.MISMATCH, id="sentence-kept-next"),
    ],
)
async def test_whole_bold_titles_and_sentences_must_read_back_bold(
    text: str, output_bold: bool, keep_with_next: bool, expected: BrandVerification
) -> None:
    source = _with_whole_bold_line(_title_only(f"{_TITLE}\n"), text, bold=True)
    inspection = await _inspect(source)
    output = deepcopy(source)
    _apply_header_requests(output, _brand_requests(source, inspection))
    output = _with_whole_bold_line(output, text, bold=output_bold, keep_with_next=keep_with_next)

    verification = await _gateway().verify_in_place(
        document=output,
        title=_TITLE,
        expected=parse_google_document(source, title=_TITLE),
        structural_sha256=inspection.structural_sha256,
        protected_structure_sha256=inspection.protected_structure_sha256,
        verify_brand=True,
    )

    assert verification.content_preserved
    assert verification.brand is expected


def _with_line_block(document: JsonObject, *, keep_lines_together: bool | None) -> JsonObject:
    output = _with_whole_bold_line(document, "Riyadh\vKS", bold=False)
    style = obj(
        obj(obj(array(obj(_tab(output)["body"])["content"])[0])["paragraph"])["paragraphStyle"]
    )
    if keep_lines_together is not None:
        style["keepLinesTogether"] = keep_lines_together
    return output


@pytest.mark.parametrize(
    ("keep_lines_together", "expected"),
    [
        pytest.param(True, BrandVerification.FULL, id="kept-whole"),
        pytest.param(False, BrandVerification.MISMATCH, id="splittable"),
        pytest.param(None, BrandVerification.MISMATCH, id="unwritten"),
    ],
)
async def test_soft_broken_lines_must_read_back_kept_together(
    keep_lines_together: bool | None, expected: BrandVerification
) -> None:
    source = _with_line_block(_title_only(f"{_TITLE}\n"), keep_lines_together=None)
    inspection = await _inspect(source)
    output = deepcopy(source)
    _apply_header_requests(output, _brand_requests(source, inspection))
    output = _with_line_block(output, keep_lines_together=keep_lines_together)

    verification = await _gateway().verify_in_place(
        document=output,
        title=_TITLE,
        expected=parse_google_document(source, title=_TITLE),
        structural_sha256=inspection.structural_sha256,
        protected_structure_sha256=inspection.protected_structure_sha256,
        verify_brand=True,
    )

    assert verification.content_preserved
    assert verification.brand is expected


_LINKED_PROSE = "Full notes are in the "
_LINK_TEXT = "Market research"
_LINK_SUFFIX = " doc.\n"


def _linked_run(text: str, start: int, style: JsonObject) -> JsonObject:
    return {
        "startIndex": start,
        "endIndex": start + len(text),
        "textRun": {"content": text, "textStyle": style},
    }


def _with_linked_paragraph(document: JsonObject) -> JsonObject:
    link_start = 1 + len(_LINKED_PROSE)
    suffix_start = link_start + len(_LINK_TEXT)
    link_style: JsonObject = {
        "link": {"url": "https://docs.google.com/document/d/market-research/edit"},
        "underline": True,
        "foregroundColor": {"color": {"rgbColor": {"blue": 0.93333334}}},
    }
    obj(_tab(document)["body"])["content"] = [
        {
            "startIndex": 1,
            "endIndex": suffix_start + len(_LINK_SUFFIX),
            "paragraph": {
                "paragraphStyle": {"namedStyleType": "NORMAL_TEXT", "direction": "LEFT_TO_RIGHT"},
                "elements": [
                    _linked_run(_LINKED_PROSE, 1, {}),
                    _linked_run(_LINK_TEXT, link_start, link_style),
                    _linked_run(_LINK_SUFFIX, suffix_start, {}),
                ],
            },
        }
    ]
    return document


def _body_paragraph_style_requests(requests: list[JsonValue]) -> list[JsonObject]:
    styles: list[JsonObject] = []
    for raw in requests:
        update = obj(raw).get("updateParagraphStyle")
        if isinstance(update, dict) and _segment_id(raw) is None:
            styles.append(obj(update["paragraphStyle"]))
    return styles


def _apply_body_font_family_writes(document: JsonObject, requests: list[JsonValue]) -> None:
    paragraph = obj(obj(array(obj(_tab(document)["body"])["content"])[0])["paragraph"])
    for raw in requests:
        update = obj(raw).get("updateTextStyle")
        if not isinstance(update, dict) or _segment_id(raw) is not None:
            continue
        family = obj(obj(update["textStyle"])["weightedFontFamily"])["fontFamily"]
        target = obj(update["range"])
        for element in array(paragraph["elements"]):
            part = obj(element)
            if part["startIndex"] == target["startIndex"]:
                style = obj(obj(part["textRun"])["textStyle"])
                style["weightedFontFamily"] = {"fontFamily": family, "weight": 400}


_IMPORTED_BODY_LAYOUT: JsonObject = {
    "alignment": "JUSTIFIED",
    "lineSpacing": 115,
    "spaceAbove": {"magnitude": 0, "unit": "PT"},
    "spaceBelow": {"magnitude": 6, "unit": "PT"},
    "keepWithNext": False,
}


async def _linked_prose_mutations(*, copy_font_defended: bool) -> list[JsonValue]:
    source = _with_linked_paragraph(_title_only(f"{_TITLE}\n"))
    parsed = parse_google_document(source, title=_TITLE)
    assert parsed.blocks[0].protected_suffix is not None
    inspection = await _inspect(source)
    return [
        *build_copy_mutations(
            replace(parsed, copy_font_defended=copy_font_defended),
            replace(parsed, copy_font_defended=copy_font_defended),
            profile=SarjBrandProfile(),
            headers=inspection.headers,
            logo_uri=CURRENT_BRAND_MANIFEST.assets.logo_uri,
        )
    ]


@pytest.mark.parametrize("copy_font_defended", [False, True], ids=["in-place", "copy"])
async def test_linked_prose_gets_only_the_brand_font(*, copy_font_defended: bool) -> None:
    requests = await _linked_prose_mutations(copy_font_defended=copy_font_defended)

    assert _body_paragraph_style_requests(requests) == []


def _apply_paragraph_style_like_docs(paragraph: JsonObject, layout: JsonObject) -> None:
    obj(paragraph["paragraphStyle"]).update(layout)
    named_style_reapplied = "namedStyleType" in layout
    for element in array(paragraph["elements"]):
        style = obj(obj(obj(element)["textRun"])["textStyle"])
        if named_style_reapplied and "link" in style:
            style["foregroundColor"] = {
                "color": {"rgbColor": {"red": 0.06666667, "green": 0.33333334, "blue": 0.8}}
            }


@pytest.mark.parametrize(
    ("font_written", "layout", "accepted"),
    [
        pytest.param(True, {}, True, id="font-only"),
        pytest.param(False, {}, False, id="font-missing"),
        pytest.param(
            True,
            {**_IMPORTED_BODY_LAYOUT, "namedStyleType": "NORMAL_TEXT"},
            False,
            id="named-style-rewrite-resets-link-color",
        ),
    ],
)
async def test_in_place_linked_prose_is_verified_as_font_only(
    *, font_written: bool, layout: JsonObject, accepted: bool
) -> None:
    source = _with_linked_paragraph(_title_only(f"{_TITLE}\n"))
    inspection = await _inspect(source)
    output = deepcopy(source)
    _apply_header_requests(output, _brand_requests(source, inspection))
    requests = await _linked_prose_mutations(copy_font_defended=False)
    _apply_body_font_family_writes(output, requests[: len(requests) * font_written])
    paragraph = obj(obj(array(obj(_tab(output)["body"])["content"])[0])["paragraph"])
    _apply_paragraph_style_like_docs(paragraph, layout)

    verification = await _gateway().verify_in_place(
        document=output,
        title=_TITLE,
        expected=parse_google_document(source, title=_TITLE),
        structural_sha256=inspection.structural_sha256,
        protected_structure_sha256=inspection.protected_structure_sha256,
        verify_brand=True,
    )

    assert (
        verification.content_preserved
        and verification.structure_preserved
        and verification.brand is BrandVerification.FULL
    ) is accepted


def _with_prose_after_link(document: JsonObject, *, space_above: int) -> JsonObject:
    content = array(obj(_tab(document)["body"])["content"])
    start = obj(content[0])["endIndex"]
    assert isinstance(start, int)
    follower = obj(deepcopy(array(obj(_body())["content"])[0]))
    paragraph = obj(follower["paragraph"])
    obj(paragraph["paragraphStyle"])["spaceAbove"] = {"magnitude": space_above, "unit": "PT"}
    paragraph["elements"] = [_branded_body_run("Approved.\n", start, bold=False)]
    follower["startIndex"] = start
    follower["endIndex"] = start + len("Approved.\n")
    content.append(follower)
    return document


def _linked_source() -> JsonObject:
    return _with_prose_after_link(_with_linked_paragraph(_title_only(f"{_TITLE}\n")), space_above=0)


async def test_prose_after_unstyled_linked_prose_is_written_with_body_spacing_above() -> None:
    source = _linked_source()
    inspection = await _inspect(source)
    parsed = parse_google_document(source, title=_TITLE)

    styles = _body_paragraph_style_requests(
        [
            *build_copy_mutations(
                parsed,
                parsed,
                profile=SarjBrandProfile(),
                headers=inspection.headers,
                logo_uri=CURRENT_BRAND_MANIFEST.assets.logo_uri,
            )
        ]
    )

    assert [obj(style["spaceAbove"])["magnitude"] for style in styles] == [6]


@pytest.mark.parametrize(
    ("space_above", "expected"),
    [
        pytest.param(6, BrandVerification.FULL, id="gap-written"),
        pytest.param(0, BrandVerification.MISMATCH, id="flush-under-linked-prose"),
    ],
)
async def test_prose_after_unstyled_linked_prose_must_read_back_its_gap(
    space_above: int, expected: BrandVerification
) -> None:
    source = _linked_source()
    inspection = await _inspect(source)
    output = deepcopy(source)
    _apply_header_requests(output, _brand_requests(source, inspection))
    _apply_body_font_family_writes(output, await _linked_prose_mutations(copy_font_defended=False))
    content = array(obj(_tab(output)["body"])["content"])
    follower = obj(obj(content[1])["paragraph"])
    obj(follower["paragraphStyle"])["spaceAbove"] = {"magnitude": space_above, "unit": "PT"}

    verification = await _gateway().verify_in_place(
        document=output,
        title=_TITLE,
        expected=parse_google_document(source, title=_TITLE),
        structural_sha256=inspection.structural_sha256,
        protected_structure_sha256=inspection.protected_structure_sha256,
        verify_brand=True,
    )

    assert verification.content_preserved
    assert verification.brand is expected


_CALLOUT: JsonObject = {"color": {"rgbColor": {"red": 1, "green": 0.95686275, "blue": 0.8980392}}}


def _with_highlighted_body(document: JsonObject, *, highlighted: bool) -> JsonObject:
    paragraph = obj(obj(array(obj(_tab(document)["body"])["content"])[0])["paragraph"])
    style = obj(obj(obj(array(paragraph["elements"])[0])["textRun"])["textStyle"])
    if highlighted:
        style["backgroundColor"] = deepcopy(_CALLOUT)
    else:
        style.pop("backgroundColor", None)
    return document


async def test_whole_paragraph_highlight_is_written_back_after_the_body_style() -> None:
    source = _with_highlighted_body(_title_only(f"{_TITLE}\n"), highlighted=True)
    inspection = await _inspect(source)
    parsed = parse_google_document(source, title=_TITLE)
    requests: list[JsonValue] = [
        *build_copy_mutations(
            parsed,
            parsed,
            profile=SarjBrandProfile(),
            headers=inspection.headers,
            logo_uri=CURRENT_BRAND_MANIFEST.assets.logo_uri,
        )
    ]
    body_text_styles = [
        obj(obj(request)["updateTextStyle"])
        for request in requests
        if "updateTextStyle" in obj(request) and _segment_id(request) is None
    ]

    assert parsed.blocks[0].authored_highlights == (TextHighlight(0, len("Approved."), "#fff4e5"),)
    assert body_text_styles[-1]["fields"] == "backgroundColor"
    assert obj(body_text_styles[-1]["range"])["startIndex"] == 1
    assert obj(body_text_styles[-1]["range"])["endIndex"] == 1 + len("Approved.")


@pytest.mark.parametrize(
    ("source_highlighted", "output_highlighted", "expected"),
    [
        pytest.param(True, True, BrandVerification.FULL, id="highlight-kept"),
        pytest.param(True, False, BrandVerification.MISMATCH, id="highlight-dropped"),
        pytest.param(False, False, BrandVerification.FULL, id="no-highlight"),
    ],
)
async def test_whole_paragraph_highlight_must_read_back_as_planned(
    *, source_highlighted: bool, output_highlighted: bool, expected: BrandVerification
) -> None:
    source = _with_highlighted_body(_title_only(f"{_TITLE}\n"), highlighted=source_highlighted)
    inspection = await _inspect(source)
    output = deepcopy(source)
    _apply_header_requests(output, _brand_requests(source, inspection))
    output = _with_highlighted_body(output, highlighted=output_highlighted)

    verification = await _gateway().verify_in_place(
        document=output,
        title=_TITLE,
        expected=parse_google_document(source, title=_TITLE),
        structural_sha256=inspection.structural_sha256,
        protected_structure_sha256=inspection.protected_structure_sha256,
        verify_brand=True,
    )

    assert verification.content_preserved
    assert verification.brand is expected


@pytest.mark.parametrize(
    ("highlight", "written"),
    [
        pytest.param(_CALLOUT, True, id="readable-highlight-kept"),
        pytest.param(
            {"color": {"rgbColor": {"blue": 0.5}}}, False, id="dark-highlight-would-hide-the-text"
        ),
    ],
)
async def test_heading_highlight_is_written_back_only_when_the_heading_stays_readable(
    *, highlight: JsonObject, written: bool
) -> None:
    source = _title_only(f"{_TITLE}\n")
    paragraph = obj(obj(array(obj(_tab(source)["body"])["content"])[0])["paragraph"])
    obj(paragraph.setdefault("paragraphStyle", {}))["namedStyleType"] = "HEADING_2"
    run = obj(obj(array(paragraph["elements"])[0])["textRun"])
    obj(run["textStyle"])["backgroundColor"] = deepcopy(highlight)
    inspection = await _inspect(source)
    parsed = parse_google_document(source, title=_TITLE)
    fields = [
        obj(obj(request)["updateTextStyle"])["fields"]
        for request in build_copy_mutations(
            parsed,
            parsed,
            profile=SarjBrandProfile(),
            headers=inspection.headers,
            logo_uri=CURRENT_BRAND_MANIFEST.assets.logo_uri,
        )
        if "updateTextStyle" in request and _segment_id(request) is None
    ]

    assert parsed.blocks[0].kind is BlockKind.HEADING
    assert ("backgroundColor" in fields) is written


def _with_indented_body(document: JsonObject, *, indent: float) -> JsonObject:
    paragraph = obj(obj(array(obj(_tab(document)["body"])["content"])[0])["paragraph"])
    style = obj(paragraph.setdefault("paragraphStyle", {}))
    for key in ("indentStart", "indentEnd", "indentFirstLine"):
        style[key] = {"magnitude": indent, "unit": "PT"}
    return document


async def test_quote_indent_is_written_with_the_body_named_style() -> None:
    source = _with_indented_body(_title_only(f"{_TITLE}\n"), indent=30)
    inspection = await _inspect(source)
    parsed = parse_google_document(source, title=_TITLE)

    styles = _body_paragraph_style_requests(
        [
            *build_copy_mutations(
                parsed,
                parsed,
                profile=SarjBrandProfile(),
                headers=inspection.headers,
                logo_uri=CURRENT_BRAND_MANIFEST.assets.logo_uri,
            )
        ]
    )

    assert parsed.blocks[0].authored_indent == ParagraphIndent(30, 30, 30)
    assert [style.get("namedStyleType") for style in styles] == ["NORMAL_TEXT"]
    assert [style.get("indentStart") for style in styles] == [{"magnitude": 30, "unit": "PT"}]
    assert [style.get("indentFirstLine") for style in styles] == [{"magnitude": 30, "unit": "PT"}]


@pytest.mark.parametrize(
    ("source_indent", "output_indent", "expected"),
    [
        pytest.param(30, 30, BrandVerification.FULL, id="indent-kept"),
        pytest.param(30, 0, BrandVerification.MISMATCH, id="indent-reset-by-named-style"),
        pytest.param(30, 36, BrandVerification.MISMATCH, id="indent-changed"),
        pytest.param(0, 0, BrandVerification.FULL, id="no-indent"),
    ],
)
async def test_quote_indent_must_read_back_as_planned(
    *, source_indent: float, output_indent: float, expected: BrandVerification
) -> None:
    source = _with_indented_body(_title_only(f"{_TITLE}\n"), indent=source_indent)
    inspection = await _inspect(source)
    output = deepcopy(source)
    _apply_header_requests(output, _brand_requests(source, inspection))
    output = _with_indented_body(output, indent=output_indent)

    verification = await _gateway().verify_in_place(
        document=output,
        title=_TITLE,
        expected=parse_google_document(source, title=_TITLE),
        structural_sha256=inspection.structural_sha256,
        protected_structure_sha256=inspection.protected_structure_sha256,
        verify_brand=True,
    )

    assert verification.content_preserved
    assert verification.brand is expected


_RED = "#cc1a1a"


def _with_colored_runs(document: JsonObject, colors: tuple[str | None, ...]) -> JsonObject:
    _with_runs(document, (False, False, False))
    paragraph = obj(obj(array(obj(_tab(document)["body"])["content"])[0])["paragraph"])
    for part, color in zip(array(paragraph["elements"]), colors, strict=True):
        if color is not None:
            channels = (int(color[index : index + 2], 16) / 255 for index in (1, 3, 5))
            rgb: JsonObject = dict(zip(("red", "green", "blue"), channels, strict=True))
            obj(obj(obj(part)["textRun"])["textStyle"])["foregroundColor"] = {
                "color": {"rgbColor": rgb}
            }
    return document


async def test_text_color_inside_a_sentence_is_written_back_after_the_body_style() -> None:
    source = _with_colored_runs(_title_only(f"{_TITLE}\n"), (None, _RED, None))
    inspection = await _inspect(source)
    parsed = parse_google_document(source, title=_TITLE)
    requests: list[JsonValue] = [
        *build_copy_mutations(
            parsed,
            parsed,
            profile=SarjBrandProfile(),
            headers=inspection.headers,
            logo_uri=CURRENT_BRAND_MANIFEST.assets.logo_uri,
        )
    ]
    body_text_styles = [
        obj(obj(request)["updateTextStyle"])
        for request in requests
        if "updateTextStyle" in obj(request) and _segment_id(request) is None
    ]
    start = 1 + len(_INLINE_TEXT[0])

    assert parsed.blocks[0].editable
    assert body_text_styles[-1]["fields"] == "foregroundColor"
    assert obj(body_text_styles[-1]["range"])["startIndex"] == start
    assert obj(body_text_styles[-1]["range"])["endIndex"] == start + len(_INLINE_TEXT[1])


@pytest.mark.parametrize(
    ("output_colors", "expected"),
    [
        pytest.param((None, _RED, None), BrandVerification.FULL, id="kept"),
        pytest.param((None, None, None), BrandVerification.MISMATCH, id="lost"),
        pytest.param((None, _RED, _RED), BrandVerification.MISMATCH, id="widened"),
        pytest.param((None, "#1a1acc", None), BrandVerification.MISMATCH, id="recolored"),
        pytest.param((_RED, _RED, None), BrandVerification.MISMATCH, id="unplanned-color"),
    ],
)
async def test_text_color_inside_a_sentence_must_read_back_exactly_as_authored(
    output_colors: tuple[str | None, ...], expected: BrandVerification
) -> None:
    source = _with_colored_runs(_title_only(f"{_TITLE}\n"), (None, _RED, None))
    inspection = await _inspect(source)
    output = deepcopy(source)
    _apply_header_requests(output, _brand_requests(source, inspection))
    output = _with_colored_runs(output, output_colors)

    verification = await _gateway().verify_in_place(
        document=output,
        title=_TITLE,
        expected=parse_google_document(source, title=_TITLE),
        structural_sha256=inspection.structural_sha256,
        protected_structure_sha256=inspection.protected_structure_sha256,
        verify_brand=True,
    )

    assert verification.content_preserved
    assert verification.brand is expected
