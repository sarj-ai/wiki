from collections.abc import Mapping
from copy import deepcopy
from http import HTTPStatus
from typing import TYPE_CHECKING, Literal, override
import uuid

from httplib2 import DEFAULT_MAX_REDIRECTS, Response
from pydantic import JsonValue
import pytest

from app.document_transform.errors import (
    DocumentGatewayError,
    InPlacePostMutationVerificationError,
)
from app.document_transform.gateway import InPlaceStageResult, NativeDocumentSnapshot
from app.document_transform.google_gateway import GoogleDocumentGateway, post_mutation_marker_range
from app.document_transform.ir import utf16_length
from app.document_transform.native_literal_lists import LiteralListPlan, plan_literal_lists
from app.document_transform.readability_json import array, content, obj
from app.document_transform.schemas import DriveFileSource
from app.document_transform.unordered_numbering import disc_definition, unordered_sets
from app.files.service import GoogleFilesService
from app.identifiers import DocsRevisionId, FileId
from app.models.user import User
from tests.round7_provider_support import DriveTransport, TransportResponse, fixture_user


if TYPE_CHECKING:
    from googleapiclient._apis.drive.v3.resources import DriveResource


type _Line = tuple[str, str]
type _Kind = Literal["pasted", "decimal", "checklist"]

_RISKS: tuple[_Line, ...] = (
    ("heading", "⚠️ Risks and asks"),
    ("risks", "Shelf load: the oak 🪵 may bow"),
    ("risks", "Paint may not dry in time"),
)
_STEPS: tuple[_Line, ...] = (
    ("heading", "Assembly"),
    ("steps", "Seat the frame"),
    ("steps", "Close the cover"),
)


def _definition(kind: _Kind) -> dict[str, JsonValue]:
    levels: list[JsonValue] = []
    for depth, value in enumerate(_disc_levels()):
        layout = {key: item for key, item in obj(value).items() if not key.startswith("glyph")}
        match kind:
            case "pasted":
                marker: dict[str, JsonValue] = {"glyphType": "GLYPH_TYPE_UNSPECIFIED"}
            case "decimal":
                marker = {"glyphType": "DECIMAL", "glyphFormat": f"%{depth}."}
            case "checklist":
                marker = {"glyphType": "GLYPH_TYPE_UNSPECIFIED", "glyphFormat": f"%{depth}"}
        levels.append({**layout, **marker})
    return {"listProperties": {"nestingLevels": levels}}


def _disc_levels() -> list[JsonValue]:
    return array(obj(obj(disc_definition())["listProperties"])["nestingLevels"])


def _document(
    lines: tuple[_Line, ...],
    *,
    kind: _Kind = "pasted",
) -> dict[str, JsonValue]:
    body: list[JsonValue] = [{"endIndex": 1, "sectionBreak": {}}]
    index = 1
    for role, label in lines:
        end = index + utf16_length(label + "\n")
        style: dict[str, JsonValue] = {
            "namedStyleType": "HEADING_2" if role == "heading" else "NORMAL_TEXT"
        }
        paragraph: dict[str, JsonValue] = {
            "elements": [
                {
                    "startIndex": index,
                    "endIndex": end,
                    "textRun": {"content": label + "\n", "textStyle": {}},
                }
            ],
            "paragraphStyle": style,
        }
        if role not in {"heading", "text"}:
            paragraph["bullet"] = {"listId": role, "textStyle": {"bold": True}}
            style |= {
                "indentStart": {"magnitude": 36, "unit": "PT"},
                "indentFirstLine": {"magnitude": 18, "unit": "PT"},
            }
        body.append({"startIndex": index, "endIndex": end, "paragraph": paragraph})
        index = end
    roles = {role for role, _ in lines} - {"heading", "text"}
    return {
        "revisionId": "before",
        "tabs": [
            {
                "tabProperties": {"tabId": "t.0"},
                "documentTab": {
                    "body": {"content": body},
                    "lists": {role: _definition(kind) for role in sorted(roles)},
                },
            }
        ],
    }


