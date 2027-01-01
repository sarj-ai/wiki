from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import json
import re
from typing import TYPE_CHECKING, Final

from pydantic import JsonValue

from app.document_transform.code_syntax import is_code_font_family, is_indented_yaml
from app.identifiers import DocsTabId


if TYPE_CHECKING:
    from app.document_transform.ir import DocumentIR


type NativeCodeRecord = dict[str, JsonValue]
RESTORED_CODE_FONT: Final[NativeCodeRecord] = {"fontFamily": "Courier New", "weight": 400}
_FENCE = re.compile(r"^ {0,3}(?P<marker>`{3,}+|~{3,}+)[ \t]*+(?P<hint>[^\r\n]*+)\n$")
_PARAGRAPH_FIELDS = frozenset({"elements", "paragraphStyle"})
_PARAGRAPH_STYLE_FIELDS = frozenset(
    {
        "namedStyleType",
        "alignment",
        "lineSpacing",
        "direction",
        "spacingMode",
        "spaceAbove",
        "spaceBelow",
        "borderBetween",
        "borderTop",
        "borderBottom",
        "borderLeft",
        "borderRight",
        "indentFirstLine",
        "indentStart",
        "indentEnd",
        "tabStops",
        "keepLinesTogether",
        "keepWithNext",
        "avoidWidowAndOrphan",
        "shading",
        "pageBreakBefore",
    }
)
_TEXT_STYLE_FIELDS = frozenset(
    {
        "weightedFontFamily",
        "fontSize",
        "foregroundColor",
        "backgroundColor",
        "bold",
        "italic",
        "underline",
        "strikethrough",
        "smallCaps",
        "baselineOffset",
    }
)
_FENCED_PROSE_FONTS = frozenset({"arial", "calibri", "aptos", "nunito", "times new roman"})
_PART_FIELDS = frozenset({"startIndex", "endIndex", "textRun"})
_RUN_FIELDS = frozenset({"content", "textStyle"})
_EMPHASIS_FIELDS = ("bold", "italic", "underline", "strikethrough", "smallCaps")
_NORMAL_WEIGHT = 400
_NESTED_STYLE_KEYS = frozenset(
    {
        "magnitude",
        "unit",
        "fontFamily",
        "weight",
        "color",
        "rgbColor",
        "red",
        "green",
        "blue",
        "backgroundColor",
        "width",
        "padding",
        "dashStyle",
        "offset",
        "alignment",
    }
)


@dataclass(frozen=True, slots=True)
class NativeCodeSourceParagraph:
    tab_id: DocsTabId
    ordinal: int
    element: NativeCodeRecord
    text: str | None


@dataclass(frozen=True, slots=True)
class NativeCodeSourceGroup:
    paragraphs: tuple[NativeCodeSourceParagraph, ...]
    language: str | None = None
    fenced: bool = False
    lost_monospace: bool = False
    complete: bool = True


def protect_native_code(document: DocumentIR, raw: NativeCodeRecord) -> DocumentIR:
    selected = {
        (item.tab_id, code_index(item.element["startIndex"]), code_index(item.element["endIndex"]))
        for group in native_code_groups(raw)
        for item in group.paragraphs
    }
    return replace(
        document,
        blocks=tuple(
            replace(block, kind=type(block.kind).CODE, editable=False, font_style_ranges=())
            if block.source_range is not None
            and (
                block.source_range.tab_id,
                block.source_range.start_index,
                block.source_range.end_index + 1,
            )
            in selected
            else block
            for block in document.blocks
        ),
    )


def native_code_groups(raw: NativeCodeRecord) -> tuple[NativeCodeSourceGroup, ...]:
    groups = []
    for tab_id, body in code_bodies(raw).items():
        paragraphs = tuple(
            NativeCodeSourceParagraph(tab_id, i, code_object(value), _text(code_object(value)))
            for i, value in enumerate(body)
        )
        groups.extend(_body_groups(paragraphs))
    return tuple(groups)


