from collections.abc import Callable, Sequence
from copy import deepcopy
from typing import Literal, NamedTuple, override
import uuid

from pydantic import JsonValue
import pytest

from app.document_transform.errors import (
    DocumentGatewayError,
    InPlacePostMutationVerificationError,
    SourceChangedError,
)
from app.document_transform.gateway import InPlaceStageResult
from app.document_transform.google_gateway import GoogleDocumentGateway
from app.document_transform.ir import utf16_length
from app.document_transform.native_footnotes import FootnotePlan, FootnoteProvider, plan_footnotes
from app.document_transform.readability_json import array, content, obj
from app.files.service import GoogleFilesService
from app.identifiers import DocsRevisionId, FileId
from app.models.user import User


type _Json = dict[str, JsonValue]
type _State = Literal["source", "created", "moved"]


class _Ref(NamedTuple):
    label: int


class _Styled(NamedTuple):
    text: str
    style: _Json


class _Line(NamedTuple):
    parts: tuple[str | _Ref | _Styled, ...]
    kind: Literal["body", "note", "table"] = "body"
    style: str = "NORMAL_TEXT"
    direction: str = "LEFT_TO_RIGHT"


_FILE = FileId("source")
_OPERATION = uuid.UUID("0199c000-0000-7000-8000-000000000045")
_CREATED = f"sarj_footnotes_created_{_OPERATION.hex}"
_MOVED = f"sarj_footnotes_moved_{_OPERATION.hex}"
_RAISED: _Json = {"baselineOffset": "SUPERSCRIPT"}
_SIZE: _Json = {"fontSize": {"magnitude": 10, "unit": "PT"}}
_LINK: _Json = {
    "link": {"url": "https://example.test/trays"},
    "foregroundColor": {"color": {"rgbColor": {"blue": 0.8}}},
    "underline": True,
}
_RULE = _Styled("", {"rule": True})


def _note(label: int, *parts: str | _Styled, direction: str = "LEFT_TO_RIGHT") -> _Line:
    return _Line((_Styled(str(label), _RAISED), *parts), "note", direction=direction)


_NOTES = (
    _note(1, " See the ", _Styled("tray guide", _LINK), " for ", _Styled("exact", {"bold": True})),
    _note(2, " Two shelves are out 🧰."),
    _note(3, " اعتمدها فريق المستودع.", direction="RIGHT_TO_LEFT"),
)
_BODY = (
    _Line(("Workshop review",), style="HEADING_1"),
    _Line(
        ("The bench 🧰 holds 14 trays", _Ref(1), " under 10", _Styled("12", _RAISED), " grains.")
    ),
    _Line(("Heavy timber", _Ref(2)), "table"),
    _Line(("تمت مراجعة الخطة", _Ref(3), "."), direction="RIGHT_TO_LEFT"),
)
_BLANK = _Line(())
_LINES = (*_BODY, _Line((_RULE,)), *_NOTES, _BLANK)


class _Writer:
    def __init__(self, state: _State) -> None:
        self.state = state
        self.index = 1

    def part(self, payload: _Json, width: int) -> JsonValue:
        start, self.index = self.index, self.index + width
        return {"startIndex": start, "endIndex": self.index, **payload}

    def run(self, text: str, style: _Json) -> JsonValue:
        return self.part(
            {"textRun": {"content": text, "textStyle": deepcopy(style)}}, utf16_length(text)
        )

    def parts(self, item: str | _Ref | _Styled) -> list[JsonValue]:
        match item:
            case _Ref(label):
                typed = [] if self.state == "moved" else [self.run(str(label), _RAISED)]
                if self.state == "source":
                    return typed
                native: _Json = {
                    "footnoteId": f"fn.{label}",
                    "footnoteNumber": str(label),
                    "textStyle": deepcopy(_RAISED),
                }
                return [*typed, self.part({"footnoteReference": native}, 1)]
            case _Styled(text, {"rule": True}):
                return [self.part({"horizontalRule": {"textStyle": {}}}, 1)]
            case _Styled(text, style):
                return [self.run(text, style)]
            case str():
                return [self.run(item, {})]

    def paragraph(self, line: _Line) -> _Json:
        start = self.index
        elements = [part for item in line.parts for part in self.parts(item)]
        elements.append(self.run("\n", {}))
        layout: _Json = {"namedStyleType": line.style, "direction": line.direction}
        return {
            "startIndex": start,
            "endIndex": self.index,
            "paragraph": {"paragraphStyle": layout, "elements": elements},
        }

    def element(self, line: _Line) -> _Json:
        if line.kind != "table":
            return self.paragraph(line)
        start = self.index
        self.index += 3
        cell = self.paragraph(line)
        self.index += 1
        cells: _Json = {"tableCells": [{"content": [cell]}]}
        table: _Json = {"rows": 1, "columns": 1, "tableRows": [cells]}
        return {"startIndex": start, "endIndex": self.index, "table": table}


