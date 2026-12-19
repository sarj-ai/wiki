from dataclasses import dataclass

from pydantic import JsonValue
import pytest

from app.document_transform.brand import authored_text_colors
from app.document_transform.ir import (
    TextHighlight,
    authored_color_ranges,
    parse_google_document,
    text_color_hex,
)
from app.document_transform.native_visual_authority import visual_authority_block_ids
from app.document_transform.unslop import model_editable_blocks


type JsonObject = dict[str, JsonValue]

_GREY: JsonObject = {"color": {"rgbColor": {"red": 0.42, "green": 0.42, "blue": 0.42}}}
_RED: JsonObject = {"color": {"rgbColor": {"red": 0.8, "green": 0.1, "blue": 0.1}}}


@dataclass(frozen=True)
class _Text:
    content: str
    style: JsonObject


def _run(content: str, style: JsonObject, start: int) -> JsonValue:
    return {
        "startIndex": start,
        "endIndex": start + len(content),
        "textRun": {"content": content, "textStyle": style},
    }


def _document(
    runs: list[_Text], *, named_style: str = "NORMAL_TEXT", bullet: bool = False
) -> JsonObject:
    elements: list[JsonValue] = []
    cursor = 1
    for text in runs:
        elements.append(_run(text.content, text.style, cursor))
        cursor += len(text.content)
    paragraph: JsonObject = {
        "paragraphStyle": {"namedStyleType": named_style},
        "elements": elements,
    }
    if bullet:
        paragraph["bullet"] = {"listId": "kix.list"}
    lists: JsonObject = {"kix.list": {"listProperties": {"nestingLevels": [{"glyphSymbol": "-"}]}}}
    return {
        "revisionId": "revision",
        "tabs": [
            {
                "tabProperties": {"tabId": "t.0"},
                "documentTab": {
                    "namedStyles": {
                        "styles": [
                            {
                                "namedStyleType": "NORMAL_TEXT",
                                "textStyle": {"fontSize": {"magnitude": 11, "unit": "PT"}},
                            }
                        ]
                    },
                    "lists": lists if bullet else {},
                    "body": {
                        "content": [{"startIndex": 1, "endIndex": cursor, "paragraph": paragraph}]
                    },
                },
            }
        ],
    }


def test_grey_byline_is_body_prose_with_its_colour_kept() -> None:
    document = _document(
        [_Text("Owner: Product team", {"foregroundColor": _GREY}), _Text("\n", {})]
    )
    parsed = parse_google_document(document, title="Source")
    block = parsed.blocks[0]

    assert block.editable
    assert visual_authority_block_ids(document, parsed) == ()
    assert authored_text_colors(block) == (TextHighlight(0, 19, "#6b6b6b"),)


def test_coloured_word_inside_a_sentence_keeps_the_paragraph_editable() -> None:
    document = _document(
        [
            _Text("Escalations are ", {}),
            _Text("at risk", {"foregroundColor": _RED}),
            _Text(" now.\n", {}),
        ]
    )
    parsed = parse_google_document(document, title="Source")

    assert parsed.blocks[0].editable
    assert visual_authority_block_ids(document, parsed) == ()
    assert authored_text_colors(parsed.blocks[0]) == (TextHighlight(16, 23, "#cc1a1a"),)


def test_larger_coloured_text_is_still_an_authored_title() -> None:
    style: JsonObject = {"foregroundColor": _RED, "fontSize": {"magnitude": 20, "unit": "PT"}}
    document = _document([_Text("Launch review", style), _Text("\n", {})])
    parsed = parse_google_document(document, title="Source")

    assert visual_authority_block_ids(document, parsed) == ("b0",)


@pytest.mark.parametrize(
    ("named_style", "bullet"),
    [
        pytest.param("HEADING_2", False, id="heading"),
        pytest.param("NORMAL_TEXT", True, id="list-item"),
    ],
)
def test_mixed_colours_outside_body_prose_stay_font_only(*, named_style: str, bullet: bool) -> None:
    document = _document(
        [
            _Text("Escalations are ", {}),
            _Text("at risk", {"foregroundColor": _RED}),
            _Text(" now.\n", {}),
        ],
        named_style=named_style,
        bullet=bullet,
    )
    parsed = parse_google_document(document, title="Source")

    assert not parsed.blocks[0].editable
    assert authored_text_colors(parsed.blocks[0]) == ()


def test_black_and_brand_ink_are_not_authored_colours() -> None:
    black: JsonObject = {"foregroundColor": {"color": {"rgbColor": {}}}}
    ink: JsonObject = {
        "foregroundColor": {
            "color": {"rgbColor": {"red": 10 / 255, "green": 10 / 255, "blue": 10 / 255}}
        }
    }
    document = _document([_Text("Plain ", black), _Text("ink\n", ink)])
    block = parse_google_document(document, title="Source").blocks[0]

    assert authored_color_ranges(
        {"elements": [{"textRun": {"content": "Plain ", "textStyle": black}}]}
    ) == (TextHighlight(0, 6, "#000000"),)
    assert authored_text_colors(block) == ()


def test_text_colour_needs_numeric_channels() -> None:
    assert text_color_hex({"foregroundColor": _RED}) == "#cc1a1a"
    assert text_color_hex({"foregroundColor": {"color": {"rgbColor": {"red": "1"}}}}) is None
    assert text_color_hex({"backgroundColor": _RED}) is None


def test_unslop_does_not_reword_paragraphs_with_authored_colour() -> None:
    sentence = "Moreover, the team is basically still at risk because two vendors are late.\n"
    coloured = _document([_Text(sentence, {"foregroundColor": _RED})])
    black = _document([_Text(sentence, {"foregroundColor": {"color": {"rgbColor": {}}}})])

    assert model_editable_blocks(parse_google_document(coloured, title="Source")) == ()
    assert len(model_editable_blocks(parse_google_document(black, title="Source"))) == 1
