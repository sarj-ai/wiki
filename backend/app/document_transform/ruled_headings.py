from collections.abc import Mapping
from copy import deepcopy
from typing import NamedTuple

from pydantic import BaseModel, ConfigDict, Field, JsonValue, NonNegativeInt, PositiveInt

from app.document_transform.code_syntax import is_code_font_family
from app.document_transform.ir import (
    ARABIC_FONT_FAMILY,
    DOCS_CODE_BLOCK_BOUNDARY,
    arabic_letters_only,
    utf16_length,
)
from app.document_transform.readability_json import array, integer, obj
from app.identifiers import DocsTabId


type _Json = dict[str, JsonValue]

_RULE_KEY = "horizontalRule"
_HEADING_STYLES = frozenset(f"HEADING_{level}" for level in range(1, 7))
_TEXT_KEYS = ("weightedFontFamily", "fontSize", "foregroundColor", "bold")
_BODY_TEXT_KEYS = ("weightedFontFamily",)
_BODY_STYLE = "NORMAL_TEXT"
_PARAGRAPH_KEYS = ("spaceAbove", "spaceBelow", "lineSpacing", "keepWithNext", "keepLinesTogether")
_TEXT_DEFAULTS: _Json = {
    "weightedFontFamily": {"fontFamily": "Arial", "weight": 400},
    "bold": False,
    "fontSize": {"magnitude": 11, "unit": "PT"},
    "foregroundColor": {"color": {"rgbColor": {}}},
}
_PARAGRAPH_DEFAULTS: _Json = {
    "spaceAbove": {"unit": "PT"},
    "spaceBelow": {"unit": "PT"},
    "lineSpacing": 100,
    "keepWithNext": False,
    "keepLinesTogether": False,
}
_CHANNELS = ("red", "green", "blue")
_HEX_BASE = 16
_CHANNEL_MAX = 255
_COLOR_TOLERANCE = 0.0005
_DIMENSION_TOLERANCE = 0.05
_PROJECTION_ERRORS = (KeyError, IndexError, TypeError, ValueError)


class HeadingAnchor(NamedTuple):
    tab_id: DocsTabId
    start: NonNegativeInt


class RuledHeadingStyle(NamedTuple):
    family: str
    size_pt: PositiveInt
    color: str
    space_above_pt: NonNegativeInt
    space_below_pt: NonNegativeInt
    line_spacing: PositiveInt
    body: bool = False


class RuledHeadingTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tab_id: DocsTabId
    body_ordinal: NonNegativeInt = Field(strict=True)
    start: NonNegativeInt = Field(strict=True)
    end: PositiveInt = Field(strict=True)
    family: str = Field(min_length=1, max_length=100)
    size_pt: PositiveInt = Field(le=96, strict=True)
    color: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    space_above_pt: NonNegativeInt = Field(le=96, strict=True)
    space_below_pt: NonNegativeInt = Field(le=96, strict=True)
    line_spacing: PositiveInt = Field(ge=100, le=200, strict=True)
    source_element: dict[str, JsonValue]
    prefixed: bool = Field(default=True, strict=True)
    body: bool = Field(default=False, strict=True)

    @property
    def text_start(self) -> int:
        return self.start + 1 if self.prefixed else self.start


def plan_ruled_heading(
    document: _Json,
    tab_id: DocsTabId,
    content: list[JsonValue],
    ordinal: int,
    style: RuledHeadingStyle,
) -> RuledHeadingTarget | None:
    element = obj(content[ordinal])
    prefixed = _starts_with_boundary(element, body=style.body)
    runs = _ruled_text_runs(element, prefixed=prefixed, body=style.body)
    if (
        runs is None
        or not _position_known(content, ordinal)
        or not (prefixed or _plain_arabic_heading(runs, style))
        or (style.body and not (prefixed and _inherits_font(runs)))
    ):
        return None
    target = RuledHeadingTarget(
        tab_id=tab_id,
        body_ordinal=ordinal,
        start=integer(element["startIndex"]),
        end=integer(element["endIndex"]) - 1,
        family=style.family,
        size_pt=style.size_pt,
        color=style.color,
        space_above_pt=style.space_above_pt,
        space_below_pt=style.space_below_pt,
        line_spacing=style.line_spacing,
        source_element=deepcopy(element),
        prefixed=prefixed,
        body=style.body,
    )
    if target.text_start >= target.end:
        return None
    try:
        project_ruled_headings(deepcopy(document), (target,), applied=True)
    except _PROJECTION_ERRORS:
        return target
    return None


