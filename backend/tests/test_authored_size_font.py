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
    paragraph_parts,
    run_style,
    small_print_document,
)
from tests.test_native_table_font import imported_document


_TAB = DocsTabId("tab-a")


def _small_print(document: Json) -> Json:
    return obj(body_content(document)[-1])


def _plan(source: Json) -> TableFontPlan:
    start = integer(_small_print(source)["startIndex"])
    return plan_table_fonts(source, authored_size_starts=frozenset({(_TAB, start)}))


def _paragraph_style(document: Json) -> Json:
    return obj(obj(_small_print(document)["paragraph"])["paragraphStyle"])


def test_small_print_gets_a_family_only_write() -> None:
    source = small_print_document(imported_document)
    plan = _plan(source)

    (target,) = plan.paragraphs
    assert not target.layout
    requests = [
        request
        for request in table_font_requests(plan)
        if obj(obj(next(iter(request.values()))).get("range", {})).get("startIndex") == target.start
    ]
    assert requests == [
        {
            "updateTextStyle": {
                "range": {"tabId": _TAB, "startIndex": target.start, "endIndex": target.end},
                "textStyle": {"weightedFontFamily": {"fontFamily": "Nunito", "weight": 400}},
                "fields": "weightedFontFamily",
            }
        }
    ]
    applied = apply_table_requests(source, table_font_requests(plan))
    assert project_table_fonts(applied, plan, applied=True) is not None
    assert script_font_proof_document(applied, plan, applied=True) != applied
    assert not _plan(applied).paragraphs


def _family_lost(document: Json) -> None:
    run_style(paragraph_parts(_small_print(document))[0]).pop("weightedFontFamily")


def _size_changed(document: Json) -> None:
    run_style(paragraph_parts(_small_print(document))[0])["fontSize"] = {
        "magnitude": 11,
        "unit": "PT",
    }


def _color_lost(document: Json) -> None:
    run_style(paragraph_parts(_small_print(document))[0]).pop("foregroundColor")


def _alignment_changed(document: Json) -> None:
    _paragraph_style(document)["alignment"] = "JUSTIFIED"


def _spacing_written(document: Json) -> None:
    _paragraph_style(document)["lineSpacing"] = 115


@pytest.mark.parametrize(
    "tamper",
    [
        pytest.param(_family_lost, id="family-lost"),
        pytest.param(_size_changed, id="size-changed"),
        pytest.param(_color_lost, id="color-lost"),
        pytest.param(_alignment_changed, id="alignment-changed"),
        pytest.param(_spacing_written, id="spacing-written"),
    ],
)
def test_small_print_projection_rejects_any_other_output(tamper: Callable[[Json], None]) -> None:
    source = small_print_document(imported_document)
    plan = _plan(source)
    applied = apply_table_requests(source, table_font_requests(plan))
    tamper(applied)

    assert project_table_fonts(applied, plan, applied=True) is None
    assert script_font_proof_document(applied, plan, applied=True) == applied


def _authored_family(document: Json) -> None:
    run_style(paragraph_parts(_small_print(document))[0])["weightedFontFamily"] = {
        "fontFamily": "Georgia",
        "weight": 400,
    }


def _code_font(document: Json) -> None:
    run_style(paragraph_parts(_small_print(document))[0])["weightedFontFamily"] = {
        "fontFamily": "Courier New",
        "weight": 400,
    }


def _non_latin(document: Json) -> None:
    part = paragraph_parts(_small_print(document))[0]
    obj(part["textRun"])["content"] = "機密機密機密機密機密機密 · Proposal SA-2027-014\n"


@pytest.mark.parametrize(
    "shape",
    [
        pytest.param(_authored_family, id="authored-family"),
        pytest.param(_code_font, id="code-font"),
        pytest.param(_non_latin, id="other-script"),
    ],
)
def test_small_print_with_an_authored_family_or_other_script_is_kept(
    shape: Callable[[Json], None],
) -> None:
    source = small_print_document(imported_document)
    shape(source)

    assert not _plan(source).paragraphs
