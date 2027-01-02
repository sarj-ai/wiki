from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field as dataclass_field
from itertools import pairwise

from pydantic import JsonValue

from app.document_transform.readability_json import array, integer, obj


type Json = dict[str, JsonValue]

TABLE_START = 100


def utf16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def html_import_table_document(
    base: Json,
    rows: tuple[tuple[str, ...], ...] = (("Name", "Value"), ("Alpha", "Beta")),
    *,
    header_rows: int = 1,
    text_style: Json | None = None,
    padding_pt: float | None = None,
) -> Json:
    document = deepcopy(base)
    document["documentId"] = "source"
    cursor = TABLE_START + 1
    table_rows: list[JsonValue] = []
    for row_index, row in enumerate(rows):
        row_start = cursor
        cursor += 1
        cells: list[JsonValue] = []
        for text in row:
            paragraph_start = cursor + 1
            paragraph_end = paragraph_start + utf16(text) + 1
            cells.append(
                _cell(
                    _CellBounds(cursor, paragraph_start, paragraph_end),
                    text,
                    text_style or {},
                    _padding(padding_pt),
                )
            )
            cursor = paragraph_end
        row_style: Json = {"minRowHeight": {"unit": "PT"}}
        if row_index < header_rows:
            row_style["tableHeader"] = True
        table_rows.append(
            {
                "startIndex": row_start,
                "endIndex": cursor,
                "tableRowStyle": row_style,
                "tableCells": cells,
            }
        )
    body = obj(obj(obj(array(document["tabs"])[0])["documentTab"])["body"])
    array(body["content"]).append(
        {
            "startIndex": TABLE_START,
            "endIndex": cursor + 1,
            "table": {"rows": len(rows), "columns": len(rows[0]), "tableRows": table_rows},
        }
    )
    return document


@dataclass(frozen=True, slots=True)
class _CellBounds:
    start: int
    paragraph_start: int
    paragraph_end: int


def _padding(points: float | None) -> Json:
    return {"unit": "PT"} if points is None else {"magnitude": points, "unit": "PT"}


def _cell(bounds: _CellBounds, text: str, style: Json, padding: Json) -> Json:
    return {
        "startIndex": bounds.start,
        "endIndex": bounds.paragraph_end,
        "tableCellStyle": {
            "backgroundColor": {},
            "columnSpan": 1,
            "rowSpan": 1,
            "contentAlignment": "TOP",
            "paddingTop": deepcopy(padding),
            "paddingBottom": deepcopy(padding),
            "paddingLeft": deepcopy(padding),
            "paddingRight": deepcopy(padding),
        },
        "content": [
            {
                "startIndex": bounds.paragraph_start,
                "endIndex": bounds.paragraph_end,
                "paragraph": {
                    "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"},
                    "elements": [
                        {
                            "startIndex": bounds.paragraph_start,
                            "endIndex": bounds.paragraph_end,
                            "textRun": {"content": text + "\n", "textStyle": deepcopy(style)},
                        }
                    ],
                },
            }
        ],
    }


def body_content(document: Json) -> list[JsonValue]:
    body = obj(obj(obj(array(document["tabs"])[0])["documentTab"])["body"])
    return array(body["content"])


def table(document: Json) -> Json:
    return next(obj(item) for item in reversed(body_content(document)) if "table" in obj(item))


def table_rows(document: Json) -> list[Json]:
    return [obj(row) for row in array(obj(table(document)["table"])["tableRows"])]


def table_cell(document: Json, row: int, cell: int) -> Json:
    return obj(array(table_rows(document)[row]["tableCells"])[cell])


def cell_style(document: Json, row: int, cell: int) -> Json:
    return obj(table_cell(document, row, cell)["tableCellStyle"])


def cell_paragraph(document: Json, row: int, cell: int) -> Json:
    return obj(array(table_cell(document, row, cell)["content"])[0])


def paragraph_parts(element: Json) -> list[Json]:
    return [obj(part) for part in array(obj(element["paragraph"])["elements"])]


def text_run(part: Json) -> Json:
    return obj(part["textRun"])


