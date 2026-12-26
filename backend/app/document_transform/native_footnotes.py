from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, replace
import re
from typing import TYPE_CHECKING, Annotated, Literal, NamedTuple
import unicodedata
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from app.document_transform.ir import utf16_length
from app.document_transform.native_payload import canonical_style
from app.document_transform.readability_json import (
    array,
    bodies,
    content,
    document_digest,
    effective_text_style,
    integer,
    obj,
    plain_text,
)
from app.identifiers import DocsRevisionId, DocsTabId, FileId, NonEmptyStr


if TYPE_CHECKING:
    from app.document_transform.schemas import DriveFileSource


_MAX_NOTES = 50
_NUMBER = re.compile(r"[1-9]\d?")
_RAISED_LABEL = re.compile(r"([1-9]\d?) ?(?=\S)")
_TYPED_LABEL = re.compile(r"([1-9]\d?)[.)] (?=\S)")
_EXPONENT_BASE = re.compile(
    r"(?:^|[^\w$€£%.,])(?:[0-9][0-9.,]*(?:[a-z][^\W\d_]?)?|[^\W\d_]|[a-z][^\W\d_])$"
)
_NATIVE_SIZE: dict[str, JsonValue] = {"magnitude": 10, "unit": "PT"}
_NATIVE_TAIL = " \n"
_DOCS_LINK_DEFAULTS = frozenset({"foregroundColor", "underline"})
_TEXT_STYLE_KEYS = frozenset(
    {
        "backgroundColor",
        "bold",
        "fontSize",
        "foregroundColor",
        "italic",
        "link",
        "smallCaps",
        "strikethrough",
        "underline",
        "weightedFontFamily",
    }
)
_NOTE_LAYOUT_KEYS = frozenset(
    {
        "alignment",
        "avoidWidowAndOrphan",
        "direction",
        "indentEnd",
        "indentFirstLine",
        "indentStart",
        "keepLinesTogether",
        "keepWithNext",
        "lineSpacing",
        "namedStyleType",
        "spaceAbove",
        "spaceBelow",
        "spacingMode",
    }
)


