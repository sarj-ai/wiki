from copy import deepcopy
from dataclasses import dataclass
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


def table(document: Json) -> Json:
    body = obj(obj(obj(array(document["tabs"])[0])["documentTab"])["body"])
    return obj(array(body["content"])[-1])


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
    rows = table_rows(result)
    for request in requests:
        if "updateTableCellStyle" in request:
            _apply_cell_style(rows, obj(request["updateTableCellStyle"]))
        elif "updateTableColumnProperties" in request:
            _apply_column_width(table(result), obj(request["updateTableColumnProperties"]))
        elif "updateParagraphStyle" in request:
            _apply_paragraph_style(rows, obj(request["updateParagraphStyle"]))
        else:
            _apply_text_style(rows, obj(request["updateTextStyle"]))
    return result


def _apply_column_width(element: Json, update: Json) -> None:
    (column,) = array(update["columnIndices"])
    style = obj(obj(element["table"]).setdefault("tableStyle", {}))
    columns = array(style["tableColumnProperties"])
    written = obj(update["tableColumnProperties"])
    columns[integer(column)] = {field: deepcopy(written[field]) for field in ("widthType", "width")}


def _apply_paragraph_style(rows: list[Json], update: Json) -> None:
    bounds = obj(update["range"])
    low, high = integer(bounds["startIndex"]), integer(bounds["endIndex"])
    written = obj(update["paragraphStyle"])
    for row in rows:
        for cell in array(row["tableCells"]):
            for value in array(obj(cell)["content"]):
                element = obj(value)
                if integer(element["endIndex"]) <= low or integer(element["startIndex"]) >= high:
                    continue
                style = obj(obj(element["paragraph"]).setdefault("paragraphStyle", {}))
                for field in str(update["fields"]).split(","):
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


def _apply_text_style(rows: list[Json], update: Json) -> None:
    bounds = obj(update["range"])
    low, high = integer(bounds["startIndex"]), integer(bounds["endIndex"])
    for row in rows:
        for cell in array(row["tableCells"]):
            for element in array(obj(cell)["content"]):
                _style_paragraph(obj(element), low, high, update)


def _style_paragraph(element: Json, low: int, high: int, update: Json) -> None:
    if integer(element["endIndex"]) <= low or integer(element["startIndex"]) >= high:
        return
    parts: list[JsonValue] = []
    for part in paragraph_parts(element):
        start, end = integer(part["startIndex"]), integer(part["endIndex"])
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