def ruled_heading_requests(target: RuledHeadingTarget) -> list[_Json]:
    text_range: _Json = {
        "tabId": target.tab_id,
        "startIndex": target.text_start,
        "endIndex": target.end,
    }
    if target.body:
        return [
            {
                "updateTextStyle": {
                    "range": text_range,
                    "textStyle": {"weightedFontFamily": {"fontFamily": target.family}},
                    "fields": "weightedFontFamily",
                }
            }
        ]
    return [
        {
            "updateTextStyle": {
                "range": deepcopy(text_range),
                "textStyle": {
                    "weightedFontFamily": {"fontFamily": target.family},
                    "fontSize": {"magnitude": target.size_pt, "unit": "PT"},
                    "foregroundColor": _rgb_color(target.color),
                    "bold": True,
                },
                "fields": ",".join(_TEXT_KEYS),
            }
        },
        {
            "updateParagraphStyle": {
                "range": deepcopy(text_range),
                "paragraphStyle": {
                    "spaceAbove": {"magnitude": target.space_above_pt, "unit": "PT"},
                    "spaceBelow": {"magnitude": target.space_below_pt, "unit": "PT"},
                    "lineSpacing": target.line_spacing,
                    "keepWithNext": True,
                    "keepLinesTogether": True,
                },
                "fields": ",".join(_PARAGRAPH_KEYS),
            }
        },
    ]


def project_ruled_headings(
    document: _Json, targets: tuple[RuledHeadingTarget, ...], *, applied: bool
) -> None:
    if len({(target.tab_id, target.body_ordinal) for target in targets}) != len(targets):
        raise ValueError
    tabs = _tabs(document)
    for target in targets:
        element = ruled_heading_element(tabs, target)
        paragraph = obj(element["paragraph"])
        if (
            element.get("startIndex") != target.start
            or element.get("endIndex") != target.end + 1
            or _ruled_text_runs(element, prefixed=target.prefixed, body=target.body) is None
        ):
            raise ValueError
        named = _named_styles(document, target.tab_id)
        paragraph_style = obj(paragraph.setdefault("paragraphStyle", {}))
        chain = _named_chain(named, paragraph_style, "paragraphStyle")
        expected_layout = _expected_layout(target)
        for key in () if target.body else _PARAGRAPH_KEYS:
            value = paragraph_style.pop(key, None)
            if applied and not _matches(
                _effective(key, value, chain, _PARAGRAPH_DEFAULTS), expected_layout[key]
            ):
                raise ValueError
        text_chain = _named_chain(named, paragraph_style, "textStyle")
        paragraph["elements"] = _canonical_parts(
            array(paragraph["elements"]), target, text_chain, applied=applied
        )


def ruled_heading_element(tabs: Mapping[DocsTabId, _Json], target: RuledHeadingTarget) -> _Json:
    return obj(array(obj(tabs[target.tab_id]["body"])["content"])[target.body_ordinal])