def run_style(part: Json) -> Json:
    return obj(text_run(part).setdefault("textStyle", {}))


def bold_cells(document: Json, rows: tuple[int, ...], columns: tuple[int, ...]) -> Json:
    for row in rows:
        for column in columns:
            for part in paragraph_parts(cell_paragraph(document, row, column)):
                run_style(part)["bold"] = True
    return document


def bold_cell_text(
    document: Json,
    row: int,
    column: int,
    *,
    characters: int | None = None,
    mark: bool | None = None,
) -> Json:
    element = cell_paragraph(document, row, column)
    (part,) = paragraph_parts(element)
    text, start = str(text_run(part)["content"]), integer(part["startIndex"])
    cut = len(text) - 1 if characters is None else characters
    obj(element["paragraph"])["elements"] = [
        {
            "startIndex": start,
            "endIndex": start + cut,
            "textRun": {"content": text[:cut], "textStyle": {"bold": True}},
        },
        {
            "startIndex": start + cut,
            "endIndex": part["endIndex"],
            "textRun": {
                "content": text[cut:],
                "textStyle": {} if mark is None else {"bold": mark},
            },
        },
    ]
    return document


@dataclass(frozen=True, slots=True)
class CellRun:
    text: str
    style: Json = dataclass_field(default_factory=dict[str, JsonValue])


def cell_with_runs(document: Json, row: int, column: int, *runs: CellRun) -> Json:
    element = cell_paragraph(document, row, column)
    (part,) = paragraph_parts(element)
    assert text_run(part)["content"] == "".join(run.text for run in runs) + "\n"
    start = integer(part["startIndex"])
    elements: list[JsonValue] = []
    for run in (*runs, CellRun("\n")):
        end = start + utf16(run.text)
        payload: Json = {"textRun": {"content": run.text, "textStyle": deepcopy(run.style)}}
        elements.append(_indexed(start, end, payload))
        start = end
    obj(element["paragraph"])["elements"] = elements
    return document


def cell_split_into_paragraphs(document: Json, row: int, column: int, *, at: int) -> Json:
    element = cell_paragraph(document, row, column)
    parts = paragraph_parts(element)
    cut = integer(element["startIndex"]) + at
    (space,) = [part for part in parts if integer(part["startIndex"]) == cut]
    assert text_run(space)["content"] == " "
    text_run(space)["content"] = "\n"
    index = parts.index(space) + 1
    second = deepcopy(element)
    second["startIndex"], element["endIndex"] = cut + 1, cut + 1
    obj(element["paragraph"])["elements"] = [*parts[:index]]
    obj(second["paragraph"])["elements"] = [*deepcopy(parts[index:])]
    array(table_cell(document, row, column)["content"]).append(second)
    return document


def with_cell_line_spacing(document: Json, percent: int) -> Json:
    for row in table_rows(document):
        for cell in array(row["tableCells"]):
            for value in array(obj(cell)["content"]):
                paragraph = obj(obj(value)["paragraph"])
                obj(paragraph.setdefault("paragraphStyle", {}))["lineSpacing"] = percent
    return document


def paragraph_text(element: Json) -> str:
    return "".join(str(text_run(part)["content"]) for part in paragraph_parts(element))


def apply_table_requests(document: Json, requests: list[Json]) -> Json:
    result = deepcopy(document)
    for request in requests:
        if "updateDocumentStyle" in request:
            _apply_document_style(result, obj(request["updateDocumentStyle"]))
        elif "updateTableCellStyle" in request:
            _apply_cell_style(table_rows(result), obj(request["updateTableCellStyle"]))
        elif "updateTableRowStyle" in request:
            _apply_row_style(table_rows(result), obj(request["updateTableRowStyle"]))
        elif "updateTableColumnProperties" in request:
            _apply_column_width(table(result), obj(request["updateTableColumnProperties"]))
        elif "updateParagraphStyle" in request:
            _apply_paragraph_style(
                _paragraph_elements(result), obj(request["updateParagraphStyle"])
            )
        else:
            _apply_text_style(_paragraph_elements(result), obj(request["updateTextStyle"]))
    return result


