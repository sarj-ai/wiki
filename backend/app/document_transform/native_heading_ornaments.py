from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from itertools import chain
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


_WORDS_THAT_MAKE_SYMBOL_REDUNDANT: Final[Mapping[str, str]] = {
    "⭐": r"why|features|highlights|benefits|لماذا|المزايا|الميزات",
    "🌟": r"why|features|highlights|benefits|لماذا|المزايا|الميزات",
    "📈": r"results|growth|expanding|expansion|النتائج|النمو|التوسع",
    "🏆": r"win|wins|winning|awards?|achievements|الجوائز|الإنجازات",
    "🐛": r"fixed|fixes|bugs?|الإصلاحات|الأخطاء",
}
_STATUS_AND_RANK_SYMBOLS = (
    "🚫🛑🚧🚦🚥🚨🚩🚭🚯🚱🚳🚷🚸🔞🆘🔴🟠🟡🟢🔵🟣🟤🟥🟧🟨🟩🟦🟪🟫🔺🔻🔼🔽🔒🔓🔐👍👎🥇🥈🥉📉🔟"
)
_PICTOGRAPHS = "\U0001f300-\U0001f3fa\U0001f400-\U0001f64f\U0001f680-\U0001f6ff\U0001f90c-\U0001f9ff\U0001fa70-\U0001faff"
_EMOJI_BY_DEFAULT = "⌚⏰☔☕⚓⚡⚽⚾⛄⛅⛪⛲⛳⛵⛺⛽✊✋✨⭐"
_TEXT_BY_DEFAULT = "\u2139⌨⏱⏲☀☁☂☃☄☎☘☝☺♟♨♻♾⚒⚔⚕⚖⚗⚙⚛⚜⛈⛏⛑⛓⛰⛱⛴⛷⛸⛹✂✈✉✌✍✏✒❄❤"
_TONES = "\U0001f3fb-\U0001f3ff"
_JOINED = rf"(?:\u200d[\u2190-\u2bff{_PICTOGRAPHS}][\ufe0f{_TONES}]?)*"
_PICTURE = (
    rf"(?:[\U0001f1e6-\U0001f1ff]{{2}}"
    rf"|(?:(?![{_STATUS_AND_RANK_SYMBOLS}])[{_PICTOGRAPHS}{_EMOJI_BY_DEFAULT}][\ufe0f{_TONES}]?"
    rf"|[{_TEXT_BY_DEFAULT}][\ufe0f{_TONES}])[\U000e0020-\U000e007f]*{_JOINED}"
    r"|[#*]\ufe0f?\u20e3)"
)
_NUMBER = r"(?:[0-9]\ufe0f?\u20e3|🔟)"
_NUMBER_SYMBOLS = (*(f"{number}\u20e3" for number in range(1, 10)), "🔟")
_CLUSTER_END = rf"(?![\ufe0e\ufe0f\u200d\u20e3{_TONES}])"
_DANGLING_SEPARATORS = r"\-–—|·•:/&+,=→"
_SPACE = r"[ \u00a0]"
_SYMBOL = re.compile(rf"(?>{_PICTURE}|{_NUMBER}){_CLUSTER_END}")
_LEADING = re.compile(rf"(?:{_SYMBOL.pattern}{_SPACE}*+)++(?![{_DANGLING_SEPARATORS}])")
_TRAILING = re.compile(
    rf"(?<![{_DANGLING_SEPARATORS} \u00a0\u200d])(?:{_SPACE}*+(?>{_PICTURE}){_CLUSTER_END})++{_SPACE}*+\Z"
)
_LETTER = re.compile(r"[^\W\d_]")
_RISING, _FALLING = "📈", "📉"
_AUTHORED_MARKS = frozenset({"link", "backgroundColor"})
_MAX_DELETIONS = 100


type _Span = tuple[int, int]
type _OrnamentDigest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class HeadingOrnamentPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    revision_id: DocsRevisionId
    tab_id: DocsTabId
    marker_range: Mapping[str, JsonValue]
    deletions: tuple[_Span, ...] = Field(min_length=1, max_length=_MAX_DELETIONS)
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
    symbols: tuple[str, ...]
    span: _Span


class _Heading(NamedTuple):
    label: str
    level: str
    ornaments: tuple[_Ornament, ...]

    @property
    def symbols(self) -> tuple[str, ...]:
        return tuple(symbol for ornament in self.ornaments for symbol in ornament.symbols)


def plan_heading_ornaments(document: dict[str, JsonValue]) -> HeadingOrnamentPlan | None:
    try:
        ((tab_id, tab),) = tuple(bodies(document))
        deletions = _removable_spans(tab)
        if not 1 <= len(deletions) <= _MAX_DELETIONS:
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
    return () if has_contents_list or _alters_named_range(tab, spans) else spans


def _decorative_spans(elements: Sequence[dict[str, JsonValue]]) -> tuple[_Span, ...]:
    headings = tuple(filter(None, map(_heading, elements)))
    text = "".join(_body_text(list(elements)))
    present = Counter(_symbols(text))
    used = Counter(chain.from_iterable(heading.symbols for heading in headings))
    decorative = frozenset(
        symbol
        for symbol in used
        if used[symbol] == present[symbol]
        and not (symbol == _RISING and _FALLING in text)
        and _carries_no_meaning(symbol, headings)
    )
    ornaments = _removable_ornaments(headings, decorative)
    if not _heading_order_gives_every_number(ornaments, present):
        ornaments = tuple(item for item in ornaments if not any(map(_is_number, item.symbols)))
    return tuple(ornament.span for ornament in ornaments)