def _canonical_parts(
    parts: list[JsonValue], target: RuledHeadingTarget, chain: list[_Json], *, applied: bool
) -> list[JsonValue]:
    expected = _expected_text(target)
    merged: list[_Json] = [deepcopy(obj(part)) for part in parts[: int(target.prefixed)]]
    for value in parts[int(target.prefixed) :]:
        part = deepcopy(obj(value))
        run = obj(part["textRun"])
        style = obj(run.setdefault("textStyle", {}))
        visible = str(run["content"]) != "\n"
        for key in _BODY_TEXT_KEYS if target.body else _TEXT_KEYS:
            observed = style.pop(key, None)
            if applied and visible and not _text_value_matches(key, observed, chain, expected[key]):
                raise ValueError
        previous = merged[-1].get("textRun") if merged else None
        if isinstance(previous, dict) and previous.get("textStyle") == style:
            previous["content"] = str(previous["content"]) + str(run["content"])
            merged[-1]["endIndex"] = part["endIndex"]
        else:
            merged.append(part)
    return list(merged)


def _text_value_matches(
    key: str, observed: JsonValue, chain: list[_Json], expected: JsonValue
) -> bool:
    effective = _effective(key, observed, chain, _TEXT_DEFAULTS)
    if key == "weightedFontFamily":
        return isinstance(effective, dict) and effective.get("fontFamily") == obj(expected).get(
            "fontFamily"
        )
    return _matches(effective, expected)


def _expected_text(target: RuledHeadingTarget) -> _Json:
    return {
        "weightedFontFamily": {"fontFamily": target.family},
        "fontSize": {"magnitude": target.size_pt, "unit": "PT"},
        "foregroundColor": _rgb_color(target.color),
        "bold": True,
    }


def _expected_layout(target: RuledHeadingTarget) -> _Json:
    return {
        "spaceAbove": {"magnitude": target.space_above_pt, "unit": "PT"},
        "spaceBelow": {"magnitude": target.space_below_pt, "unit": "PT"},
        "lineSpacing": target.line_spacing,
        "keepWithNext": True,
        "keepLinesTogether": True,
    }


def _effective(key: str, observed: JsonValue, chain: list[_Json], defaults: _Json) -> JsonValue:
    if observed is not None:
        return observed
    for style in reversed(chain):
        if (value := style.get(key)) is not None:
            return value
    return defaults.get(key)


def _heading_parts(element: _Json, *, body: bool) -> list[JsonValue] | None:
    paragraph = element.get("paragraph")
    if not isinstance(paragraph, dict) or "bullet" in paragraph:
        return None
    style = paragraph.get("paragraphStyle")
    parts = paragraph.get("elements")
    if not isinstance(style, dict) or not isinstance(parts, list):
        return None
    named = style.get("namedStyleType")
    if named == _BODY_STYLE if body else named in _HEADING_STYLES:
        return parts
    return None


def _starts_with_boundary(element: _Json, *, body: bool) -> bool:
    parts = _heading_parts(element, body=body)
    return parts is not None and bool(parts) and _leading_boundary(parts[0])


def _inherits_font(runs: list[_Json]) -> bool:
    return all(
        "weightedFontFamily" not in (style := obj(run.get("textStyle", {})))
        and style.get("bold") is not True
        for run in runs
    )


def _plain_arabic_heading(runs: list[_Json], style: RuledHeadingStyle) -> bool:
    visible = [run for run in runs if str(run["content"]) != "\n"]
    text = "".join(str(run["content"]) for run in visible)
    return (
        style.family == ARABIC_FONT_FAMILY
        and arabic_letters_only(text)
        and all(run.get("textStyle", {}) == visible[0].get("textStyle", {}) for run in visible)
    )


def _ruled_text_runs(element: _Json, *, prefixed: bool, body: bool) -> list[_Json] | None:
    parts = _heading_parts(element, body=body)
    if (
        parts is None
        or not parts[int(prefixed) :]
        or (prefixed and not _leading_boundary(parts[0]))
    ):
        return None
    runs = [_plain_run(part) for part in parts[int(prefixed) :]]
    if any(run is None for run in runs):
        return None
    texts = [str(run["content"]) for run in runs if run is not None]
    if not "".join(texts).strip() or not texts[-1].endswith("\n"):
        return None
    return [run for run in runs if run is not None]