def _apply_document_style(document: Json, update: Json) -> None:
    tab = obj(obj(array(document["tabs"])[0])["documentTab"])
    style = obj(tab.setdefault("documentStyle", {}))
    for field in str(update["fields"]).split(","):
        style[field] = deepcopy(obj(update["documentStyle"])[field])


def _paragraph_elements(document: Json) -> list[Json]:
    elements: list[Json] = []
    for value in body_content(document):
        item = obj(value)
        if "paragraph" in item:
            elements.append(item)
        elif "table" in item:
            elements.extend(
                obj(element)
                for row in array(obj(item["table"])["tableRows"])
                for cell in array(obj(row)["tableCells"])
                for element in array(obj(cell)["content"])
            )
    return elements


def _apply_row_style(rows: list[Json], update: Json) -> None:
    for index in array(update["rowIndices"]):
        style = obj(rows[integer(index)].setdefault("tableRowStyle", {}))
        for field in str(update["fields"]).split(","):
            style[field] = deepcopy(obj(update["tableRowStyle"])[field])


def _apply_column_width(element: Json, update: Json) -> None:
    (column,) = array(update["columnIndices"])
    style = obj(obj(element["table"]).setdefault("tableStyle", {}))
    columns = array(style["tableColumnProperties"])
    written = obj(update["tableColumnProperties"])
    columns[integer(column)] = {field: deepcopy(written[field]) for field in ("widthType", "width")}


def _apply_paragraph_style(elements: list[Json], update: Json) -> None:
    bounds = obj(update["range"])
    low, high = integer(bounds["startIndex"]), integer(bounds["endIndex"])
    written = obj(update["paragraphStyle"])
    for element in elements:
        if integer(element["endIndex"]) <= low or integer(element["startIndex"]) >= high:
            continue
        style = obj(obj(element["paragraph"]).setdefault("paragraphStyle", {}))
        for field in str(update["fields"]).split(","):
            parent, _, child = field.partition(".")
            if child:
                obj(style.setdefault(parent, {}))[child] = deepcopy(obj(written[parent])[child])
            else:
                style[field] = deepcopy(written[field])


def _apply_cell_style(rows: list[Json], update: Json) -> None:
    cell_range = obj(update["tableRange"])
    location = obj(cell_range["tableCellLocation"])
    first = integer(location["columnIndex"])
    cells = array(rows[integer(location["rowIndex"])]["tableCells"])
    for value in cells[first : first + integer(cell_range["columnSpan"])]:
        cell = obj(value)
        style = obj(cell.setdefault("tableCellStyle", {}))
        for field in str(update["fields"]).split(","):
            style[field] = deepcopy(obj(update["tableCellStyle"])[field])
    _drop_merged_interior_borders(rows)


def merge_cells(document: Json, row: int, column: int, *, rows: int = 1, columns: int = 1) -> Json:
    style = cell_style(document, row, column)
    style["rowSpan"], style["columnSpan"] = rows, columns
    return document


def _drop_merged_interior_borders(rows: list[Json]) -> None:
    for row_index, row in enumerate(rows):
        for column, value in enumerate(array(row["tableCells"])):
            style = obj(obj(value).get("tableCellStyle", {}))
            span = _Span(
                row_index,
                column,
                integer(style.get("rowSpan", 1)),
                integer(style.get("columnSpan", 1)),
            )
            _drop_interior(rows, span)


@dataclass(frozen=True, slots=True)
class _Span:
    row: int
    column: int
    rows: int
    columns: int


def _drop_interior(rows: list[Json], span: _Span) -> None:
    last_row, last_column = span.row + span.rows - 1, span.column + span.columns - 1
    for row in range(span.row, last_row + 1):
        for column in range(span.column, last_column + 1):
            style = obj(obj(array(rows[row]["tableCells"])[column])["tableCellStyle"])
            interior = {
                "borderTop": row > span.row,
                "borderBottom": row < last_row,
                "borderLeft": column > span.column,
                "borderRight": column < last_column,
            }
            for key in (key for key, inside in interior.items() if inside):
                style.pop(key, None)


