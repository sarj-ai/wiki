from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, replace
import hashlib
from itertools import pairwise
import json
import re
from typing import Literal, NamedTuple
import unicodedata

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    NonNegativeFloat,
    NonNegativeInt,
    PositiveFloat,
    PositiveInt,
    ValidationError,
)

from app.document_transform.brand_manifest import CURRENT_BRAND_MANIFEST
from app.document_transform.ir import (
    ARABIC_FONT_FAMILY,
    DOCS_CODE_BLOCK_BOUNDARY,
    MAX_DOC_TABS,
    font_safe_baseline,
    has_arabic_letter,
    utf16_length,
)
from app.document_transform.native_code_source import (
    RESTORED_CODE_FONT,
    lost_code_font_lines,
    native_code_groups,
)
from app.document_transform.native_fonts.context import resolve_native_font_values
from app.document_transform.native_pasted_tables import (
    CellPosition,
    PastedText,
    is_border_docs_keeps_inside_pasted_merge,
    widths_fitted_to_text,
    without_pasted_styles,
)
from app.document_transform.readability_geometry import pageless_tab, readable_table_width
from app.document_transform.readability_json import array, integer, obj, plain_text
from app.document_transform.ruled_headings import (
    HeadingAnchor,
    RuledHeadingStyle,
    RuledHeadingTarget,
    plan_ruled_heading,
    project_ruled_headings,
    ruled_heading_element,
    ruled_heading_requests,
)
from app.document_transform.table_contrast import table_text_has_readable_contrast
from app.document_transform.table_layout import (
    fitted_table_column_widths,
    missing_table_value,
    numeric_table_value,
)
from app.identifiers import DocsTabId


type _Json = dict[str, JsonValue]