def _segment(note: _Line, *, moved: bool) -> _Json:
    writer = _Writer("moved")
    writer.index = 0
    elements: list[JsonValue] = []
    for ordinal, item in enumerate(note.parts[1:] if moved else ()):
        match item:
            case str():
                elements.append(writer.run(item if ordinal else item.removeprefix(" "), _SIZE))
            case _Styled(text, style):
                elements.append(writer.run(text, {**_SIZE, **style}))
            case _Ref():
                pytest.fail("notes hold no references")
    elements.append(writer.run(" \n", _SIZE))
    layout: _Json = {
        "namedStyleType": "NORMAL_TEXT",
        "direction": note.direction if moved else "LEFT_TO_RIGHT",
        "lineSpacing": 100,
    }
    return {
        "content": [
            {
                "endIndex": writer.index,
                "paragraph": {"elements": elements, "paragraphStyle": layout},
            }
        ]
    }


def _document(state: _State = "source", *, lines: Sequence[_Line] = _LINES) -> _Json:
    writer = _Writer(state)
    kept = [line for line in lines if state != "moved" or line.kind != "note"]
    if state == "moved" and lines[-1].kind == "note":
        kept.append(_Line((), direction=lines[-1].direction))
    body: list[JsonValue] = [
        {"endIndex": 1, "sectionBreak": {"sectionStyle": {}}},
        *(writer.element(line) for line in kept),
    ]
    notes = [line for line in lines if line.kind == "note"]
    final_character_span: list[JsonValue] = [
        {"startIndex": writer.index - 1, "endIndex": writer.index}
    ]
    if state != "source":
        final_character_span.extend(
            {"segmentId": f"fn.{n}", "endIndex": 2} for n in range(1, len(notes) + 1)
        )
    named: _Json = {"earlier": _named("earlier", final_character_span)}
    tab: _Json = {"body": {"content": body}, "namedRanges": named}
    if state != "source":
        boundary = _start_of_first_reference(body) - 1
        for marker in (_CREATED, _MOVED)[: 1 if state == "created" else 2]:
            span: _Json = {"startIndex": boundary, "endIndex": boundary + 1}
            named[marker] = _named(marker, [span])
        tab["footnotes"] = {
            f"fn.{ordinal}": _segment(note, moved=state == "moved")
            for ordinal, note in enumerate(notes, start=1)
        }
    return {
        "revisionId": state,
        "tabs": [{"tabProperties": {"tabId": "t.0"}, "documentTab": tab}],
    }


def _named(name: str, ranges: list[JsonValue]) -> _Json:
    return {"name": name, "namedRanges": [{"name": name, "ranges": ranges}]}


def _start_of_first_reference(body: list[JsonValue]) -> int:
    parts = array(obj(obj(body[2])["paragraph"])["elements"])
    start = obj(parts[1])["startIndex"]
    assert isinstance(start, int)
    return start


def _tab(document: _Json) -> _Json:
    return obj(obj(array(document["tabs"])[0])["documentTab"])


def _note_paragraph(document: _Json, label: int) -> _Json:
    segment = obj(obj(_tab(document)["footnotes"])[f"fn.{label}"])
    return obj(obj(array(segment["content"])[0])["paragraph"])


def _parts(document: _Json, element: int) -> list[JsonValue]:
    return array(obj(obj(content(_tab(document))[element])["paragraph"])["elements"])