def _removable_ornaments(
    headings: Sequence[_Heading], decorative: frozenset[str]
) -> tuple[_Ornament, ...]:
    variants: defaultdict[str, set[tuple[str, ...]]] = defaultdict(set)
    for heading in headings:
        variants[heading.label].add(heading.symbols)
    unambiguous = (heading for heading in headings if len(variants[heading.label]) == 1)
    return tuple(
        ornament
        for ornament in chain.from_iterable(heading.ornaments for heading in unambiguous)
        if decorative.issuperset(ornament.symbols)
    )


def _heading_order_gives_every_number(
    ornaments: Sequence[_Ornament], present: Counter[str]
) -> bool:
    symbols = chain.from_iterable(ornament.symbols for ornament in ornaments)
    numbers = tuple(filter(_is_number, symbols))
    return (
        numbers == _NUMBER_SYMBOLS[: len(numbers)]
        and len(numbers) == Counter(map(_is_number, present.elements()))[True]
    )


def _carries_no_meaning(symbol: str, headings: Sequence[_Heading]) -> bool:
    marked = tuple(heading for heading in headings if symbol in heading.symbols)
    levels = {heading.level for heading in marked}
    peers = (heading for heading in headings if heading.level in levels)
    has_one_label = len({heading.label for heading in marked}) == 1
    return (has_one_label or all(symbol in peer.symbols for peer in peers)) and all(
        _is_redundant_beside(symbol, heading.label) for heading in marked
    )


def _is_redundant_beside(symbol: str, label: str) -> bool:
    words = _WORDS_THAT_MAKE_SYMBOL_REDUNDANT.get(symbol)
    return words is None or re.search(rf"\b(?:{words})\b", label, re.IGNORECASE) is not None


def _symbols(text: str) -> tuple[str, ...]:
    return tuple(match.group().replace("\ufe0f", "") for match in _SYMBOL.finditer(text))


def _is_number(symbol: str) -> bool:
    return re.fullmatch(_NUMBER, symbol) is not None


def _heading(element: Mapping[str, JsonValue]) -> _Heading | None:
    paragraph = obj(element.get("paragraph", {}))
    level = str(obj(paragraph.get("paragraphStyle", {})).get("namedStyleType"))
    if level != "TITLE" and not level.startswith("HEADING_"):
        return None
    text = "".join(_body_text(paragraph)).removesuffix("\n")
    leading, trailing = _LEADING.match(text), _TRAILING.search(text)
    first = leading.end() if leading else 0
    last = trailing.start() if trailing else len(text)
    label = " ".join(text[first:last].casefold().split())
    if not _LETTER.search(label) or not _editable(element):
        return _Heading(label, level, ())
    start = integer(element["startIndex"])
    return _Heading(
        label,
        level,
        tuple(
            _Ornament(
                _symbols(match.group()),
                (
                    start + utf16_length(text[: match.start()]),
                    start + utf16_length(text[: match.end()]),
                ),
            )
            for match in (leading, trailing)
            if match is not None
        ),
    )


def _editable(element: Mapping[str, JsonValue]) -> bool:
    try:
        plain_text(dict(element))
    except KeyError, TypeError, ValueError:
        return False
    return all(map(_unmarked, array(obj(element["paragraph"])["elements"])))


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


def _alters_named_range(tab: Mapping[str, JsonValue], deletions: Sequence[_Span]) -> bool:
    return any(
        start <= integer(span["startIndex"]) < end or start <= integer(span["endIndex"]) <= end
        for span in _named_spans(tab)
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
    for element in map(obj, content(tab)):
        if "paragraph" in element:
            for deletion in deletions:
                _remove_span(obj(element["paragraph"]), deletion)
    _shift_indices(tab["body"], deletions)
    for span in _named_spans(tab):
        _shift_indices(span, deletions)
    return _digest(projected, tab)


def _remove_span(paragraph: dict[str, JsonValue], deletion: _Span) -> None:
    removed_start, removed_end = deletion
    kept: list[JsonValue] = []
    for part in map(obj, array(paragraph["elements"])):
        start, end = integer(part.get("startIndex", 0)), integer(part["endIndex"])
        if end <= removed_start or removed_end <= start:
            kept.append(part)
            continue
        if removed_start <= start and end <= removed_end:
            continue
        run = obj(part["textRun"])
        units = str(run["content"]).encode("utf-16-le")
        before = units[: 2 * max(removed_start - start, 0)]
        run["content"] = (before + units[2 * (min(removed_end, end) - start) :]).decode("utf-16-le")
        if start >= removed_start:
            part["startIndex"] = removed_end
        if end <= removed_end:
            part["endIndex"] = removed_start
        kept.append(part)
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
    for element in map(obj, content(tab)):
        if "paragraph" in element:
            _join_runs_of_equal_style(obj(element["paragraph"]))
    return document_digest(document)


def _join_runs_of_equal_style(paragraph: dict[str, JsonValue]) -> None:
    joined: list[JsonValue] = []
    for part in map(obj, array(paragraph["elements"])):
        previous = obj(joined[-1]) if joined else {}
        if "textRun" in part and "textRun" in previous:
            run, earlier = obj(part["textRun"]), obj(previous["textRun"])
            if {**run, "content": ""} == {**earlier, "content": ""}:
                earlier["content"] = f"{earlier['content']}{run['content']}"
                previous["endIndex"] = part["endIndex"]
                continue
        joined.append(part)
    paragraph["elements"] = joined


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