def _tab(document: dict[str, JsonValue]) -> dict[str, JsonValue]:
    return obj(obj(array(document["tabs"])[0])["documentTab"])


def _candidates(document: dict[str, JsonValue]) -> list[str]:
    return [item.list_id for item in unordered_sets(document)]


@pytest.mark.parametrize("kind", ["pasted", "decimal"])
@pytest.mark.parametrize(
    "heading",
    [
        "Risks",
        "⚠️ Risks and asks",
        "Known limitations:",
        "Options",
        "المخاطر",
        "المخاطر والافتراضات",
    ],
)
def test_numbered_set_becomes_bullets_without_other_changes(heading: str, kind: _Kind) -> None:
    document = _document((("heading", heading), *_RISKS[1:], *_STEPS), kind=kind)
    assert _candidates(document) == ["risks"]
    plan = plan_literal_lists(document, ("risks",))
    assert plan is not None
    first, last = (obj(content(_tab(document))[position]) for position in (2, 3))
    assert plan.requests == (
        {
            "createParagraphBullets": {
                "range": {
                    "tabId": "t.0",
                    "startIndex": first["startIndex"],
                    "endIndex": int(str(last["endIndex"])) - 1,
                },
                "bulletPreset": "BULLET_DISC_CIRCLE_SQUARE",
            }
        },
    )


@pytest.mark.parametrize(
    "heading",
    [
        "Steps",
        "Next steps",
        "Top risks",
        "3. Risks",
        "Risks by severity",
        "Decisions requested",
        "Requirements",
        "Agenda",
        "Goals",
        "الخطوات",
    ],
)
def test_other_headings_keep_their_numbers(heading: str) -> None:
    assert not _candidates(_document((("heading", heading), *_RISKS[1:])))


@pytest.mark.parametrize(
    "text",
    [
        "Risk 2 needs an owner.",
        "See risks 1 and 2.",
        "Start with the second one.",
        "Only item #2 is open.",
        "We accept (2) for now.",
        "The first two are linked.",
        "Listed in order of cost.",
        "Ranked with finance.",
        "راجع الخطر الثاني.",
        "راجع البند ٢.",
    ],
)
def test_numbers_that_the_document_uses_are_kept(text: str) -> None:
    assert not _candidates(_document((*_RISKS, ("text", text))))
    in_footnote = _document(_RISKS)
    _tab(in_footnote)["footnotes"] = {"note": {"content": [{"textRun": {"content": text}}]}}
    assert not _candidates(in_footnote)


@pytest.mark.parametrize(
    "lines",
    [
        (*_RISKS[:2], ("risks", "Then the paint dries")),
        (*_RISKS[:2], ("risks", "الخطوة الأخيرة")),
        _RISKS[:2],
        (*_RISKS, ("text", "Two more:"), ("risks", "Delivery can slip")),
        (_RISKS[0], ("text", "These are open."), *_RISKS[1:]),
        (("text", "Risks"), *_RISKS[1:]),
    ],
    ids=["sequence", "arabic-sequence", "single", "continued", "lead-in", "not-a-heading"],
)
def test_ordered_or_unclear_lists_keep_their_numbers(lines: tuple[_Line, ...]) -> None:
    assert not _candidates(_document(lines))


@pytest.mark.parametrize("change", ["checklist", "indent", "nested", "start", "suggested", "tabs"])
def test_layouts_that_bullets_would_alter_are_kept(change: str) -> None:
    document = _document(_RISKS, kind="checklist" if change == "checklist" else "decimal")
    paragraph = obj(obj(content(_tab(document))[3])["paragraph"])
    levels = obj(obj(obj(_tab(document)["lists"])["risks"])["listProperties"])["nestingLevels"]
    match change:
        case "indent":
            obj(paragraph["paragraphStyle"])["indentStart"] = {"magnitude": 54, "unit": "PT"}
        case "nested":
            obj(paragraph["bullet"])["nestingLevel"] = 1
        case "start":
            obj(array(levels)[0])["startNumber"] = 4
        case "suggested":
            paragraph["suggestedBulletChanges"] = {"suggestion": {}}
        case "tabs":
            extra = deepcopy(obj(array(document["tabs"])[0]))
            obj(extra["tabProperties"])["tabId"] = "t.1"
            array(document["tabs"]).append(extra)
        case _:
            pass
    assert not _candidates(document)


