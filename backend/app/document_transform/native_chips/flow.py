from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum, auto
from http import HTTPStatus
from itertools import pairwise
from typing import Annotated, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, JsonValue, RootModel

from app.document_transform.errors import (
    DocumentGatewayError,
    InPlaceNeedsReviewError,
    InPlacePostMutationVerificationError,
    OutputVerificationError,
    PostprocessingSkippedError,
    SourceChangedError,
)
from app.document_transform.ir import parse_google_document, utf16_length
from app.document_transform.native_chips.detection import (
    SHARED_DATE_RANGE,
    BlockedNativeSpan,
    DetectedNativeSpan,
    LocatedNativePlaceSpan,
    NativeChipContext,
    NativeDateProperties,
    NativeDateValue,
    borrows_year,
    dates_are_joined,
    detect_address_spans,
    detect_date_spans,
    native_chip_context,
    starts_partial_range,
)
from app.document_transform.native_chips.nodes import native_chip_node
from app.document_transform.native_chips.protection import (
    ProtectedNativeChipRange,
    mask_native_code_text,
    native_code_chip_ranges,
    protect_native_chip_candidates,
    protect_native_code_candidates,
    protected_native_chip_ranges,
)
from app.document_transform.native_quote_spans import NativeInlineRange
from app.document_transform.readability_json import (
    array,
    bodies,
    document_digest,
    effective_text_style,
    integer,
    obj,
)
from app.identifiers import DocsNamedRangeId, DocsRevisionId, DocsTabId, FileId


type _PlannerVersion = Literal[1, 2, 3, 4, 5, 6]
_INLINE_CODE_PLANNER_VERSION: Literal[3] = 3
_SHORT_NAME_PLANNER_VERSION: Literal[4] = 4
_CHIP_YEAR_PLANNER_VERSION: Literal[5] = 5
_WHOLE_RANGE_PLANNER_VERSION: Literal[6] = 6
_CURRENT_CHIP_PLANNER_VERSION = _WHOLE_RANGE_PLANNER_VERSION
_MAX_CHIPS = 100
_MAX_MARKER_NAME = 128
_CHIP_STYLE_FIELDS = frozenset(
    {
        "bold",
        "italic",
        "underline",
        "strikethrough",
        "smallCaps",
        "backgroundColor",
        "foregroundColor",
        "fontSize",
        "weightedFontFamily",
        "baselineOffset",
    }
)


class NativeChipSpan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    tab_id: DocsTabId
    start: int
    end: int
    original_text: str
    text_style: dict[str, JsonValue]
    date_value: NativeDateValue


class _NativeDateRequest(RootModel[NativeDateProperties]):
    root: NativeDateProperties