class _Docs(GoogleDocumentGateway):
    def __init__(
        self,
        document: _Json,
        *after_write: _Json,
        rejected_write: int | None = None,
        comments: bool = False,
    ) -> None:
        super().__init__(user=User(), files=object.__new__(GoogleFilesService), logo_uri="")
        self.current = document
        self.after_write = list(after_write)
        self.rejected_write = rejected_write
        self.comments = comments
        self.markers: list[str] = []
        self.requests: list[list[_Json]] = []
        self.undo: list[_Json] = []

    @property
    def provider(self) -> FootnoteProvider:
        assert self.footnote_provider is not None
        return self.footnote_provider

    @override
    def _get_document_sync(self, file_id: FileId) -> _Json:
        return deepcopy(self.current)

    @override
    def _comments_absent_sync(self, source_id: FileId) -> bool:
        return not self.comments

    @override
    async def apply_in_place_stage(
        self,
        *,
        document_id: FileId,
        required_revision_id: DocsRevisionId,
        marker_name: str,
        marker_range: _Json,
        requests: list[_Json],
    ) -> InPlaceStageResult:
        assert document_id == _FILE
        assert required_revision_id == self.current["revisionId"]
        self.markers.append(marker_name)
        if len(self.markers) == self.rejected_write:
            raise DocumentGatewayError(http_status=400)
        self.requests.append(requests)
        self.current = self.after_write.pop(0)
        return InPlaceStageResult(
            revision_id=DocsRevisionId(str(self.current["revisionId"])),
            document=deepcopy(self.current),
        )

    @override
    def _restore_native_chips_sync(
        self, document_id: FileId, revision_id: DocsRevisionId, requests: list[_Json]
    ) -> None:
        assert revision_id == self.current["revisionId"]
        self.undo = requests
        self.current = self.after_write.pop(0)


@pytest.fixture
def plan() -> FootnotePlan:
    planned = plan_footnotes(_document())
    assert planned is not None
    return planned


async def test_typed_notes_become_native_footnotes_in_two_writes(plan: FootnotePlan) -> None:
    gateway = _Docs(_document(), _document("created"), _document("moved"))
    completed = await gateway.provider.apply(_FILE, plan, _OPERATION)
    assert completed.completed_revision_id == "moved"
    assert completed.declined is None
    assert gateway.markers == [_CREATED, _MOVED]
    created, moved = gateway.requests
    assert [next(iter(request)) for request in created] == ["createFootnote"] * 3
    assert [
        (obj(insert["location"])["segmentId"], insert["text"])
        for request in moved
        if (insert := obj(request.get("insertText", {})))
    ] == [
        ("fn.1", "See the tray guide for exact"),
        ("fn.2", "Two shelves are out 🧰."),
        ("fn.3", "اعتمدها فريق المستودع."),
    ]
    assert await gateway.provider.apply(_FILE, completed, _OPERATION) == completed
    assert len(gateway.requests) == 2
    assert plan_footnotes(gateway.current) is None


def test_deletions_cover_exactly_the_typed_numbers_and_notes(plan: FootnotePlan) -> None:
    source, created = _document(), _document("created")
    gone = [
        (_span(part), obj(obj(part)["textRun"])["content"])
        for part in _all_parts(created)
        if "textRun" in obj(part)
        and obj(obj(part)["textRun"])["textStyle"] == _RAISED
        and obj(obj(part)["textRun"])["content"] in {"1", "2", "3"}
    ]
    notes = [obj(content(_tab(source))[element]) for element in (6, 7, 8)]
    assert plan.deletions == ((notes[0]["startIndex"], notes[-1]["endIndex"]),)
    assert [label for _, label in gone] == ["1", "2", "3", "1", "2", "3"]
    assert [start + ordinal for ordinal, start in enumerate(plan.references)] == [
        span[0] for span, _ in gone[:3]
    ]


def _span(part: JsonValue) -> list[JsonValue]:
    return [obj(part)["startIndex"], obj(part)["endIndex"]]


def _all_parts(value: JsonValue) -> list[JsonValue]:
    match value:
        case {"elements": list() as parts}:
            return parts
        case dict():
            return [part for child in value.values() for part in _all_parts(child)]
        case list():
            return [part for child in value for part in _all_parts(child)]
        case _:
            return []


async def test_notes_that_end_the_document_leave_one_empty_paragraph() -> None:
    lines = _LINES[:-1]
    source = _document(lines=lines)
    planned = plan_footnotes(source)
    assert planned is not None
    gateway = _Docs(source, _document("created", lines=lines), _document("moved", lines=lines))
    completed = await gateway.provider.apply(_FILE, planned, _OPERATION)
    assert completed.completed_revision_id == "moved"
    last = obj(content(_tab(source))[-1])
    assert planned.deletions[-1] == (last["startIndex"], planned.deletions[-1][1])
    assert last["endIndex"] == planned.deletions[-1][1] + 1


def test_typed_number_labels_need_a_rule_above_them() -> None:
    typed = tuple(_Line((f"{label}. Note {label} is short.",), "note") for label in range(1, 4))
    ruled = plan_footnotes(_document(lines=(*_BODY, _Line((_RULE,)), *typed)))
    assert ruled is not None
    assert ["".join(run.text for run in note.runs) for note in ruled.notes] == [
        "Note 1 is short.",
        "Note 2 is short.",
        "Note 3 is short.",
    ]
    assert plan_footnotes(_document(lines=(*_BODY, *typed))) is None


