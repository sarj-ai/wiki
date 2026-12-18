from dataclasses import replace

from pydantic import JsonValue
import pytest

from app.document_transform.brand import (
    DocsRequest,
    SarjBrandProfile,
    authored_bold_spans,
    authored_label_end,
    build_copy_mutations,
)
from app.document_transform.ir import parse_google_document, utf16_length
from app.document_transform.readability_json import obj


type JsonObject = dict[str, JsonValue]


def _run(text: str, *, bold: bool | None = None) -> JsonObject:
    style: JsonObject = {} if bold is None else {"bold": bold}
    return {"textRun": {"content": text, "textStyle": style}}


def _document(runs: list[JsonObject]) -> JsonObject:
    index = 1
    elements: list[JsonValue] = []
    for run in runs:
        text_run = run["textRun"]
        assert isinstance(text_run, dict)
        content = text_run["content"]
        assert isinstance(content, str)
        end = index + utf16_length(content)
        elements.append({"startIndex": index, "endIndex": end, **run})
        index = end
    paragraph: JsonObject = {
        "startIndex": 1,
        "endIndex": index,
        "paragraph": {"elements": elements},
    }
    return {
        "revisionId": "revision",
        "tabs": [
            {"tabProperties": {"tabId": "tab"}, "documentTab": {"body": {"content": [paragraph]}}}
        ],
    }


def _label_requests(runs: list[JsonObject]) -> list[DocsRequest]:
    parsed = parse_google_document(_document(runs), title="Brief")
    requests = build_copy_mutations(
        parsed, parsed, profile=SarjBrandProfile(), headers=(), logo_uri=""
    )
    return [
        request
        for request in requests
        if "updateTextStyle" in request and request["updateTextStyle"]["fields"] == "bold"
    ]


_LABELLED = [_run("Why:", bold=True), _run(" 21 of 35 candidates failed English.\n")]


def test_leading_bold_label_is_parsed_as_an_authored_label() -> None:
    block = parse_google_document(_document(_LABELLED), title="Brief").blocks[0]

    assert block.editable
    assert block.authored_label_end == utf16_length("Why:")
    assert authored_label_end(block) == utf16_length("Why:")


def test_format_rewrites_the_label_bold_after_the_body_font_write() -> None:
    parsed = parse_google_document(_document(_LABELLED), title="Brief")
    requests = build_copy_mutations(
        parsed, parsed, profile=SarjBrandProfile(), headers=(), logo_uri=""
    )
    text_styles: list[JsonObject] = [
        request["updateTextStyle"] for request in requests if "updateTextStyle" in request
    ]

    assert [style["fields"] for style in text_styles] == [
        "weightedFontFamily,fontSize,foregroundColor,bold",
        "bold",
    ]
    assert obj(text_styles[0]["textStyle"])["bold"] is False
    assert text_styles[1] == {
        "range": {"startIndex": 1, "endIndex": 5, "tabId": "tab"},
        "textStyle": {"bold": True},
        "fields": "bold",
    }


@pytest.mark.parametrize(
    ("runs", "bold_ranges"),
    [
        pytest.param(
            [_run("Strong lead-in. ", bold=True), _run("Ordinary prose.\n")],
            [(1, 17)],
            id="no-colon",
        ),
        pytest.param(
            [_run("Note ", bold=False), _run("Why:", bold=True), _run(" more text.\n")],
            [(6, 10)],
            id="not-leading",
        ),
        pytest.param([_run("Why: all of it is bold.\n", bold=True)], [(1, 24)], id="whole"),
        pytest.param(
            [_run(" Why:", bold=True), _run(" leading space.\n")], [(1, 6)], id="leading-space"
        ),
        pytest.param([_run("Why:", bold=True), _run("\n")], [], id="label-only"),
        pytest.param(
            [_run(f"{'x' * 90}:", bold=True), _run(" long label.\n")], [(1, 92)], id="too-long"
        ),
        pytest.param(
            [
                _run("We go with "),
                _run("Ashby", bold=True),
                _run(" and keep "),
                _run("Lever", bold=True),
                _run(" read-only.\n"),
            ],
            [(12, 17), (27, 32)],
            id="inside-sentence",
        ),
    ],
)
def test_other_bold_shapes_keep_exactly_their_authored_bold(
    runs: list[JsonObject], bold_ranges: list[tuple[int, ...]]
) -> None:
    block = parse_google_document(_document(runs), title="Brief").blocks[0]

    styles: list[JsonObject] = [request["updateTextStyle"] for request in _label_requests(runs)]

    assert block.authored_label_end is None
    assert [
        (obj(style["range"])["startIndex"], obj(style["range"])["endIndex"]) for style in styles
    ] == bold_ranges


def test_reworded_paragraph_never_bolds_new_text() -> None:
    parsed = parse_google_document(_document(_LABELLED), title="Brief")
    reworded = replace(parsed.blocks[0], text="Why: candidates failed English.")

    assert authored_label_end(reworded) is None
    assert authored_bold_spans(reworded) == ()
