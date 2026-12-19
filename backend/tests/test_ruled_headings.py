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
    CODE_BLOCK_EDGE,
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


def docs_readback(document: Json, requests: list[Json], *, first: int = 1) -> Json:
    result = deepcopy(document)
    paragraph = ruled_heading(result)
    for request in requests:
        if update := request.get("updateParagraphStyle"):
            obj(paragraph["paragraphStyle"]).update(obj(obj(update)["paragraphStyle"]))
        if update := request.get("updateTextStyle"):
            style = {k: v for k, v in obj(obj(update)["textStyle"]).items() if k != "bold"}
            family = obj(style.pop("weightedFontFamily"))
            for part in array(paragraph["elements"])[first:]:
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


_CODE_EDGE_HEADING = ruled_document(_BASE, edge=CODE_BLOCK_EDGE)


def test_heading_after_a_code_block_is_planned_after_the_block_edge() -> None:
    plan = _plan(_CODE_EDGE_HEADING)
    ranges = [obj(next(iter(obj(r).values())))["range"] for r in table_font_requests(plan)]
    assert {(integer(obj(r)["startIndex"]), integer(obj(r)["endIndex"])) for r in ranges} == {
        (RULED_START + 1, RULED_START + 1 + utf16(RULED_TEXT))
    }
    output = docs_readback(_CODE_EDGE_HEADING, table_font_requests(plan))
    assert project_table_fonts(output, plan, applied=True) == project_table_fonts(
        _CODE_EDGE_HEADING, plan
    )
    edge = obj(obj(array(ruled_heading(output)["elements"])[0])["textRun"])
    obj(edge["textStyle"])["weightedFontFamily"] = {"fontFamily": "Nunito", "weight": 400}
    assert project_table_fonts(output, plan, applied=True) != project_table_fonts(
        _CODE_EDGE_HEADING, plan
    )


@pytest.mark.parametrize(
    "edge",
    [
        {"textRun": {"content": "\ue000", "textStyle": {}}},
        {"textRun": {"content": "\ue907", "textStyle": {"link": {"url": "https://example.test"}}}},
    ],
    ids=["other-private-use", "linked-edge"],
)
def test_only_a_plain_code_block_edge_counts_as_a_heading_prefix(edge: Json) -> None:
    assert _plan(ruled_document(_BASE, edge=edge)).headings == ()


_ARABIC_TEXT = "دليل استخدام الوكيل"
_ARABIC_HEADING = ruled_document(_BASE, text=_ARABIC_TEXT, prefixed=False)


def test_plain_arabic_heading_is_set_in_tajawal_over_its_whole_text() -> None:
    plan = _plan(_ARABIC_HEADING)
    requests = table_font_requests(plan)
    assert [(h.start, h.end, h.family, h.prefixed) for h in plan.headings] == [
        (RULED_START, RULED_START + utf16(_ARABIC_TEXT), "Tajawal", False)
    ]
    ranges = [obj(next(iter(obj(r).values())))["range"] for r in requests]
    assert {(integer(obj(r)["startIndex"]), integer(obj(r)["endIndex"])) for r in ranges} == {
        (RULED_START, RULED_START + utf16(_ARABIC_TEXT))
    }
    paragraph_style = obj(obj(requests[1])["updateParagraphStyle"])
    assert "direction" not in obj(paragraph_style["paragraphStyle"])
    assert "alignment" not in obj(paragraph_style["paragraphStyle"])
    assert "namedStyleType" not in str(paragraph_style["fields"])


def test_arabic_heading_readback_matches_and_a_repeat_plans_nothing() -> None:
    plan = _plan(_ARABIC_HEADING)
    output = docs_readback(_ARABIC_HEADING, table_font_requests(plan), first=0)
    assert project_table_fonts(_ARABIC_HEADING, plan, applied=True) is None
    assert project_table_fonts(output, plan, applied=True) == project_table_fonts(
        _ARABIC_HEADING, plan
    )
    assert _plan(output).headings == ()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("weightedFontFamily", {"fontFamily": "Nunito", "weight": 400}),
        ("foregroundColor", {"color": {"rgbColor": {"red": 1}}}),
        ("fontSize", {"magnitude": 11, "unit": "PT"}),
    ],
    ids=["latin-family", "color", "size"],
)
def test_arabic_heading_projection_rejects_a_wrong_style(key: str, value: Json) -> None:
    plan = _plan(_ARABIC_HEADING)
    output = docs_readback(_ARABIC_HEADING, table_font_requests(plan), first=0)
    run = obj(obj(array(ruled_heading(output)["elements"])[0])["textRun"])
    obj(run["textStyle"])[key] = value
    assert project_table_fonts(output, plan, applied=True) != project_table_fonts(
        _ARABIC_HEADING, plan
    )