def _apply_text_style(elements: list[Json], update: Json) -> None:
    bounds = obj(update["range"])
    low, high = integer(bounds["startIndex"]), integer(bounds["endIndex"])
    for element in elements:
        _style_paragraph(element, low, high, update)


def _docs_extends_write_to_paragraph_mark(element: Json, high: int) -> bool:
    return high == integer(element["endIndex"]) - 1


def _style_paragraph(element: Json, low: int, high: int, update: Json) -> None:
    if integer(element["endIndex"]) <= low or integer(element["startIndex"]) >= high:
        return
    if _docs_extends_write_to_paragraph_mark(element, high):
        high += 1
    parts: list[JsonValue] = []
    for part in paragraph_parts(element):
        start, end = integer(part["startIndex"]), integer(part["endIndex"])
        if "textRun" not in part:
            assert end <= low or start >= high
            parts.append(part)
            continue
        cuts = sorted({start, end, min(max(low, start), end), min(max(high, start), end)})
        remaining = str(text_run(part)["content"])
        for left, right in pairwise(cuts):
            piece = ""
            while utf16(piece) < right - left:
                piece, remaining = piece + remaining[0], remaining[1:]
            split = deepcopy(part)
            split["startIndex"], split["endIndex"] = left, right
            text_run(split)["content"] = piece
            if low <= left and right <= high:
                _write_text_fields(run_style(split), update)
            parts.append(split)
    obj(element["paragraph"])["elements"] = parts


def _write_text_fields(style: Json, update: Json) -> None:
    fields = str(update["fields"]).split(",")
    if "weightedFontFamily" in fields and "bold" not in fields:
        style.pop("bold", None)
    for field in fields:
        style[field] = deepcopy(obj(update["textStyle"])[field])


@dataclass(frozen=True, slots=True)
class BodyRun:
    text: str
    bold: bool = False
    code: bool = False


def with_body_paragraph(document: Json, runs: tuple[BodyRun, ...], *, rtl: bool) -> Json:
    content = body_content(document)
    start = integer(obj(content[-1])["endIndex"])
    elements: list[JsonValue] = []
    cursor = start
    for index, run in enumerate(runs):
        text = run.text + ("\n" if index == len(runs) - 1 else "")
        style: Json = {"bold": True} if run.bold else {}
        if run.code:
            style.update(deepcopy(INLINE_CODE_STYLE))
        elements.append(
            {
                "startIndex": cursor,
                "endIndex": cursor + utf16(text),
                "textRun": {"content": text, "textStyle": style},
            }
        )
        cursor += utf16(text)
    content.append(
        {
            "startIndex": start,
            "endIndex": cursor,
            "paragraph": {
                "paragraphStyle": {
                    "namedStyleType": "NORMAL_TEXT",
                    "direction": "RIGHT_TO_LEFT" if rtl else "LEFT_TO_RIGHT",
                },
                "elements": elements,
            },
        }
    )
    return document


ARABIC_CELL = "سيئة كثير"
ARABIC_LINE = "يا هلا [الاسم]! وش تحب نناديك؟"
MIXED_LINE = (BodyRun("Button: "), BodyRun("فاهم / Got it", bold=True))


def arabic_document(build: Callable[[tuple[tuple[str, ...], ...]], Json]) -> Json:
    document = build((("Score", "Meaning"), ("1", ARABIC_CELL)))
    with_body_paragraph(document, (BodyRun(ARABIC_LINE),), rtl=True)
    return with_body_paragraph(document, MIXED_LINE, rtl=False)


ARABIC_LIST_ITEMS = ("يرد الوكيل على المكالمة خلال ثانيتين.", "يتحقق من هوية العميل.")


def arabic_list_document(build: Callable[[tuple[tuple[str, ...], ...]], Json]) -> Json:
    document = arabic_document(build)
    tab = obj(obj(array(document["tabs"])[0])["documentTab"])
    tab["lists"] = {"kix.list.ar": {"listProperties": {"nestingLevels": [{}]}}}
    for text in ARABIC_LIST_ITEMS:
        with_body_paragraph(document, (BodyRun(text),), rtl=True)
        item = obj(obj(body_content(document)[-1])["paragraph"])
        item["bullet"] = {"listId": "kix.list.ar", "textStyle": {}}
    return with_body_paragraph(document, (BodyRun("Closing note after the list."),), rtl=False)