@pytest.mark.parametrize(
    ("state", "remaining"),
    [
        pytest.param("created", ("moved",), id="after-references"),
        pytest.param("moved", (), id="after-notes"),
    ],
)
async def test_interrupted_conversion_resumes_without_duplicate_references(
    plan: FootnotePlan, state: _State, remaining: tuple[_State, ...]
) -> None:
    gateway = _Docs(_document(state), *(_document(after) for after in remaining))
    completed = await gateway.provider.apply(_FILE, plan, _OPERATION)
    assert completed.completed_revision_id == "moved"
    assert not any("createFootnote" in item for batch in gateway.requests for item in batch)


def _lose_words(document: _Json) -> None:
    obj(obj(array(_note_paragraph(document, 2)["elements"])[0])["textRun"])["content"] = (
        "Two shelves are."
    )


def _swap_notes(document: _Json) -> None:
    segments = obj(_tab(document)["footnotes"])
    segments["fn.1"], segments["fn.2"] = segments["fn.2"], segments["fn.1"]


def _native_reference(document: _Json) -> _Json:
    return next(obj(part) for part in _parts(document, 2) if "footnoteReference" in obj(part))


def _duplicate_reference(document: _Json) -> None:
    _parts(document, 2).append(deepcopy(_native_reference(document)))


def _mislink(document: _Json) -> None:
    obj(_native_reference(document)["footnoteReference"])["footnoteId"] = "fn.2"


def _unknown_reference(document: _Json) -> None:
    obj(_native_reference(document)["footnoteReference"])["footnoteId"] = "fn.9"


def _change_link(document: _Json) -> None:
    run = obj(obj(array(_note_paragraph(document, 1)["elements"])[1])["textRun"])
    obj(run["textStyle"])["link"] = {"url": "https://example.test/other"}


def _drop_emphasis(document: _Json) -> None:
    run = obj(obj(array(_note_paragraph(document, 1)["elements"])[3])["textRun"])
    obj(run["textStyle"]).pop("bold")


def _flip_direction(document: _Json) -> None:
    obj(_note_paragraph(document, 3)["paragraphStyle"])["direction"] = "LEFT_TO_RIGHT"


def _change_exponent(document: _Json) -> None:
    for part in _parts(document, 2):
        run = obj(obj(part).get("textRun", {}))
        if run.get("content") == "12":
            run["textStyle"] = {}


def _change_body(document: _Json) -> None:
    obj(obj(_parts(document, 1)[0])["textRun"])["content"] = "Workshop result"


def _extra_note(document: _Json) -> None:
    segments = obj(_tab(document)["footnotes"])
    segments["fn.4"] = deepcopy(segments["fn.1"])


_DAMAGE_VISIBLE_BEFORE_THE_MOVE = (
    _duplicate_reference,
    _mislink,
    _unknown_reference,
    _change_exponent,
    _change_body,
    _extra_note,
)


@pytest.mark.parametrize(
    "damage",
    [
        *_DAMAGE_VISIBLE_BEFORE_THE_MOVE,
        _swap_notes,
        _lose_words,
        _change_link,
        _drop_emphasis,
        _flip_direction,
    ],
)
async def test_moved_notes_must_match_the_source_exactly(
    plan: FootnotePlan, damage: Callable[[_Json], None]
) -> None:
    damaged = _document("moved")
    damage(damaged)
    gateway = _Docs(_document(), _document("created"), damaged)
    with pytest.raises(InPlacePostMutationVerificationError):
        await gateway.provider.apply(_FILE, plan, _OPERATION)


@pytest.mark.parametrize("damage", _DAMAGE_VISIBLE_BEFORE_THE_MOVE)
async def test_typed_notes_stay_when_the_new_references_look_wrong(
    plan: FootnotePlan, damage: Callable[[_Json], None]
) -> None:
    damaged = _document("created")
    damage(damaged)
    gateway = _Docs(_document(), damaged)
    with pytest.raises(InPlacePostMutationVerificationError):
        await gateway.provider.apply(_FILE, plan, _OPERATION)
    assert gateway.markers == [_CREATED]


async def test_rejected_references_leave_the_document_alone(plan: FootnotePlan) -> None:
    gateway = _Docs(_document(), rejected_write=1)
    completed = await gateway.provider.apply(_FILE, plan, _OPERATION)
    assert completed.declined == "provider_rejected"
    assert completed.completed_revision_id == plan.revision_id
    assert not gateway.requests


