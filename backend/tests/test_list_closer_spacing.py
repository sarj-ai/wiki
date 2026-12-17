from pydantic import JsonValue, RootModel

from app.document_transform.brand import (
    SarjBrandProfile,
    build_copy_mutations,
    paragraph_spacing,
    with_list_closers,
)
from app.document_transform.ir import DocumentIR, parse_google_document, utf16_length
from app.document_transform.readability_json import integer, obj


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