INLINE_CODE_STYLE: Json = {
    "weightedFontFamily": {"fontFamily": "Roboto Mono", "weight": 400},
    "foregroundColor": {"color": {"rgbColor": {"red": 0.09, "green": 0.5, "blue": 0.22}}},
}
INLINE_CODE_LINE = (
    BodyRun("Use "),
    BodyRun("speech_rate", code=True),
    BodyRun(" instead of "),
    BodyRun("voice_speed", code=True),
    BodyRun("."),
)


def inline_code_document(build: Callable[[tuple[tuple[str, ...], ...]], Json]) -> Json:
    document = build((("Field", "Meaning"), ("rate", "Speech rate")))
    with_body_paragraph(document, INLINE_CODE_LINE, rtl=False)
    tab = obj(obj(array(document["tabs"])[0])["documentTab"])
    tab["lists"] = {"kix.list.code": {"listProperties": {"nestingLevels": [{}]}}}
    with_body_paragraph(
        document,
        (BodyRun("New "), BodyRun("call.ended", code=True), BodyRun(" webhook field.")),
        rtl=False,
    )
    obj(obj(body_content(document)[-1])["paragraph"])["bullet"] = {
        "listId": "kix.list.code",
        "textStyle": {},
    }
    return with_body_paragraph(document, (BodyRun("Closing note after the list."),), rtl=False)


def arabic_then_prose_document(build: Callable[[tuple[tuple[str, ...], ...]], Json]) -> Json:
    document = arabic_document(build)
    with_body_paragraph(document, (BodyRun(ARABIC_LINE),), rtl=True)
    return with_body_paragraph(
        document, (BodyRun("Hey [first name]! Before we start."),), rtl=False
    )


RULED_START = 11
RULED_TEXT = "2. 🤖 Introduce a voice agent"
_RULED_HEADING_3: Json = {
    "namedStyleType": "HEADING_3",
    "paragraphStyle": {"spaceAbove": {"magnitude": 12, "unit": "PT"}},
    "textStyle": {"bold": True, "fontSize": {"magnitude": 14, "unit": "PT"}},
}


def _indexed(start: int, end: int, payload: Json) -> Json:
    return {"startIndex": start, "endIndex": end, **payload}


def _ruled_run(start: int, text: str, style: Json | None = None) -> Json:
    return _indexed(
        start, start + utf16(text), {"textRun": {"content": text, "textStyle": style or {}}}
    )


CODE_BLOCK_EDGE: Json = {
    "textRun": {
        "content": "\ue907",
        "textStyle": {"foregroundColor": {"color": {"rgbColor": {"red": 0.2, "green": 0.3}}}},
    }
}
RULE_EDGE: Json = {"horizontalRule": {"textStyle": {}}}


def ruled_document(
    base: Json,
    *,
    named: str = "HEADING_3",
    text: str = RULED_TEXT,
    run_style: Json | None = None,
    edge: Json | None = None,
    prefixed: bool = True,
) -> Json:
    document = deepcopy(base)
    document["documentId"] = "source"
    tab = obj(obj(array(document["tabs"])[0])["documentTab"])
    array(obj(tab["namedStyles"])["styles"]).append(deepcopy(_RULED_HEADING_3))
    text_start = RULED_START + int(prefixed)
    end = text_start + utf16(text) + 1
    prefix = [_indexed(RULED_START, text_start, deepcopy(edge or RULE_EDGE))] if prefixed else []
    paragraph: Json = {
        "paragraphStyle": {
            "namedStyleType": named,
            "direction": "LEFT_TO_RIGHT" if prefixed else "RIGHT_TO_LEFT",
        },
        "elements": [*prefix, _ruled_run(text_start, text + "\n", run_style)],
    }
    array(obj(tab["body"])["content"]).append(_indexed(RULED_START, end, {"paragraph": paragraph}))
    return document