async def test_rejected_notes_remove_the_new_references(plan: FootnotePlan) -> None:
    restored = {**_document(), "revisionId": "restored"}
    gateway = _Docs(_document(), _document("created"), restored, rejected_write=2)
    completed = await gateway.provider.apply(_FILE, plan, _OPERATION)
    assert completed.declined == "provider_rejected"
    assert completed.completed_revision_id == "restored"
    native = [
        _span(part) for part in _all_parts(_document("created")) if "footnoteReference" in obj(part)
    ]
    assert [
        _span(obj(request["deleteContentRange"])["range"]) for request in gateway.undo[1:]
    ] == native[::-1]


async def test_incomplete_undo_is_reported(plan: FootnotePlan) -> None:
    gateway = _Docs(_document(), _document("created"), _document("created"), rejected_write=2)
    with pytest.raises(InPlacePostMutationVerificationError):
        await gateway.provider.apply(_FILE, plan, _OPERATION)


@pytest.mark.parametrize("comments", [False, True])
async def test_concurrent_change_stops_before_any_write(
    plan: FootnotePlan, *, comments: bool
) -> None:
    changed = _document()
    if not comments:
        changed["revisionId"] = "concurrent"
    gateway = _Docs(changed, comments=comments)
    with pytest.raises(SourceChangedError):
        await gateway.provider.apply(_FILE, plan, _OPERATION)
    assert not gateway.markers


def _replaced(ordinal: int, line: _Line) -> tuple[_Line, ...]:
    return (*_LINES[:ordinal], line, *_LINES[ordinal + 1 :])


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(_replaced(3, _Line(("Plan reviewed.",))), id="missing-reference"),
        pytest.param(_replaced(3, _Line(("Reviewed", _Ref(2)))), id="reused-reference"),
        pytest.param((_BODY[0], _BODY[3], *_BODY[1:3], *_LINES[4:]), id="references-out-of-order"),
        pytest.param((*_BODY, _NOTES[0], _NOTES[2], _BLANK), id="missing-note"),
        pytest.param((*_BODY, *_NOTES[:2], _BLANK), id="missing-last-note"),
        pytest.param((*_BODY, _NOTES[1], _NOTES[0], _NOTES[2], _BLANK), id="notes-out-of-order"),
        pytest.param((*_LINES, _Line(("Closing remarks.",))), id="text-after-notes"),
        pytest.param((*_BODY, _Line(("Notes",), style="HEADING_2"), *_NOTES), id="notes-heading"),
        pytest.param(_replaced(3, _Line(("The area is 14", _Ref(3)))), id="exponent-number"),
        pytest.param(_replaced(3, _Line(("The floor is 10m", _Ref(3)))), id="exponent-unit"),
        pytest.param(_replaced(3, _Line(("Solve for x", _Ref(3)))), id="exponent-variable"),
        pytest.param(_replaced(3, _Line(("Reviewed ", _Ref(3)))), id="detached-reference"),
        pytest.param(
            _replaced(3, _Line(("Reviewed", _Styled("3", {**_RAISED, **_LINK})))),
            id="already-linked-reference",
        ),
        pytest.param(
            _replaced(3, _Line(("Reviewed", _Ref(3), _Styled("a", _RAISED)))), id="compound-marker"
        ),
        pytest.param(
            _replaced(6, _note(2, " See ", _Styled("this", {"link": {"url": "https://x.test"}}))),
            id="link-without-its-own-style",
        ),
    ],
)
def test_ambiguous_notes_stay_as_typed(lines: tuple[_Line, ...]) -> None:
    assert plan_footnotes(_document(lines=lines)) is None


def _existing_footnote(document: _Json) -> None:
    _tab(document)["footnotes"] = {"fn.1": _segment(_NOTES[0], moved=True)}


def _pageless(document: _Json) -> None:
    _tab(document)["documentStyle"] = {"documentFormat": {"documentMode": "PAGELESS"}}


def _second_tab(document: _Json) -> None:
    array(document["tabs"]).append(
        {"tabProperties": {"tabId": "t.1"}, "documentTab": {"body": {"content": []}}}
    )


def _range_inside_notes(document: _Json) -> None:
    start = obj(content(_tab(document))[7])["startIndex"]
    assert isinstance(start, int)
    obj(_tab(document)["namedRanges"])["authored"] = _named(
        "authored", [{"startIndex": start + 2, "endIndex": start + 5}]
    )


@pytest.mark.parametrize("alter", [_existing_footnote, _pageless, _second_tab, _range_inside_notes])
def test_unsupported_documents_stay_as_typed(alter: Callable[[_Json], None]) -> None:
    document = _document()
    alter(document)
    assert plan_footnotes(document) is None