@pytest.mark.parametrize(
    "document",
    [
        ruled_document(_BASE, prefixed=False),
        ruled_document(_BASE, text="دليل Sarj", prefixed=False),
        ruled_document(
            _BASE,
            text=_ARABIC_TEXT,
            prefixed=False,
            run_style={"link": {"url": "https://example.test"}},
        ),
    ],
    ids=["latin", "mixed-script", "linked"],
)
def test_only_plain_arabic_headings_are_styled_without_a_prefix(document: Json) -> None:
    assert _plan(document).headings == ()


_SMALL_PRINT: Json = {"fontSize": {"magnitude": 8, "unit": "PT"}}
_RULED_NOTE = ruled_document(_BASE, named="NORMAL_TEXT", run_style=_SMALL_PRINT)


def test_body_text_merged_with_a_rule_gets_only_the_sarj_family() -> None:
    plan = _plan(_RULED_NOTE)
    assert [(h.start, h.family, h.body) for h in plan.headings] == [(RULED_START, "Nunito", True)]
    assert table_font_requests(plan) == [
        {
            "updateTextStyle": {
                "range": {
                    "tabId": "tab-a",
                    "startIndex": RULED_START + 1,
                    "endIndex": RULED_START + 1 + utf16(RULED_TEXT),
                },
                "textStyle": {"weightedFontFamily": {"fontFamily": "Nunito"}},
                "fields": "weightedFontFamily",
            }
        }
    ]


def test_ruled_body_readback_matches_and_a_repeat_plans_nothing() -> None:
    plan = _plan(_RULED_NOTE)
    output = docs_readback(_RULED_NOTE, table_font_requests(plan))
    assert project_table_fonts(_RULED_NOTE, plan, applied=True) is None
    assert project_table_fonts(output, plan, applied=True) == project_table_fonts(_RULED_NOTE, plan)
    assert _plan(output).headings == ()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("weightedFontFamily", {"fontFamily": "Arial", "weight": 400}),
        ("fontSize", {"magnitude": 11, "unit": "PT"}),
        ("bold", True),
        ("foregroundColor", {"color": {"rgbColor": {"red": 1}}}),
    ],
    ids=["family", "size", "bold", "color"],
)
def test_ruled_body_projection_rejects_any_other_text_change(key: str, value: Json) -> None:
    plan = _plan(_RULED_NOTE)
    output = docs_readback(_RULED_NOTE, table_font_requests(plan))
    run = obj(obj(array(ruled_heading(output)["elements"])[1])["textRun"])
    obj(run["textStyle"])[key] = value
    assert project_table_fonts(output, plan, applied=True) != project_table_fonts(_RULED_NOTE, plan)


def test_ruled_body_projection_rejects_a_layout_change() -> None:
    plan = _plan(_RULED_NOTE)
    output = docs_readback(_RULED_NOTE, table_font_requests(plan))
    obj(ruled_heading(output)["paragraphStyle"])["lineSpacing"] = 115
    assert project_table_fonts(output, plan, applied=True) != project_table_fonts(_RULED_NOTE, plan)


@pytest.mark.parametrize(
    "document",
    [
        ruled_document(_BASE, named="NORMAL_TEXT", prefixed=False),
        ruled_document(_BASE, named="NORMAL_TEXT", run_style={"bold": True}),
        ruled_document(
            _BASE, named="NORMAL_TEXT", run_style={"weightedFontFamily": {"fontFamily": "Georgia"}}
        ),
        ruled_document(_BASE, named="NORMAL_TEXT", text="دليل Sarj"),
    ],
    ids=["no-rule", "bold", "authored-family", "mixed-script"],
)
def test_other_ruled_body_text_is_left_alone(document: Json) -> None:
    assert _plan(document).headings == ()
