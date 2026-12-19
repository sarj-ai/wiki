from copy import deepcopy

import pytest

from app.document_transform.brand import SarjBrandProfile, ruled_heading_styles
from app.document_transform.ir import parse_google_document
from app.document_transform.native_table_font import (
    TableFontPlan,
    plan_table_fonts,
    project_table_fonts,
    table_font_requests,
)
from app.document_transform.readability_json import array, integer, obj
from tests.native_table_style_support import (
    RULED_START,
    RULED_TEXT,
    Json,
    ruled_document,
    ruled_heading,
    utf16,
)


_BASE: Json = {
    "documentId": "source",
    "revisionId": "revision-1",
    "tabs": [
        {
            "tabProperties": {"tabId": "tab-a"},
            "documentTab": {
                "namedStyles": {"styles": [{"namedStyleType": "NORMAL_TEXT", "textStyle": {}}]},
                "body": {
                    "content": [
                        {
                            "startIndex": 1,
                            "endIndex": 11,
                            "paragraph": {
                                "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"},
                                "elements": [
                                    {
                                        "startIndex": 1,
                                        "endIndex": 11,
                                        "textRun": {"content": "Approved.\n", "textStyle": {}},
                                    }
                                ],
                            },
                        }
                    ]
                },
            },
        }
    ],
}


def _plan(document: Json) -> TableFontPlan:
    ir = parse_google_document(document, title="Ruled")
    return plan_table_fonts(document, heading_styles=ruled_heading_styles(ir, SarjBrandProfile()))


def docs_readback(document: Json, requests: list[Json]) -> Json:
    result = deepcopy(document)
    paragraph = ruled_heading(result)
    for request in requests:
        if update := request.get("updateParagraphStyle"):
            obj(paragraph["paragraphStyle"]).update(obj(obj(update)["paragraphStyle"]))
        if update := request.get("updateTextStyle"):
            style = {k: v for k, v in obj(obj(update)["textStyle"]).items() if k != "bold"}
            family = obj(style.pop("weightedFontFamily"))
            for part in array(paragraph["elements"])[1:]:
                run_style = obj(obj(obj(part)["textRun"])["textStyle"])
                run_style.update(deepcopy(style))
                run_style["weightedFontFamily"] = {**family, "weight": 400}
    return result


def test_heading_merged_with_a_rule_is_planned_inside_its_text() -> None:
    plan = _plan(ruled_document(_BASE))
    requests = table_font_requests(plan)
    assert [(target.start, target.end, target.size_pt) for target in plan.headings] == [
        (RULED_START, RULED_START + 1 + utf16(RULED_TEXT), 12)
    ]
    ranges = [obj(next(iter(obj(r).values())))["range"] for r in requests]
    assert {(integer(obj(r)["startIndex"]), integer(obj(r)["endIndex"])) for r in ranges} == {
        (RULED_START + 1, RULED_START + 1 + utf16(RULED_TEXT))
    }
    text = obj(obj(requests[0])["updateTextStyle"])
    assert obj(text["textStyle"])["bold"] is True
    assert obj(obj(text["textStyle"])["weightedFontFamily"])["fontFamily"] == "Nunito"


def test_docs_readback_matches_the_exact_projection() -> None:
    source = ruled_document(_BASE)
    plan = _plan(source)
    output = docs_readback(source, table_font_requests(plan))
    assert project_table_fonts(source, plan, applied=True) is None
    assert project_table_fonts(output, plan, applied=True) == project_table_fonts(source, plan)
    assert _plan(output).headings == ()


def _tamper(document: Json, change: str) -> None:
    paragraph = ruled_heading(document)
    rule, run = (obj(part) for part in array(paragraph["elements"]))
    style = obj(obj(run["textRun"])["textStyle"])
    match change:
        case "bold":
            style["bold"] = False
        case "color":
            style["foregroundColor"] = {"color": {"rgbColor": {"red": 1}}}
        case "family":
            style["weightedFontFamily"] = {"fontFamily": "Arial", "weight": 400}
        case "spacing":
            obj(paragraph["paragraphStyle"])["spaceBelow"] = {"magnitude": 2, "unit": "PT"}
        case "rule":
            obj(rule["horizontalRule"])["textStyle"] = {"bold": True}
        case "alignment":
            obj(paragraph["paragraphStyle"])["alignment"] = "CENTER"
        case _:
            obj(run["textRun"])["content"] = "2. 🤖 Introduce a voice agent!\n"


@pytest.mark.parametrize(
    "change", ["bold", "color", "family", "spacing", "rule", "alignment", "text"]
)
def test_projection_rejects_unplanned_or_missing_changes(change: str) -> None:
    source = ruled_document(_BASE)
    plan = _plan(source)
    output = docs_readback(source, table_font_requests(plan))
    _tamper(output, change)
    assert project_table_fonts(output, plan, applied=True) != project_table_fonts(source, plan)


@pytest.mark.parametrize(
    "document",
    [
        ruled_document(_BASE, named="NORMALRULED_TEXT"),
        ruled_document(_BASE, text="   "),
        ruled_document(_BASE, run_style={"link": {"url": "https://example.test"}}),
        ruled_document(_BASE, run_style={"weightedFontFamily": {"fontFamily": "Roboto Mono"}}),
    ],
    ids=["paragraph", "blank", "link", "code"],
)
def test_other_rule_paragraphs_are_not_restyled(document: Json) -> None:
    assert _plan(document).headings == ()
