from bisect import bisect_left
from collections.abc import Awaitable, Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from itertools import groupby
import re
from typing import TYPE_CHECKING, Annotated, Final, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from app.document_transform.brand_manifest import CURRENT_BRAND_MANIFEST
from app.document_transform.readability_json import (
    array,
    bodies,
    content,
    document_digest,
    integer,
    obj,
    plain_text,
)
from app.document_transform.unordered_numbering import (
    UnorderedSet,
    disc_definition,
    unordered_sets,
)
from app.identifiers import DocsRevisionId, DocsTabId, FileId


if TYPE_CHECKING:
    from app.document_transform.schemas import DriveFileSource


_LIST_HEADING = re.compile(
    r"\b(?:materials|supplies|inventory|findings|options|alternatives|items|"
    r"المواد|المستلزمات|الخيارات|البدائل|العناصر):?$",
    re.IGNORECASE,
)
_LIST_LINE = re.compile(r"[-*•] [^\W\d_][\w '’\u0300-\u036f\u064b-\u065f-]{0,119}\n")
_PRESET = "BULLET_DISC_CIRCLE_SQUARE"
_PREFIX_WIDTH = 2
_MIN_ITEMS = 2
_MAX_ITEMS = 100
_INDENT: Final[Mapping[str, JsonValue]] = {
    "indentStart": {"magnitude": 36, "unit": "PT"},
    "indentFirstLine": {"magnitude": 18, "unit": "PT"},
}


type _ListDigest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class LiteralListPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    revision_id: DocsRevisionId
    tab_id: DocsTabId
    marker_range: Mapping[str, JsonValue]
    starts: tuple[tuple[int, ...], ...]
    numbered_list_ids: tuple[str, ...] = ()
    source_sha256: _ListDigest
    expected_sha256: _ListDigest
    requests: tuple[Mapping[str, JsonValue], ...] = Field(min_length=1, max_length=3 * _MAX_ITEMS)
    completed_revision_id: DocsRevisionId | None = None
    declined: Literal["provider_rejected"] | None = None

    @property
    def converted_detail(self) -> str:
        typed = "Typed list markers became native bullets."
        numbered = "Numbered lists with no set order became bulleted lists."
        return " ".join(
            detail
            for detail, applies in ((typed, self.starts), (numbered, self.numbered_list_ids))
            if applies
        )


@dataclass(frozen=True, slots=True)
class LiteralListProvider:
    plan: Callable[[DriveFileSource, DocsRevisionId], Awaitable[LiteralListPlan | None]]
    apply: Callable[[FileId, LiteralListPlan, UUID], Awaitable[LiteralListPlan]]


def plan_literal_lists(
    document: dict[str, JsonValue], numbered_list_ids: tuple[str, ...] = ()
) -> LiteralListPlan | None:
    try:
        return _plan(document, numbered_list_ids)
    except KeyError, TypeError, ValueError, IndexError:
        return None


def _plan(
    document: dict[str, JsonValue], numbered_list_ids: tuple[str, ...]
) -> LiteralListPlan | None:
    tabs = tuple(bodies(document))
    revision = document.get("revisionId")
    if len(tabs) != 1 or not isinstance(revision, str) or not revision:
        return None
    ((tab_id, tab),) = tabs
    elements = [obj(item) for item in content(tab)]
    groups = _eligible_groups(elements)
    source_starts = tuple(integer(item["startIndex"]) for group in groups for item in group)
    numbered = tuple(item for item in unordered_sets(document) if item.list_id in numbered_list_ids)
    if (
        not (source_starts or numbered)
        or len(source_starts) > _MAX_ITEMS
        or len(numbered) != len(numbered_list_ids)
    ):
        return None

    expected = deepcopy(document)
    ((_, expected_tab),) = tuple(bodies(expected))
    _shift_body_indices(expected_tab["body"], source_starts)
    _shift_named_ranges(expected_tab, source_starts)
    expected_items = _paragraph_positions(content(expected_tab))
    requests: list[dict[str, JsonValue]] = [
        {"deleteContentRange": {"range": _range(tab_id, start, start + _PREFIX_WIDTH)}}
        for start in reversed(source_starts)
    ]
    starts = tuple(
        tuple(_shift(integer(item["startIndex"]), source_starts) for item in group)
        for group in groups
    )
    for group_starts in starts:
        requests.extend(_project_group(tab_id, group_starts, expected_items))
    if numbered:
        requests.extend(
            _project_numbered(tab_id, obj(expected_tab["lists"]), numbered, source_starts)
        )
    return LiteralListPlan(
        revision_id=DocsRevisionId(revision),
        tab_id=tab_id,
        marker_range=_range(
            tab_id, integer(elements[-1]["endIndex"]) - 1, integer(elements[-1]["endIndex"])
        ),
        starts=starts,
        numbered_list_ids=numbered_list_ids,
        source_sha256=document_digest(document),
        expected_sha256=_projection_digest(expected, expected_tab),
        requests=tuple(requests),
    )