def _body_groups(paragraphs: tuple[NativeCodeSourceParagraph, ...]) -> list[NativeCodeSourceGroup]:
    groups: list[NativeCodeSourceGroup] = []
    cursor = 0
    while cursor < len(paragraphs):
        item = paragraphs[cursor]
        soft_fence = _closes_itself(item.text)
        if not soft_fence and (fence := _fence(item.text)):
            closing = _closing_fence(paragraphs, cursor, fence.group("marker"))
            stop = closing if closing is not None else len(paragraphs)
            groups.append(
                NativeCodeSourceGroup(
                    paragraphs=paragraphs[cursor:stop],
                    language=fence.group("hint").strip(" \t") or None,
                    fenced=True,
                    complete=closing is not None,
                )
            )
            cursor = stop
        elif _mono(item):
            stop = _mono_stop(paragraphs, cursor)
            groups.append(NativeCodeSourceGroup(paragraphs[cursor:stop]))
            cursor = stop
        else:
            if soft_fence:
                groups.append(NativeCodeSourceGroup((item,), fenced=True))
            elif is_unstyled_yaml(item.element):
                groups.append(NativeCodeSourceGroup((item,), language="yaml", lost_monospace=True))
            cursor += 1
    return groups


def is_unstyled_yaml(element: NativeCodeRecord) -> bool:
    text = _text(element)
    if text is None or "\v" not in text:
        return False
    paragraph = code_object(element["paragraph"])
    style = paragraph.get("paragraphStyle", {})
    return (
        not set(paragraph) - _PARAGRAPH_FIELDS
        and _paragraph_style_safe(style)
        and _unshaded_left_to_right(code_object(style))
        and all(_plain_prose_run(part) for part in code_array(paragraph["elements"]))
        and is_indented_yaml(text.removesuffix("\n").replace("\v", "\n"))
    )


def lost_code_font_lines(group: NativeCodeSourceGroup) -> tuple[NativeCodeSourceParagraph, ...]:
    if group.lost_monospace:
        return group.paragraphs
    if not (group.fenced and group.complete and all(map(_plain_fence_line, group.paragraphs))):
        return ()
    return tuple(item for item in group.paragraphs if not _mono(item))


def _plain_fence_line(item: NativeCodeSourceParagraph) -> bool:
    if not native_code_eligible(item, fenced=True):
        return False
    paragraph = code_object(item.element["paragraph"])
    return _unshaded_left_to_right(code_object(paragraph.get("paragraphStyle", {}))) and (
        item.text == "\n"
        or _mono(item)
        or all(_plain_prose_run(part) for part in code_array(paragraph["elements"]))
    )


def _unshaded_left_to_right(style: NativeCodeRecord) -> bool:
    shading = code_object(style.get("shading", {}))
    return style.get("direction") != "RIGHT_TO_LEFT" and not shading.get("backgroundColor")


def _plain_prose_run(value: JsonValue) -> bool:
    part = code_object(value)
    run = code_object(part["textRun"])
    style = run.get("textStyle", {})
    if set(part) - _PART_FIELDS or set(run) - _RUN_FIELDS or not _text_style_safe(style):
        return False
    style = code_object(style)
    font = _font(style)
    if font is None or (font and font.casefold() not in _FENCED_PROSE_FONTS):
        return False
    return (
        code_object(style.get("weightedFontFamily", {})).get("weight", _NORMAL_WEIGHT)
        == _NORMAL_WEIGHT
        and not style.get("backgroundColor")
        and not any(style.get(key) for key in _EMPHASIS_FIELDS)
    )


def _mono_stop(items: tuple[NativeCodeSourceParagraph, ...], start: int) -> int:
    stop = start + 1
    while (
        stop < len(items)
        and not _fence(items[stop].text)
        and (_mono(items[stop]) or items[stop].text == "\n")
    ):
        stop += 1
    while items[stop - 1].text == "\n":
        stop -= 1
    return stop


def _closing_fence(
    items: tuple[NativeCodeSourceParagraph, ...], start: int, marker: str
) -> int | None:
    return next(
        (index + 1 for index in range(start + 1, len(items)) if _is_closing(items[index], marker)),
        None,
    )