class NativeChipSkip(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    tab_id: DocsTabId
    start: int
    end: int
    kind: Literal["date", "place"]
    reason: str


class NativeChipPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    planner_version: _PlannerVersion = 1
    document_id: FileId
    source_revision_id: DocsRevisionId
    source_sha256: str
    before: dict[str, JsonValue]
    marker_name: str
    marker_range: dict[str, JsonValue]
    spans: tuple[NativeChipSpan, ...]
    skipped: tuple[NativeChipSkip, ...]
    requests: list[dict[str, JsonValue]]


class PendingNativeChipCheckpoint(NativeChipPlan):
    complete: Literal[False] = False
    revision_id: None = None


class CompletedNativeChipCheckpoint(NativeChipPlan):
    complete: Literal[True] = True
    revision_id: DocsRevisionId
    declined_reason: Literal["provider_rejected"] | None = None


NativeChipCheckpoint = Annotated[
    PendingNativeChipCheckpoint | CompletedNativeChipCheckpoint, Field(discriminator="complete")
]


@dataclass(frozen=True, slots=True)
class _ChipParagraph:
    tab_id: DocsTabId
    node: dict[str, JsonValue]
    text: str
    detection_text: str
    code_ranges: tuple[NativeInlineRange, ...]


def _paragraphs(value: JsonValue) -> Iterator[dict[str, JsonValue]]:
    match value:
        case dict():
            if "paragraph" in value:
                yield value
            else:
                for child in value.values():
                    yield from _paragraphs(child)
        case list():
            for child in value:
                yield from _paragraphs(child)
        case _:
            return


def plan_native_chips(
    document: dict[str, JsonValue],
    *,
    operation_id: uuid.UUID,
    planner_version: _PlannerVersion = _CURRENT_CHIP_PLANNER_VERSION,
) -> NativeChipCheckpoint | None:
    protected = protected_native_chip_ranges(
        parse_google_document(document, title=native_chip_node(document).title)
    )
    tabs = dict(bodies(document))
    paragraphs = tuple(_chip_paragraphs(document, planner_version=planner_version))
    context_text = "\n".join(
        (
            *(item.detection_text for item in paragraphs),
            *(_date_chip_days(paragraphs) if planner_version >= _CHIP_YEAR_PLANNER_VERSION else ()),
        )
    )
    context = native_chip_context(
        str(native_chip_node(document).title),
        context_text,
        full_names_only=planner_version != _SHORT_NAME_PLANNER_VERSION,
        allow_split_ranges=planner_version
        not in {_SHORT_NAME_PLANNER_VERSION, _WHOLE_RANGE_PLANNER_VERSION},
    )
    conversions = tuple(
        _within_chip_limit(
            unit
            for item in paragraphs
            for unit in _conversion_units(
                item,
                tuple(
                    _candidate_conversion(item.tab_id, tabs[item.tab_id], item.node, candidate)
                    for candidate in _paragraph_candidates(
                        item, context=context, protected=protected, planner_version=planner_version
                    )
                ),
                planner_version=planner_version,
            )
        )
    )
    spans = [value for value in conversions if isinstance(value, NativeChipSpan)]
    skipped = [value for value in conversions if isinstance(value, NativeChipSkip)]
    if not spans and not skipped:
        return None
    first_tab = next(iter(tabs))
    terminal = array(obj(tabs[first_tab]["body"])["content"])[-1]
    terminal_end = integer(obj(terminal)["endIndex"])
    ordered = tuple(sorted(spans, key=lambda span: (span.tab_id, -span.start)))
    return PendingNativeChipCheckpoint(
        planner_version=planner_version,
        document_id=FileId(str(document["documentId"])),
        source_revision_id=DocsRevisionId(str(document["revisionId"])),
        source_sha256=document_digest(document),
        before=deepcopy(document),
        marker_name=f"sarj_native_chips_{operation_id.hex}",
        marker_range={"tabId": first_tab, "startIndex": terminal_end - 1, "endIndex": terminal_end},
        spans=ordered,
        skipped=tuple(skipped),
        requests=chip_requests(ordered),
    )


def _within_chip_limit(
    units: Iterable[tuple[NativeChipSpan | NativeChipSkip, ...]],
) -> Iterator[NativeChipSpan | NativeChipSkip]:
    converted = 0
    for unit in units:
        spans = sum(isinstance(value, NativeChipSpan) for value in unit)
        if converted + spans > _MAX_CHIPS:
            yield from _skips(unit, "conversion_limit")
        else:
            converted += spans
            yield from unit


def _conversion_units(
    paragraph: _ChipParagraph,
    conversions: tuple[NativeChipSpan | NativeChipSkip, ...],
    *,
    planner_version: _PlannerVersion,
) -> Iterator[tuple[NativeChipSpan | NativeChipSkip, ...]]:
    if planner_version < _WHOLE_RANGE_PLANNER_VERSION:
        yield from ((conversion,) for conversion in conversions)
        return
    ordered = sorted(conversions, key=lambda value: value.start)
    first = 0
    for index, conversion in enumerate(ordered):
        following = ordered[index + 1] if index + 1 < len(ordered) else None
        if following is not None and _joined(paragraph, conversion, following):
            continue
        unit = tuple(ordered[first : index + 1])
        first = index + 1
        splits = _splits_range(unit) or starts_partial_range(
            _source_text(paragraph, conversion.start, conversion.end),
            _source_text(paragraph, conversion.end, integer(paragraph.node["endIndex"])),
        )
        yield _skips(unit, SHARED_DATE_RANGE) if splits else unit


def _joined(
    paragraph: _ChipParagraph,
    first: NativeChipSpan | NativeChipSkip,
    second: NativeChipSpan | NativeChipSkip,
) -> bool:
    return (
        _is_date(first)
        and _is_date(second)
        and first.end <= second.start
        and dates_are_joined(
            _source_text(paragraph, first.start, first.end),
            _source_text(paragraph, first.end, second.start),
        )
    )


def _source_text(paragraph: _ChipParagraph, start: int, end: int) -> str:
    origin = integer(paragraph.node["startIndex"])
    return paragraph.text.encode("utf-16-le")[(start - origin) * 2 : (end - origin) * 2].decode(
        "utf-16-le"
    )


def _is_date(conversion: NativeChipSpan | NativeChipSkip) -> bool:
    return isinstance(conversion, NativeChipSpan) or conversion.kind == "date"


def _splits_range(unit: tuple[NativeChipSpan | NativeChipSkip, ...]) -> bool:
    spans = [value for value in unit if isinstance(value, NativeChipSpan)]
    return len(spans) != len(unit) or any(
        first.date_value.timestamp > second.date_value.timestamp
        and (borrows_year(first.original_text) or borrows_year(second.original_text))
        for first, second in pairwise(spans)
    )


def _skips(
    unit: tuple[NativeChipSpan | NativeChipSkip, ...], reason: str
) -> tuple[NativeChipSkip, ...]:
    return tuple(
        NativeChipSkip(
            tab_id=value.tab_id, start=value.start, end=value.end, kind="date", reason=reason
        )
        if isinstance(value, NativeChipSpan)
        else value
        for value in unit
    )


def _date_chip_days(paragraphs: Iterable[_ChipParagraph]) -> Iterator[str]:
    for item in paragraphs:
        for part in array(obj(item.node["paragraph"])["elements"]):
            if (chip := obj(part).get("dateElement")) is not None:
                timestamp = native_chip_node(obj(chip)).date_properties.get("timestamp")
                if isinstance(timestamp, str):
                    yield timestamp.partition("T")[0]


def _chip_paragraphs(
    document: Mapping[str, JsonValue], *, planner_version: _PlannerVersion
) -> Iterator[_ChipParagraph]:
    for tab_id, tab in bodies(document):
        for node in _paragraphs(native_chip_node(tab).body):
            text = _paragraph_text(node)
            ranges = (
                native_code_chip_ranges(dict(document), tab_id=tab_id, node=node, text=text)
                if planner_version >= _INLINE_CODE_PLANNER_VERSION
                else ()
            )
            yield _ChipParagraph(tab_id, node, text, mask_native_code_text(text, ranges), ranges)


def _paragraph_candidates(
    paragraph: _ChipParagraph,
    *,
    context: NativeChipContext,
    protected: tuple[ProtectedNativeChipRange, ...],
    planner_version: _PlannerVersion,
) -> tuple[DetectedNativeSpan, ...]:
    date_context = _paragraph_date_context(context, paragraph.node)
    original = (
        *detect_address_spans(paragraph.text, context=context),
        *detect_date_spans(paragraph.text, context=date_context),
    )
    prose = (
        original
        if paragraph.detection_text == paragraph.text
        else (
            *detect_address_spans(paragraph.detection_text, context=context),
            *detect_date_spans(paragraph.detection_text, context=date_context),
        )
    )
    return protect_native_chip_candidates(
        protect_native_code_candidates(original, prose, paragraph.code_ranges),
        text=paragraph.text,
        tab_id=paragraph.tab_id,
        paragraph_start=integer(paragraph.node["startIndex"]),
        protected=protected,
        enabled=planner_version != 1,
    )


def _paragraph_date_context(
    context: NativeChipContext, paragraph: dict[str, JsonValue]
) -> NativeChipContext:
    if any("dateElement" in obj(part) for part in array(obj(paragraph["paragraph"])["elements"])):
        return replace(context, anchored_date=None)
    return context


def _candidate_conversion(
    tab_id: DocsTabId,
    tab: dict[str, JsonValue],
    paragraph: dict[str, JsonValue],
    candidate: DetectedNativeSpan,
) -> NativeChipSpan | NativeChipSkip:
    first = integer(paragraph["startIndex"]) + candidate.start
    end = integer(paragraph["startIndex"]) + candidate.end
    if isinstance(candidate, BlockedNativeSpan | LocatedNativePlaceSpan):
        return NativeChipSkip(
            tab_id=tab_id,
            start=first,
            end=end,
            kind=candidate.kind,
            reason=candidate.skip_reason
            if isinstance(candidate, BlockedNativeSpan)
            else "native_place_insertion_unsupported_by_verified_api",
        )
    reason: str | None = None
    run = _containing_text_run(paragraph, first, end)
    if reason is None and (run is None or _annotation_inside(tab, first, end)):
        reason = "style_or_annotation_overlap"
    style = obj(native_chip_node(obj(run["textRun"])).text_style) if run is not None else {}
    if reason is None and set(style) - _CHIP_STYLE_FIELDS:
        reason = "unsupported_or_linked_text_style"
    if reason is not None:
        return NativeChipSkip(
            tab_id=tab_id,
            start=first,
            end=end,
            kind=candidate.kind,
            reason=reason,
        )
    return NativeChipSpan(
        tab_id=tab_id,
        start=first,
        end=end,
        original_text=candidate.text,
        text_style=style,
        date_value=candidate.date_value,
    )


def _containing_text_run(
    paragraph: dict[str, JsonValue], start: int, end: int
) -> dict[str, JsonValue] | None:
    if set(paragraph) - {"startIndex", "endIndex", "paragraph"}:
        return None
    for value in array(obj(paragraph["paragraph"])["elements"]):
        part = obj(value)
        if (
            set(part) <= {"startIndex", "endIndex", "textRun"}
            and "textRun" in part
            and integer(part["startIndex"]) <= start < end <= integer(part["endIndex"])
        ):
            run = obj(part["textRun"])
            if set(run) <= {"content", "textStyle"}:
                return part
    return None


def _annotation_inside(tab: dict[str, JsonValue], start: int, end: int) -> bool:
    for group in obj(native_chip_node(tab).named_ranges).values():
        for definition in array(native_chip_node(obj(group)).named_ranges):
            for value in native_chip_node(obj(definition)).ranges:
                span = obj(value)
                if not native_chip_node(span).segment_id and any(
                    type(boundary) is int and start < boundary < end
                    for boundary in (
                        native_chip_node(span).start_index,
                        native_chip_node(span).end_index,
                    )
                ):
                    return True
    return False


def chip_requests(spans: tuple[NativeChipSpan, ...]) -> list[dict[str, JsonValue]]:
    requests: list[dict[str, JsonValue]] = []
    for span in spans:
        properties: dict[str, JsonValue] = _NativeDateRequest(
            span.date_value.properties()
        ).model_dump(mode="json")
        requests.extend(
            [
                {
                    "deleteContentRange": {
                        "range": {
                            "tabId": span.tab_id,
                            "startIndex": span.start,
                            "endIndex": span.end,
                        }
                    }
                },
                {
                    "insertDate": {
                        "location": {"tabId": span.tab_id, "index": span.start},
                        "dateElementProperties": properties,
                    }
                },
            ]
        )
        if span.text_style:
            requests.append(
                {
                    "updateTextStyle": {
                        "range": {
                            "tabId": span.tab_id,
                            "startIndex": span.start,
                            "endIndex": span.start + 1,
                        },
                        "textStyle": span.text_style,
                        "fields": ",".join(sorted(span.text_style)),
                    }
                }
            )
    return requests


def _restore_indices(value: JsonValue, *, boundary: int, delta: int) -> None:
    match value:
        case dict():
            for key, child in value.items():
                if key in {"startIndex", "endIndex"} and type(child) is int and child >= boundary:
                    value[key] = child + delta
                elif isinstance(child, (dict, list)):
                    _restore_indices(child, boundary=boundary, delta=delta)
        case list():
            for child in value:
                _restore_indices(child, boundary=boundary, delta=delta)
        case _:
            return


def verify_native_chips(document: dict[str, JsonValue], checkpoint: NativeChipCheckpoint) -> None:
    _validate_chip_checkpoint(checkpoint)
    _verify_chip_projection(document, checkpoint, mode=_ProjectionMode.VERIFY)


class _ProjectionMode(Enum):
    VERIFY = auto()
    RESTORE = auto()


def _verify_chip_projection(
    document: dict[str, JsonValue], checkpoint: NativeChipCheckpoint, *, mode: _ProjectionMode
) -> None:
    if native_chip_node(document).document_id != checkpoint.document_id:
        raise InPlaceNeedsReviewError
    if document_digest(checkpoint.before) != checkpoint.source_sha256:
        raise InPlaceNeedsReviewError
    if checkpoint.spans and not has_chip_marker(document, checkpoint):
        raise InPlaceNeedsReviewError
    projected = deepcopy(document)
    tabs = dict(bodies(projected))
    if checkpoint.requests != chip_requests(checkpoint.spans):
        raise InPlaceNeedsReviewError
    ids: set[str] = _date_ids(checkpoint.before) if mode is _ProjectionMode.RESTORE else set()
    for tab_id, tab in tabs.items():
        _project_chip_tab(tab_id, tab, checkpoint, document, ids, mode=mode)
    converted_paragraphs = frozenset(
        (tab_id, integer(node["startIndex"]))
        for tab_id, tab in bodies(checkpoint.before)
        for node in _paragraphs(native_chip_node(tab).body)
        if any(
            span.tab_id == tab_id
            and integer(node["startIndex"]) <= span.start < integer(node["endIndex"])
            for span in checkpoint.spans
        )
    )
    if document_digest(
        _coalesce_text_runs(projected, converted_paragraphs=converted_paragraphs)
    ) != document_digest(
        _coalesce_text_runs(checkpoint.before, converted_paragraphs=converted_paragraphs)
    ):
        raise InPlaceNeedsReviewError


def _project_chip_tab(
    tab_id: DocsTabId,
    tab: dict[str, JsonValue],
    checkpoint: NativeChipCheckpoint,
    document: dict[str, JsonValue],
    existing_ids: set[str],
    *,
    mode: _ProjectionMode,
) -> None:
    for span, start in _chip_locations(checkpoint, tab_id):
        identifier = _restore_chip(
            tab, span, start=start, before=checkpoint.before, document=document, mode=mode
        )
        if identifier in existing_ids:
            raise InPlaceNeedsReviewError
        existing_ids.add(identifier)
    if tab_id == checkpoint.marker_range["tabId"]:
        obj(native_chip_node(tab).named_ranges).pop(checkpoint.marker_name, None)


def _chip_locations(
    checkpoint: NativeChipCheckpoint, tab_id: DocsTabId
) -> Iterator[tuple[NativeChipSpan, int]]:
    targets = [span for span in checkpoint.spans if span.tab_id == tab_id]
    for span in targets:
        yield (
            span,
            span.start
            - sum(other.end - other.start - 1 for other in targets if other.start < span.start),
        )


def _date_ids(document: Mapping[str, JsonValue]) -> set[str]:
    return {
        str(chip["dateId"])
        for _, tab in bodies(document)
        for node in _paragraphs(tab)
        for value in array(obj(node["paragraph"])["elements"])
        if isinstance(chip := obj(value).get("dateElement"), dict) and "dateId" in chip
    }


def _restore_chip(
    tab: dict[str, JsonValue],
    span: NativeChipSpan,
    *,
    start: int,
    before: dict[str, JsonValue],
    document: dict[str, JsonValue],
    mode: _ProjectionMode,
) -> str:
    matches = [
        (node, part)
        for node in _paragraphs(native_chip_node(tab).body)
        for value in array(obj(node["paragraph"])["elements"])
        if native_chip_node(part := obj(value)).start_index == start and "dateElement" in part
    ]
    if len(matches) != 1:
        raise InPlaceNeedsReviewError
    node, part = matches[0]
    identifier = _verify_chip_properties(part, span, start=start, mode=mode)
    if _chip_style(
        document, span.tab_id, node, obj(native_chip_node(obj(part["dateElement"])).text_style)
    ) != _source_style(before, span):
        raise InPlaceNeedsReviewError
    delta = span.end - span.start - 1
    _restore_indices(native_chip_node(tab).body, boundary=start + 1, delta=delta)
    _restore_annotations(tab, boundary=start + 1, delta=delta)
    part.pop("dateElement")
    part["textRun"] = {"content": span.original_text, "textStyle": span.text_style}
    return identifier


def _verify_chip_properties(
    part: dict[str, JsonValue], span: NativeChipSpan, *, start: int, mode: _ProjectionMode
) -> str:
    chip = obj(part["dateElement"])
    properties = obj(native_chip_node(chip).date_properties)
    expected = span.date_value.properties()
    actual = {key: value for key, value in properties.items() if key != "displayText"}
    if mode is _ProjectionMode.RESTORE:
        timestamp = actual.get("timestamp")
        if not isinstance(timestamp, str) or not timestamp.endswith("Z"):
            raise InPlaceNeedsReviewError
        datetime.fromisoformat(timestamp)
        actual["timestamp"] = expected["timestamp"]
    if (
        native_chip_node(part).end_index != start + 1
        or set(part) - {"startIndex", "endIndex", "dateElement"}
        or set(chip) - {"dateId", "textStyle", "dateElementProperties"}
        or actual != expected
        or not _verified_date_display(properties.get("displayText"), span, mode=mode)
    ):
        raise InPlaceNeedsReviewError
    identifier = native_chip_node(chip).date_id
    if not isinstance(identifier, str) or not identifier:
        raise InPlaceNeedsReviewError
    return identifier


def _verified_date_display(
    display: JsonValue, span: NativeChipSpan, *, mode: _ProjectionMode
) -> bool:
    if not isinstance(display, str) or not display.strip():
        return False
    iso_day = span.date_value.properties()["timestamp"].partition("T")[0]
    return mode is _ProjectionMode.RESTORE or span.date_value.has_time or display == iso_day


def _chip_style(
    document: dict[str, JsonValue],
    tab_id: DocsTabId,
    node: dict[str, JsonValue],
    style: dict[str, JsonValue],
) -> dict[str, JsonValue]:
    tab = dict(bodies(document))[tab_id]
    return effective_text_style(
        document, tab, obj(native_chip_node(obj(node["paragraph"])).paragraph_style), style
    )


def _source_style(document: dict[str, JsonValue], span: NativeChipSpan) -> dict[str, JsonValue]:
    tab = dict(bodies(document))[span.tab_id]
    node = next(
        p
        for p in _paragraphs(native_chip_node(tab).body)
        if integer(p["startIndex"]) <= span.start < integer(p["endIndex"])
    )
    return _chip_style(document, span.tab_id, node, span.text_style)


def _restore_annotations(tab: dict[str, JsonValue], *, boundary: int, delta: int) -> None:
    for group in obj(native_chip_node(tab).named_ranges).values():
        for definition in array(native_chip_node(obj(group)).named_ranges):
            for value in native_chip_node(obj(definition)).ranges:
                if not native_chip_node(obj(value)).segment_id:
                    _restore_indices(value, boundary=boundary, delta=delta)


def has_chip_marker(document: dict[str, JsonValue], checkpoint: NativeChipCheckpoint) -> bool:
    return _chip_marker(document, checkpoint) is not None


def _chip_marker(
    document: Mapping[str, JsonValue], checkpoint: NativeChipCheckpoint
) -> dict[str, JsonValue] | None:
    for tab_id, tab in bodies(document):
        if tab_id != checkpoint.marker_range["tabId"]:
            continue
        named_ranges = obj(native_chip_node(tab).named_ranges)
        if checkpoint.marker_name not in named_ranges:
            return None
        marker = named_ranges[checkpoint.marker_name]
        definitions = array(native_chip_node(obj(marker)).named_ranges)
        if len(definitions) != 1:
            raise InPlaceNeedsReviewError
        definition = obj(definitions[0])
        ranges = native_chip_node(definition).ranges
        shift = sum(
            span.end - span.start - 1
            for span in checkpoint.spans
            if span.tab_id == tab_id and span.end <= integer(checkpoint.marker_range["startIndex"])
        )
        actual = dict(obj(ranges[0])) if len(ranges) == 1 else {}
        # A range in a documentTab may omit its enclosing tabId. Both forms
        # identify exactly the same tab; a different explicit tab still fails.
        if native_chip_node(actual).tab_id == tab_id:
            actual.pop("tabId")
        if actual != {
            "startIndex": integer(checkpoint.marker_range["startIndex"]) - shift,
            "endIndex": integer(checkpoint.marker_range["endIndex"]) - shift,
        }:
            raise InPlaceNeedsReviewError
        return definition
    return None


@dataclass(frozen=True, slots=True)
class NativeChipWriteReceipt:
    revision_id: DocsRevisionId
    marker_id: DocsNamedRangeId


@dataclass(frozen=True, slots=True)
class NativeChipProvider:
    read: Callable[[FileId], Awaitable[dict[str, JsonValue]]]
    write: Callable[[FileId, NativeChipCheckpoint], Awaitable[NativeChipWriteReceipt | None]]
    rollback: (
        Callable[[FileId, DocsRevisionId, list[dict[str, JsonValue]]], Awaitable[None]] | None
    ) = None

    async def apply(self, checkpoint: NativeChipCheckpoint) -> CompletedNativeChipCheckpoint:
        _validate_chip_checkpoint(checkpoint)
        document = await self.read(checkpoint.document_id)
        if isinstance(checkpoint, CompletedNativeChipCheckpoint):
            _verify_chip_completion(document, checkpoint)
            return checkpoint
        declined_reason = None
        if checkpoint.spans and has_chip_marker(document, checkpoint):
            _verify_committed_chips(document, checkpoint)
        else:
            _require_chip_preimage(document, checkpoint)
            if checkpoint.requests:
                updated = await self._write_and_verify(checkpoint)
                if updated is None:
                    declined_reason = "provider_rejected"
                else:
                    document = updated
        return CompletedNativeChipCheckpoint.model_validate(
            {
                **checkpoint.model_dump(),
                "complete": True,
                "revision_id": document["revisionId"],
                "declined_reason": declined_reason,
            }
        )

    async def _write_and_verify(
        self, checkpoint: NativeChipCheckpoint
    ) -> dict[str, JsonValue] | None:
        if legacy_protected_conversion_count(checkpoint):
            raise InPlaceNeedsReviewError
        rollback = self.rollback
        if rollback is None:
            raise PostprocessingSkippedError
        try:
            receipt = await self.write(checkpoint.document_id, checkpoint)
        except DocumentGatewayError as error:
            if error.http_status != HTTPStatus.BAD_REQUEST:
                raise
            _require_chip_preimage(await self.read(checkpoint.document_id), checkpoint)
            return None
        document = await self.read(checkpoint.document_id)
        if receipt is not None and (
            document.get("revisionId") != receipt.revision_id
            or receipt.revision_id == checkpoint.source_revision_id
        ):
            raise InPlacePostMutationVerificationError
        try:
            verify_native_chips(document, checkpoint)
            if receipt is not None:
                _verify_chip_marker_receipt(document, checkpoint, receipt)
        except (InPlaceNeedsReviewError, KeyError, IndexError, TypeError, ValueError) as error:
            if receipt is None:
                raise InPlacePostMutationVerificationError from error
            requests = _chip_rollback_requests(document, checkpoint, receipt)
            try:
                await rollback(checkpoint.document_id, receipt.revision_id, requests)
            except DocumentGatewayError as restore_error:
                raise InPlacePostMutationVerificationError from restore_error
            if document_digest(await self.read(checkpoint.document_id)) != checkpoint.source_sha256:
                raise InPlacePostMutationVerificationError from error
            raise OutputVerificationError from error
        return document


def _verify_chip_completion(
    document: dict[str, JsonValue], checkpoint: CompletedNativeChipCheckpoint
) -> None:
    if document.get("revisionId") != checkpoint.revision_id:
        raise SourceChangedError
    if checkpoint.spans and checkpoint.declined_reason is None:
        _verify_committed_chips(document, checkpoint)
    elif document_digest(document) != checkpoint.source_sha256:
        raise SourceChangedError


def _verify_committed_chips(
    document: dict[str, JsonValue], checkpoint: NativeChipCheckpoint
) -> None:
    try:
        _verify_chip_projection(document, checkpoint, mode=_ProjectionMode.VERIFY)
    except (InPlaceNeedsReviewError, KeyError, IndexError, TypeError, ValueError) as error:
        raise InPlacePostMutationVerificationError from error


def _require_chip_preimage(
    document: dict[str, JsonValue], checkpoint: NativeChipCheckpoint
) -> None:
    if (
        document.get("revisionId") != checkpoint.source_revision_id
        or document_digest(document) != checkpoint.source_sha256
    ):
        raise SourceChangedError


def _chip_rollback_requests(
    document: dict[str, JsonValue],
    checkpoint: NativeChipCheckpoint,
    receipt: NativeChipWriteReceipt,
) -> list[dict[str, JsonValue]]:
    if _chip_marker(checkpoint.before, checkpoint) is not None:
        raise InPlacePostMutationVerificationError
    try:
        _verify_chip_marker_receipt(document, checkpoint, receipt)
        _verify_chip_projection(document, checkpoint, mode=_ProjectionMode.RESTORE)
    except (InPlaceNeedsReviewError, KeyError, IndexError, TypeError, ValueError) as error:
        raise InPlacePostMutationVerificationError from error
    requests: list[dict[str, JsonValue]] = [
        {
            "deleteNamedRange": {
                "namedRangeId": receipt.marker_id,
                "tabsCriteria": {"tabIds": [checkpoint.marker_range["tabId"]]},
            }
        }
    ]
    for tab_id, _ in bodies(checkpoint.before):
        for span, start in _chip_locations(checkpoint, tab_id):
            requests.extend(
                [
                    {"deleteContentRange": {"range": _chip_range(tab_id, start, start + 1)}},
                    {
                        "insertText": {
                            "location": {"tabId": tab_id, "index": start},
                            "text": span.original_text,
                        }
                    },
                    {
                        "updateTextStyle": {
                            "range": _chip_range(tab_id, start, start + span.end - span.start),
                            "textStyle": span.text_style,
                            "fields": ",".join(sorted(_CHIP_STYLE_FIELDS | {"link"})),
                        }
                    },
                ]
            )
    return requests


def _chip_range(tab_id: DocsTabId, start: int, end: int) -> dict[str, JsonValue]:
    return {"tabId": tab_id, "startIndex": start, "endIndex": end}


def _verify_chip_marker_receipt(
    document: Mapping[str, JsonValue],
    checkpoint: NativeChipCheckpoint,
    receipt: NativeChipWriteReceipt,
) -> None:
    marker = _chip_marker(document, checkpoint)
    if (
        marker is None
        or set(marker) != {"name", "namedRangeId", "ranges"}
        or marker.get("name") != checkpoint.marker_name
        or marker.get("namedRangeId") != receipt.marker_id
    ):
        raise InPlaceNeedsReviewError


def _validate_chip_checkpoint(checkpoint: NativeChipCheckpoint) -> None:
    before = native_chip_node(checkpoint.before)
    if (
        before.document_id != checkpoint.document_id
        or before.revision_id != checkpoint.source_revision_id
        or document_digest(checkpoint.before) != checkpoint.source_sha256
        or not checkpoint.marker_name
        or len(checkpoint.marker_name) > _MAX_MARKER_NAME
    ):
        raise InPlaceNeedsReviewError
    planned = plan_native_chips(
        checkpoint.before,
        operation_id=uuid.UUID(int=0),
        planner_version=checkpoint.planner_version,
    )
    if (
        planned is None
        or planned.spans != checkpoint.spans
        or planned.skipped != checkpoint.skipped
        or planned.requests != checkpoint.requests
        or planned.marker_range != checkpoint.marker_range
    ):
        raise InPlaceNeedsReviewError
    _verify_declined_checkpoint(checkpoint)


def _verify_declined_checkpoint(checkpoint: NativeChipCheckpoint) -> None:
    if (
        isinstance(checkpoint, CompletedNativeChipCheckpoint)
        and checkpoint.declined_reason is not None
        and (not checkpoint.spans or checkpoint.revision_id != checkpoint.source_revision_id)
    ):
        raise InPlaceNeedsReviewError


def legacy_protected_conversion_count(checkpoint: NativeChipCheckpoint) -> int:
    if checkpoint.planner_version >= _INLINE_CODE_PLANNER_VERSION:
        return 0
    protected = plan_native_chips(
        checkpoint.before,
        operation_id=uuid.UUID(int=0),
        planner_version=_INLINE_CODE_PLANNER_VERSION,
    )
    protected_spans = protected.spans if protected is not None else ()
    return sum(span not in protected_spans for span in checkpoint.spans)


def _paragraph_text(element: dict[str, JsonValue]) -> str:
    result = []
    cursor = integer(element["startIndex"])
    for value in array(obj(element["paragraph"])["elements"]):
        part = obj(value)
        if (
            native_chip_node(part).start_index != cursor
            or type(native_chip_node(part).end_index) is not int
        ):
            raise InPlaceNeedsReviewError
        if "textRun" in part:
            text = obj(part["textRun"])["content"]
            if not isinstance(text, str) or utf16_length(text) != integer(
                part["endIndex"]
            ) - integer(cursor):
                raise InPlaceNeedsReviewError
            result.append(text)
        else:
            result.append("\ufffc" * (integer(part["endIndex"]) - integer(cursor)))
        cursor = integer(part["endIndex"])
    if cursor != element["endIndex"]:
        raise InPlaceNeedsReviewError
    return "".join(result)


def _coalesce_text_runs(
    document: dict[str, JsonValue],
    *,
    converted_paragraphs: frozenset[tuple[DocsTabId, int]] = frozenset(),
) -> dict[str, JsonValue]:
    result = deepcopy(document)
    for tab_id, tab in bodies(result):
        if native_chip_node(tab).named_ranges == {}:
            tab.pop("namedRanges", None)
        for node in _paragraphs(native_chip_node(tab).body):
            paragraph = obj(node["paragraph"])
            merged: list[JsonValue] = []
            for value in _comparison_elements(
                result,
                tab,
                node,
                converted=(tab_id, integer(node["startIndex"])) in converted_paragraphs,
            ):
                part = obj(value)
                previous = obj(merged[-1]) if merged else None
                if (
                    previous is not None
                    and _plain_run(previous)
                    and _plain_run(part)
                    and previous["endIndex"] == part["startIndex"]
                    and native_chip_node(obj(previous["textRun"])).text_style
                    == native_chip_node(obj(part["textRun"])).text_style
                ):
                    obj(previous["textRun"])["content"] = str(
                        obj(previous["textRun"])["content"]
                    ) + str(obj(part["textRun"])["content"])
                    previous["endIndex"] = part["endIndex"]
                else:
                    merged.append(part)
            paragraph["elements"] = merged
    return result


def _comparison_elements(
    document: dict[str, JsonValue],
    tab: dict[str, JsonValue],
    node: Mapping[str, JsonValue],
    *,
    converted: bool,
) -> list[JsonValue]:
    paragraph = obj(node["paragraph"])
    elements = array(paragraph["elements"])
    if not converted:
        return elements
    for value in elements:
        part = obj(value)
        if _plain_run(part):
            run = obj(part["textRun"])
            run["textStyle"] = effective_text_style(
                document,
                tab,
                obj(native_chip_node(paragraph).paragraph_style),
                obj(native_chip_node(run).text_style),
            )
    return elements


def _plain_run(value: Mapping[str, JsonValue]) -> bool:
    return (
        set(value) <= {"startIndex", "endIndex", "textRun"}
        and "textRun" in value
        and set(obj(value["textRun"])) <= {"content", "textStyle"}
    )
