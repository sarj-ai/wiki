from pydantic import JsonValue, RootModel
import pytest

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


@pytest.mark.parametrize(
    ("space_below", "gap"),
    [
        pytest.param({"magnitude": 6, "unit": "PT"}, 6, id="spaced-for-moved-notes"),
        pytest.param({"magnitude": 12, "unit": "PT"}, 2, id="authored-gap"),
        pytest.param({"magnitude": 2, "unit": "PT"}, 2, id="compact"),
        pytest.param({"unit": "PT"}, 2, id="unspaced"),
    ],
)
def test_final_list_item_keeps_the_gap_it_had_before_its_notes_moved(
    space_below: Json, gap: int
) -> None:
    document = _document("NORMAL_TEXT")
    body = obj(obj(obj(array(document["tabs"])[0])["documentTab"])["body"])
    items = array(body["content"])[:-1]
    for item in items:
        obj(obj(obj(item)["paragraph"])["paragraphStyle"])["spaceBelow"] = space_below
    body["content"] = items
    assert _space_below(parse_google_document(document, title="Workshop")) == [2, 2, gap]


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


_DATE_CHIP: Json = {
    "dateElement": {
        "dateId": "date",
        "dateElementProperties": {
            "displayText": "2026-12-22",
            "timestamp": "2026-12-22T00:00:00Z",
        },
    }
}
_LINKED_DATE: Json = {
    "textRun": {
        "content": "2026-12-22",
        "textStyle": {"link": {"url": "https://example.test"}},
    }
}


_FOOTNOTE: Json = {
    "footnoteReference": {
        "footnoteId": "fn.1",
        "footnoteNumber": "1",
        "textStyle": {"baselineOffset": "SUPERSCRIPT"},
    }
}


def _element_then_body(space_below: Json, element: Json) -> DocumentIR:
    dated: Json = {
        "startIndex": 1,
        "endIndex": 12,
        "paragraph": {
            "paragraphStyle": {"namedStyleType": "NORMAL_TEXT", "spaceBelow": space_below},
            "elements": [
                {"startIndex": 1, "endIndex": 11, **element},
                {"startIndex": 11, "endIndex": 12, "textRun": {"content": "\n"}},
            ],
        },
    }
    after = _paragraph(
        12,
        "The taller tray fits in the second drawer.",
        {"namedStyleType": "NORMAL_TEXT"},
        bullet=False,
    )
    document = _document("NORMAL_TEXT")
    obj(obj(array(document["tabs"])[0])["documentTab"])["body"] = {"content": [dated, after]}
    return parse_google_document(document, title="Workshop")


@pytest.mark.parametrize(
    ("space_below", "element", "gap"),
    [
        pytest.param({"magnitude": 6, "unit": "PT"}, _DATE_CHIP, 0, id="spaced-chip"),
        pytest.param({"magnitude": 2, "unit": "PT"}, _DATE_CHIP, 6, id="tight-chip"),
        pytest.param({"unit": "PT"}, _DATE_CHIP, 6, id="unspaced-chip"),
        pytest.param({"magnitude": 6, "unit": "PT"}, _LINKED_DATE, 6, id="linked-text"),
        pytest.param({"magnitude": 6, "unit": "PT"}, _FOOTNOTE, 0, id="spaced-footnote"),
        pytest.param({"unit": "PT"}, _FOOTNOTE, 6, id="unspaced-footnote"),
    ],
)
def test_only_a_spaced_native_element_paragraph_already_provides_the_gap(
    space_below: Json, element: Json, gap: int
) -> None:
    document = _element_then_body(space_below, element)
    assert [block.editable for block in document.blocks] == [False, True]
    body = with_list_closers(document).blocks[1]
    assert paragraph_spacing(body, SarjBrandProfile()).above == gap