def _closes_itself(text: str | None) -> bool:
    opening, *body = (text or "").removesuffix("\n").split("\v")
    fence = _fence(f"{opening}\n")
    return fence is not None and len(body) == next(
        (
            count
            for count, line in enumerate(body, start=1)
            if _closes(f"{line}\n", fence.group("marker"))
        ),
        None,
    )


def _is_closing(item: NativeCodeSourceParagraph, marker: str) -> bool:
    return _closes(item.text, marker)


def _closes(text: str | None, marker: str) -> bool:
    found = _fence(text)
    return bool(
        found
        and not found.group("hint").strip(" \t")
        and found.group("marker")[0] == marker[0]
        and len(found.group("marker")) >= len(marker)
    )


def _fence(text: str | None) -> re.Match[str] | None:
    found = _FENCE.fullmatch(text or "")
    # CommonMark permits arbitrary info strings, including attributes and paths.
    # Backticks in a backtick info string instead indicate inline code.
    if found and found.group("marker").startswith("`") and "`" in found.group("hint"):
        return None
    return found


def _mono(item: NativeCodeSourceParagraph) -> bool:
    paragraph = item.element.get("paragraph")
    if not isinstance(paragraph, dict):
        return False
    parts = paragraph.get("elements")
    if not isinstance(parts, list):
        return False
    fonts = []
    for part in parts:
        if not isinstance(part, dict) or not isinstance(run := part.get("textRun"), dict):
            return False
        text = run.get("content")
        if not isinstance(text, str):
            return False
        if text.removesuffix("\n"):
            fonts.append(_font(run.get("textStyle", {})))
    return bool(fonts) and all(font is not None and is_code_font_family(font) for font in fonts)


def _font(value: JsonValue) -> str | None:
    if not isinstance(value, dict):
        return None
    family = value.get("weightedFontFamily", {})
    if not isinstance(family, dict) or set(family) - {"fontFamily", "weight"}:
        return None
    font = family.get("fontFamily", "")
    return font if isinstance(font, str) else None


def native_code_eligible(item: NativeCodeSourceParagraph, *, fenced: bool) -> bool:
    element = item.element
    if set(element) - {"startIndex", "endIndex", "paragraph"}:
        return False
    paragraph = element.get("paragraph")
    if not isinstance(paragraph, dict) or set(paragraph) - _PARAGRAPH_FIELDS:
        return False
    if not _paragraph_style_safe(paragraph.get("paragraphStyle", {})):
        return False
    start, end = element.get("startIndex"), element.get("endIndex")
    if type(start) is not int or type(end) is not int or start < 0 or end <= start:
        return False
    parts = paragraph.get("elements")
    return (
        isinstance(parts, list)
        and bool(parts)
        and _runs_safe(parts, start, end, fenced=fenced)
        and bool(item.text and item.text.endswith("\n"))
    )


def _paragraph_style_safe(value: JsonValue) -> bool:
    if not isinstance(value, dict) or set(value) - _PARAGRAPH_STYLE_FIELDS:
        return False
    if value.get("namedStyleType", "NORMAL_TEXT") != "NORMAL_TEXT" or not all(
        _known_nested(child) for child in value.values()
    ):
        return False
    shading = value.get("shading", {})
    return isinstance(shading, dict) and not set(shading) - {"backgroundColor"}


def _runs_safe(parts: list[JsonValue], start: int, end: int, *, fenced: bool) -> bool:
    cursor = start
    for value in parts:
        if not _safe_part(value, fenced=fenced):
            return False
        part = code_object(value)
        run = code_object(part["textRun"])
        text = code_string(run["content"])
        if part["startIndex"] != cursor or part["endIndex"] != cursor + code_units(text):
            return False
        cursor = code_index(part["endIndex"])
    return cursor == end


