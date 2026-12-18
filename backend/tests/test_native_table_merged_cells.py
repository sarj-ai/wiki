from collections.abc import Callable

import pytest

from app.document_transform.native_table_font import (
    plan_table_fonts,
    project_table_fonts,
    table_font_proof_matches,
    table_font_requests,
)
from tests.native_table_style_support import (
    Json,
    apply_table_requests,
    cell_style,
    merge_cells,
)
from tests.test_native_table_font import imported_document


_ROLLOUT = (
    ("Phase", "Customers", "Start"),
    ("Pilot", "Two pilot customers", "Jan 5"),
    ("", "", "Jan 12"),
    ("General availability", "All customers", "Feb 1"),
)
_GROUPED_HEADER = (
    ("Quarter goals", "", "Owner"),
    ("Hire two engineers", "Ship Arabic voices", "Talent"),
)


def _rollout() -> Json:
    document = imported_document(_ROLLOUT)
    merge_cells(document, 1, 0, rows=2)
    return merge_cells(document, 1, 1, rows=2)


def _grouped_header() -> Json:
    return merge_cells(imported_document(_GROUPED_HEADER), 0, 0, columns=2)


def _border_keys(document: Json, row: int, column: int) -> set[str]:
    return {key for key in cell_style(document, row, column) if key.startswith("border")}


def test_table_with_merged_rows_is_restyled() -> None:
    source = _rollout()
    plan = plan_table_fonts(source)
    (table,) = plan.tables
    assert table.whole_rows == (0, 3)
    actual = apply_table_requests(source, table_font_requests(plan))
    assert _border_keys(actual, 1, 0) == {"borderTop", "borderLeft", "borderRight"}
    assert _border_keys(actual, 2, 0) == {"borderBottom", "borderLeft", "borderRight"}
    assert cell_style(actual, 2, 0)["rowSpan"] == 1
    assert cell_style(actual, 1, 0)["rowSpan"] == 2
    assert table_font_proof_matches(actual, plan, applied=True)
    assert project_table_fonts(actual, plan, applied=True) == project_table_fonts(source, plan)
    assert not table_font_proof_matches(source, plan, applied=True)


def test_merged_header_cells_are_shaded_without_fitting_widths() -> None:
    source = _grouped_header()
    plan = plan_table_fonts(source)
    (table,) = plan.tables
    assert table.header_rows == 1
    assert table.widths == ()
    actual = apply_table_requests(source, table_font_requests(plan))
    assert (
        cell_style(actual, 0, 1)["backgroundColor"] == cell_style(actual, 0, 0)["backgroundColor"]
    )
    assert _border_keys(actual, 0, 0) == {"borderTop", "borderBottom", "borderLeft"}
    assert table_font_proof_matches(actual, plan, applied=True)


def _hidden_text() -> Json:
    return merge_cells(imported_document(_ROLLOUT), 1, 2, rows=2)


def _past_the_edge() -> Json:
    return merge_cells(imported_document(_ROLLOUT), 2, 0, rows=3)


def _across_header() -> Json:
    rows = (("Phase", "Customers"), ("Pilot", ""), ("General availability", "All customers"))
    return merge_cells(imported_document(rows), 0, 1, rows=2)


def _overlapping() -> Json:
    document = merge_cells(imported_document(_ROLLOUT), 1, 1, rows=2)
    return merge_cells(document, 2, 0, columns=2)


@pytest.mark.parametrize(
    "build",
    [
        pytest.param(_hidden_text, id="covered-cell-has-text"),
        pytest.param(_past_the_edge, id="span-past-table"),
        pytest.param(_across_header, id="span-crosses-header"),
        pytest.param(_overlapping, id="overlapping-spans"),
    ],
)
def test_unclear_merges_leave_the_table_unchanged(build: Callable[[], Json]) -> None:
    source = build()
    plan = plan_table_fonts(source)
    assert not plan.tables
    assert project_table_fonts(source, plan) == source


def _interior_border_kept(document: Json) -> None:
    cell_style(document, 1, 0)["borderBottom"] = cell_style(document, 1, 0)["borderTop"]


def _outer_border_lost(document: Json) -> None:
    cell_style(document, 2, 1).pop("borderBottom")


def _covered_padding_lost(document: Json) -> None:
    cell_style(document, 2, 0)["paddingTop"] = {"magnitude": 5, "unit": "PT"}


def _span_changed(document: Json) -> None:
    cell_style(document, 1, 1)["rowSpan"] = 1


@pytest.mark.parametrize(
    "tamper",
    [
        pytest.param(_interior_border_kept, id="interior-border-kept"),
        pytest.param(_outer_border_lost, id="outer-border-lost"),
        pytest.param(_covered_padding_lost, id="covered-padding-lost"),
        pytest.param(_span_changed, id="span-changed"),
    ],
)
def test_merged_cells_must_read_back_exactly(tamper: Callable[[Json], None]) -> None:
    source = _rollout()
    plan = plan_table_fonts(source)
    actual = apply_table_requests(source, table_font_requests(plan))
    assert table_font_proof_matches(actual, plan, applied=True)
    tamper(actual)
    assert not table_font_proof_matches(actual, plan, applied=True)