def _leading_boundary(part: JsonValue) -> bool:
    if not isinstance(part, dict):
        return False
    if set(part) == {"startIndex", "endIndex", _RULE_KEY}:
        return True
    run = part.get("textRun")
    return (
        set(part) == {"startIndex", "endIndex", "textRun"}
        and isinstance(run, dict)
        and run.get("content") == DOCS_CODE_BLOCK_BOUNDARY
        and "link" not in obj(run.get("textStyle", {}))
        and integer(part["endIndex"]) - integer(part["startIndex"]) == 1
    )


def _plain_run(part: JsonValue) -> _Json | None:
    if not isinstance(part, dict) or set(part) != {"startIndex", "endIndex", "textRun"}:
        return None
    run = part["textRun"]
    if not isinstance(run, dict) or not isinstance(run.get("content"), str):
        return None
    style = run.get("textStyle", {})
    if not isinstance(style, dict) or "link" in style:
        return None
    font = str(obj(style.get("weightedFontFamily", {})).get("fontFamily", ""))
    if is_code_font_family(font) or "mono" in font.casefold():
        return None
    content = str(run["content"])
    if integer(part["endIndex"]) - integer(part["startIndex"]) != utf16_length(content):
        return None
    return run


def _position_known(content: list[JsonValue], ordinal: int) -> bool:
    element = obj(content[ordinal])
    start, end = element.get("startIndex"), element.get("endIndex")
    if type(start) is not int or type(end) is not int:
        return False
    before = [obj(value).get("endIndex") for value in content[:ordinal]]
    after = [obj(value).get("startIndex") for value in content[ordinal + 1 :]]
    return all(type(value) is int and value <= start for value in before) and all(
        type(value) is int and value >= end for value in after
    )


def _named_chain(named: Mapping[str, _Json], paragraph_style: _Json, kind: str) -> list[_Json]:
    name = str(paragraph_style.get("namedStyleType", "NORMAL_TEXT"))
    return [
        obj(named.get("NORMAL_TEXT", {}).get(kind, {})),
        obj(named.get(name, {}).get(kind, {})),
    ]


def _named_styles(document: _Json, tab_id: DocsTabId) -> dict[str, _Json]:
    named = obj(
        _tabs(document).get(tab_id, {}).get("namedStyles") or document.get("namedStyles") or {}
    )
    return {
        str(obj(value).get("namedStyleType")): obj(value)
        for value in array(named.get("styles", []))
    }


def _tabs(document: _Json) -> dict[DocsTabId, _Json]:
    result: dict[DocsTabId, _Json] = {}
    pending = list(array(document["tabs"]))
    while pending:
        tab = obj(pending.pop(0))
        identifier = obj(tab["tabProperties"])["tabId"]
        if not isinstance(identifier, str) or not identifier or identifier in result:
            raise ValueError
        result[DocsTabId(identifier)] = obj(tab["documentTab"])
        pending.extend(array(tab.get("childTabs", [])))
    return result


def _rgb_color(value: str) -> _Json:
    normalized = value.removeprefix("#")
    rgb: _Json = {
        key: int(normalized[index : index + 2], _HEX_BASE) / _CHANNEL_MAX
        for index, key in zip((0, 2, 4), _CHANNELS, strict=True)
    }
    return {"color": {"rgbColor": rgb}}


def _matches(observed: JsonValue, expected: JsonValue) -> bool:
    if isinstance(expected, dict):
        if not isinstance(observed, dict):
            return False
        return all(
            _matches(observed.get(key, _missing_number(value)), value)
            for key, value in expected.items()
        )
    if isinstance(expected, bool) or not isinstance(expected, (int, float)):
        return observed == expected
    if isinstance(observed, bool) or not isinstance(observed, (int, float)):
        return False
    tolerance = _COLOR_TOLERANCE if isinstance(expected, float) else _DIMENSION_TOLERANCE
    return abs(observed - expected) < tolerance


def _missing_number(value: JsonValue) -> JsonValue:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return 0.0 if isinstance(value, float) else 0
