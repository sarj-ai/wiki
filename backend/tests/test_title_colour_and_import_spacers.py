from collections.abc import Callable

import pytest

from app.document_transform.native_table_font import (
    TableFontPlan,
    plan_table_fonts,
    project_table_fonts,
    script_font_proof_document,
    table_font_requests,
)
from app.document_transform.readability_json import integer, obj
from app.identifiers import DocsTabId
from tests.native_table_style_support import (
    Json,
    apply_table_requests,
    body_content,
    imported_spacer_document,
    manual_title_document,
    paragraph_parts,
    run_style,
    text_run,
)
from tests.test_native_table_font import imported_document


_TAB = DocsTabId("tab-a")
_PURPLE = {"red": 0x39 / 0xFF, "green": 0x28 / 0xFF, "blue": 0x68 / 0xFF}


def _title(document: Json) -> Json:
    return obj(body_content(document)[-1])


def _spacer(document: Json) -> Json:
    return obj(body_content(document)[-2])


def _title_plan(source: Json) -> TableFontPlan:
    start = integer(_title(source)["startIndex"])
    return plan_table_fonts(source, authored_size_starts=frozenset({(_TAB, start)}))


def _spacer_plan(source: Json) -> TableFontPlan:
    return plan_table_fonts(source)


def _requests_at(plan: TableFontPlan, start: int) -> list[Json]:
    return [
        request
        for request in table_font_requests(plan)
        if obj(obj(next(iter(request.values()))).get("range", {})).get("startIndex") == start
    ]


def test_manual_title_is_planned_in_the_sarj_heading_colour() -> None:
    source = manual_title_document(imported_document)
    plan = _title_plan(source)

    (target,) = plan.paragraphs
    assert target.color == "#392868"
    assert _requests_at(plan, target.start) == [
        {
            "updateTextStyle": {
                "range": {"tabId": _TAB, "startIndex": run.start, "endIndex": run.end},
                "textStyle": {
                    "weightedFontFamily": {"fontFamily": "Nunito", "weight": 400},
                    "bold": True,
                    "foregroundColor": {"color": {"rgbColor": _PURPLE}},
                },
                "fields": "weightedFontFamily,bold,foregroundColor",
            }
        }
        for run in target.runs
    ]
    applied = apply_table_requests(source, table_font_requests(plan))
    assert project_table_fonts(applied, plan, applied=True) is not None
    assert project_table_fonts(source, plan, applied=True) is None
    assert script_font_proof_document(applied, plan, applied=True) != applied
    assert not _title_plan(applied).paragraphs


def _title_colour_lost(document: Json) -> None:
    for part in paragraph_parts(_title(document)):
        run_style(part).pop("foregroundColor", None)


def _title_recoloured(document: Json) -> None:
    run_style(paragraph_parts(_title(document))[0])["foregroundColor"] = {
        "color": {"rgbColor": {"red": 0.8, "green": 0.1, "blue": 0.1}}
    }


def _title_resized(document: Json) -> None:
    run_style(paragraph_parts(_title(document))[0])["fontSize"] = {"magnitude": 26, "unit": "PT"}


def _title_unbolded(document: Json) -> None:
    run_style(paragraph_parts(_title(document))[0])["bold"] = False


def _title_aligned(document: Json) -> None:
    obj(obj(_title(document)["paragraph"])["paragraphStyle"])["alignment"] = "CENTER"


@pytest.mark.parametrize(
    "tamper",
    [
        pytest.param(_title_colour_lost, id="colour-lost"),
        pytest.param(_title_recoloured, id="recoloured"),
        pytest.param(_title_resized, id="resized"),
        pytest.param(_title_unbolded, id="unbolded"),
        pytest.param(_title_aligned, id="aligned"),
    ],
)
def test_manual_title_projection_rejects_any_other_output(tamper: Callable[[Json], None]) -> None:
    source = manual_title_document(imported_document)
    plan = _title_plan(source)
    applied = apply_table_requests(source, table_font_requests(plan))
    tamper(applied)

    assert project_table_fonts(applied, plan, applied=True) is None


def _body_size(document: Json) -> None:
    for part in paragraph_parts(_title(document)):
        run_style(part)["fontSize"] = {"magnitude": 12, "unit": "PT"}


def _authored_colour(document: Json) -> None:
    for part in paragraph_parts(_title(document)):
        run_style(part)["foregroundColor"] = {
            "color": {"rgbColor": {"red": 0.2, "green": 0.2, "blue": 0.2}}
        }


def _long_line(document: Json) -> None:
    run = text_run(paragraph_parts(_title(document))[0])
    run["content"] = str(run["content"]) * 5


