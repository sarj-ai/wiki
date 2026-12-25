from collections import defaultdict
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Annotated, Final, Literal, NamedTuple
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from app.document_transform.code_syntax import is_code_font_family
from app.document_transform.ir import utf16_length
from app.document_transform.readability_json import (
    array,
    bodies,
    content,
    document_digest,
    integer,
    obj,
    plain_text,
)
from app.identifiers import DocsRevisionId, DocsTabId, FileId


if TYPE_CHECKING:
    from app.document_transform.schemas import DriveFileSource


_LABELS_REPEATING_SYMBOL: Final[Mapping[str, str]] = {
    "✨": r"added|new|features|highlights|recommendations?|الإضافات|الجديد|الميزات|التوصيات",
    "🚀": r"launch|rollout|roadmap|getting started|next steps|الإطلاق|الخطوات التالية",
    "⭐": r"why|features|highlights|benefits|لماذا|المزايا|الميزات",
    "🌟": r"why|features|highlights|benefits|لماذا|المزايا|الميزات",
    "📈": r"results|growth|expanding|expansion|النتائج|النمو|التوسع",
    "📊": r"results|metrics|data|snapshot|impact|النتائج|المؤشرات|البيانات|الأثر",
    "💰": r"pricing|prices?|costs?|budget|الأسعار|التكلفة|الميزانية",
    "🏥": r"clinics?|hospitals?|health|healthcare|العيادات|المستشفيات|الصحة",
    "🎯": r"goals?|objectives?|targets?|الأهداف",
    "📅": r"timeline|schedule|calendar|next week|الجدول|المواعيد",
    "🧭": r"summary|overview|direction|الملخص|نظرة عامة",
    "💡": r"why|ideas?|insights?|لماذا|الأفكار",
    "🏆": r"win|wins|winning|awards?|achievements|الجوائز|الإنجازات",
    "🐛": r"fixed|fixes|bugs?|الإصلاحات|الأخطاء",
    "🔧": r"changed|changes|fixed|fixes|maintenance|التغييرات|الصيانة",
}
_ORNAMENTED_HEADING = re.compile(
    rf"([{''.join(_LABELS_REPEATING_SYMBOL)}])\ufe0f?[ \u00a0]+([^\W\d_].*)\n"
)
_RISING, _FALLING = "📈", "📉"
_AUTHORED_MARKS = frozenset({"link", "backgroundColor"})
_MIN_HEADINGS = 2
_MAX_HEADINGS = 100


type _Span = tuple[int, int]
type _OrnamentDigest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class HeadingOrnamentPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    revision_id: DocsRevisionId
    tab_id: DocsTabId
    marker_range: Mapping[str, JsonValue]
    deletions: tuple[_Span, ...] = Field(min_length=_MIN_HEADINGS, max_length=_MAX_HEADINGS)
    source_sha256: _OrnamentDigest
    expected_sha256: _OrnamentDigest
    completed_revision_id: DocsRevisionId | None = None
    declined: Literal["provider_rejected"] | None = None

    @property
    def requests(self) -> tuple[dict[str, JsonValue], ...]:
        return tuple(
            {"deleteContentRange": {"range": _range(self.tab_id, start, end)}}
            for start, end in reversed(self.deletions)
        )


@dataclass(frozen=True, slots=True)
class HeadingOrnamentProvider:
    plan: Callable[[DriveFileSource, DocsRevisionId], Awaitable[HeadingOrnamentPlan | None]]
    apply: Callable[[FileId, HeadingOrnamentPlan, UUID], Awaitable[HeadingOrnamentPlan]]


class _Ornament(NamedTuple):
    symbol: str
    label: str
    span: _Span


def plan_heading_ornaments(document: dict[str, JsonValue]) -> HeadingOrnamentPlan | None:
    try:
        ((tab_id, tab),) = tuple(bodies(document))
        deletions = _removable_spans(tab)
        if not _MIN_HEADINGS <= len(deletions) <= _MAX_HEADINGS:
            return None
        end = integer(obj(content(tab)[-1])["endIndex"])
        return HeadingOrnamentPlan(
            revision_id=DocsRevisionId(str(document["revisionId"])),
            tab_id=tab_id,
            marker_range=_range(tab_id, end - 1, end),
            deletions=deletions,
            source_sha256=document_digest(document),
            expected_sha256=_expected_digest(document, deletions),
        )
    except KeyError, TypeError, ValueError, IndexError:
        return None


def _removable_spans(tab: Mapping[str, JsonValue]) -> tuple[_Span, ...]:
    elements = [obj(item) for item in content(dict(tab))]
    spans = _decorative_spans(elements)
    has_contents_list = any("tableOfContents" in element for element in elements)
    return () if has_contents_list or _touches_named_range(tab, spans) else spans