type _Json = dict[str, JsonValue]
type _Direction = Literal["LEFT_TO_RIGHT", "RIGHT_TO_LEFT"]
type _FootnoteDigest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class FootnoteRun(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    text: NonEmptyStr
    style: Mapping[str, JsonValue]


class FootnoteNote(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    direction: _Direction
    runs: tuple[FootnoteRun, ...] = Field(min_length=1)


class FootnotePlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    revision_id: DocsRevisionId
    tab_id: DocsTabId
    marker_range: Mapping[str, JsonValue]
    references: tuple[int, ...] = Field(min_length=1, max_length=_MAX_NOTES)
    notes: tuple[FootnoteNote, ...] = Field(min_length=1, max_length=_MAX_NOTES)
    deletions: tuple[tuple[int, int], ...] = Field(min_length=1, max_length=2)
    source_sha256: _FootnoteDigest
    created_sha256: _FootnoteDigest
    moved_sha256: _FootnoteDigest
    completed_revision_id: DocsRevisionId | None = None
    declined: Literal["provider_rejected"] | None = None


@dataclass(frozen=True, slots=True)
class FootnoteProvider:
    plan: Callable[[DriveFileSource, DocsRevisionId], Awaitable[FootnotePlan | None]]
    apply: Callable[[FileId, FootnotePlan, UUID], Awaitable[FootnotePlan]]


class _SourceNote(NamedTuple):
    label: int
    raised: bool
    note: FootnoteNote


class _SourceBlock(NamedTuple):
    first: int
    last: int
    notes: tuple[FootnoteNote, ...]


@dataclass(frozen=True, slots=True)
class _Edits:
    references: tuple[int, ...]
    deletions: tuple[tuple[int, int], ...]
    moved: bool

    def position(self, ordinal: int) -> int:
        start = self.references[ordinal]
        return self.shifted(start) if self.moved else start + _width(ordinal) + ordinal

    def shifted(self, index: int) -> int:
        passed = [
            ordinal
            for ordinal, start in enumerate(self.references)
            if start + _width(ordinal) <= index
        ]
        if not self.moved:
            return index + len(passed)
        return (
            index
            + sum(1 - _width(ordinal) for ordinal in passed)
            - sum(end - start for start, end in self.deletions if end <= index)
        )


@dataclass(frozen=True, slots=True)
class _TypedFootnotes:
    tab_id: DocsTabId
    block: _SourceBlock
    edits: _Edits


def _width(ordinal: int) -> int:
    return len(str(ordinal + 1))


def plan_footnotes(document: _Json) -> FootnotePlan | None:
    try:
        source = _typed_footnotes(document)
        return None if source is None else _plan(document, source)
    except KeyError, TypeError, ValueError, IndexError:
        return None


def _typed_footnotes(document: _Json) -> _TypedFootnotes | None:
    tabs = tuple(bodies(document))
    if len(tabs) != 1:
        return None
    ((tab_id, tab),) = tabs
    if tab.get("footnotes") or _pageless(tab):
        return None
    elements = [obj(item) for item in content(tab)]
    if (block := _note_block(elements)) is None:
        return None
    references = _references(elements[: block.first], count=len(block.notes))
    if references is None:
        return None
    edits = _Edits(references, _deletions(elements, block), moved=False)
    return None if _splits_named_range(tab, edits) else _TypedFootnotes(tab_id, block, edits)


def _plan(document: _Json, source: _TypedFootnotes) -> FootnotePlan:
    edits = source.edits
    stable_marker_range = _range(source.tab_id, edits.references[0] - 1, edits.references[0])
    return FootnotePlan(
        revision_id=DocsRevisionId(_text(document["revisionId"])),
        tab_id=source.tab_id,
        marker_range=stable_marker_range,
        references=edits.references,
        notes=source.block.notes,
        deletions=edits.deletions,
        source_sha256=document_digest(document),
        created_sha256=_expected_digest(document, source.block, edits),
        moved_sha256=_expected_digest(document, source.block, replace(edits, moved=True)),
    )


def _text(value: JsonValue) -> str:
    if not isinstance(value, str) or not value:
        raise TypeError
    return value


def _pageless(tab: Mapping[str, JsonValue]) -> bool:
    match tab.get("documentStyle"):
        case {"documentFormat": {"documentMode": mode}}:
            return mode != "PAGES"
        case _:
            return False


def _note_block(elements: Sequence[_Json]) -> _SourceBlock | None:
    last = len(elements) - 1
    while last > 0 and _blank(elements[last]):
        last -= 1
    notes: list[_SourceNote] = []
    first = last + 1
    while first > 0 and (note := _source_note(elements[first - 1])) is not None:
        if notes and note.label != notes[0].label - 1:
            return None
        notes.insert(0, note)
        first -= 1
        if note.label == 1:
            break
    if not notes or notes[0].label != 1 or len({note.raised for note in notes}) != 1:
        return None
    previous = first - 1
    while previous > 0 and _blank(elements[previous]):
        previous -= 1
    if not _opens_notes(elements[previous], raised=notes[0].raised):
        return None
    return _SourceBlock(first, last, tuple(note.note for note in notes))


def _blank(element: _Json) -> bool:
    try:
        return plain_text(element) == "\n"
    except KeyError, TypeError, ValueError:
        return False


def _opens_notes(element: _Json, *, raised: bool) -> bool:
    paragraph = obj(element.get("paragraph", {}))
    if raised:
        style = str(obj(paragraph.get("paragraphStyle", {})).get("namedStyleType"))
        return "sectionBreak" not in element and not style.startswith("HEADING_")
    return any("horizontalRule" in obj(part) for part in array(paragraph.get("elements", [])))


def _source_note(element: _Json) -> _SourceNote | None:
    try:
        text = plain_text(element).removesuffix("\n")
    except KeyError, TypeError, ValueError:
        return None
    paragraph = obj(element["paragraph"])
    layout = obj(paragraph.get("paragraphStyle", {}))
    if layout.get("namedStyleType") != "NORMAL_TEXT" or set(layout) - _NOTE_LAYOUT_KEYS:
        return None
    runs = [obj(obj(part)["textRun"]) for part in array(paragraph["elements"])]
    raised = _raised(runs[0])
    label = (_RAISED_LABEL if raised else _TYPED_LABEL).match(text)
    if (
        label is None
        or (raised and str(runs[0]["content"]).rstrip(" ") != label[1])
        or any(unicodedata.category(character) in {"Cc", "Co"} for character in text)
    ):
        return None
    note_runs = _note_runs(runs, start=label.end(), end=len(text))
    if note_runs is None:
        return None
    direction = layout.get("direction")
    return _SourceNote(
        int(label[1]),
        raised,
        FootnoteNote(
            direction="RIGHT_TO_LEFT" if direction == "RIGHT_TO_LEFT" else "LEFT_TO_RIGHT",
            runs=note_runs,
        ),
    )


def _note_runs(runs: Sequence[_Json], *, start: int, end: int) -> tuple[FootnoteRun, ...] | None:
    result: list[FootnoteRun] = []
    cursor = 0
    for run in runs:
        text = str(run["content"])
        kept = text[max(0, start - cursor) : max(0, end - cursor)]
        cursor += len(text)
        if not kept:
            continue
        style = obj(run.get("textStyle", {}))
        restyled = "link" in style and not set(style) >= _DOCS_LINK_DEFAULTS
        if set(style) - _TEXT_STYLE_KEYS or restyled:
            return None
        result.append(FootnoteRun(text=kept, style={"fontSize": _NATIVE_SIZE, **style}))
    return tuple(result)


def _raised(run: Mapping[str, JsonValue]) -> bool:
    return obj(run.get("textStyle", {})).get("baselineOffset") == "SUPERSCRIPT"


def _references(elements: Sequence[_Json], *, count: int) -> tuple[int, ...] | None:
    found: list[tuple[int, int]] = []
    for paragraph in _paragraphs(list(elements)):
        parts = [obj(part) for part in array(paragraph["elements"])]
        for ordinal, part in enumerate(parts):
            run = obj(part.get("textRun", {}))
            text = str(run.get("content", "")).removesuffix("\n")
            if (
                not _raised(run)
                or not _NUMBER.fullmatch(text)
                or (int(text) > count and _EXPONENT_BASE.search(_text_before(parts, ordinal)))
            ):
                continue
            if not _is_reference(parts, ordinal):
                return None
            found.append((int(text), integer(part["startIndex"])))
    if [label for label, _ in found] != list(range(1, count + 1)):
        return None
    return tuple(start for _, start in found)


def _is_reference(parts: Sequence[_Json], ordinal: int) -> bool:
    part = parts[ordinal]
    run = obj(part["textRun"])
    if (
        ordinal == 0
        or set(part) != {"startIndex", "endIndex", "textRun"}
        or set(run) != {"content", "textStyle"}
        or set(obj(run["textStyle"])) - (_TEXT_STYLE_KEYS - {"link"}) != {"baselineOffset"}
        or any(_raised(obj(near.get("textRun", {}))) for near in _neighbours(parts, ordinal))
    ):
        return False
    before = _text_before(parts, ordinal)
    base = before[-1]
    return not base.isspace() and utf16_length(base) == 1 and not _EXPONENT_BASE.search(before)


def _text_before(parts: Sequence[_Json], ordinal: int) -> str:
    return "".join(
        str(obj(item["textRun"])["content"]) if "textRun" in item else "\n"
        for item in parts[:ordinal]
    )


def _neighbours(parts: Sequence[_Json], ordinal: int) -> Iterator[_Json]:
    yield parts[ordinal - 1]
    if (
        ordinal + 1 < len(parts)
        and obj(parts[ordinal + 1].get("textRun", {})).get("content") != "\n"
    ):
        yield parts[ordinal + 1]


def _paragraphs(value: JsonValue) -> Iterator[_Json]:
    match value:
        case {"paragraph": dict() as paragraph}:
            yield paragraph
        case dict():
            for child in value.values():
                yield from _paragraphs(child)
        case list():
            for child in value:
                yield from _paragraphs(child)
        case _:
            return


def _deletions(elements: Sequence[_Json], block: _SourceBlock) -> tuple[tuple[int, int], ...]:
    start = integer(elements[block.first]["startIndex"])
    last = elements[block.last]
    end = integer(last["endIndex"])
    if block.last + 1 < len(elements):
        return ((start, end),)
    last_start = integer(last["startIndex"])
    without_final_break = (last_start, end - 1)
    earlier_notes = ((start, last_start),) if start < last_start else ()
    return (*earlier_notes, without_final_break)


def _named_spans(tab: Mapping[str, JsonValue]) -> Iterator[list[JsonValue]]:
    for group in obj(tab.get("namedRanges", {})).values():
        for named in array(obj(group)["namedRanges"]):
            yield array(obj(named)["ranges"])


def _splits_named_range(tab: Mapping[str, JsonValue], edits: _Edits) -> bool:
    boundaries = [
        integer(obj(span)[key])
        for spans in _named_spans(tab)
        for span in spans
        if not obj(span).get("segmentId")
        for key in ("startIndex", "endIndex")
    ]
    touched = (
        *((start, start + _width(ordinal)) for ordinal, start in enumerate(edits.references)),
        *((start, end - 1) for start, end in edits.deletions),
    )
    return any(start <= boundary <= end for boundary in boundaries for start, end in touched)


def _expected_digest(document: _Json, block: _SourceBlock, edits: _Edits) -> str:
    projected = deepcopy(document)
    ((_, tab),) = tuple(bodies(projected))
    elements = content(tab)
    _project_references(elements, edits)
    if edits.moved:
        kept = [] if block.last + 1 < len(elements) else [_emptied(obj(elements[block.last]))]
        elements[block.first : block.last + 1] = kept
    _project_named_ranges(tab, edits)
    notes = [
        _expected_note(document, tab, note) if edits.moved else _canonical_note(None, [])
        for note in block.notes
    ]
    return _digest(projected, tab, notes)


def _project_references(elements: list[JsonValue], edits: _Edits) -> None:
    labels = {start: str(ordinal + 1) for ordinal, start in enumerate(edits.references)}
    for paragraph in _paragraphs(elements):
        paragraph["elements"] = [
            piece
            for part in array(paragraph["elements"])
            for piece in _projected_parts(obj(part), labels, moved=edits.moved)
        ]


def _project_named_ranges(tab: _Json, edits: _Edits) -> None:
    for spans in _named_spans(tab):
        for span in map(obj, spans):
            if not span.get("segmentId"):
                span.update(
                    {key: edits.shifted(integer(span[key])) for key in ("startIndex", "endIndex")}
                )


def _expected_note(document: _Json, tab: _Json, note: FootnoteNote) -> JsonValue:
    return _canonical_note(
        note.direction,
        [(run.text, effective_text_style(document, tab, {}, dict(run.style))) for run in note.runs],
    )


def _projected_parts(part: _Json, labels: Mapping[int, str], *, moved: bool) -> list[JsonValue]:
    label = labels.get(integer(part["startIndex"]))
    if label is None:
        return [part]
    run = obj(part["textRun"])
    style = run["textStyle"]
    pieces: list[JsonValue] = [{"footnoteReference": {"footnoteNumber": label, "textStyle": style}}]
    if not moved:
        pieces.insert(0, {"textRun": {"content": label, "textStyle": style}})
    if str(run["content"]).endswith("\n"):
        pieces.append({"textRun": {"content": "\n", "textStyle": style}})
    return pieces


def _emptied(element: _Json) -> _Json:
    paragraph = obj(element["paragraph"])
    line_break: _Json = {
        "textRun": {**obj(obj(array(paragraph["elements"])[-1])["textRun"]), "content": "\n"}
    }
    return {"paragraph": {**paragraph, "elements": [line_break]}}


def _canonical_note(direction: JsonValue, runs: Sequence[tuple[str, _Json]]) -> JsonValue:
    merged: list[tuple[str, JsonValue]] = []
    for text, style in runs:
        stable = canonical_style(style)
        if merged and merged[-1][1] == stable:
            merged[-1] = (merged[-1][0] + text, stable)
        else:
            merged.append((text, stable))
    return {
        "direction": direction,
        "runs": [{"text": text, "style": style} for text, style in merged],
    }


def _digest(document: _Json, tab: _Json, notes: list[JsonValue]) -> str:
    _drop_indices_implied_by_content(tab["body"])
    if tab.get("namedRanges") == {}:
        tab.pop("namedRanges")
    tab["footnotes"] = notes
    return document_digest(document)


def _drop_indices_implied_by_content(value: JsonValue) -> None:
    match value:
        case dict():
            value.pop("startIndex", None)
            value.pop("endIndex", None)
            for child in value.values():
                _drop_indices_implied_by_content(child)
        case list():
            for child in value:
                _drop_indices_implied_by_content(child)
        case _:
            return


def created_footnote_ids(
    document: _Json, plan: FootnotePlan, *, marker: str
) -> tuple[str, ...] | None:
    edits = _Edits(plan.references, plan.deletions, moved=False)
    return _verified_ids(document, edits, markers=(marker,), expected_sha256=plan.created_sha256)


def verify_moved_footnotes(
    document: _Json, plan: FootnotePlan, *, markers: tuple[str, str]
) -> bool:
    edits = _Edits(plan.references, plan.deletions, moved=True)
    ids = _verified_ids(document, edits, markers=markers, expected_sha256=plan.moved_sha256)
    return ids is not None


def _verified_ids(
    document: _Json, edits: _Edits, *, markers: tuple[str, ...], expected_sha256: str
) -> tuple[str, ...] | None:
    projected = deepcopy(document)
    try:
        ((_, tab),) = tuple(bodies(projected))
        segments = _detached_segments(tab, markers)
        if (ids := _take_reference_ids(tab, edits)) is None:
            return None
        notes = _observed_notes(projected, tab, segments, ids)
        return ids if _digest(projected, tab, notes) == expected_sha256 else None
    except KeyError, TypeError, ValueError, IndexError:
        return None


def _detached_segments(tab: _Json, markers: tuple[str, ...]) -> _Json:
    for marker in markers:
        obj(tab["namedRanges"]).pop(marker)
    segments = obj(tab.pop("footnotes"))
    for spans in _named_spans(tab):
        spans[:] = [span for span in spans if obj(span).get("segmentId") not in segments]
    return segments


def _observed_notes(
    document: _Json, tab: _Json, segments: _Json, ids: tuple[str, ...]
) -> list[JsonValue]:
    if sorted(ids) != sorted(segments):
        return []
    return [_observed_note(document, tab, obj(segments[identifier])) for identifier in ids]


def _take_reference_ids(tab: _Json, edits: _Edits) -> tuple[str, ...] | None:
    parts = [
        obj(part)
        for paragraph in _paragraphs(tab["body"])
        for part in array(paragraph["elements"])
        if "footnoteReference" in obj(part)
    ]
    positions = [(integer(part["startIndex"]), integer(part["endIndex"])) for part in parts]
    planned = [edits.position(ordinal) for ordinal in range(len(edits.references))]
    if positions != [(start, start + 1) for start in planned]:
        return None
    return tuple(str(obj(part["footnoteReference"]).pop("footnoteId")) for part in parts)


def _observed_note(document: _Json, tab: _Json, segment: _Json) -> JsonValue:
    (element,) = array(segment["content"])
    paragraph = obj(obj(element)["paragraph"])
    layout = obj(paragraph["paragraphStyle"])
    parts = [obj(part) for part in array(paragraph["elements"])]
    if set(paragraph) != {"elements", "paragraphStyle"} or not all(map(_plain_run, parts)):
        return None
    runs = [
        (
            str(obj(part["textRun"])["content"]),
            effective_text_style(
                document, tab, layout, obj(obj(part["textRun"]).get("textStyle", {}))
            ),
        )
        for part in parts
    ]
    text = "".join(run for run, _ in runs)
    if not text.endswith(_NATIVE_TAIL):
        return None
    kept = _without_tail(runs, length=len(text) - len(_NATIVE_TAIL))
    return _canonical_note(layout.get("direction", "LEFT_TO_RIGHT") if kept else None, kept)


def _plain_run(part: _Json) -> bool:
    return set(part) <= {"startIndex", "endIndex", "textRun"} and set(obj(part["textRun"])) <= {
        "content",
        "textStyle",
    }


def _without_tail(runs: Sequence[tuple[str, _Json]], *, length: int) -> list[tuple[str, _Json]]:
    kept: list[tuple[str, _Json]] = []
    for text, style in runs:
        if visible := text[:length]:
            kept.append((visible, style))
        length -= len(visible)
    return kept


def create_footnote_requests(plan: FootnotePlan) -> list[_Json]:
    return [
        {
            "createFootnote": {
                "location": {"tabId": plan.tab_id, "index": start + _width(ordinal)},
            }
        }
        for ordinal, start in reversed(tuple(enumerate(plan.references)))
    ]


def move_footnote_requests(plan: FootnotePlan, ids: tuple[str, ...]) -> list[_Json]:
    requests: list[_Json] = []
    for identifier, note in zip(ids, plan.notes, strict=True):
        requests.extend(_note_requests(plan.tab_id, identifier, note))
    added = len(plan.references)
    deletions = [
        *((start + added, end + added) for start, end in reversed(plan.deletions)),
        *(
            (start + ordinal, start + ordinal + _width(ordinal))
            for ordinal, start in reversed(tuple(enumerate(plan.references)))
        ),
    ]
    requests.extend(_deletion(plan.tab_id, start, end) for start, end in deletions)
    return requests


def _note_requests(tab_id: DocsTabId, identifier: str, note: FootnoteNote) -> list[_Json]:
    segment: _Json = {"tabId": tab_id, "segmentId": identifier}
    text = "".join(run.text for run in note.runs)
    requests: list[_Json] = [
        {"insertText": {"location": {**segment, "index": 0}, "text": text}},
        {
            "updateParagraphStyle": {
                "range": {**segment, "startIndex": 0, "endIndex": utf16_length(text)},
                "paragraphStyle": {"direction": note.direction},
                "fields": "direction",
            }
        },
    ]
    cursor = 0
    for run in note.runs:
        end = cursor + utf16_length(run.text)
        requests.append(
            {
                "updateTextStyle": {
                    "range": {**segment, "startIndex": cursor, "endIndex": end},
                    "textStyle": dict(run.style),
                    "fields": ",".join(sorted(run.style)),
                }
            }
        )
        cursor = end
    return requests


def remove_footnote_requests(plan: FootnotePlan, *, marker: str) -> list[_Json]:
    edits = _Edits(plan.references, plan.deletions, moved=False)
    positions = [edits.position(ordinal) for ordinal in range(len(plan.references))]
    return [
        {"deleteNamedRange": {"name": marker, "tabsCriteria": {"tabIds": [plan.tab_id]}}},
        *(_deletion(plan.tab_id, start, start + 1) for start in reversed(positions)),
    ]


def _deletion(tab_id: DocsTabId, start: int, end: int) -> _Json:
    return {"deleteContentRange": {"range": _range(tab_id, start, end)}}


def _range(tab_id: DocsTabId, start: int, end: int) -> _Json:
    return {"tabId": tab_id, "startIndex": start, "endIndex": end}