def _safe_part(value: JsonValue, *, fenced: bool) -> bool:
    if not isinstance(value, dict) or set(value) - _PART_FIELDS:
        return False
    if type(value.get("startIndex")) is not int or type(value.get("endIndex")) is not int:
        return False
    run = value.get("textRun")
    if not isinstance(run, dict) or set(run) - _RUN_FIELDS:
        return False
    text = run.get("content")
    if not isinstance(text, str) or not text:
        return False
    style = run.get("textStyle", {})
    if not _text_style_safe(style):
        return False
    font = _font(style)
    if font is None:
        return False
    if text == "\n":
        return not font or is_code_font_family(font) or font.casefold() in _FENCED_PROSE_FONTS
    return is_code_font_family(font) or (
        fenced and (not font or font.casefold() in _FENCED_PROSE_FONTS)
    )


def _text_style_safe(value: JsonValue) -> bool:
    return (
        isinstance(value, dict)
        and not set(value) - _TEXT_STYLE_FIELDS
        and value.get("baselineOffset", "NONE") == "NONE"
        and all(_known_nested(child) for child in value.values())
    )


def _text(element: NativeCodeRecord) -> str | None:
    paragraph = element.get("paragraph")
    if (
        not isinstance(paragraph, dict)
        or not isinstance(parts := paragraph.get("elements"), list)
        or not parts
    ):
        return None
    pieces = []
    for part in parts:
        if not isinstance(part, dict) or not isinstance(run := part.get("textRun"), dict):
            return None
        text = run.get("content")
        if not isinstance(text, str):
            return None
        pieces.append(text)
    return "".join(pieces)


def _known_nested(value: JsonValue) -> bool:
    match value:
        case dict():
            return not set(value) - _NESTED_STYLE_KEYS and all(
                _known_nested(child) for child in value.values()
            )
        case list():
            return all(_known_nested(child) for child in value)
        case _:
            return True


def code_bodies(raw: NativeCodeRecord) -> dict[DocsTabId, list[JsonValue]]:
    result: dict[DocsTabId, list[JsonValue]] = {}

    def visit(tabs: list[JsonValue]) -> None:
        for value in tabs:
            tab = code_object(value)
            properties = code_object(tab["tabProperties"])
            tab_id = DocsTabId(code_string(properties["tabId"]))
            if tab_id in result:
                msg = "Invalid native code tab identity"
                raise ValueError(msg)
            document_tab = code_object(tab["documentTab"])
            body = code_object(document_tab.get("body", {}))
            result[tab_id] = code_array(body.get("content", []))
            visit(code_array(tab.get("childTabs", [])))

    visit(code_array(raw.get("tabs", [])))
    return result


def code_parents(raw: NativeCodeRecord) -> str:
    values: list[JsonValue] = [raw.get("namedStyles")]

    def visit(tabs: list[JsonValue]) -> None:
        for value in tabs:
            tab = code_object(value)
            properties = code_object(tab["tabProperties"])
            document_tab = code_object(tab["documentTab"])
            values.append([properties["tabId"], document_tab.get("namedStyles")])
            visit(code_array(tab.get("childTabs", [])))

    visit(code_array(raw.get("tabs", [])))
    return hashlib.sha256(code_json(values).encode()).hexdigest()


def code_object(value: JsonValue) -> NativeCodeRecord:
    if not isinstance(value, dict):
        msg = "Expected native code JSON object"
        raise TypeError(msg)
    return value


def code_array(value: JsonValue) -> list[JsonValue]:
    if not isinstance(value, list):
        msg = "Expected native code JSON array"
        raise TypeError(msg)
    return value


def code_index(value: JsonValue) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        msg = "Expected native code integer position"
        raise TypeError(msg)
    return value


def code_string(value: JsonValue) -> str:
    if not isinstance(value, str):
        msg = "Expected native code text"
        raise TypeError(msg)
    return value


def code_color(hex_color: str) -> NativeCodeRecord:
    value = hex_color.removeprefix("#")
    rgb: NativeCodeRecord = {
        key: int(value[offset : offset + 2], 16) / 255
        for key, offset in (("red", 0), ("green", 2), ("blue", 4))
    }
    return {"color": {"rgbColor": rgb}}


def code_units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def code_json(value: JsonValue) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