@pytest.mark.parametrize(
    ("exported", "numbered"),
    [
        ("{heading}\r\n1. {first}\r\n2. {second}\r\n", True),
        ("Intro\r\n{heading}\r\n1. {first}\r\n2. {second}\r\nEnd", True),
        ("{heading}\r\n* {first}\r\n* {second}\r\n", False),
        ("{heading}\r\n1) {first}\r\n2) {second}\r\n", False),
        ("{heading}\r\n4. {first}\r\n5. {second}\r\n", False),
        ("{heading}\r\n1. {first}\r\n2. {second} later\r\n", False),
        ("", False),
    ],
)
def test_only_visible_plain_numbers_count(exported: str, *, numbered: bool) -> None:
    (candidate,) = unordered_sets(_document(_RISKS))
    text = "\ufeff" + exported.format(heading=_RISKS[0][1], first=_RISKS[1][1], second=_RISKS[2][1])
    assert candidate.is_visibly_numbered_in(text) is numbered


class _Provider(GoogleDocumentGateway):
    def __init__(self, source: dict[str, JsonValue], damage: str | None = None) -> None:
        super().__init__(user=User(), files=object.__new__(GoogleFilesService), logo_uri="")
        self.current = source
        self.damage = damage
        self.writes = 0

    @override
    def _get_document_sync(self, file_id: FileId) -> dict[str, JsonValue]:
        return deepcopy(self.current)

    @override
    def _comments_absent_sync(self, source_id: FileId) -> bool:
        return True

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
        assert required_revision_id == self.current["revisionId"]
        self.writes += 1
        if self.damage == "rejected":
            raise DocumentGatewayError(http_status=HTTPStatus.BAD_REQUEST)
        final_range = post_mutation_marker_range(marker_range, requests)
        tab = _tab(self.current)
        lists = obj(tab["lists"])
        lists["risks"] = disc_definition()
        tab["namedRanges"] = {
            marker_name: {"namedRanges": [{"name": marker_name, "ranges": [final_range]}]}
        }
        self.current["revisionId"] = "after"
        item = obj(obj(content(tab)[2])["paragraph"])
        match self.damage:
            case "text":
                obj(obj(array(item["elements"])[0])["textRun"])["content"] = "Shelf load\n"
            case "indent":
                obj(item["paragraphStyle"])["indentStart"] = {"magnitude": 72, "unit": "PT"}
            case "marker style":
                obj(item["bullet"])["textStyle"] = {}
            case "steps":
                lists["steps"] = disc_definition()
            case "merged":
                obj(item["bullet"])["listId"] = "steps"
            case _:
                pass
        return InPlaceStageResult(
            revision_id=DocsRevisionId("after"), document=deepcopy(self.current)
        )


@pytest.fixture
def plan() -> LiteralListPlan:
    planned = plan_literal_lists(_document((*_RISKS, *_STEPS)), ("risks",))
    assert planned is not None
    return planned


async def test_gateway_recovers_a_finished_write_without_writing_again(
    plan: LiteralListPlan,
) -> None:
    gateway = _Provider(_document((*_RISKS, *_STEPS)))
    provider = gateway.literal_list_provider
    assert provider is not None
    operation = uuid.uuid7()
    completed = await provider.apply(FileId("source"), plan, operation)
    assert completed.completed_revision_id == "after"
    assert completed.converted_detail.startswith("Numbered lists")
    assert await provider.apply(FileId("source"), plan, operation) == completed
    assert gateway.writes == 1
    assert not _candidates(gateway.current)