TABLE_FONT_FAMILY = CURRENT_BRAND_MANIFEST.document.font_family
TABLE_FONT_SIZE_PT = CURRENT_BRAND_MANIFEST.document.table_size_pt or 10
TABLE_LINE_SPACING_PERCENT = CURRENT_BRAND_MANIFEST.document.line_spacing_percent
_WHOLE_ROW_MAX_CELL_CHARS = 400
_SAME_CELL_GAP = 1
_NEXT_CELL_GAP = 2
_NEXT_ROW_GAP = 3
_BODY_SPACE_BELOW_PT = CURRENT_BRAND_MANIFEST.document.paragraph_space_below_pt
_LIST_SPACE_BELOW_PT = CURRENT_BRAND_MANIFEST.document.list_space_below_pt or 0
_LIST_CLOSER_SPACE_BELOW_PT = max(_LIST_SPACE_BELOW_PT, _BODY_SPACE_BELOW_PT)
_SINGLE_LINE_SPACING_PERCENT = 100
_COLORS = CURRENT_BRAND_MANIFEST.colors
_BORDER_WIDTH_PT = 0.5
_PADDING_VERTICAL_PT = 4
_PADDING_HORIZONTAL_PT = 6
_DOCS_DEFAULT_PADDING_PT = 5.0
_MAX_COLUMNS = 20
_MAX_TARGETS = 2500
_MAX_RUNS = 20_000
_COLOR_TOLERANCE = 0.0005
_HEX_BASE = 16
_CHANNEL_MAX = 255
_DIMENSION_TOLERANCE = 0.05
_TWIPS_PER_POINT = 20
_MIN_WIDTH_CHANGE_TWIPS = 200
_PLAN_ERRORS = (KeyError, IndexError, TypeError, ValueError)
_NUMBER_ALIGNMENT = "END"
_MIN_NUMBER_CELLS = 2
_PER_UNIT = re.compile(r"(?P<amount>.+?)[ \u00a0]*/[ \u00a0]*[A-Za-z]{1,12}")
_DURATION_PART = r"\d+(?:\.\d+)?[ \u00a0]?(?:d|h|hr|hrs|m|min|mins|s|sec|secs|ms)"
_COMPOUND_DURATION = re.compile(
    rf"{_DURATION_PART}(?:[ \u00a0]+{_DURATION_PART}){{1,2}}", re.IGNORECASE
)
_POINT_CHANGE = re.compile(r"(?P<amount>[+−-][ \u00a0]?\d+(?:\.\d+)?)[ \u00a0]?(?:pts?|pp|bps?)")
_PROOF_ERRORS = (*_PLAN_ERRORS, AttributeError)
_STYLE_KEYS = frozenset(
    {
        "backgroundColor",
        "baselineOffset",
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
_CELL_KEYS = frozenset(
    {
        "backgroundColor",
        "columnSpan",
        "contentAlignment",
        "paddingBottom",
        "paddingLeft",
        "paddingRight",
        "paddingTop",
        "rowSpan",
    }
)
_MAX_TITLE_CHARACTERS = 120
_MIN_TITLE_SIZE_PT = 14
_TITLE_BLOCKING_KEYS = frozenset({"foregroundColor", "backgroundColor", "link", "smallCaps"})
_SPACER_SIZE_PT = 1
_SPACER_ZERO_KEYS = ("indentFirstLine", "indentStart", "spaceAbove", "spaceBelow")
_SPACER_STYLE_KEYS = frozenset({"direction", "namedStyleType", *_SPACER_ZERO_KEYS})
_CODE_BLOCK_RUN_KEYS = frozenset({"weightedFontFamily", "bold", "italic"})
_CODE_BLOCK_STYLE_KEYS = ("keepLinesTogether", "shading")
_PADDING_KEYS = ("paddingTop", "paddingBottom", "paddingLeft", "paddingRight")
_BORDER_KEYS = ("borderTop", "borderBottom", "borderLeft", "borderRight")
_CODE_TOKENS = (
    "mono",
    "courier",
    "consolas",
    "menlo",
    "code",
    "math",
    "symbol",
    "monaco",
    "andale",
    "cascadia",
    "inconsolata",
    "lucida console",
)


class _ColumnWidth(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    magnitude: PositiveFloat = Field(allow_inf_nan=False)
    unit: Literal["PT"]


class _ColumnProperties(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    width_type: Literal["FIXED_WIDTH", "EVENLY_DISTRIBUTED"] = Field(alias="widthType")
    width: _ColumnWidth | None = None


class _TableColumns(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    columns: tuple[_ColumnProperties, ...] = Field(default=(), alias="tableColumnProperties")


class TableRunRange(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    start: NonNegativeInt = Field(strict=True)
    end: PositiveInt = Field(strict=True)
    font: bool = Field(strict=True)
    header: bool = Field(strict=True)
    color: bool = Field(strict=True)
    bold: bool | None = Field(default=None, strict=True)
    family: Literal["Tajawal"] | None = None


class _TableParagraph(BaseModel):
    """One table paragraph whose visible text receives planned text styles."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tab_id: DocsTabId
    body_ordinal: NonNegativeInt = Field(strict=True)
    row: NonNegativeInt = Field(strict=True)
    cell: NonNegativeInt = Field(strict=True)
    paragraph: NonNegativeInt = Field(strict=True)
    start: NonNegativeInt = Field(strict=True)
    end: NonNegativeInt = Field(strict=True)
    header: bool = Field(strict=True)
    runs: tuple[TableRunRange, ...] = Field(max_length=_MAX_RUNS)
    residual_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    line_spacing: bool = Field(default=False, strict=True)
    align_end: bool = Field(default=False, strict=True)


class TableFontParagraph(_TableParagraph):
    font: Literal[True] = True
    weight: int = Field(ge=100, le=900, multiple_of=100, strict=True)


class TableKeptFontParagraph(_TableParagraph):
    font: Literal[False] = False
    weight: None = None


type TableFontTarget = TableFontParagraph | TableKeptFontParagraph


@dataclass(frozen=True, slots=True)
class _LineSpacingSpan:
    first: TableFontTarget
    last: TableFontTarget


class TableStyleTarget(BaseModel):
    """One table whose cells receive brand borders, padding and header shading."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tab_id: DocsTabId
    body_ordinal: NonNegativeInt = Field(strict=True)
    start: NonNegativeInt = Field(strict=True)
    rows: PositiveInt = Field(strict=True)
    columns: PositiveInt = Field(le=_MAX_COLUMNS, strict=True)
    header_rows: NonNegativeInt = Field(strict=True)
    widths: tuple[PositiveInt, ...] = Field(default=(), max_length=_MAX_COLUMNS)
    pasted_widths: tuple[PositiveInt, ...] = Field(default=(), max_length=_MAX_COLUMNS)
    whole_rows: tuple[NonNegativeInt, ...] = Field(default=(), max_length=_MAX_TARGETS)


class ListFontTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tab_id: DocsTabId
    body_ordinal: NonNegativeInt = Field(strict=True)
    start: NonNegativeInt = Field(strict=True)
    end: PositiveInt = Field(strict=True)
    weight: int = Field(ge=100, le=900, multiple_of=100, strict=True)
    runs: tuple[TableRunRange, ...] = Field(min_length=1, max_length=_MAX_RUNS)
    bold_terminator: bool = False
    source_element: dict[str, JsonValue] | None = None
    space_below: NonNegativeInt | None = Field(default=None, le=_LIST_CLOSER_SPACE_BELOW_PT)


class ScriptParagraphTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tab_id: DocsTabId
    body_ordinal: NonNegativeInt = Field(strict=True)
    start: NonNegativeInt = Field(strict=True)
    end: PositiveInt = Field(strict=True)
    weight: int = Field(ge=100, le=900, multiple_of=100, strict=True)
    runs: tuple[TableRunRange, ...] = Field(min_length=1, max_length=_MAX_RUNS)
    bold_terminator: bool = False
    source_element: dict[str, JsonValue]
    layout: bool = True
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")


class CodeBlockTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tab_id: DocsTabId
    body_ordinal: NonNegativeInt = Field(strict=True)
    start: NonNegativeInt = Field(strict=True)
    end: PositiveInt = Field(strict=True)
    shade: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    source_element: dict[str, JsonValue]
    restore_font: bool = Field(default=False, strict=True)


class BlankSpacerTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tab_id: DocsTabId
    body_ordinal: NonNegativeInt = Field(strict=True)
    start: NonNegativeInt = Field(strict=True)
    end: PositiveInt = Field(strict=True)
    source_element: dict[str, JsonValue]


class TableFontPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal[2] = 2
    tables: tuple[TableStyleTarget, ...] = Field(default=(), max_length=_MAX_TARGETS)
    targets: tuple[TableFontTarget, ...] = Field(max_length=_MAX_TARGETS)
    lists: tuple[ListFontTarget, ...] = Field(default=(), max_length=_MAX_TARGETS)
    paragraphs: tuple[ScriptParagraphTarget, ...] = Field(default=(), max_length=_MAX_TARGETS)
    headings: tuple[RuledHeadingTarget, ...] = Field(default=(), max_length=_MAX_TARGETS)
    code_blocks: tuple[CodeBlockTarget, ...] = Field(default=(), max_length=_MAX_TARGETS)
    blank_spacers: tuple[BlankSpacerTarget, ...] = Field(default=(), max_length=_MAX_TARGETS)
    inventory_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    parents_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    skipped_paragraphs: NonNegativeInt = Field(le=100_000, strict=True)


class _CellParagraph(NamedTuple):
    row: NonNegativeInt
    cell: NonNegativeInt
    ordinal: NonNegativeInt
    element: _Json


@dataclass(frozen=True, slots=True)
class _PlannedTable:
    table: TableStyleTarget
    targets: tuple[TableFontTarget, ...]


class _Segment(NamedTuple):
    start: NonNegativeInt
    end: PositiveInt
    content: str
    style: _Json
    terminator: bool


def plan_table_fonts(
    document: _Json,
    list_starts: frozenset[tuple[DocsTabId, int]] = frozenset(),
    script_starts: frozenset[tuple[DocsTabId, int]] = frozenset(),
    heading_styles: Mapping[HeadingAnchor, RuledHeadingStyle] | None = None,
    authored_size_starts: frozenset[tuple[DocsTabId, int]] = frozenset(),
    *,
    code_block_starts: frozenset[tuple[DocsTabId, int]] = frozenset(),
    script_list_starts: frozenset[tuple[DocsTabId, int]] = frozenset(),
) -> TableFontPlan:
    tables: list[TableStyleTarget] = []
    targets: list[TableFontTarget] = []
    skipped = 0
    for tab_id, tab in _tabs(document).items():
        content = array(obj(tab.get("body", {})).get("content", []))
        for ordinal, value in enumerate(content):
            element = obj(value)
            if "table" not in element:
                continue
            count = _paragraph_count(element)
            planned = _plan_table(document, tab_id, content, ordinal)
            if planned is None:
                skipped += count
                continue
            tables.append(planned.table)
            targets.extend(planned.targets)
            skipped += count - sum(1 for target in planned.targets if target.font)
    proof_tables, proof_targets = tuple(tables), tuple(targets)
    proof_lists = (
        *_list_targets(document, list_starts),
        *_body_targets(document, script_list_starts, _plan_script_list_item),
    )
    proof_paragraphs = (
        *_body_targets(document, script_starts, _plan_script_paragraph),
        *_body_targets(document, authored_size_starts, _plan_authored_size_paragraph),
    )
    proof_headings = _heading_targets(document, heading_styles or {})
    proof_code = _code_block_targets(document, code_block_starts)
    proof_blanks = _blank_spacer_targets(
        document, frozenset((target.tab_id, target.body_ordinal) for target in proof_code)
    )
    projected = _project(document, proof_tables, proof_targets, applied=False)
    _project_lists(projected, proof_lists, applied=False)
    _project_script_paragraphs(projected, proof_paragraphs, applied=False)
    project_ruled_headings(projected, proof_headings, applied=False)
    _project_code_blocks(projected, proof_code, applied=False)
    _project_blank_spacers(projected, proof_blanks, applied=False)
    return TableFontPlan(
        tables=proof_tables,
        targets=proof_targets,
        lists=proof_lists,
        paragraphs=proof_paragraphs,
        headings=proof_headings,
        code_blocks=proof_code,
        blank_spacers=proof_blanks,
        inventory_sha256=_inventory(
            projected,
            proof_lists,
            proof_paragraphs,
            proof_headings,
            proof_code,
            blank_spacers=proof_blanks,
        ),
        parents_sha256=_parents(document),
        skipped_paragraphs=skipped,
    )


def project_table_fonts(
    document: _Json, plan: TableFontPlan, *, applied: bool = False
) -> _Json | None:
    try:
        result = _project(document, plan.tables, plan.targets, applied=applied)
        _project_body_targets(result, plan, applied=applied)
        parents = _parents(document)
        inventory = _inventory(
            result,
            plan.lists,
            plan.paragraphs,
            plan.headings,
            plan.code_blocks,
            blank_spacers=plan.blank_spacers,
        )
    except _PROOF_ERRORS:
        return None
    if parents != plan.parents_sha256 or inventory != plan.inventory_sha256:
        return None
    return result


def _project_body_targets(result: _Json, plan: TableFontPlan, *, applied: bool) -> None:
    _project_lists(result, plan.lists, applied=applied)
    _project_script_paragraphs(result, plan.paragraphs, applied=applied)
    project_ruled_headings(result, plan.headings, applied=applied)
    _project_code_blocks(result, plan.code_blocks, applied=applied)
    _project_blank_spacers(result, plan.blank_spacers, applied=applied)


def table_font_requests(plan: TableFontPlan) -> list[_Json]:
    requests: list[_Json] = []
    for table in plan.tables:
        for row in range(table.rows):
            style = _cell_style(header=row < table.header_rows)
            requests.append(
                {
                    "updateTableCellStyle": {
                        "tableRange": {
                            "tableCellLocation": {
                                "tableStartLocation": {"index": table.start, "tabId": table.tab_id},
                                "rowIndex": row,
                                "columnIndex": 0,
                            },
                            "rowSpan": 1,
                            "columnSpan": table.columns,
                        },
                        "tableCellStyle": style,
                        "fields": ",".join(style),
                    }
                }
            )
        requests.extend(_column_width_requests(table))
        requests.extend(_whole_row_requests(table))
    for target in plan.targets:
        requests.extend(_run_request(target, run) for run in target.runs)
    requests.extend(_line_spacing_request(span) for span in _line_spacing_spans(plan.targets))
    requests.extend(_align_end_request(target) for target in plan.targets if target.align_end)
    requests.extend(_body_requests(plan))
    return requests


def _body_requests(plan: TableFontPlan) -> list[_Json]:
    requests: list[_Json] = []
    for item in plan.lists:
        requests.extend(_body_text_style_requests(item))
        if item.space_below is not None:
            requests.append(_list_spacing_request(item, item.space_below))
    for paragraph in plan.paragraphs:
        requests.extend(_body_text_style_requests(paragraph))
        if paragraph.layout:
            requests.append(_script_layout_request(paragraph))
    for heading in plan.headings:
        requests.extend(ruled_heading_requests(heading))
    for block in _adjacent_restored_code(plan.code_blocks):
        requests.extend(_code_block_requests(block))
    requests.extend(_blank_spacer_request(blank) for blank in plan.blank_spacers)
    return requests


def _adjacent_restored_code(targets: tuple[CodeBlockTarget, ...]) -> list[CodeBlockTarget]:
    merged: list[CodeBlockTarget] = []
    for target in targets:
        previous = merged[-1] if merged else None
        if (
            previous is not None
            and previous.restore_font
            and target.restore_font
            and (previous.tab_id, previous.end + 1) == (target.tab_id, target.start)
        ):
            merged[-1] = previous.model_copy(update={"end": target.end})
        else:
            merged.append(target)
    return merged


def _code_block_requests(target: CodeBlockTarget) -> list[_Json]:
    block: _Json = {
        "tabId": target.tab_id,
        "startIndex": target.start,
        "endIndex": max(target.end, target.start + 1),
    }
    style: _Json = {
        "keepLinesTogether": True,
        "shading": {"backgroundColor": _rgb_color(target.shade)},
    }
    fields = "keepLinesTogether,shading.backgroundColor"
    if not target.restore_font:
        return [
            {"updateParagraphStyle": {"range": block, "paragraphStyle": style, "fields": fields}}
        ]
    return [
        {
            "updateParagraphStyle": {
                "range": block,
                "paragraphStyle": {**style, "alignment": "START"},
                "fields": f"{fields},alignment",
            }
        },
        {
            "updateTextStyle": {
                "range": block,
                "textStyle": {"weightedFontFamily": RESTORED_CODE_FONT},
                "fields": "weightedFontFamily",
            }
        },
    ]


def _script_layout_request(target: ScriptParagraphTarget) -> _Json:
    return {
        "updateParagraphStyle": {
            "range": {"tabId": target.tab_id, "startIndex": target.start, "endIndex": target.end},
            "paragraphStyle": {
                "lineSpacing": TABLE_LINE_SPACING_PERCENT,
                "spaceBelow": {"magnitude": _BODY_SPACE_BELOW_PT, "unit": "PT"},
            },
            "fields": "lineSpacing,spaceBelow",
        }
    }


def _list_spacing_request(target: ListFontTarget, space_below: int) -> _Json:
    return {
        "updateParagraphStyle": {
            "range": {"tabId": target.tab_id, "startIndex": target.start, "endIndex": target.end},
            "paragraphStyle": {"spaceBelow": {"magnitude": space_below, "unit": "PT"}},
            "fields": "spaceBelow",
        }
    }


def script_font_proof_document(document: _Json, plan: TableFontPlan, *, applied: bool) -> _Json:
    restored = [
        *(
            (target.tab_id, target.body_ordinal, target.source_element)
            for target in plan.paragraphs
        ),
        *((target.tab_id, target.body_ordinal, target.source_element) for target in plan.headings),
        *(
            (target.tab_id, target.body_ordinal, target.source_element)
            for target in plan.code_blocks
        ),
        *(
            (target.tab_id, target.body_ordinal, target.source_element)
            for target in plan.blank_spacers
        ),
        *(
            (target.tab_id, target.body_ordinal, target.source_element)
            for target in plan.lists
            if target.source_element is not None
        ),
    ]
    if not restored or project_table_fonts(document, plan, applied=applied) is None:
        return document
    result = deepcopy(document)
    tabs = _tabs(result)
    for tab_id, ordinal, source in restored:
        content = array(obj(tabs[tab_id]["body"])["content"])
        content[ordinal] = deepcopy(source)
    return result


def _column_width_requests(table: TableStyleTarget) -> list[_Json]:
    return [
        {
            "updateTableColumnProperties": {
                "tableStartLocation": {"index": table.start, "tabId": table.tab_id},
                "columnIndices": [column],
                "tableColumnProperties": {
                    "widthType": "FIXED_WIDTH",
                    "width": {"magnitude": width / _TWIPS_PER_POINT, "unit": "PT"},
                },
                "fields": "widthType,width",
            }
        }
        for column, width in enumerate(table.widths)
    ]


def _whole_row_requests(table: TableStyleTarget) -> list[_Json]:
    if not table.whole_rows:
        return []
    return [
        {
            "updateTableRowStyle": {
                "tableStartLocation": {"index": table.start, "tabId": table.tab_id},
                "rowIndices": list(table.whole_rows),
                "tableRowStyle": {"preventOverflow": True},
                "fields": "preventOverflow",
            }
        }
    ]


def _body_text_style_requests(target: ListFontTarget | ScriptParagraphTarget) -> list[_Json]:
    requests = [_list_run_request(target, run) for run in target.runs]
    if target.bold_terminator and target.runs[-1].bold is not True:
        requests.append(
            {
                "updateTextStyle": {
                    "range": {
                        "tabId": target.tab_id,
                        "startIndex": target.end,
                        "endIndex": target.end + 1,
                    },
                    "textStyle": {"bold": True},
                    "fields": "bold",
                }
            }
        )
    return requests


def _list_run_request(target: ListFontTarget | ScriptParagraphTarget, run: TableRunRange) -> _Json:
    text_style: _Json = {
        "weightedFontFamily": {
            "fontFamily": run.family or TABLE_FONT_FAMILY,
            "weight": target.weight,
        }
    }
    if run.bold is not None:
        text_style["bold"] = run.bold
    if isinstance(target, ScriptParagraphTarget) and target.color is not None:
        text_style["foregroundColor"] = _rgb_color(target.color)
    return {
        "updateTextStyle": {
            "range": {"tabId": target.tab_id, "startIndex": run.start, "endIndex": run.end},
            "textStyle": text_style,
            "fields": ",".join(text_style),
        }
    }


def table_font_proof_matches(document: _Json | None, plan: TableFontPlan, *, applied: bool) -> bool:
    return document is not None and project_table_fonts(document, plan, applied=applied) is not None


def _line_spacing_spans(targets: tuple[TableFontTarget, ...]) -> list[_LineSpacingSpan]:
    spans: list[_LineSpacingSpan] = []
    for target in targets:
        if not target.line_spacing:
            continue
        if spans and _next_cell_paragraph(spans[-1].last, target):
            spans[-1] = replace(spans[-1], last=target)
        else:
            spans.append(_LineSpacingSpan(first=target, last=target))
    return spans


def _next_cell_paragraph(previous: TableFontTarget, target: TableFontTarget) -> bool:
    same_table = (previous.tab_id, previous.body_ordinal) == (target.tab_id, target.body_ordinal)
    return same_table and _structural_gap(previous, target) == target.start - previous.end


def _structural_gap(previous: TableFontTarget, target: TableFontTarget) -> int | None:
    same_row = target.row == previous.row
    if same_row and target.cell == previous.cell:
        return _SAME_CELL_GAP if target.paragraph == previous.paragraph + 1 else None
    if target.paragraph != 0:
        return None
    if same_row and target.cell == previous.cell + 1:
        return _NEXT_CELL_GAP
    return _NEXT_ROW_GAP if target.row == previous.row + 1 and target.cell == 0 else None


def _line_spacing_request(span: _LineSpacingSpan) -> _Json:
    return {
        "updateParagraphStyle": {
            "range": {
                "tabId": span.first.tab_id,
                "startIndex": span.first.start,
                "endIndex": span.last.end,
            },
            "paragraphStyle": {"lineSpacing": TABLE_LINE_SPACING_PERCENT},
            "fields": "lineSpacing",
        }
    }


def _align_end_request(target: TableFontTarget) -> _Json:
    return {
        "updateParagraphStyle": {
            "range": {"tabId": target.tab_id, "startIndex": target.start, "endIndex": target.end},
            "paragraphStyle": {"alignment": _NUMBER_ALIGNMENT},
            "fields": "alignment",
        }
    }


def _run_request(target: TableFontTarget, run: TableRunRange) -> _Json:
    text_style: _Json = {}
    if run.font:
        text_style["weightedFontFamily"] = {
            "fontFamily": run.family or TABLE_FONT_FAMILY,
            "weight": target.weight,
        }
        text_style["fontSize"] = {"magnitude": TABLE_FONT_SIZE_PT, "unit": "PT"}
    if run.header:
        text_style["bold"] = True
    elif run.font and run.bold is not None:
        text_style["bold"] = run.bold
    if run.color:
        text_style["foregroundColor"] = _rgb_color(_COLORS.tint_foreground)
    return {
        "updateTextStyle": {
            "range": {"tabId": target.tab_id, "startIndex": run.start, "endIndex": run.end},
            "textStyle": text_style,
            "fields": ",".join(text_style),
        }
    }


def _plan_table(
    document: _Json, tab_id: DocsTabId, content: list[JsonValue], ordinal: int
) -> _PlannedTable | None:
    try:
        table = _table_target(tab_id, content, ordinal)
        targets = (
            None if table is None else _paragraph_targets(document, table, obj(content[ordinal]))
        )
    except _PLAN_ERRORS:
        return None
    if table is None or targets is None:
        return None
    if table.pasted_widths:
        fitted = _with_pasted_widths(document, table, obj(content[ordinal]), targets)
        if fitted is None:
            return None
    else:
        fitted = _with_fitted_widths(document, table, obj(content[ordinal]))
    return _PlannedTable(_with_whole_rows(fitted, obj(content[ordinal])), tuple(targets))


def _with_whole_rows(table: TableStyleTarget, element: _Json) -> TableStyleTarget:
    try:
        texts = _cell_texts(element, table)
        rows = array(obj(element["table"])["tableRows"])
        styles = [obj(obj(row).get("tableRowStyle", {})) for row in rows]
        spanned = _row_spanned_rows(element, table)
    except _PLAN_ERRORS:
        return table
    whole_rows = tuple(
        index
        for index, (cells, style) in enumerate(zip(texts, styles, strict=True))
        if "preventOverflow" not in style
        and index not in spanned
        and all(utf16_length(text) <= _WHOLE_ROW_MAX_CELL_CHARS for text in cells)
    )
    return table.model_copy(update={"whole_rows": whole_rows})


def _table_merges(element: _Json, table: TableStyleTarget) -> tuple[_MergedCell, ...]:
    return _required_merges(array(obj(element["table"])["tableRows"]), table.columns)


def _required_merges(rows: list[JsonValue], columns: int) -> tuple[_MergedCell, ...]:
    if (merges := _merged_cells([obj(row) for row in rows], columns)) is None:
        raise ValueError
    return merges


def _row_spanned_rows(element: _Json, table: TableStyleTarget) -> frozenset[int]:
    return frozenset(
        row
        for merge in _table_merges(element, table)
        if merge.rows > 1
        for row in range(merge.row, merge.row + merge.rows)
    )


def _with_fitted_widths(
    document: _Json, table: TableStyleTarget, element: _Json
) -> TableStyleTarget:
    try:
        total = _default_width_total(document, table, _table_columns(element))
        rows = _cell_texts(element, table)
        merges = _table_merges(element, table)
    except _PLAN_ERRORS:
        return table
    if total is None or any(merge.columns > 1 for merge in merges):
        return table
    widths = fitted_table_column_widths(rows, total=total, header_rows=table.header_rows)
    even = total / table.columns
    if widths is None or all(abs(width - even) < _MIN_WIDTH_CHANGE_TWIPS for width in widths):
        return table
    return table.model_copy(update={"widths": widths})


def _with_pasted_widths(
    document: _Json, table: TableStyleTarget, element: _Json, targets: Sequence[TableFontTarget]
) -> TableStyleTarget | None:
    try:
        widths = widths_fitted_to_text(
            table.pasted_widths,
            _pasted_texts(element, table, targets),
            padding_pt=_PADDING_HORIZONTAL_PT,
            total=_page_width(document, table),
        )
    except _PLAN_ERRORS:
        return None
    return None if widths is None else table.model_copy(update={"widths": widths})


def _page_width(document: _Json, table: TableStyleTarget) -> int | None:
    tab = _tabs(document)[table.tab_id]
    if pageless_tab(tab):
        return None
    return min(
        readable_table_width(document, version, start=table.start)
        for version in (tab, _with_brand_margins(tab))
    )


def _pasted_texts(
    element: _Json, table: TableStyleTarget, targets: Sequence[TableFontTarget]
) -> list[PastedText]:
    restyled = {
        (target.row, target.cell, target.paragraph)
        for target in targets
        if all(run.font for run in target.runs)
        and sum(run.end - run.start for run in target.runs) == target.end - target.start
    }
    spans = {
        CellPosition(merge.row, merge.column): merge.columns
        for merge in _table_merges(element, table)
    }
    return [
        PastedText(
            column=cell,
            columns=spans.get(CellPosition(row, cell), 1),
            text=text,
            restyled=(row, cell, paragraph) in restyled,
        )
        for row, cell, paragraph, item in _paragraphs(element)
        if (text := _visible_text(item)).strip()
    ]


def _visible_text(element: _Json) -> str:
    runs = [
        obj(obj(part).get("textRun", {})) for part in array(obj(element["paragraph"])["elements"])
    ]
    return "".join(str(run.get("content", " ")) for run in runs)


def _with_brand_margins(tab: _Json) -> _Json:
    margin: JsonValue = {
        "magnitude": CURRENT_BRAND_MANIFEST.document.horizontal_margin_pt,
        "unit": "PT",
    }
    return {
        **tab,
        "documentStyle": {
            **obj(tab.get("documentStyle", {})),
            "marginLeft": margin,
            "marginRight": margin,
        },
    }


def _default_width_total(
    document: _Json, table: TableStyleTarget, columns: tuple[_ColumnProperties, ...]
) -> int | None:
    if _evenly_distributed(columns, table.columns):
        return readable_table_width(document, _tabs(document)[table.tab_id], start=table.start)
    equal = _equal_fixed_twips(columns, table.columns)
    return None if equal is None else equal * table.columns


def _table_columns(element: _Json) -> tuple[_ColumnProperties, ...]:
    return _TableColumns.model_validate(obj(element["table"]).get("tableStyle", {})).columns


def _evenly_distributed(columns: tuple[_ColumnProperties, ...], count: int) -> bool:
    return len(columns) == count and all(
        column.width_type == "EVENLY_DISTRIBUTED" and column.width is None for column in columns
    )


def _equal_fixed_twips(columns: tuple[_ColumnProperties, ...], count: int) -> int | None:
    widths = {_fixed_width_twips(column) for column in columns}
    if len(columns) != count or len(widths) != 1:
        return None
    return next(iter(widths))


def _fixed_widths_twips(columns: tuple[_ColumnProperties, ...], count: int) -> tuple[int, ...]:
    widths = [width for column in columns if (width := _fixed_width_twips(column)) is not None]
    if not len(widths) == len(columns) == count:
        raise ValueError
    return tuple(widths)


def _fixed_width_twips(column: _ColumnProperties) -> int | None:
    if column.width_type != "FIXED_WIDTH" or column.width is None:
        return None
    exact = column.width.magnitude * _TWIPS_PER_POINT
    twips = round(exact)
    return twips if abs(exact - twips) < 1 else None


def _cell_texts(element: _Json, table: TableStyleTarget) -> tuple[tuple[str, ...], ...]:
    cells = [[""] * table.columns for _ in range(table.rows)]
    for row, cell, _, item in _paragraphs(element):
        cells[row][cell] = f"{cells[row][cell]} {plain_text(item).strip()}".strip()
    return tuple(tuple(row) for row in cells)


def _table_target(
    tab_id: DocsTabId, content: list[JsonValue], ordinal: int
) -> TableStyleTarget | None:
    element = obj(content[ordinal])
    if not _table_position_known(content, ordinal) or not _safe_table(element):
        return None
    table = obj(element["table"])
    rows, columns = integer(table["rows"]), integer(table["columns"])
    table_rows = [obj(row) for row in array(table["tableRows"])]
    if not 0 < columns <= _MAX_COLUMNS or len(table_rows) != rows:
        return None
    pasted_widths: tuple[int, ...] = ()
    pasted = without_pasted_styles(table_rows, _covered_cells(table_rows, columns))
    if pasted is not None:
        table_rows = list(pasted.rows)
        pasted_widths = _fixed_widths_twips(_table_columns(element), columns)
    if (header_rows := _leading_header_rows(table_rows)) is None:
        return None
    if header_rows == 0 and _bold_label_row(table_rows):
        header_rows = 1
    may_only_arrange_text = pasted is not None and not pasted.bordered and header_rows == 0
    if may_only_arrange_text:
        return None
    if not all(
        _plain_row(row, columns, shaded=index >= header_rows)
        for index, row in enumerate(table_rows)
    ):
        return None
    merges = _merged_cells(table_rows, columns)
    if merges is None or any(merge.crosses_row(header_rows) for merge in merges):
        return None
    return TableStyleTarget(
        tab_id=tab_id,
        body_ordinal=ordinal,
        start=integer(element["startIndex"]),
        rows=rows,
        columns=columns,
        header_rows=header_rows,
        pasted_widths=pasted_widths,
    )


def _covered_cells(rows: list[_Json], columns: int) -> frozenset[CellPosition]:
    return frozenset(
        position
        for merge in _merged_cells(rows, columns) or ()
        for position in merge.positions() - {CellPosition(merge.row, merge.column)}
    )


def _plain_row(row: _Json, columns: int, *, shaded: bool = False) -> bool:
    cells = [obj(cell) for cell in array(row["tableCells"])]
    return len(cells) == columns and all(
        _unstyled_cell(cell, shaded=shaded) and _paragraph_only(cell) for cell in cells
    )


def _paragraph_only(cell: _Json) -> bool:
    items = array(cell["content"])
    return bool(items) and all("paragraph" in obj(item) for item in items)


def _leading_header_rows(rows: list[_Json]) -> int | None:
    headers = [obj(row.get("tableRowStyle", {})).get("tableHeader") is True for row in rows]
    count = headers.index(False) if False in headers else len(headers)
    return None if any(headers[count:]) else count


def _bold_label_row(rows: list[_Json]) -> bool:
    return len(rows) > 1 and _row_all_bold(rows[0]) and not _row_all_bold(rows[1])


def _row_all_bold(row: _Json) -> bool:
    cells = [obj(cell) for cell in array(row["tableCells"])]
    return bool(cells) and all(_cell_all_bold(cell) for cell in cells)


def _cell_all_bold(cell: _Json) -> bool:
    visible: list[_Segment] = []
    for value in array(cell["content"]):
        segments = _styleable_segments(obj(value))
        if segments is None:
            return False
        visible.extend(s for s in segments if not s.terminator and s.content.strip())
    return bool(visible) and all(segment.style.get("bold") is True for segment in visible)


def _unstyled_cell(cell: _Json, *, shaded: bool = False) -> bool:
    style = obj(cell.get("tableCellStyle", {}))
    if set(style) - _CELL_KEYS or _cell_span(style) is None:
        return False
    background = style.get("backgroundColor", {})
    if background not in ({}, {"color": {}}) and not (shaded and _cell_shading(background)):
        return False
    paddings = {_padding_points(style, key) for key in _PADDING_KEYS}
    return paddings <= {0.0} or paddings == {_DOCS_DEFAULT_PADDING_PT}


class _RgbChannels(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    red: NonNegativeFloat = Field(default=0, le=1, allow_inf_nan=False)
    green: NonNegativeFloat = Field(default=0, le=1, allow_inf_nan=False)
    blue: NonNegativeFloat = Field(default=0, le=1, allow_inf_nan=False)


class _RgbColor(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rgb_color: _RgbChannels = Field(alias="rgbColor")


class _CellShading(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    color: _RgbColor


def _cell_shading(value: JsonValue) -> bool:
    try:
        _CellShading.model_validate(value)
    except ValidationError:
        return False
    return True


class _CellSpan(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    rows: PositiveInt = Field(default=1, alias="rowSpan", strict=True)
    columns: PositiveInt = Field(default=1, alias="columnSpan", strict=True)


def _cell_span(style: _Json) -> _CellSpan | None:
    try:
        return _CellSpan.model_validate(style)
    except ValidationError:
        return None


@dataclass(frozen=True, slots=True)
class _MergedCell:
    row: int
    column: int
    rows: int
    columns: int

    def covers(self, cell: CellPosition) -> bool:
        return (
            self.row <= cell.row < self.row + self.rows
            and self.column <= cell.column < self.column + self.columns
        )

    def positions(self) -> frozenset[CellPosition]:
        return frozenset(
            CellPosition(row, column)
            for row in range(self.row, self.row + self.rows)
            for column in range(self.column, self.column + self.columns)
        )

    def crosses_row(self, boundary: int) -> bool:
        return self.row < boundary < self.row + self.rows

    def interior_borders(self, cell: CellPosition) -> frozenset[str]:
        if not self.covers(cell):
            return frozenset()
        inside = {
            "borderTop": cell.row > self.row,
            "borderBottom": cell.row < self.row + self.rows - 1,
            "borderLeft": cell.column > self.column,
            "borderRight": cell.column < self.column + self.columns - 1,
        }
        return frozenset(key for key, interior in inside.items() if interior)


def _merged_cells(rows: list[_Json], columns: int) -> tuple[_MergedCell, ...] | None:
    merges: list[_MergedCell] = []
    for row_index, row in enumerate(rows):
        for column, value in enumerate(array(row["tableCells"])):
            span = _cell_span(obj(obj(value).get("tableCellStyle", {})))
            if span is None:
                return None
            if span.rows > 1 or span.columns > 1:
                merges.append(_MergedCell(row_index, column, span.rows, span.columns))
    cells = [[obj(cell) for cell in array(row["tableCells"])] for row in rows]
    return tuple(merges) if _merges_fit(merges, cells, columns) else None


def _merges_fit(merges: list[_MergedCell], cells: list[list[_Json]], columns: int) -> bool:
    covered: set[CellPosition] = set()
    for merge in merges:
        if merge.row + merge.rows > len(cells) or merge.column + merge.columns > columns:
            return False
        region = merge.positions()
        if region & covered:
            return False
        covered |= region
        hidden = region - {CellPosition(merge.row, merge.column)}
        if not all(_blank_cell(cells[cell.row][cell.column]) for cell in hidden):
            return False
    return True


def _blank_cell(cell: _Json) -> bool:
    return _cell_span(obj(cell.get("tableCellStyle", {}))) == _CellSpan() and all(
        not plain_text(obj(item)).strip() for item in array(cell["content"])
    )


def _interior_borders(merges: tuple[_MergedCell, ...], cell: CellPosition) -> frozenset[str]:
    return frozenset(key for merge in merges for key in merge.interior_borders(cell))


def _padding_points(style: _Json, key: str) -> float | None:
    match style.get(key, {}):
        case {"magnitude": int() | float() as magnitude}:
            return float(magnitude)
        case {"magnitude": _}:
            return None
        case dict():
            return 0.0
        case _:
            return None


def _paragraph_targets(
    document: _Json, table: TableStyleTarget, element: _Json
) -> list[TableFontTarget] | None:
    targets: list[TableFontTarget] = []
    background = _cell_style(header=True)["backgroundColor"]
    number_columns = _number_columns(element, table)
    for row, cell, paragraph, item in _paragraphs(element):
        header = row < table.header_rows
        segments = _styleable_segments(item)
        if segments is None:
            if header and not _paragraph_contrast(document, table.tab_id, item, background):
                return None
            continue
        paragraph_style = obj(obj(item["paragraph"]).get("paragraphStyle", {}))
        if header and not _links_readable(
            document, table.tab_id, paragraph_style, segments, background
        ):
            return None
        weight = _uniform_weight(document, table.tab_id, paragraph_style, segments)
        pieces = _script_pieces(segments) if weight is not None else None
        font = pieces is not None
        written = pieces or _ScriptPieces(segments, {})
        runs = _run_ranges(written.segments, font=font, header=header, families=written.families)
        if runs:
            targets.append(
                _target(
                    table,
                    _CellParagraph(row, cell, paragraph, item),
                    runs,
                    weight=weight if font else None,
                    header=header,
                    line_spacing=_single_line_spaced(document, table.tab_id, paragraph_style),
                    align_end=cell in number_columns and _start_aligned(item, paragraph_style),
                )
            )
    return targets


def _number_columns(element: _Json, table: TableStyleTarget) -> frozenset[int]:
    try:
        texts = _cell_texts(element, table)
        merges = _table_merges(element, table)
    except _PLAN_ERRORS:
        return frozenset()
    if table.header_rows == 0 or any(merge.columns > 1 for merge in merges):
        return frozenset()
    body = texts[table.header_rows :]
    return frozenset(
        column for column in range(table.columns) if _number_column([row[column] for row in body])
    )


def _number_column(values: list[str]) -> bool:
    present = [value.strip() for value in values if not missing_table_value(value)]
    return len(present) >= _MIN_NUMBER_CELLS and all(_number_like(value) for value in present)


def _number_like(value: str) -> bool:
    per_unit = _PER_UNIT.fullmatch(value)
    return (
        numeric_table_value(value)
        or _COMPOUND_DURATION.fullmatch(value) is not None
        or _POINT_CHANGE.fullmatch(value) is not None
        or (per_unit is not None and numeric_table_value(per_unit.group("amount")))
    )


def _start_aligned(item: _Json, paragraph_style: _Json) -> bool:
    return (
        paragraph_style.get("alignment", "START") == "START"
        and paragraph_style.get("direction", "LEFT_TO_RIGHT") == "LEFT_TO_RIGHT"
        and not has_arabic_letter(plain_text(item))
    )


def _single_line_spaced(document: _Json, tab_id: DocsTabId, paragraph_style: _Json) -> bool:
    spacing = paragraph_style.get("lineSpacing")
    if spacing is None:
        named = _named_paragraph_styles(document, tab_id)
        spacing = named.get(str(paragraph_style.get("namedStyleType", "NORMAL_TEXT")), {}).get(
            "lineSpacing"
        )
    return _matches(spacing, _SINGLE_LINE_SPACING_PERCENT)


def _links_readable(
    document: _Json,
    tab_id: DocsTabId,
    paragraph_style: _Json,
    segments: list[_Segment],
    background: JsonValue,
) -> bool:
    return all(
        table_text_has_readable_contrast(
            _resolved_colors(document, tab_id, paragraph_style, segment.style), background
        )
        for segment in segments
        if not segment.terminator and "link" in segment.style
    )


def _target(
    table: TableStyleTarget,
    located: _CellParagraph,
    runs: tuple[TableRunRange, ...],
    *,
    weight: int | None,
    header: bool,
    line_spacing: bool,
    align_end: bool = False,
) -> TableFontTarget:
    kept = TableKeptFontParagraph(
        tab_id=table.tab_id,
        body_ordinal=table.body_ordinal,
        row=located.row,
        cell=located.cell,
        paragraph=located.ordinal,
        start=integer(located.element["startIndex"]),
        end=integer(located.element["endIndex"]) - 1,
        header=header,
        runs=runs,
        residual_sha256="0" * 64,
        line_spacing=line_spacing,
        align_end=align_end,
    )
    target: TableFontTarget = (
        kept
        if weight is None
        else TableFontParagraph.model_validate(
            {**kept.model_dump(exclude={"font"}), "weight": weight}
        )
    )
    return target.model_copy(
        update={"residual_sha256": _residual_sha256(located.element, target, applied=False)}
    )


def _styleable_segments(
    element: _Json,
    paragraph_keys: frozenset[str] = frozenset({"elements", "paragraphStyle"}),
    *,
    shifted_markers: bool = False,
) -> list[_Segment] | None:
    try:
        paragraph = obj(element["paragraph"])
        if (
            set(element) - {"startIndex", "endIndex", "paragraph"}
            or set(paragraph) - paragraph_keys
        ):
            return None
        segments = _segments(element)
    except _PLAN_ERRORS:
        return None
    for segment in segments:
        style = segment.style
        family = style.get("weightedFontFamily", {})
        if (
            set(style) - _STYLE_KEYS
            or not isinstance(family, dict)
            or set(family) - {"fontFamily", "weight"}
            or not _baseline_allowed(segment, shifted_markers=shifted_markers)
        ):
            return None
    if not "".join(segment.content for segment in segments).strip():
        return None
    return segments


def _baseline_allowed(segment: _Segment, *, shifted_markers: bool) -> bool:
    if segment.style.get("baselineOffset", "NONE") == "NONE":
        return True
    return (
        shifted_markers
        and not segment.terminator
        and font_safe_baseline(segment.style, segment.content)
    )


def _segments(element: _Json) -> list[_Segment]:
    start, end = integer(element["startIndex"]), integer(element["endIndex"])
    parts = array(obj(element["paragraph"])["elements"])
    if not 0 <= start < end or not parts:
        raise ValueError
    result: list[_Segment] = []
    cursor = start
    for value in parts:
        part = obj(value)
        result.extend(_part_segments(part, cursor, end))
        cursor = integer(part["endIndex"])
    if cursor != end:
        raise ValueError
    return result


def _part_segments(part: _Json, cursor: int, end: int) -> list[_Segment]:
    if set(part) - {"startIndex", "endIndex", "textRun"}:
        raise ValueError
    run = obj(part["textRun"])
    text, style = run.get("content"), obj(run.get("textStyle", {}))
    if set(run) - {"content", "textStyle"} or not isinstance(text, str) or not text:
        raise ValueError
    right = integer(part["endIndex"])
    if integer(part["startIndex"]) != cursor or right != cursor + utf16_length(text):
        raise ValueError
    if right != end:
        return [_Segment(cursor, right, text, style, terminator=False)]
    if not text.endswith("\n"):
        raise ValueError
    terminator = _Segment(right - 1, right, "\n", style, terminator=True)
    if not text[:-1]:
        return [terminator]
    return [_Segment(cursor, right - 1, text[:-1], style, terminator=False), terminator]


def _uniform_weight(
    document: _Json, tab_id: DocsTabId, paragraph_style: _Json, segments: list[_Segment]
) -> int | None:
    weights = {
        resolve_native_font_values(document, tab_id, paragraph_style, segment.style).weight
        for segment in segments
        if not segment.terminator and not _code_style(segment.style)
    }
    return next(iter(weights)) if len(weights) == 1 else None


def _run_ranges(
    segments: list[_Segment],
    *,
    font: bool,
    header: bool,
    families: Mapping[int, Literal["Tajawal"]] | None = None,
) -> tuple[TableRunRange, ...]:
    ranges: list[TableRunRange] = []
    for segment in segments:
        if segment.terminator:
            continue
        styled = font and not _code_style(segment.style)
        item = TableRunRange(
            start=segment.start,
            end=segment.end,
            font=styled,
            header=header,
            color=header and "link" not in segment.style,
            bold=_authored_bold(segment.style) if font and not header else None,
            family=families.get(segment.start) if styled and families else None,
        )
        if not (item.font or item.header or item.color):
            continue
        previous = ranges[-1] if ranges else None
        if (
            previous is not None
            and previous.end == item.start
            and (previous.font, previous.header, previous.color, previous.bold, previous.family)
            == (item.font, item.header, item.color, item.bold, item.family)
        ):
            ranges[-1] = previous.model_copy(update={"end": item.end})
        else:
            ranges.append(item)
    return tuple(ranges)


def _authored_bold(style: _Json) -> bool | None:
    bold = style.get("bold")
    return bold if isinstance(bold, bool) else None


def _bold_terminator(segments: list[_Segment], runs: tuple[TableRunRange, ...]) -> bool:
    if not segments or not runs:
        return False
    terminator = segments[-1]
    return runs[-1].end == terminator.start and terminator.style.get("bold") is True


def _paragraph_contrast(
    document: _Json, tab_id: DocsTabId, element: _Json, background: JsonValue
) -> bool:
    paragraph = obj(element.get("paragraph", {}))
    paragraph_style = obj(paragraph.get("paragraphStyle", {}))
    for value in array(paragraph.get("elements", [])):
        run = obj(value).get("textRun")
        if not isinstance(run, dict) or not str(run.get("content", "")).strip():
            continue
        colors = _resolved_colors(document, tab_id, paragraph_style, obj(run.get("textStyle", {})))
        if not table_text_has_readable_contrast(colors, background):
            return False
    return True


def _resolved_colors(
    document: _Json, tab_id: DocsTabId, paragraph_style: _Json, style: _Json
) -> _Json:
    named = _named_text_styles(document, tab_id)
    result: _Json = {}
    for value in (
        named.get("NORMAL_TEXT", {}),
        named.get(str(paragraph_style.get("namedStyleType", "NORMAL_TEXT")), {}),
        style,
    ):
        for key in ("foregroundColor", "backgroundColor"):
            if key in value:
                result[key] = value[key]
    return result


def _named_paragraph_styles(document: _Json, tab_id: DocsTabId) -> dict[str, _Json]:
    named = obj(
        _tabs(document).get(tab_id, {}).get("namedStyles") or document.get("namedStyles") or {}
    )
    result: dict[str, _Json] = {}
    for value in array(named.get("styles", [])):
        style = obj(value)
        result[str(style.get("namedStyleType"))] = obj(style.get("paragraphStyle", {}))
    return result


def _named_text_styles(document: _Json, tab_id: DocsTabId) -> dict[str, _Json]:
    named = obj(
        _tabs(document).get(tab_id, {}).get("namedStyles") or document.get("namedStyles") or {}
    )
    result: dict[str, _Json] = {}
    for value in array(named.get("styles", [])):
        style = obj(value)
        result[str(style.get("namedStyleType"))] = obj(style.get("textStyle", {}))
    return result


def _project(
    document: _Json,
    tables: tuple[TableStyleTarget, ...],
    targets: tuple[TableFontTarget, ...],
    *,
    applied: bool,
) -> _Json:
    result = deepcopy(document)
    tabs = _tabs(result)
    table_identities = {(table.tab_id, table.body_ordinal) for table in tables}
    identities = {(t.tab_id, t.body_ordinal, t.row, t.cell, t.paragraph) for t in targets}
    if len(table_identities) != len(tables) or len(identities) != len(targets):
        raise ValueError
    if any((target.tab_id, target.body_ordinal) not in table_identities for target in targets):
        raise ValueError
    for target in targets:
        element = _at(tabs, target)
        if (
            element.get("startIndex") != target.start
            or element.get("endIndex") != target.end + 1
            or not _residual_matches(element, target, applied=applied)
        ):
            raise ValueError
        element.clear()
        element.update(
            {
                "startIndex": target.start,
                "endIndex": target.end + 1,
                "tableStyleResidualSha256": target.residual_sha256,
            }
        )
    for table in tables:
        _project_cells(tabs, table, applied=applied)
    return result


def _project_cells(tabs: dict[DocsTabId, _Json], table: TableStyleTarget, *, applied: bool) -> None:
    element = obj(array(obj(tabs[table.tab_id]["body"])["content"])[table.body_ordinal])
    value = obj(element["table"])
    rows = array(value["tableRows"])
    if (
        element.get("startIndex") != table.start
        or value.get("rows") != table.rows
        or value.get("columns") != table.columns
        or len(rows) != table.rows
    ):
        raise ValueError
    _project_widths(value, table, applied=applied)
    _project_whole_rows(rows, table, applied=applied)
    merges = _required_merges(rows, table.columns)
    for index, row in enumerate(rows):
        expected = _cell_style(header=index < table.header_rows)
        cells = array(obj(row)["tableCells"])
        if len(cells) != table.columns:
            raise ValueError
        for column, cell_value in enumerate(cells):
            interior = _interior_borders(merges, CellPosition(index, column))
            _project_cell(
                obj(cell_value),
                expected,
                interior,
                applied=applied,
                pasted=bool(table.pasted_widths),
            )


def _project_cell(
    cell: _Json, expected: _Json, interior: frozenset[str], *, applied: bool, pasted: bool
) -> None:
    style = obj(cell.get("tableCellStyle", {}))
    for key, wanted in expected.items():
        written = style.pop(key, None)
        if key in interior:
            matched = written is None or (
                pasted and is_border_docs_keeps_inside_pasted_merge(written)
            )
        else:
            matched = _matches(written, wanted)
        if applied and not matched:
            raise ValueError
    if "tableCellStyle" in cell and not style:
        cell.pop("tableCellStyle")


def _project_whole_rows(rows: list[JsonValue], table: TableStyleTarget, *, applied: bool) -> None:
    for index in table.whole_rows:
        row = obj(rows[index])
        style = obj(row.get("tableRowStyle", {}))
        kept_whole = style.pop("preventOverflow", None) is True
        if applied and not kept_whole:
            raise ValueError
        if "tableRowStyle" in row and not style:
            row.pop("tableRowStyle")


def _project_widths(value: _Json, table: TableStyleTarget, *, applied: bool) -> None:
    if not table.widths:
        return
    columns = _TableColumns.model_validate(value["tableStyle"]).columns
    if len(table.widths) != table.columns or len(columns) != table.columns:
        raise ValueError
    if applied:
        if any(
            _fixed_width_twips(column) != width
            for column, width in zip(columns, table.widths, strict=True)
        ):
            raise ValueError
    elif table.pasted_widths:
        if _fixed_widths_twips(columns, table.columns) != table.pasted_widths:
            raise ValueError
    elif not (
        _evenly_distributed(columns, table.columns)
        or _equal_fixed_twips(columns, table.columns) is not None
    ):
        raise ValueError
    obj(value["tableStyle"])["tableColumnProperties"] = [
        {"fittedWidthTwips": width} for width in table.widths
    ]


def _residual_matches(element: _Json, target: TableFontTarget, *, applied: bool) -> bool:
    if _residual_sha256(element, target, applied=applied) == target.residual_sha256:
        return True
    mark = _segments(element)[-1].style
    if not applied or not _bolds_text_end(target) or mark.get("bold") is not True:
        return False
    before_docs_bolded_it: _Json = {key: value for key, value in mark.items() if key != "bold"}
    return any(
        _residual_sha256(element, target, applied=True, mark_style=style) == target.residual_sha256
        for style in (before_docs_bolded_it, {**before_docs_bolded_it, "bold": False})
    )


def _bolds_text_end(target: TableFontTarget) -> bool:
    if not target.runs:
        return False
    last = target.runs[-1]
    return last.font and last.bold is True and last.end == target.end


def _residual_sha256(
    element: _Json, target: TableFontTarget, *, applied: bool, mark_style: _Json | None = None
) -> str:
    segments = _segments(element)
    paragraph = deepcopy(obj(element["paragraph"]))
    paragraph.pop("elements")
    if target.line_spacing:
        _project_line_spacing(paragraph, check=applied)
    if target.align_end:
        _project_alignment(paragraph, check=applied)
    canonical: list[JsonValue] = []
    previous: _Json | None = None
    for segment in segments:
        replaced = mark_style if segment.terminator else None
        style = deepcopy(segment.style if replaced is None else replaced)
        check = applied and not segment.terminator
        if target.font and not _code_style(style):
            _project_font(
                style, target, check=check, family=_segment_family(target, segment, check=check)
            )
        if target.header:
            _project_header(style, check=check)
        if previous is not None and previous["style"] == style:
            previous["content"] = str(previous["content"]) + segment.content
        else:
            previous = {"content": segment.content, "style": style}
            canonical.append(previous)
    return _sha({"paragraph": paragraph, "runs": canonical})


def _project_line_spacing(paragraph: _Json, *, check: bool) -> None:
    spacing = obj(paragraph.get("paragraphStyle", {})).pop("lineSpacing", None)
    expected = TABLE_LINE_SPACING_PERCENT if check else _SINGLE_LINE_SPACING_PERCENT
    if (check or spacing is not None) and not _matches(spacing, expected):
        raise ValueError


def _project_alignment(paragraph: _Json, *, check: bool) -> None:
    alignment = obj(paragraph.get("paragraphStyle", {})).pop("alignment", None)
    if (alignment != _NUMBER_ALIGNMENT) if check else (alignment not in {None, "START"}):
        raise ValueError


def _segment_family(target: TableFontTarget, segment: _Segment, *, check: bool) -> str:
    if not check:
        return TABLE_FONT_FAMILY
    families = {
        run.family
        for run in target.runs
        if run.font and run.start < segment.end and segment.start < run.end
    }
    if len(families) != 1:
        raise ValueError
    return next(iter(families)) or TABLE_FONT_FAMILY


def _project_font(style: _Json, target: TableFontTarget, *, check: bool, family: str) -> None:
    written = obj(style.get("weightedFontFamily", {}))
    if check and (
        written.get("fontFamily") != family
        or written.get("weight") != target.weight
        or not _matches(style.get("fontSize"), {"magnitude": TABLE_FONT_SIZE_PT, "unit": "PT"})
    ):
        raise ValueError
    style.pop("weightedFontFamily", None)
    style.pop("fontSize", None)


def _project_header(style: _Json, *, check: bool) -> None:
    if check and style.get("bold") is not True:
        raise ValueError
    style.pop("bold", None)
    if "link" in style:
        return
    if check and not _matches(style.get("foregroundColor"), _rgb_color(_COLORS.tint_foreground)):
        raise ValueError
    style.pop("foregroundColor", None)


def _cell_style(*, header: bool) -> _Json:
    border: _Json = {
        "color": _rgb_color(_COLORS.border),
        "width": {"magnitude": _BORDER_WIDTH_PT, "unit": "PT"},
        "dashStyle": "SOLID",
    }
    style: _Json = {key: deepcopy(border) for key in _BORDER_KEYS}
    style.update(
        {
            "paddingTop": {"magnitude": _PADDING_VERTICAL_PT, "unit": "PT"},
            "paddingBottom": {"magnitude": _PADDING_VERTICAL_PT, "unit": "PT"},
            "paddingLeft": {"magnitude": _PADDING_HORIZONTAL_PT, "unit": "PT"},
            "paddingRight": {"magnitude": _PADDING_HORIZONTAL_PT, "unit": "PT"},
        }
    )
    if header:
        style["backgroundColor"] = _rgb_color(_COLORS.primary_tint)
    return style


def _rgb_color(value: str) -> _Json:
    normalized = value.removeprefix("#")
    rgb: _Json = {
        key: int(normalized[index : index + 2], _HEX_BASE) / _CHANNEL_MAX
        for index, key in zip((0, 2, 4), ("red", "green", "blue"), strict=True)
    }
    return {"color": {"rgbColor": rgb}}


def _matches(observed: JsonValue, expected: JsonValue) -> bool:
    if isinstance(expected, dict):
        if not isinstance(observed, dict):
            return False
        return all(
            _matches(observed.get(key, 0.0 if isinstance(value, float) else None), value)
            for key, value in expected.items()
        )
    if isinstance(expected, bool) or not isinstance(expected, (int, float)):
        return observed == expected
    if isinstance(observed, bool) or not isinstance(observed, (int, float)):
        return False
    tolerance = _COLOR_TOLERANCE if isinstance(expected, float) else _DIMENSION_TOLERANCE
    return abs(observed - expected) < tolerance


def _code_style(style: _Json) -> bool:
    family = style.get("weightedFontFamily", {})
    font = family.get("fontFamily", "") if isinstance(family, dict) else ""
    return isinstance(font, str) and any(token in font.casefold() for token in _CODE_TOKENS)


def _non_latin(text: str) -> bool:
    return any(
        character.isalpha() and "LATIN" not in unicodedata.name(character, "") for character in text
    )


def _sha(value: JsonValue) -> str:
    return hashlib.sha256(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def _tabs(document: _Json) -> dict[DocsTabId, _Json]:
    result: dict[DocsTabId, _Json] = {}
    pending = list(array(document["tabs"]))
    while pending:
        tab = obj(pending.pop(0))
        identifier = obj(tab["tabProperties"])["tabId"]
        if not isinstance(identifier, str) or not identifier or identifier in result:
            raise ValueError
        result[DocsTabId(identifier)] = obj(tab["documentTab"])
        if len(result) > MAX_DOC_TABS:
            raise ValueError
        pending.extend(array(tab.get("childTabs", [])))
    return result


def _parents(document: _Json) -> str:
    named: _Json = {key: tab.get("namedStyles") for key, tab in _tabs(document).items()}
    return _sha([document.get("namedStyles"), named])


def _paragraphs(table: _Json) -> list[_CellParagraph]:
    result: list[_CellParagraph] = []
    for row_index, row in enumerate(array(obj(table["table"])["tableRows"])):
        for cell_index, cell in enumerate(array(obj(row)["tableCells"])):
            for paragraph_index, value in enumerate(array(obj(cell)["content"])):
                element = obj(value)
                if "paragraph" in element:
                    result.append(_CellParagraph(row_index, cell_index, paragraph_index, element))
    return result


def _safe_table(table: _Json) -> bool:
    if set(table) - {"startIndex", "endIndex", "table"}:
        return False
    value = obj(table["table"])
    if set(value) - {"rows", "columns", "tableRows", "tableStyle"}:
        return False
    previous_row_end = table["startIndex"]
    for row_value in array(value["tableRows"]):
        row = obj(row_value)
        if (
            set(row) - {"startIndex", "endIndex", "tableCells", "tableRowStyle"}
            or not _contains(table, row)
            or integer(row["startIndex"]) < integer(previous_row_end)
        ):
            return False
        previous_row_end = row["endIndex"]
        previous_cell_end = row["startIndex"]
        for cell_value in array(row["tableCells"]):
            cell = obj(cell_value)
            if (
                set(cell) - {"startIndex", "endIndex", "content", "tableCellStyle"}
                or not _contains(row, cell)
                or integer(cell["startIndex"]) < integer(previous_cell_end)
            ):
                return False
            previous_cell_end = cell["endIndex"]
            previous_end = cell["startIndex"]
            for item in array(cell["content"]):
                element = obj(item)
                if not _contains(cell, element) or integer(element["startIndex"]) < integer(
                    previous_end
                ):
                    return False
                previous_end = element["endIndex"]
    return True


def _contains(parent: _Json, child: _Json) -> bool:
    bounds = [
        parent.get("startIndex"),
        parent.get("endIndex"),
        child.get("startIndex"),
        child.get("endIndex"),
    ]
    if not all(type(value) is int for value in bounds):
        return False
    parent_start, parent_end, child_start, child_end = (integer(value) for value in bounds)
    return parent_start <= child_start < child_end <= parent_end


def _paragraph_count(value: JsonValue) -> int:
    match value:
        case dict():
            return int("paragraph" in value) + sum(
                _paragraph_count(child) for child in value.values()
            )
        case list():
            return sum(_paragraph_count(child) for child in value)
        case _:
            return 0


def _table_position_known(content: Sequence[JsonValue], ordinal: int) -> bool:
    table = obj(content[ordinal])
    start, end = table.get("startIndex"), table.get("endIndex")
    if type(start) is not int or type(end) is not int:
        return False
    before = [obj(element).get("endIndex") for element in content[:ordinal]]
    after = [obj(element).get("startIndex") for element in content[ordinal + 1 :]]
    return all(type(value) is int and value <= start for value in before) and all(
        type(value) is int and value >= end for value in after
    )


def _at(tabs: dict[DocsTabId, _Json], target: TableFontTarget) -> _Json:
    table = obj(array(obj(tabs[target.tab_id]["body"])["content"])[target.body_ordinal])
    cells = array(obj(array(obj(table["table"])["tableRows"])[target.row])["tableCells"])
    return obj(array(obj(cells[target.cell])["content"])[target.paragraph])


def _inventory(
    document: _Json,
    lists: tuple[ListFontTarget, ...] = (),
    paragraphs: tuple[ScriptParagraphTarget, ...] = (),
    headings: tuple[RuledHeadingTarget, ...] = (),
    code_blocks: tuple[CodeBlockTarget, ...] = (),
    *,
    blank_spacers: tuple[BlankSpacerTarget, ...] = (),
) -> str:
    tables: list[JsonValue] = []
    tabs = _tabs(document)
    for tab_id, tab in tabs.items():
        for ordinal, element in enumerate(array(obj(tab.get("body", {})).get("content", []))):
            if "table" in obj(element):
                tables.append([tab_id, ordinal, element])
    if not lists and not paragraphs and not headings and not code_blocks and not blank_spacers:
        return _sha(tables)
    items: list[JsonValue] = []
    for target in lists:
        element = _list_element(tabs, target)
        paragraph = obj(element["paragraph"])
        items.append(
            [target.tab_id, target.body_ordinal, element]
            if target.source_element is not None
            else [target.tab_id, target.body_ordinal, paragraph["bullet"], paragraph["elements"]]
        )
    payload: _Json = {"tables": tables, "lists": items}
    payload.update(_body_inventory(tabs, paragraphs, headings, code_blocks, blank_spacers))
    return _sha(payload)


def _body_inventory(
    tabs: dict[DocsTabId, _Json],
    paragraphs: tuple[ScriptParagraphTarget, ...],
    headings: tuple[RuledHeadingTarget, ...],
    code_blocks: tuple[CodeBlockTarget, ...],
    blank_spacers: tuple[BlankSpacerTarget, ...],
) -> _Json:
    payload: _Json = {}
    if paragraphs:
        payload["paragraphs"] = [
            [target.tab_id, target.body_ordinal, _list_element(tabs, target)]
            for target in paragraphs
        ]
    if headings:
        payload["headings"] = [
            [target.tab_id, target.body_ordinal, ruled_heading_element(tabs, target)]
            for target in headings
        ]
    if code_blocks:
        payload["code_blocks"] = [
            [target.tab_id, target.body_ordinal, _list_element(tabs, target)]
            for target in code_blocks
        ]
    if blank_spacers:
        payload["blank_spacers"] = [
            [target.tab_id, target.body_ordinal, _list_element(tabs, target)]
            for target in blank_spacers
        ]
    return payload


_LIST_PARAGRAPH_KEYS = frozenset({"elements", "paragraphStyle", "bullet"})


def _heading_targets(
    document: _Json, styles: Mapping[HeadingAnchor, RuledHeadingStyle]
) -> tuple[RuledHeadingTarget, ...]:
    def plan(
        document: _Json, tab_id: DocsTabId, content: list[JsonValue], ordinal: int
    ) -> RuledHeadingTarget | None:
        start = obj(content[ordinal]).get("startIndex")
        style = styles.get(HeadingAnchor(tab_id, start)) if isinstance(start, int) else None
        return (
            None if style is None else plan_ruled_heading(document, tab_id, content, ordinal, style)
        )

    return _body_targets(document, frozenset(styles), plan)


def _list_targets(
    document: _Json, list_starts: frozenset[tuple[DocsTabId, int]]
) -> tuple[ListFontTarget, ...]:
    return _body_targets(document, list_starts, _plan_list)


def _body_targets[T](
    document: _Json,
    starts: frozenset[tuple[DocsTabId, int]],
    plan: Callable[[_Json, DocsTabId, list[JsonValue], int], T | None],
) -> tuple[T, ...]:
    if not starts:
        return ()
    targets: list[T] = []
    for tab_id, tab in _tabs(document).items():
        content = array(obj(tab.get("body", {})).get("content", []))
        for ordinal, value in enumerate(content):
            if (tab_id, obj(value).get("startIndex")) not in starts:
                continue
            try:
                target = plan(document, tab_id, content, ordinal)
            except _PLAN_ERRORS:
                target = None
            if target is not None:
                targets.append(target)
    return tuple(targets)


class _ScriptPieces(NamedTuple):
    segments: list[_Segment]
    families: Mapping[int, Literal["Tajawal"]]


def _script_pieces(segments: list[_Segment]) -> _ScriptPieces | None:
    visible = [segment for segment in segments if not segment.terminator]
    scripts = _resolved_scripts("".join(segment.content for segment in visible))
    if scripts is None:
        return None
    pieces: list[_Segment] = []
    families: dict[int, Literal["Tajawal"]] = {}
    offset = 0
    for segment in segments:
        if segment.terminator:
            pieces.append(segment)
            continue
        cursor = segment.start
        for chunk, script in _script_chunks(segment.content, scripts[offset:]):
            end = cursor + utf16_length(chunk)
            pieces.append(segment._replace(start=cursor, end=end, content=chunk))
            if script == "arabic":
                families[cursor] = ARABIC_FONT_FAMILY
            cursor = end
        offset += len(segment.content)
    return _ScriptPieces(pieces, families)


def _resolved_scripts(text: str) -> list[str] | None:
    letters = [_letter_script(character) for character in text]
    if "other" in letters:
        return None
    current = next((script for script in letters if script is not None), "latin")
    resolved: list[str] = []
    for script in letters:
        current = script or current
        resolved.append(current)
    return resolved


def _letter_script(character: str) -> str | None:
    if not character.isalpha():
        return None
    name = unicodedata.name(character, "")
    if "LATIN" in name:
        return "latin"
    return "arabic" if "ARABIC" in name else "other"


def _script_chunks(text: str, scripts: list[str]) -> list[tuple[str, str]]:
    chunks: list[tuple[str, str]] = []
    for character, script in zip(text, scripts, strict=False):
        if chunks and chunks[-1][1] == script:
            chunks[-1] = (chunks[-1][0] + character, script)
        else:
            chunks.append((character, script))
    return chunks


def _plan_script_paragraph(
    document: _Json, tab_id: DocsTabId, content: list[JsonValue], ordinal: int
) -> ScriptParagraphTarget | None:
    element = obj(content[ordinal])
    paragraph = obj(element["paragraph"])
    if (segments := _styleable_segments(element)) is None or not _table_position_known(
        content, ordinal
    ):
        return None
    paragraph_style = obj(paragraph.get("paragraphStyle", {}))
    weight = _uniform_weight(document, tab_id, paragraph_style, segments)
    pieces = _script_pieces(segments)
    if weight is not None and pieces is not None and not pieces.families:
        runs = _inline_code_runs(segments, weight)
        return (
            None
            if runs is None
            else ScriptParagraphTarget(
                tab_id=tab_id,
                body_ordinal=ordinal,
                start=integer(element["startIndex"]),
                end=integer(element["endIndex"]) - 1,
                weight=weight,
                runs=runs,
                bold_terminator=_bold_terminator(segments, runs),
                source_element=deepcopy(element),
                layout=False,
            )
        )
    if (
        weight is None
        or pieces is None
        or any(_code_style(segment.style) for segment in segments)
        or _script_paragraph_done(paragraph_style, pieces, weight)
    ):
        return None
    runs = _run_ranges(pieces.segments, font=True, header=False, families=pieces.families)
    return ScriptParagraphTarget(
        tab_id=tab_id,
        body_ordinal=ordinal,
        start=integer(element["startIndex"]),
        end=integer(element["endIndex"]) - 1,
        weight=weight,
        runs=runs,
        bold_terminator=_bold_terminator(segments, runs),
        source_element=deepcopy(element),
    )


def _plan_authored_size_paragraph(
    document: _Json, tab_id: DocsTabId, content: list[JsonValue], ordinal: int
) -> ScriptParagraphTarget | None:
    element = obj(content[ordinal])
    paragraph = obj(element["paragraph"])
    if (segments := _styleable_segments(element)) is None or not _table_position_known(
        content, ordinal
    ):
        return None
    weight = _uniform_weight(document, tab_id, obj(paragraph.get("paragraphStyle", {})), segments)
    pieces = _script_pieces(segments)
    if weight is None or pieces is None:
        return None
    title = _manual_title(pieces)
    families = [
        segment.style["weightedFontFamily"]
        for segment in segments
        if "weightedFontFamily" in segment.style
    ]
    sarj_family = {"fontFamily": TABLE_FONT_FAMILY, "weight": weight}
    if families and not (title and all(family == sarj_family for family in families)):
        return None
    runs = _run_ranges(pieces.segments, font=True, header=False, families=pieces.families)
    return ScriptParagraphTarget(
        tab_id=tab_id,
        body_ordinal=ordinal,
        start=integer(element["startIndex"]),
        end=integer(element["endIndex"]) - 1,
        weight=weight,
        runs=runs,
        bold_terminator=_bold_terminator(segments, runs),
        source_element=deepcopy(element),
        layout=False,
        color=_COLORS.primary if title else None,
    )


def _manual_title(pieces: _ScriptPieces) -> bool:
    visible = [segment for segment in pieces.segments if not segment.terminator]
    text = "".join(segment.content for segment in visible)
    return (
        not pieces.families
        and len(text.strip()) <= _MAX_TITLE_CHARACTERS
        and "\v" not in text
        and all(
            not set(segment.style) & _TITLE_BLOCKING_KEYS
            and _title_size(segment.style.get("fontSize"))
            for segment in visible
        )
    )


def _title_size(value: JsonValue) -> bool:
    if not isinstance(value, dict) or value.get("unit") != "PT":
        return False
    magnitude = value.get("magnitude")
    return (
        isinstance(magnitude, (int, float))
        and not isinstance(magnitude, bool)
        and magnitude >= _MIN_TITLE_SIZE_PT
    )


def _planned_color(target: ListFontTarget | ScriptParagraphTarget) -> str | None:
    return target.color if isinstance(target, ScriptParagraphTarget) else None


def _blank_spacer_targets(
    document: _Json, code_lines: frozenset[tuple[DocsTabId, int]]
) -> tuple[BlankSpacerTarget, ...]:
    targets: list[BlankSpacerTarget] = []
    for tab_id, tab in _tabs(document).items():
        content = array(obj(tab.get("body", {})).get("content", []))
        targets.extend(
            BlankSpacerTarget(
                tab_id=tab_id,
                body_ordinal=ordinal,
                start=integer(obj(content[ordinal])["startIndex"]),
                end=integer(obj(content[ordinal])["endIndex"]) - 1,
                source_element=deepcopy(obj(content[ordinal])),
            )
            for ordinal in range(1, len(content) - 1)
            if (tab_id, ordinal) not in code_lines and _imported_blank_spacer(content, ordinal)
        )
    return tuple(targets)


def _imported_blank_spacer(content: list[JsonValue], ordinal: int) -> bool:
    paragraph = obj(content[ordinal]).get("paragraph")
    if not isinstance(paragraph, dict) or set(paragraph) != {"elements", "paragraphStyle"}:
        return False
    parts = array(paragraph["elements"])
    style = obj(paragraph["paragraphStyle"])
    return (
        len(parts) == 1
        and obj(parts[0]).get("textRun") == {"content": "\n", "textStyle": {}}
        and set(style) == _SPACER_STYLE_KEYS
        and style.get("namedStyleType") == "NORMAL_TEXT"
        and style.get("direction") == "LEFT_TO_RIGHT"
        and all(_zero_points(style[key]) for key in _SPACER_ZERO_KEYS)
        and _table_position_known(content, ordinal)
        and all(_spacer_neighbour(obj(content[index])) for index in (ordinal - 1, ordinal + 1))
    )


def _spacer_neighbour(element: _Json) -> bool:
    return "paragraph" in element and DOCS_CODE_BLOCK_BOUNDARY not in json.dumps(
        element, ensure_ascii=False
    )


def _zero_points(value: JsonValue) -> bool:
    return isinstance(value, dict) and value == {"unit": "PT"}


def _blank_spacer_request(target: BlankSpacerTarget) -> _Json:
    return {
        "updateTextStyle": {
            "range": {
                "tabId": target.tab_id,
                "startIndex": target.start,
                "endIndex": target.end + 1,
            },
            "textStyle": {"fontSize": {"magnitude": _SPACER_SIZE_PT, "unit": "PT"}},
            "fields": "fontSize",
        }
    }


def _project_blank_spacers(
    document: _Json, targets: tuple[BlankSpacerTarget, ...], *, applied: bool
) -> None:
    tabs = _tabs(document)
    if len({(target.tab_id, target.body_ordinal) for target in targets}) != len(targets):
        raise ValueError
    for target in targets:
        element = _list_element(tabs, target)
        parts = array(obj(element["paragraph"])["elements"])
        if (
            element.get("startIndex") != target.start
            or element.get("endIndex") != target.end + 1
            or len(parts) != 1
        ):
            raise ValueError
        run = obj(obj(parts[0])["textRun"])
        shrunk = obj(run.setdefault("textStyle", {})).pop("fontSize", None) == {
            "magnitude": _SPACER_SIZE_PT,
            "unit": "PT",
        }
        if shrunk is not applied or run.get("content") != "\n":
            raise ValueError


def _script_paragraph_done(paragraph_style: _Json, pieces: _ScriptPieces, weight: int) -> bool:
    return (
        _matches(paragraph_style.get("lineSpacing"), TABLE_LINE_SPACING_PERCENT)
        and _matches(
            paragraph_style.get("spaceBelow"), {"magnitude": _BODY_SPACE_BELOW_PT, "unit": "PT"}
        )
        and all(
            segment.style.get("weightedFontFamily")
            == {
                "fontFamily": pieces.families.get(segment.start, TABLE_FONT_FAMILY),
                "weight": weight,
            }
            for segment in pieces.segments
            if not segment.terminator
        )
    )


def _project_script_paragraphs(
    document: _Json, targets: tuple[ScriptParagraphTarget, ...], *, applied: bool
) -> None:
    tabs = _tabs(document)
    if len({(target.tab_id, target.body_ordinal) for target in targets}) != len(targets):
        raise ValueError
    for target in targets:
        element = _list_element(tabs, target)
        paragraph = obj(element["paragraph"])
        if (
            element.get("startIndex") != target.start
            or element.get("endIndex") != target.end + 1
            or "bullet" in paragraph
        ):
            raise ValueError
        paragraph["elements"] = _canonical_list_runs(element, target, applied=applied)
        if not target.layout:
            continue
        style = obj(paragraph.setdefault("paragraphStyle", {}))
        spacing, below = style.pop("lineSpacing", None), style.pop("spaceBelow", None)
        if applied and not (
            _matches(spacing, TABLE_LINE_SPACING_PERCENT)
            and _matches(below, {"magnitude": _BODY_SPACE_BELOW_PT, "unit": "PT"})
        ):
            raise ValueError


def _code_block_targets(
    document: _Json, starts: frozenset[tuple[DocsTabId, int]]
) -> tuple[CodeBlockTarget, ...]:
    if not starts:
        return ()
    repaired = _font_loss_by_code_line(document, starts)
    native_block_tabs = {
        tab_id
        for tab_id, tab in _tabs(document).items()
        if DOCS_CODE_BLOCK_BOUNDARY in json.dumps(tab.get("body", {}), ensure_ascii=False)
    }

    def plan(
        _document: _Json, tab_id: DocsTabId, content: Sequence[JsonValue], ordinal: int
    ) -> CodeBlockTarget | None:
        element = obj(content[ordinal])
        paragraph = obj(element["paragraph"])
        start = integer(element["startIndex"])
        restore_font = repaired.get((tab_id, start))
        if restore_font is None:
            shadeable = _plain_code_paragraph(paragraph)
        else:
            shadeable = restore_font or _code_block_layout_unset(
                obj(paragraph.get("paragraphStyle", {}))
            )
        if (
            not shadeable
            or tab_id in native_block_tabs
            or not _table_position_known(content, ordinal)
        ):
            return None
        return CodeBlockTarget(
            tab_id=tab_id,
            body_ordinal=ordinal,
            start=start,
            end=integer(element["endIndex"]) - 1,
            shade=_COLORS.subtle,
            source_element=deepcopy(element),
            restore_font=bool(restore_font),
        )

    return _body_targets(document, starts | repaired.keys(), plan)


def _font_loss_by_code_line(
    document: _Json, starts: frozenset[tuple[DocsTabId, int]]
) -> dict[tuple[DocsTabId, int], bool]:
    lines: dict[tuple[DocsTabId, int], bool] = {}
    for group in native_code_groups(document):
        lost = lost_code_font_lines(group)
        if not lost:
            continue
        block = {
            (item.tab_id, integer(item.element["startIndex"])): item for item in group.paragraphs
        }
        if all(anchor in starts or item.text == "\n" for anchor, item in block.items()):
            lines.update((anchor, item in lost) for anchor, item in block.items())
    return lines


def _plain_code_paragraph(paragraph: _Json) -> bool:
    style = obj(paragraph.get("paragraphStyle", {}))
    return (
        "bullet" not in paragraph
        and style.get("namedStyleType", "NORMAL_TEXT") == "NORMAL_TEXT"
        and _code_block_layout_unset(style)
        and _plain_code_runs(array(paragraph.get("elements", [])))
    )


def _plain_code_runs(parts: list[JsonValue]) -> bool:
    texts: list[str] = []
    for value in parts:
        part = obj(value)
        run = obj(part.get("textRun", {}))
        style = obj(run.get("textStyle", {}))
        content = run.get("content")
        if (
            set(part) != {"startIndex", "endIndex", "textRun"}
            or not isinstance(content, str)
            or not set(style) <= _CODE_BLOCK_RUN_KEYS
            or (content.strip("\n") and not _code_style(style))
        ):
            return False
        texts.append(content)
    text = "".join(texts)
    return bool(text.strip()) and text.endswith("\n")


def _code_block_layout_unset(style: _Json) -> bool:
    shading = style.get("shading")
    return style.get("keepLinesTogether") in {None, False} and (
        shading is None
        or (
            isinstance(shading, dict)
            and set(shading) <= {"backgroundColor"}
            and "color" not in obj(shading.get("backgroundColor", {}))
        )
    )


def _project_code_blocks(
    document: _Json, targets: tuple[CodeBlockTarget, ...], *, applied: bool
) -> None:
    tabs = _tabs(document)
    if len({(target.tab_id, target.body_ordinal) for target in targets}) != len(targets):
        raise ValueError
    for target in targets:
        element = _list_element(tabs, target)
        paragraph = obj(element["paragraph"])
        if (
            element.get("startIndex") != target.start
            or element.get("endIndex") != target.end + 1
            or "bullet" in paragraph
        ):
            raise ValueError
        if target.restore_font:
            if applied:
                _project_restored_code(element, target)
            continue
        written = _take_source_style(
            obj(paragraph.setdefault("paragraphStyle", {})), target, _CODE_BLOCK_STYLE_KEYS
        )
        expected = (
            _code_block_shaded(written, target) if applied else _code_block_layout_unset(written)
        )
        if not expected:
            raise ValueError


def _take_source_style(style: _Json, target: CodeBlockTarget, keys: tuple[str, ...]) -> _Json:
    written: _Json = {key: style.pop(key) for key in keys if key in style}
    source = obj(obj(target.source_element["paragraph"]).get("paragraphStyle", {}))
    style.update({key: deepcopy(source[key]) for key in keys if key in source})
    return written


def _project_restored_code(element: _Json, target: CodeBlockTarget) -> None:
    source = target.source_element
    kept = _segments(source)[-1].style.get("weightedFontFamily")
    font_written = all(
        segment.style.get("weightedFontFamily") == RESTORED_CODE_FONT
        or (segment.terminator and segment.style.get("weightedFontFamily") == kept)
        for segment in _segments(element)
    )
    paragraph = obj(element["paragraph"])
    written = _take_source_style(
        obj(paragraph.setdefault("paragraphStyle", {})),
        target,
        (*_CODE_BLOCK_STYLE_KEYS, "alignment"),
    )
    if (
        not font_written
        or _runs_without_font_or_explicit_regular(element)
        != _runs_without_font_or_explicit_regular(source)
        or not _code_block_shaded(written, target)
        or written.get("alignment") != "START"
    ):
        raise ValueError
    paragraph["elements"] = deepcopy(obj(source["paragraph"])["elements"])


def _runs_without_font_or_explicit_regular(element: _Json) -> list[tuple[str, _Json]]:
    merged: list[tuple[str, _Json]] = []
    for segment in _segments(element):
        content = segment.content
        style = {
            key: value
            for key, value in segment.style.items()
            if key != "weightedFontFamily" and (key, value) != ("bold", False)
        }
        if merged and merged[-1][1] == style:
            content = merged.pop()[0] + content
        merged.append((content, style))
    return merged


def _code_block_shaded(style: _Json, target: CodeBlockTarget) -> bool:
    shading = style.get("shading")
    if style.get("keepLinesTogether") is not True or not isinstance(shading, dict):
        return False
    background = obj(shading.get("backgroundColor", {}))
    color = obj(background.get("color", {}))
    return (
        set(shading) == {"backgroundColor"}
        and set(background) == {"color"}
        and set(color) == {"rgbColor"}
        and _matches(background, _rgb_color(target.shade))
    )


def _plan_list(
    document: _Json, tab_id: DocsTabId, content: list[JsonValue], ordinal: int
) -> ListFontTarget | None:
    element = obj(content[ordinal])
    paragraph = obj(element["paragraph"])
    if not isinstance(paragraph.get("bullet"), dict) or not _table_position_known(content, ordinal):
        return None
    if (
        segments := _styleable_segments(element, _LIST_PARAGRAPH_KEYS, shifted_markers=True)
    ) is None:
        return None
    visible = [segment for segment in segments if not segment.terminator]
    weight = _uniform_weight(document, tab_id, obj(paragraph.get("paragraphStyle", {})), segments)
    if weight is None or _non_latin("".join(segment.content for segment in visible)):
        return None
    wanted: _Json = {"fontFamily": TABLE_FONT_FAMILY, "weight": weight}
    if all(
        segment.style.get("weightedFontFamily") == wanted
        for segment in visible
        if not _code_style(segment.style)
    ):
        return None
    start, end = integer(element["startIndex"]), integer(element["endIndex"]) - 1
    runs = _split_whole_paragraph_run(
        _run_ranges(segments, font=True, header=False), visible, start=start, end=end
    )
    if not runs:
        return None
    return ListFontTarget(
        tab_id=tab_id,
        body_ordinal=ordinal,
        start=start,
        end=end,
        weight=weight,
        runs=runs,
        bold_terminator=_bold_terminator(segments, runs),
    )


def _plan_script_list_item(
    document: _Json, tab_id: DocsTabId, content: list[JsonValue], ordinal: int
) -> ListFontTarget | None:
    element = obj(content[ordinal])
    paragraph = obj(element["paragraph"])
    if not isinstance(paragraph.get("bullet"), dict) or not _table_position_known(content, ordinal):
        return None
    if (segments := _styleable_segments(element, _LIST_PARAGRAPH_KEYS)) is None:
        return None
    paragraph_style = obj(paragraph.get("paragraphStyle", {}))
    weight = _uniform_weight(document, tab_id, paragraph_style, segments)
    pieces = _script_pieces(segments)
    if weight is not None and pieces is not None and not pieces.families:
        return _inline_code_list_item(element, tab_id, ordinal, segments, weight)
    if (
        weight is None
        or pieces is None
        or any("weightedFontFamily" in segment.style for segment in segments)
        or not _space_unset(paragraph_style.get("spaceBelow"))
    ):
        return None
    start, end = integer(element["startIndex"]), integer(element["endIndex"]) - 1
    visible = [segment for segment in pieces.segments if not segment.terminator]
    runs = _split_whole_paragraph_run(
        _run_ranges(pieces.segments, font=True, header=False, families=pieces.families),
        visible,
        start=start,
        end=end,
    )
    if not runs:
        return None
    return ListFontTarget(
        tab_id=tab_id,
        body_ordinal=ordinal,
        start=start,
        end=end,
        weight=weight,
        runs=runs,
        bold_terminator=_bold_terminator(segments, runs),
        source_element=deepcopy(element),
        space_below=_LIST_CLOSER_SPACE_BELOW_PT
        if _closes_list_before_prose(content, ordinal)
        else _LIST_SPACE_BELOW_PT,
    )


def _inline_code_list_item(
    element: _Json, tab_id: DocsTabId, ordinal: int, segments: list[_Segment], weight: int
) -> ListFontTarget | None:
    if (runs := _inline_code_runs(segments, weight)) is None:
        return None
    start, end = integer(element["startIndex"]), integer(element["endIndex"]) - 1
    visible = [segment for segment in segments if not segment.terminator]
    split = _split_whole_paragraph_run(runs, visible, start=start, end=end)
    if not split:
        return None
    return ListFontTarget(
        tab_id=tab_id,
        body_ordinal=ordinal,
        start=start,
        end=end,
        weight=weight,
        runs=split,
        bold_terminator=_bold_terminator(segments, split),
        source_element=deepcopy(element),
    )


def _inline_code_runs(segments: list[_Segment], weight: int) -> tuple[TableRunRange, ...] | None:
    visible = [segment for segment in segments if not segment.terminator]
    prose = [segment for segment in visible if not _code_style(segment.style)]
    wanted: _Json = {"fontFamily": TABLE_FONT_FAMILY, "weight": weight}
    authored = [
        segment.style["weightedFontFamily"]
        for segment in prose
        if "weightedFontFamily" in segment.style
    ]
    has_code = len(prose) < len(visible)
    has_letters = any(character.isalpha() for segment in prose for character in segment.content)
    already_set = len(authored) == len(prose) and all(family == wanted for family in authored)
    if (
        not has_code
        or not has_letters
        or already_set
        or any(family != wanted for family in authored)
        or any(DOCS_CODE_BLOCK_BOUNDARY in segment.content for segment in segments)
    ):
        return None
    return _run_ranges(segments, font=True, header=False) or None


def keeps_inline_code(target: ListFontTarget | ScriptParagraphTarget) -> bool:
    source = target.source_element
    if source is None:
        return False
    try:
        segments = _segments(source)
    except _PLAN_ERRORS:
        return False
    return any(_code_style(segment.style) for segment in segments if not segment.terminator)


def _closes_list_before_prose(content: list[JsonValue], ordinal: int) -> bool:
    if ordinal + 1 >= len(content):
        return False
    following = obj(obj(content[ordinal + 1]).get("paragraph", {}))
    style = obj(following.get("paragraphStyle", {}))
    text = "".join(
        piece
        for part in array(following.get("elements", []))
        if isinstance(piece := obj(obj(part).get("textRun", {})).get("content"), str)
    )
    return (
        bool(following)
        and "bullet" not in following
        and style.get("namedStyleType", "NORMAL_TEXT") == "NORMAL_TEXT"
        and bool(text.strip())
    )


def _split_whole_paragraph_run(
    runs: tuple[TableRunRange, ...], visible: list[_Segment], *, start: int, end: int
) -> tuple[TableRunRange, ...]:
    whole_paragraph = len(runs) == 1 and (runs[0].start, runs[0].end) == (start, end)
    if not whole_paragraph:
        return runs
    text = "".join(segment.content for segment in visible)
    middle = start + utf16_length(text[: len(text) // 2])
    if not start < middle < end:
        return ()
    (run,) = runs
    return (run.model_copy(update={"end": middle}), run.model_copy(update={"start": middle}))


def _list_element(
    tabs: dict[DocsTabId, _Json],
    target: ListFontTarget | ScriptParagraphTarget | CodeBlockTarget | BlankSpacerTarget,
) -> _Json:
    return obj(array(obj(tabs[target.tab_id]["body"])["content"])[target.body_ordinal])


def _project_lists(document: _Json, lists: tuple[ListFontTarget, ...], *, applied: bool) -> None:
    tabs = _tabs(document)
    if len({(target.tab_id, target.body_ordinal) for target in lists}) != len(lists):
        raise ValueError
    for target in lists:
        element = _list_element(tabs, target)
        paragraph = obj(element["paragraph"])
        if (
            element.get("startIndex") != target.start
            or element.get("endIndex") != target.end + 1
            or not isinstance(paragraph.get("bullet"), dict)
        ):
            raise ValueError
        paragraph["elements"] = _canonical_list_runs(element, target, applied=applied)
        if target.space_below is not None:
            _project_list_spacing(paragraph, target.space_below, applied=applied)


def _project_list_spacing(paragraph: _Json, space_below: int, *, applied: bool) -> None:
    below = obj(paragraph.setdefault("paragraphStyle", {})).pop("spaceBelow", None)
    expected = (
        _matches(below, {"magnitude": space_below, "unit": "PT"})
        if applied
        else _space_unset(below)
    )
    if not expected:
        raise ValueError


def _space_unset(value: JsonValue) -> bool:
    return value is None or value == {"unit": "PT"}


def _canonical_list_runs(
    element: _Json, target: ListFontTarget | ScriptParagraphTarget, *, applied: bool
) -> list[JsonValue]:
    merged: list[_Segment] = []
    for segment in _segments(element):
        style = deepcopy(segment.style)
        if segment.terminator:
            _project_list_terminator(style, target)
        else:
            _project_list_segment(style, segment, target, check=applied)
        if merged and merged[-1].style == style:
            previous = merged[-1]
            merged[-1] = previous._replace(
                end=segment.end, content=previous.content + segment.content
            )
        else:
            merged.append(segment._replace(style=style))
    return [
        {
            "startIndex": item.start,
            "endIndex": item.end,
            "textRun": {"content": item.content, "textStyle": item.style},
        }
        for item in merged
    ]


def _project_list_segment(
    style: _Json, segment: _Segment, target: ListFontTarget | ScriptParagraphTarget, *, check: bool
) -> None:
    covering = [run for run in target.runs if run.start < segment.end and segment.start < run.end]
    if not covering:
        return
    contiguous = all(left.end == right.start for left, right in pairwise(covering))
    uniform = len({run.bold for run in covering}) == 1 and (
        not check or len({run.family for run in covering}) == 1
    )
    if not contiguous or covering[0].start > segment.start or covering[-1].end < segment.end:
        raise ValueError
    if not uniform:
        raise ValueError
    color = _planned_color(target)
    if check and not _segment_reads_as_planned(style, covering[0], target, color):
        raise ValueError
    style.pop("weightedFontFamily", None)
    if color is not None:
        style.pop("foregroundColor", None)


def _segment_reads_as_planned(
    style: _Json,
    run: TableRunRange,
    target: ListFontTarget | ScriptParagraphTarget,
    color: str | None,
) -> bool:
    family = {"fontFamily": run.family or TABLE_FONT_FAMILY, "weight": target.weight}
    return (
        style.get("weightedFontFamily") == family
        and (run.bold is None or style.get("bold") is run.bold)
        and (color is None or _colored_as_planned(style, color))
    )


def _colored_as_planned(style: _Json, color: str) -> bool:
    observed = obj(style.get("foregroundColor", {}))
    return set(observed) == {"color"} and _matches(observed, _rgb_color(color))


def _project_list_terminator(style: _Json, target: ListFontTarget | ScriptParagraphTarget) -> None:
    last = target.runs[-1]
    if last.end != target.end:
        return
    style.pop("weightedFontFamily", None)
    if last.bold is not None and not target.bold_terminator:
        style.pop("bold", None)
    if _planned_color(target) is not None:
        style.pop("foregroundColor", None)