def _project_numbered(
    tab_id: DocsTabId,
    expected_lists: dict[str, JsonValue],
    numbered: tuple[UnorderedSet, ...],
    source_starts: tuple[int, ...],
) -> list[dict[str, JsonValue]]:
    expected_lists.update({item.list_id: disc_definition() for item in numbered})
    return [
        _bullet_request(tab_id, _shift(item.start, source_starts), _shift(item.end, source_starts))
        for item in numbered
    ]


def _bullet_request(tab_id: DocsTabId, start: int, end: int) -> dict[str, JsonValue]:
    return {
        "createParagraphBullets": {
            "range": _range(tab_id, start, end),
            "bulletPreset": _PRESET,
        }
    }


def _paragraph_positions(values: Sequence[JsonValue]) -> dict[int, dict[str, JsonValue]]:
    return {integer(item["startIndex"]): item for item in map(obj, values) if "paragraph" in item}


def _project_group(
    tab_id: DocsTabId,
    starts: tuple[int, ...],
    expected_items: Mapping[int, dict[str, JsonValue]],
) -> list[dict[str, JsonValue]]:
    first, *_, last = starts
    requests: list[dict[str, JsonValue]] = [
        _bullet_request(tab_id, first, integer(expected_items[last]["endIndex"]) - 1)
    ]
    for start in starts:
        source = expected_items[start]
        paragraph = _paragraph(source)
        first_run = obj(obj(array(paragraph["elements"])[0])["textRun"])
        first_run["content"] = str(first_run["content"])[_PREFIX_WIDTH:]
        end = integer(source["endIndex"]) - 1
        style = _brand_style(closes=start == last and _prose(expected_items.get(end + 1)))
        obj(paragraph["paragraphStyle"]).update({**style, **_INDENT})
        requests.append(
            {
                "updateParagraphStyle": {
                    "range": _range(tab_id, start, end),
                    "paragraphStyle": style,
                    "fields": "alignment,lineSpacing,spaceBelow",
                }
            }
        )
    return requests


def _eligible_groups(
    elements: Sequence[dict[str, JsonValue]],
) -> list[list[dict[str, JsonValue]]]:
    groups: list[list[dict[str, JsonValue]]] = []
    for marked, items in groupby(enumerate(elements), key=lambda pair: _marked_line(pair[1])):
        if not marked:
            continue
        run = list(items)
        first = run[0][0]
        following = run[-1][0] + 1
        if (
            len(run) >= _MIN_ITEMS
            and first > 0
            and _list_heading(elements[first - 1])
            and (following == len(elements) or _ends_list(elements[following]))
        ):
            groups.append([item for _, item in run])
    return groups


def _ends_list(element: Mapping[str, JsonValue]) -> bool:
    if not _paragraph(element):
        return True
    try:
        return not plain_text(dict(element)).lstrip().startswith(("-", "*", "•"))
    except KeyError, TypeError, ValueError:
        return False


def _marked_line(element: Mapping[str, JsonValue]) -> bool:
    paragraph = _paragraph(element)
    style = obj(paragraph.get("paragraphStyle", {}))
    if (
        style.get("namedStyleType") != "NORMAL_TEXT"
        or style.get("alignment") not in {None, "START", "JUSTIFIED"}
        or any(key.startswith("indent") for key in style)
        or "bullet" in paragraph
        or "bullet" in style
    ):
        return False
    try:
        text = plain_text(dict(element))
    except KeyError, TypeError, ValueError:
        return False
    if not _LIST_LINE.fullmatch(text):
        return False
    runs = [obj(obj(value)["textRun"]) for value in array(paragraph["elements"])]
    first_style = obj(runs[0].get("textStyle", {}))
    return (
        len(str(runs[0]["content"])) > _PREFIX_WIDTH
        and "link" not in first_style
        and all(
            obj(obj(run.get("textStyle", {})).get("weightedFontFamily", {})).get("fontFamily")
            in {None, "Nunito", "Tajawal", "Arial"}
            for run in runs
        )
    )


def _paragraph(element: Mapping[str, JsonValue]) -> dict[str, JsonValue]:
    return obj(element.get("paragraph", {}))


