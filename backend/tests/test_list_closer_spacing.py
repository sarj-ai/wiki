from pydantic import JsonValue, RootModel

from app.document_transform.brand import (
    SarjBrandProfile,
    build_copy_mutations,
    paragraph_spacing,
    with_list_closers,
)
from app.document_transform.ir import DocumentIR, parse_google_document, utf16_length
from app.document_transform.readability_json import array, integer, obj


type Json = dict[str, JsonValue]


class _Request(RootModel[dict[str, JsonValue]]):
    pass


def _paragraph(start: int, text: str, style: Json, *, bullet: bool) -> Json:
    end = start + utf16_length(text) + 1
    paragraph: Json = {
        "paragraphStyle": style,
        "elements": [{"startIndex": start, "endIndex": end, "textRun": {"content": text + "\n"}}],
    }
    if bullet:
        paragraph["bullet"] = {"listId": "list", "nestingLevel": 0}
    return {"startIndex": start, "endIndex": end, "paragraph": paragraph}


def _document(after_list: str) -> Json:
    content: list[JsonValue] = []
    cursor = 1
    for text in ("Review evidence", "Confirm retries", "Record decision"):
        item = _paragraph(cursor, text, {"namedStyleType": "NORMAL_TEXT"}, bullet=True)
        content.append(item)
        cursor = integer(item["endIndex"])
    closing = _paragraph(
        cursor, "Baseline from the hiring report.", {"namedStyleType": after_list}, bullet=False
    )
    content.append(closing)
    return {
        "revisionId": "revision",
        "tabs": [
            {
                "tabProperties": {"tabId": "tab"},
                "documentTab": {
                    "body": {"content": content},
                    "lists": {"list": {"listProperties": {"nestingLevels": [{}]}}},
                },
            }
        ],
    }


def _parsed(after_list: str) -> DocumentIR:
    return parse_google_document(_document(after_list), title="Review")


def _space_below(document: DocumentIR) -> list[int]:
    requests = build_copy_mutations(
        document, document, profile=SarjBrandProfile(), headers=(), logo_uri=""
    )
    updates = [_Request.model_validate(request).root for request in requests]
    return [
        integer(
            obj(obj(obj(update["updateParagraphStyle"])["paragraphStyle"])["spaceBelow"])[
                "magnitude"
            ]
        )
        for update in updates
        if "updateParagraphStyle" in update
    ]


def test_last_list_item_before_body_text_gets_body_spacing_below() -> None:
    document = _parsed("NORMAL_TEXT")
    closers = with_list_closers(document)
    assert [block.closes_list for block in closers.blocks] == [False, False, True, False]
    assert paragraph_spacing(closers.blocks[2], SarjBrandProfile()).below == 6
    assert _space_below(document) == [2, 2, 6, 6]


def test_list_item_before_a_heading_keeps_the_compact_list_spacing() -> None:
    document = _parsed("HEADING_2")
    assert not any(block.closes_list for block in with_list_closers(document).blocks)
    assert _space_below(document)[:3] == [2, 2, 2]


def _code_then(following_style: str) -> DocumentIR:
    code = _paragraph(
        1, "uv run deploy --canary 10", {"namedStyleType": "NORMAL_TEXT"}, bullet=False
    )
    for element in array(obj(code["paragraph"])["elements"]):
        obj(obj(element)["textRun"])["textStyle"] = {
            "weightedFontFamily": {"fontFamily": "Courier New"}
        }
    after = _paragraph(
        integer(code["endIndex"]),
        "The canary sends a tenth of calls first.",
        {"namedStyleType": following_style},
        bullet=False,
    )
    document = _document("NORMAL_TEXT")
    obj(obj(array(document["tabs"])[0])["documentTab"])["body"] = {"content": [code, after]}
    return parse_google_document(document, title="Runbook")


def test_body_text_after_an_unstyled_code_paragraph_gets_body_spacing_above() -> None:
    document = _code_then("NORMAL_TEXT")
    assert [block.editable for block in document.blocks] == [False, True]
    marked = with_list_closers(document)
    assert [block.follows_unstyled_paragraph for block in marked.blocks] == [False, True]
    assert paragraph_spacing(marked.blocks[1], SarjBrandProfile()).above == 6


def test_heading_after_an_unstyled_code_paragraph_keeps_heading_spacing() -> None:
    document = _code_then("HEADING_2")
    assert not any(block.follows_unstyled_paragraph for block in with_list_closers(document).blocks)


def _table(start: int) -> Json:
    cell = _paragraph(start + 3, "Vendor", {"namedStyleType": "NORMAL_TEXT"}, bullet=False)
    end = integer(cell["endIndex"]) + 1
    return {
        "startIndex": start,
        "endIndex": end,
        "table": {
            "rows": 1,
            "columns": 1,
            "tableRows": [
                {
                    "startIndex": start + 1,
                    "endIndex": end,
                    "tableCells": [{"startIndex": start + 2, "endIndex": end, "content": [cell]}],
                }
            ],
        },
    }


def _table_then(following_style: str) -> DocumentIR:
    lead = _paragraph(1, "At a glance.", {"namedStyleType": "NORMAL_TEXT"}, bullet=False)
    table = _table(integer(lead["endIndex"]))
    after = _paragraph(
        integer(table["endIndex"]),
        "Based on public pages.",
        {"namedStyleType": following_style},
        bullet=False,
    )
    document = _document("NORMAL_TEXT")
    obj(obj(array(document["tabs"])[0])["documentTab"])["body"] = {"content": [lead, table, after]}
    return parse_google_document(document, title="Market")


def test_body_text_right_after_a_table_gets_body_spacing_above() -> None:
    document = _table_then("NORMAL_TEXT")
    body = [block for block in document.blocks if block.text != "Vendor"]
    assert [block.follows_table for block in body] == [False, True]
    marked = {block.text: block for block in with_list_closers(document).blocks}
    assert not marked["At a glance."].follows_unstyled_paragraph
    assert marked["Based on public pages."].follows_unstyled_paragraph
    assert paragraph_spacing(marked["Based on public pages."], SarjBrandProfile()).above == 6


def test_heading_right_after_a_table_keeps_heading_spacing() -> None:
    document = _table_then("HEADING_2")
    assert not any(block.follows_unstyled_paragraph for block in with_list_closers(document).blocks)
