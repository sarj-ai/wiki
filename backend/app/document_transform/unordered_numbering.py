from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import groupby, pairwise
import re

from pydantic import JsonValue

from app.document_transform.readability_json import array, bodies, content, integer, obj


_SETS = (
    r"(?:risks|asks|findings|options|alternatives|materials|supplies|inventory|benefits|features|"
    r"assumptions|dependencies|limitations|constraints|examples|strengths|weaknesses|pros|cons|"
    r"المخاطر|النتائج|الخيارات|البدائل|المواد|المستلزمات|المزايا|الميزات|الافتراضات|القيود|الأمثلة)"
)
_SET_HEADING = re.compile(
    r"[\W_]*(?:(?:the|our|known|open|other|possible|potential|main|key)\s+)*"
    rf"{_SETS}(?:(?:\s+(?:and|or|&)\s+|,\s*|\s+و){_SETS})*\s*:?\s*",
    re.IGNORECASE,
)
_MEMBER = (
    r"(?:risk|ask|finding|option|alternative|material|supply|benefit|feature|assumption|"
    r"dependency|limitation|constraint|example|strength|weakness|pro|con|item|point|number)s?"
)
_ARABIC_MEMBER = r"(?:الخطر|النتيجة|الخيار|البديل|الميزة|الافتراض|القيد|المثال|البند|النقطة|رقم)"
_NUMBERS_USED = re.compile(
    rf"\b(?:{_MEMBER}|dependencies|nos?\.)\s?\#?(?:\d|(?:one|two|three|four|five)\b)"
    rf"|\b(?:first|second|third|fourth|fifth|last|former|latter)\s"
    rf"(?:{_MEMBER}|one|two|three|four|five)\b"
    r"|[#№]\s?\d|[(\[]\d{1,2}[)\]]"
    r"|\bin (?:priority |descending |ascending )?order of\b|\branked\b|\b(?:highest|worst) first\b"
    r"|\bby (?:priority|severity|likelihood|impact|importance)\b"
    rf"|{_ARABIC_MEMBER}\s(?:\d|الأول|الثاني|الثالث|الرابع|الخامس|الأخير)"
    r"|(?:حسب|بحسب) (?:الأولوية|الأهمية|الترتيب)",
    re.IGNORECASE,
)
_SEQUENCED_ITEM = re.compile(
    r"\W*(?:first|second|third|then|next|finally|last|lastly|step|phase|stage|day|week|month|"
    r"before|after|once|أولا|ثانيا|ثالثا|ثم|أخيرا|الخطوة|المرحلة|بعد|قبل)\b",
    re.IGNORECASE,
)
_GLYPHS = "●○■"
_MARKER_FIELDS = frozenset({"bulletAlignment", "glyphFormat", "glyphSymbol", "glyphType"})
_MARKER_PT = 18
_LEVEL_PT = 36
_LEVELS = 9
_MIN_ITEMS = 2


@dataclass(frozen=True, slots=True)
class UnorderedSet:
    list_id: str
    start: int
    end: int
    heading: str
    items: tuple[str, ...]

    def is_visibly_numbered_in(self, exported_text: str) -> bool:
        lines = "\n" + "\n".join(exported_text.removeprefix("\ufeff").splitlines()) + "\n"
        numbered = "".join(f"{number}. {item}" for number, item in enumerate(self.items, 1))
        return f"\n{self.heading}{numbered}" in lines


def unordered_sets(document: Mapping[str, JsonValue]) -> tuple[UnorderedSet, ...]:
    try:
        ((_, tab),) = tuple(bodies(document))
        return tuple(_sets(tab))
    except KeyError, TypeError, ValueError, IndexError:
        return ()


def _sets(tab: dict[str, JsonValue]) -> Iterator[UnorderedSet]:
    if _NUMBERS_USED.search(_text(tab)):
        return
    lists = obj(tab.get("lists", {}))
    uses = Counter(str(value["listId"]) for value in _objects(tab["body"]) if "listId" in value)
    groups = [
        (list_id, list(items)) for list_id, items in groupby(map(obj, content(tab)), key=_list_id)
    ]
    for (_, before), (list_id, items) in pairwise(groups):
        if (
            list_id is not None
            and _names_a_set(before[-1])
            and _MIN_ITEMS <= len(items) == uses[list_id]
            and all(map(_is_plain_item, items))
            and _changes_markers_only(lists[list_id])
        ):
            yield UnorderedSet(
                list_id=list_id,
                start=integer(items[0]["startIndex"]),
                end=integer(items[-1]["endIndex"]) - 1,
                heading=_text(before[-1]),
                items=tuple(map(_text, items)),
            )


def disc_definition() -> JsonValue:
    return {
        "listProperties": {
            "nestingLevels": [
                {
                    **_preset_layout(depth),
                    "bulletAlignment": "START",
                    "glyphFormat": f"%{depth}",
                    "glyphSymbol": _GLYPHS[depth % len(_GLYPHS)],
                }
                for depth in range(_LEVELS)
            ]
        }
    }


def _changes_markers_only(definition: JsonValue) -> bool:
    if set(obj(definition)) != {"listProperties"}:
        return False
    levels = list(map(obj, array(obj(obj(definition)["listProperties"])["nestingLevels"])))
    return (
        "glyphSymbol" not in levels[0]
        and levels[0].get("glyphFormat", "%0.") == "%0."
        and [
            {key: value for key, value in level.items() if key not in _MARKER_FIELDS}
            for level in levels
        ]
        == [_preset_layout(depth) for depth in range(_LEVELS)]
    )


def _preset_layout(depth: int) -> dict[str, JsonValue]:
    return {
        "indentFirstLine": {"magnitude": _MARKER_PT + depth * _LEVEL_PT, "unit": "PT"},
        "indentStart": {"magnitude": _LEVEL_PT + depth * _LEVEL_PT, "unit": "PT"},
        "startNumber": 1,
        "textStyle": {"underline": False},
    }


def _is_plain_item(element: Mapping[str, JsonValue]) -> bool:
    paragraph = obj(element["paragraph"])
    style = obj(paragraph["paragraphStyle"])
    layout = _preset_layout(0)
    return (
        set(paragraph) == {"bullet", "elements", "paragraphStyle"}
        and set(obj(paragraph["bullet"])) <= {"listId", "textStyle"}
        and style.get("namedStyleType") == "NORMAL_TEXT"
        and all(style.get(key) == layout[key] for key in ("indentFirstLine", "indentStart"))
        and _SEQUENCED_ITEM.match(_text(dict(element))) is None
    )


def _names_a_set(element: Mapping[str, JsonValue]) -> bool:
    style = obj(obj(element.get("paragraph", {})).get("paragraphStyle", {}))
    return (
        str(style.get("namedStyleType")).startswith("HEADING_")
        and _SET_HEADING.fullmatch(_text(dict(element))) is not None
    )


def _list_id(element: Mapping[str, JsonValue]) -> str | None:
    list_id = obj(obj(element.get("paragraph", {})).get("bullet", {})).get("listId")
    return list_id if isinstance(list_id, str) else None


def _text(value: JsonValue) -> str:
    return "".join(
        str(obj(found["textRun"])["content"]) for found in _objects(value) if "textRun" in found
    )


def _objects(value: JsonValue) -> Iterator[dict[str, JsonValue]]:
    children: Sequence[JsonValue] = ()
    match value:
        case dict():
            yield value
            children = list(value.values())
        case list():
            children = value
        case _:
            pass
    for child in children:
        yield from _objects(child)