def ruled_heading(document: Json) -> Json:
    tab = obj(obj(array(document["tabs"])[0])["documentTab"])
    return obj(obj(array(obj(tab["body"])["content"])[-1])["paragraph"])


def code_block_closer_document(base: Json) -> Json:
    document = deepcopy(base)
    document["documentId"] = "source"
    tab = obj(obj(array(document["tabs"])[0])["documentTab"])
    code = "x = 1\n"
    code_style: Json = {
        "fontSize": {"magnitude": 9, "unit": "PT"},
        "weightedFontFamily": {"fontFamily": "Roboto Mono", "weight": 400},
    }
    closer = RULED_START + 1 + utf16(code)
    paragraphs = [
        (
            RULED_START,
            [
                _indexed(RULED_START, RULED_START + 1, deepcopy(CODE_BLOCK_EDGE)),
                _ruled_run(RULED_START + 1, code, code_style),
            ],
        ),
        (
            closer,
            [
                _indexed(closer, closer + 1, deepcopy(CODE_BLOCK_EDGE)),
                _ruled_run(closer + 1, "\n"),
            ],
        ),
    ]
    for start, elements in paragraphs:
        end = integer(obj(elements[-1])["endIndex"])
        paragraph: Json = {
            "paragraphStyle": {"namedStyleType": "NORMAL_TEXT", "direction": "LEFT_TO_RIGHT"},
            "elements": list(elements),
        }
        array(obj(tab["body"])["content"]).append(_indexed(start, end, {"paragraph": paragraph}))
    return document


SMALL_PRINT = "CONFIDENTIAL · Proposal SA-2027-014"
SMALL_PRINT_STYLE: Json = {
    "fontSize": {"magnitude": 9, "unit": "PT"},
    "foregroundColor": {"color": {"rgbColor": {"red": 0.4, "green": 0.4, "blue": 0.4}}},
}


def small_print_document(build: Callable[[tuple[tuple[str, ...], ...]], Json]) -> Json:
    document = with_body_paragraph(
        build((("Item", "Total"), ("Platform fee", "144,000"))), (BodyRun(SMALL_PRINT),), rtl=False
    )
    paragraph = obj(obj(body_content(document)[-1])["paragraph"])
    obj(paragraph["paragraphStyle"])["alignment"] = "END"
    for part in array(paragraph["elements"]):
        obj(obj(part)["textRun"])["textStyle"] = deepcopy(SMALL_PRINT_STYLE)
    return document


def with_body_shading(document: Json) -> Json:
    cell_style(document, 1, 1)["backgroundColor"] = {
        "color": {"rgbColor": {"red": 1, "green": 0.95, "blue": 0.8}}
    }
    return document


PRE_CODE = "trunk_pools:\v  ruh:\v    - carrier: stc-primary\v      weight: 100"
PRE_CODE_STYLE: Json = {"weightedFontFamily": {"fontFamily": "Courier", "weight": 400}}


def pre_code_document(build: Callable[[tuple[tuple[str, ...], ...]], Json]) -> Json:
    document = with_body_paragraph(
        build((("Item", "Total"), ("Platform fee", "144,000"))), (BodyRun(PRE_CODE),), rtl=False
    )
    paragraph = obj(obj(body_content(document)[-1])["paragraph"])
    obj(paragraph["paragraphStyle"])["shading"] = {"backgroundColor": {}}
    obj(obj(array(paragraph["elements"])[0])["textRun"])["textStyle"] = deepcopy(PRE_CODE_STYLE)
    return document


PLAIN_YAML = (
    'worker:\v  active: false\v  release_date: "2026-12-22"\v  queues:\v'
    "    - name: catalog-refresh\v      budget_seconds: 35\v"
    '      labels: ["build:night", "weekend"]\v    - name: index-backfill\v'
    "      budget_seconds: 80\v  # Review the query limit before enabling the standby worker.\v"
    "  query_limit: 120"
)


