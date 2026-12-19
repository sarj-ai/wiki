from pydantic import JsonValue
import pytest

from app.document_transform.native_fonts.context import (
    NativeFontValues,
    resolve_native_font_values,
)
from app.document_transform.native_fonts.semantics import capture_font_semantics


type Json = dict[str, JsonValue]


def _document(normal: Json | None) -> Json:
    document_tab: Json = {}
    if normal is not None:
        document_tab["namedStyles"] = {
            "styles": [{"namedStyleType": "NORMAL_TEXT", "textStyle": normal}]
        }
    return {"tabs": [{"tabProperties": {"tabId": "t.0"}, "documentTab": document_tab}]}


def test_imported_unset_normal_text_resolves_to_docs_default_weight() -> None:
    document = _document({"fontSize": {"magnitude": 11, "unit": "PT"}})
    assert resolve_native_font_values(document, "t.0", {}, {}) == NativeFontValues(False, 400)
    assert resolve_native_font_values(document, "t.0", {}, {"bold": True}) == NativeFontValues(
        True, 400
    )


@pytest.mark.parametrize(
    ("normal", "text_style"),
    [
        (None, {}),
        ({}, {"weightedFontFamily": {"fontFamily": "Arial"}}),
        ({"weightedFontFamily": {"fontFamily": "Arial"}}, {}),
        ({}, {"bold": "yes"}),
        ({}, {"weightedFontFamily": {"fontFamily": "Arial", "weight": 450}}),
    ],
    ids=[
        "missing_chain",
        "run_family_without_weight",
        "parent_family_without_weight",
        "bad_bold",
        "bad_weight",
    ],
)
def test_ambiguous_or_malformed_values_stay_unknown(normal: Json | None, text_style: Json) -> None:
    values = resolve_native_font_values(_document(normal), "t.0", {}, text_style)
    assert values.bold is None or values.weight is None


def test_linked_paragraph_in_unset_document_has_font_semantics() -> None:
    document = _document({})
    element: Json = {
        "startIndex": 1,
        "endIndex": 25,
        "paragraph": {
            "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"},
            "elements": [
                {
                    "startIndex": 1,
                    "endIndex": 9,
                    "textRun": {"content": "See the ", "textStyle": {}},
                },
                {
                    "startIndex": 9,
                    "endIndex": 20,
                    "textRun": {
                        "content": "linked docs",
                        "textStyle": {"link": {"url": "https://example.test"}, "underline": True},
                    },
                },
                {
                    "startIndex": 20,
                    "endIndex": 25,
                    "textRun": {"content": " now\n", "textStyle": {}},
                },
            ],
        },
    }
    semantics = capture_font_semantics(
        document, "t.0", element, target_font_family="Nunito", preserve_family=False
    )
    assert [(item.end, item.bold, item.weight) for item in semantics.intervals] == [
        (24, False, 400)
    ]