def _decorative_spans(elements: Sequence[dict[str, JsonValue]]) -> tuple[_Span, ...]:
    text = "".join(_body_text(list(elements)))
    by_symbol: defaultdict[str, list[_Ornament]] = defaultdict(list)
    for ornament in filter(None, map(_ornament, elements)):
        by_symbol[ornament.symbol].append(ornament)
    return tuple(
        sorted(
            ornament.span
            for symbol, ornaments in by_symbol.items()
            if _carries_no_meaning(symbol, ornaments, text)
            for ornament in ornaments
        )
    )


def _carries_no_meaning(symbol: str, ornaments: Sequence[_Ornament], text: str) -> bool:
    return (
        len({ornament.label for ornament in ornaments}) == 1
        and text.count(symbol) == len(ornaments)
        and not (symbol == _RISING and _FALLING in text)
    )


def _ornament(element: Mapping[str, JsonValue]) -> _Ornament | None:
    paragraph = obj(element.get("paragraph", {}))
    style = str(obj(paragraph.get("paragraphStyle", {})).get("namedStyleType"))
    if style != "TITLE" and not style.startswith("HEADING_"):
        return None
    try:
        match = _ORNAMENTED_HEADING.fullmatch(plain_text(dict(element)))
    except KeyError, TypeError, ValueError:
        return None
    if match is None or not all(map(_unmarked, array(paragraph["elements"]))):
        return None
    symbol, label = match.groups()
    if not re.search(rf"\b(?:{_LABELS_REPEATING_SYMBOL[symbol]})\b", label, re.IGNORECASE):
        return None
    start = integer(element["startIndex"])
    width = utf16_length(match.group()[: match.start(2)])
    return _Ornament(symbol, " ".join(label.casefold().split()), (start, start + width))


def _unmarked(part: JsonValue) -> bool:
    style = obj(obj(obj(part)["textRun"]).get("textStyle", {}))
    font = obj(style.get("weightedFontFamily", {})).get("fontFamily", "")
    return not _AUTHORED_MARKS & set(style) and not is_code_font_family(str(font))


def _body_text(value: JsonValue) -> Iterator[str]:
    match value:
        case {"textRun": {"content": str() as text}}:
            yield text
        case dict():
            for child in value.values():
                yield from _body_text(child)
        case list():
            for child in value:
                yield from _body_text(child)
        case _:
            return


def _touches_named_range(tab: Mapping[str, JsonValue], deletions: Sequence[_Span]) -> bool:
    return any(
        start <= integer(span[key]) <= end
        for span in _named_spans(tab)
        for key in ("startIndex", "endIndex")
        for start, end in deletions
    )


def _named_spans(tab: Mapping[str, JsonValue]) -> Iterator[dict[str, JsonValue]]:
    for group in obj(tab.get("namedRanges", {})).values():
        for named in array(obj(group)["namedRanges"]):
            for span in map(obj, array(obj(named)["ranges"])):
                if not span.get("segmentId"):
                    yield span


def _expected_digest(document: dict[str, JsonValue], deletions: tuple[_Span, ...]) -> str:
    projected = deepcopy(document)
    ((_, tab),) = tuple(bodies(projected))
    ends = dict(deletions)
    for element in map(obj, content(tab)):
        if (end := ends.get(integer(element.get("startIndex", 0)))) is not None:
            _remove_prefix(obj(element["paragraph"]), end)
    _shift_indices(tab["body"], deletions)
    for span in _named_spans(tab):
        _shift_indices(span, deletions)
    return _digest(projected, tab)


def _remove_prefix(paragraph: dict[str, JsonValue], end: int) -> None:
    kept = [part for part in array(paragraph["elements"]) if integer(obj(part)["endIndex"]) > end]
    first = obj(kept[0])
    removed = end - integer(first["startIndex"])
    run = obj(first["textRun"])
    run["content"] = str(run["content"]).encode("utf-16-le")[2 * removed :].decode("utf-16-le")
    first["startIndex"] = end
    paragraph["elements"] = kept


def _shift_indices(value: JsonValue, deletions: Sequence[_Span]) -> None:
    match value:
        case list():
            for item in value:
                _shift_indices(item, deletions)
        case dict():
            for key, item in value.items():
                if key in {"startIndex", "endIndex"}:
                    index = integer(item)
                    value[key] = index - sum(
                        end - start for start, end in deletions if end <= index
                    )
                else:
                    _shift_indices(item, deletions)
        case _:
            return


def _digest(document: dict[str, JsonValue], tab: dict[str, JsonValue]) -> str:
    if tab.get("namedRanges") == {}:
        tab.pop("namedRanges")
    return document_digest(document)


def verify_heading_ornaments(
    document: dict[str, JsonValue], plan: HeadingOrnamentPlan, *, marker: str
) -> bool:
    projected = deepcopy(document)
    try:
        ((_, tab),) = tuple(bodies(projected))
        obj(tab["namedRanges"]).pop(marker)
        return _digest(projected, tab) == plan.expected_sha256
    except KeyError, TypeError, ValueError, IndexError:
        return False


def _range(tab_id: DocsTabId, start: int, end: int) -> dict[str, JsonValue]:
    return {"tabId": tab_id, "startIndex": start, "endIndex": end}