@pytest.mark.parametrize(
    "shape",
    [
        pytest.param(_body_size, id="body-size"),
        pytest.param(_authored_colour, id="authored-colour"),
        pytest.param(_long_line, id="long-line"),
    ],
)
def test_only_large_uncoloured_short_lines_take_the_heading_colour(
    shape: Callable[[Json], None],
) -> None:
    source = manual_title_document(imported_document)
    shape(source)

    assert all(target.color is None for target in _title_plan(source).paragraphs)


def test_imported_blank_line_is_planned_as_a_one_point_spacer() -> None:
    source = imported_spacer_document(imported_document)
    plan = _spacer_plan(source)

    (target,) = plan.blank_spacers
    assert target.start == integer(_spacer(source)["startIndex"])
    assert _requests_at(plan, target.start) == [
        {
            "updateTextStyle": {
                "range": {"tabId": _TAB, "startIndex": target.start, "endIndex": target.end + 1},
                "textStyle": {"fontSize": {"magnitude": 1, "unit": "PT"}},
                "fields": "fontSize",
            }
        }
    ]
    applied = apply_table_requests(source, table_font_requests(plan))
    assert project_table_fonts(applied, plan, applied=True) is not None
    assert project_table_fonts(source, plan, applied=True) is None
    assert project_table_fonts(applied, plan, applied=False) is None
    assert script_font_proof_document(applied, plan, applied=True) != applied
    assert not _spacer_plan(applied).blank_spacers


def _spacer_run_style(document: Json) -> Json:
    return run_style(paragraph_parts(_spacer(document))[0])


def _spacer_resized(document: Json) -> None:
    _spacer_run_style(document)["fontSize"] = {"magnitude": 4, "unit": "PT"}


def _spacer_restyled(document: Json) -> None:
    _spacer_run_style(document)["bold"] = True


def _spacer_spaced(document: Json) -> None:
    obj(obj(_spacer(document)["paragraph"])["paragraphStyle"])["spaceBelow"] = {
        "magnitude": 6,
        "unit": "PT",
    }


@pytest.mark.parametrize(
    "tamper",
    [
        pytest.param(_spacer_resized, id="resized"),
        pytest.param(_spacer_restyled, id="restyled"),
        pytest.param(_spacer_spaced, id="spaced"),
    ],
)
def test_spacer_projection_rejects_any_other_output(tamper: Callable[[Json], None]) -> None:
    source = imported_spacer_document(imported_document)
    plan = _spacer_plan(source)
    applied = apply_table_requests(source, table_font_requests(plan))
    tamper(applied)

    assert project_table_fonts(applied, plan, applied=True) is None


def _authored_blank(document: Json) -> None:
    obj(_spacer(document)["paragraph"])["paragraphStyle"] = {
        "namedStyleType": "NORMAL_TEXT",
        "direction": "LEFT_TO_RIGHT",
    }


def _styled_blank(document: Json) -> None:
    _spacer_run_style(document)["fontSize"] = {"magnitude": 11, "unit": "PT"}


def _code_block_neighbour(document: Json) -> None:
    run = text_run(paragraph_parts(_title(document))[0])
    run["content"] = "\ue907" + str(run["content"])[1:]


@pytest.mark.parametrize(
    "shape",
    [
        pytest.param(_authored_blank, id="authored-blank"),
        pytest.param(_styled_blank, id="styled-blank"),
        pytest.param(_code_block_neighbour, id="code-block-neighbour"),
    ],
)
def test_only_unstyled_imported_blank_lines_between_paragraphs_are_planned(
    shape: Callable[[Json], None],
) -> None:
    source = imported_spacer_document(imported_document)
    shape(source)

    assert not _spacer_plan(source).blank_spacers


def test_trailing_blank_line_is_left_to_the_terminal_rule() -> None:
    source = imported_spacer_document(imported_document)
    body_content(source).pop()

    assert not _spacer_plan(source).blank_spacers


def test_title_already_in_the_sarj_font_still_takes_the_heading_colour() -> None:
    source = manual_title_document(imported_document)
    for part in paragraph_parts(_title(source)):
        run_style(part)["weightedFontFamily"] = {"fontFamily": "Nunito", "weight": 400}
    plan = _title_plan(source)

    (target,) = plan.paragraphs
    assert target.color == "#392868"
    applied = apply_table_requests(source, table_font_requests(plan))
    assert project_table_fonts(applied, plan, applied=True) is not None
    assert not _title_plan(applied).paragraphs


def test_small_print_in_another_family_is_not_planned() -> None:
    source = manual_title_document(imported_document)
    for part in paragraph_parts(_title(source)):
        run_style(part)["weightedFontFamily"] = {"fontFamily": "Georgia", "weight": 400}

    assert not _title_plan(source).paragraphs