def plain_yaml_document(
    build: Callable[[tuple[tuple[str, ...], ...]], Json], text: str = PLAIN_YAML
) -> Json:
    document = with_body_paragraph(
        build((("Item", "Total"), ("Platform fee", "144,000"))), (BodyRun(text),), rtl=False
    )
    paragraph = obj(obj(body_content(document)[-1])["paragraph"])
    obj(obj(array(paragraph["elements"])[0])["textRun"])["textStyle"] = {
        "weightedFontFamily": {"fontFamily": "Arial", "weight": 400}
    }
    return with_body_paragraph(
        document, (BodyRun("Owner: catalog team. Review date: December 22, 2026."),), rtl=False
    )


def fenced_code_document(
    build: Callable[[tuple[tuple[str, ...], ...]], Json], lines: tuple[str, ...]
) -> Json:
    document = build((("Item", "Total"), ("Platform fee", "144,000")))
    for text in ("Copy this as written.", *lines, "Ask the platform team first."):
        document = with_body_paragraph(document, (BodyRun(text),), rtl=False)
        for part in paragraph_parts(obj(body_content(document)[-1])):
            text_run(part)["textStyle"] = {}
    return document


MANUAL_TITLE = "Weekly status: Voice platform"
MANUAL_TITLE_STYLE: Json = {"bold": True, "fontSize": {"magnitude": 20, "unit": "PT"}}


def manual_title_document(build: Callable[[tuple[tuple[str, ...], ...]], Json]) -> Json:
    document = with_body_paragraph(
        build((("Item", "Total"), ("Platform fee", "144,000"))), (BodyRun(MANUAL_TITLE),), rtl=False
    )
    paragraph = obj(obj(body_content(document)[-1])["paragraph"])
    for part in array(paragraph["elements"]):
        obj(obj(part)["textRun"])["textStyle"] = deepcopy(MANUAL_TITLE_STYLE)
    return document


IMPORTED_SPACER_STYLE: Json = {
    "direction": "LEFT_TO_RIGHT",
    "indentFirstLine": {"unit": "PT"},
    "indentStart": {"unit": "PT"},
    "namedStyleType": "NORMAL_TEXT",
    "spaceAbove": {"unit": "PT"},
    "spaceBelow": {"unit": "PT"},
}


def with_imported_spacer(document: Json) -> Json:
    content = body_content(document)
    start = integer(obj(content[-1])["endIndex"])
    content.append(
        {
            "startIndex": start,
            "endIndex": start + 1,
            "paragraph": {
                "paragraphStyle": deepcopy(IMPORTED_SPACER_STYLE),
                "elements": [
                    {
                        "startIndex": start,
                        "endIndex": start + 1,
                        "textRun": {"content": "\n", "textStyle": {}},
                    }
                ],
            },
        }
    )
    return document


def imported_spacer_document(build: Callable[[tuple[tuple[str, ...], ...]], Json]) -> Json:
    document = with_body_paragraph(
        build((("Item", "Total"), ("Platform fee", "144,000"))),
        (BodyRun("Check three things:"),),
        rtl=False,
    )
    with_imported_spacer(document)
    return with_body_paragraph(document, (BodyRun("Then call support."),), rtl=False)


def pasted_border(*, bordered: bool = True) -> Json:
    return {
        "color": {"color": {"rgbColor": {}}},
        "dashStyle": "SOLID",
        "width": {"magnitude": 0.75, "unit": "PT"} if bordered else {"unit": "PT"},
    }


def as_pasted(document: Json, widths: tuple[float, ...], *, bordered: bool = True) -> Json:
    for row in table_rows(document):
        for value in array(row["tableCells"]):
            style = obj(obj(value)["tableCellStyle"])
            style["contentAlignment"] = "MIDDLE"
            for side in ("Top", "Bottom", "Left", "Right"):
                style[f"border{side}"] = pasted_border(bordered=bordered)
                style[f"padding{side}"] = {"magnitude": 1, "unit": "PT"}
    obj(table(document)["table"])["tableStyle"] = {
        "tableColumnProperties": [
            {"widthType": "FIXED_WIDTH", "width": {"magnitude": width, "unit": "PT"}}
            for width in widths
        ]
    }
    return document