async def test_gateway_keeps_the_numbers_when_docs_rejects_the_write(
    plan: LiteralListPlan,
) -> None:
    source = _document((*_RISKS, *_STEPS))
    gateway = _Provider(deepcopy(source), "rejected")
    provider = gateway.literal_list_provider
    assert provider is not None
    declined = await provider.apply(FileId("source"), plan, uuid.uuid7())
    assert declined.declined == "provider_rejected"
    assert gateway.current == source


@pytest.mark.parametrize("damage", ["text", "indent", "marker style", "steps", "merged"])
async def test_gateway_rejects_any_other_change(plan: LiteralListPlan, damage: str) -> None:
    gateway = _Provider(_document((*_RISKS, *_STEPS)), damage)
    provider = gateway.literal_list_provider
    assert provider is not None
    with pytest.raises(InPlacePostMutationVerificationError):
        await provider.apply(FileId("source"), plan, uuid.uuid7())


def test_typed_and_numbered_lists_convert_in_one_write() -> None:
    typed = (("heading", "Materials"), ("text", "- Oak board"), ("text", "- Glue"))
    document = _document((*typed, *_RISKS))
    plan = plan_literal_lists(document, ("risks",))
    assert plan is not None
    assert [next(iter(request)) for request in plan.requests].count("deleteContentRange") == 2
    source = unordered_sets(document)[0]
    assert obj(plan.requests[-1]["createParagraphBullets"])["range"] == {
        "tabId": "t.0",
        "startIndex": source.start - 4,
        "endIndex": source.end - 4,
    }
    assert plan.converted_detail.count("bullet") == 2


def test_plan_requires_every_list_it_was_given() -> None:
    assert plan_literal_lists(_document((*_RISKS, *_STEPS)), ("risks", "steps")) is None
    assert plan_literal_lists(_document((*_RISKS, *_STEPS))) is None


class _ExportTransport(DriveTransport):
    def __init__(self, text: str, status: str) -> None:
        super().__init__()
        self.response = TransportResponse(Response({"status": status}), text.encode())

    @override
    def request(
        self,
        uri: str,
        method: str = "GET",
        body: str | bytes | None = None,
        headers: Mapping[str, str] | None = None,
        *,
        redirections: int = DEFAULT_MAX_REDIRECTS,
        connection_type: object | None = None,
    ) -> TransportResponse:
        assert (method, uri) == (
            "GET",
            "https://www.googleapis.com/drive/v3/files/source/export?mimeType=text%2Fplain",
        )
        return self.response


class _PlanningProvider(_Provider):
    def __init__(self, source: dict[str, JsonValue], transport: _ExportTransport) -> None:
        super().__init__(source)
        self.transport = transport

    @override
    async def load_drive_source(self, source: DriveFileSource) -> NativeDocumentSnapshot:
        return NativeDocumentSnapshot(
            title="Plan",
            parent_folder_id=FileId("folder"),
            modified_time=source.expected_modified_time,
            revision_id=DocsRevisionId("before"),
            google_document=self.current,
        )

    @override
    def _drive(self) -> DriveResource:
        return self.transport.factory(fixture_user(), None)


@pytest.mark.parametrize(
    ("marker", "status", "numbered"),
    [("{}.", "200", ("risks",)), ("*", "200", None), ("{}.", "403", None)],
    ids=["numbers", "bullets", "no-export"],
)
async def test_planning_reads_the_visible_markers_from_the_export(
    marker: str, status: str, numbered: tuple[str, ...] | None
) -> None:
    heading, *items = (label for _, label in _RISKS)
    exported = [heading, *(f"{marker.format(n)} {item}" for n, item in enumerate(items, 1))]
    gateway = _PlanningProvider(_document(_RISKS), _ExportTransport("\r\n".join(exported), status))
    provider = gateway.literal_list_provider
    assert provider is not None
    source = DriveFileSource(
        kind="drive_file", file_id=FileId("source"), expected_modified_time="now"
    )
    plan = await provider.plan(source, DocsRevisionId("before"))
    assert (plan.numbered_list_ids if plan else None) == numbered