def _list_heading(element: Mapping[str, JsonValue]) -> bool:
    if not str(
        obj(_paragraph(element).get("paragraphStyle", {})).get("namedStyleType", "")
    ).startswith("HEADING_"):
        return False
    try:
        return _LIST_HEADING.search(plain_text(dict(element)).removesuffix("\n")) is not None
    except KeyError, TypeError, ValueError:
        return False


def _prose(element: Mapping[str, JsonValue] | None) -> bool:
    if element is None:
        return False
    paragraph = _paragraph(element)
    if "bullet" in paragraph:
        return False
    try:
        return obj(paragraph.get("paragraphStyle", {})).get(
            "namedStyleType"
        ) == "NORMAL_TEXT" and bool(plain_text(dict(element)).strip())
    except KeyError, TypeError, ValueError:
        return False


def _brand_style(*, closes: bool) -> dict[str, JsonValue]:
    brand = CURRENT_BRAND_MANIFEST.document
    spacing = brand.paragraph_space_below_pt if closes else brand.list_space_below_pt
    return {
        "alignment": "START",
        "lineSpacing": brand.list_line_spacing_percent or brand.line_spacing_percent,
        "spaceBelow": {"magnitude": spacing, "unit": "PT"},
    }


def _range(tab_id: DocsTabId, start: int, end: int) -> dict[str, JsonValue]:
    return {"tabId": tab_id, "startIndex": start, "endIndex": end}


def _shift(index: int, starts: tuple[int, ...]) -> int:
    return index - _PREFIX_WIDTH * bisect_left(starts, index)


def _shift_body_indices(value: JsonValue, starts: tuple[int, ...]) -> None:
    match value:
        case list():
            for item in value:
                _shift_body_indices(item, starts)
        case dict():
            for key, item in value.items():
                if key in {"startIndex", "endIndex"}:
                    value[key] = _shift(integer(item), starts)
                else:
                    _shift_body_indices(item, starts)
        case _:
            pass


def _shift_named_ranges(tab: Mapping[str, JsonValue], starts: tuple[int, ...]) -> None:
    for group in obj(tab.get("namedRanges", {})).values():
        for named in array(obj(group)["namedRanges"]):
            for item in array(obj(named)["ranges"]):
                span = obj(item)
                if span.get("segmentId"):
                    continue
                start, end = integer(span["startIndex"]), integer(span["endIndex"])
                first = bisect_left(starts, start - _PREFIX_WIDTH + 1)
                if first < len(starts) and starts[first] < end:
                    raise ValueError
                _shift_body_indices(span, starts)


def _projection_digest(document: dict[str, JsonValue], tab: dict[str, JsonValue]) -> str:
    for field in ("lists", "namedRanges"):
        if tab.get(field) == {}:
            tab.pop(field)
    return document_digest(document)


def verify_literal_lists(
    document: dict[str, JsonValue], plan: LiteralListPlan, *, marker: str
) -> bool:
    try:
        return _projection_matches(deepcopy(document), plan, marker)
    except KeyError, TypeError, ValueError, IndexError:
        return False


def _projection_matches(
    projected: dict[str, JsonValue], plan: LiteralListPlan, marker: str
) -> bool:
    ((tab_id, tab),) = tuple(bodies(projected))
    if tab_id != plan.tab_id:
        return False
    obj(tab["namedRanges"]).pop(marker)
    lists = obj(tab["lists"])
    paragraphs = _paragraph_positions(content(tab))
    for group in plan.starts:
        ids = {_remove_verified_bullet(_paragraph(paragraphs[start])) for start in group}
        if len(ids) != 1 or not _disc_definition(lists.pop(ids.pop())):
            return False
    return _projection_digest(projected, tab) == plan.expected_sha256


def _remove_verified_bullet(paragraph: dict[str, JsonValue]) -> str:
    bullet = obj(paragraph.pop("bullet"))
    identifier = bullet.get("listId")
    if (
        not isinstance(identifier, str)
        or not identifier
        or bullet.get("nestingLevel", 0) != 0
        or set(bullet) - {"listId", "nestingLevel", "textStyle"}
        or "link" in obj(bullet.get("textStyle", {}))
    ):
        raise ValueError
    return identifier


def _disc_definition(definition: JsonValue) -> bool:
    marker = obj(array(obj(obj(definition)["listProperties"])["nestingLevels"])[0])
    return (
        marker.get("glyphSymbol") == "●"
        and marker.get("glyphFormat") == "%0"
        and marker.get("glyphType") in {None, "GLYPH_TYPE_UNSPECIFIED"}
        and all(marker.get(key) == value for key, value in _INDENT.items())
    )
