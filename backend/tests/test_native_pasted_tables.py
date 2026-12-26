from collections.abc import Callable
from copy import deepcopy

import pytest

from app.document_transform.native_table_font import (
    TableStyleTarget,
    plan_table_fonts,
    project_table_fonts,
    table_font_proof_matches,
    table_font_requests,
)
from app.document_transform.readability_json import array, obj
from tests.native_table_style_support import (
    Json,
    apply_table_requests,
    as_pasted,
    bold_cells,
    cell_style,
    merge_cells,
    pasted_border,
    table,
)
from tests.test_native_table_font import imported_document


_COUNTERS = (("Counter", "Depth"), ("Oak", "60 cm"), ("Slate", "62 cm"))
_ORDERS = (
    ("Item", "Supplier", "Lead time", "Deposit", "Status", "What still needs a decision"),
    (
        "Base cabinets",
        "Northgate Joinery",
        "6 weeks",
        "$1,200",
        "Ordered",
        "Whether the corner unit opens to the left or to the right of the window.",
    ),
    ("Worktop", "Stone & Slate", "4 weeks", "$900", "Quoted", "Honed or polished finish."),
)
_ORDER_WIDTHS = (59.25, 67.5, 42.75, 42.0, 48.0, 174.0)
_ROOMS = (("Room", "Task"), ("Kitchen", "Remove tiles"), ("", "Move the socket"), ("Clean", ""))
_PAGE_POINTS = 468


def _pasted(
    rows: tuple[tuple[str, ...], ...] = _COUNTERS,
    widths: tuple[float, ...] = (45.75, 34.5),
    *,
    bordered: bool = True,
) -> Json:
    document = imported_document(rows, header_rows=0)
    return as_pasted(
        bold_cells(document, (0,), tuple(range(len(rows[0])))), widths, bordered=bordered
    )


def _merged() -> Json:
    document = _pasted(_ROOMS, (41.25, 82.5))
    merge_cells(document, 1, 0, rows=2)
    merge_cells(document, 3, 0, columns=2)
    for row, column in ((2, 0), (3, 1)):
        style = cell_style(document, row, column)
        style["contentAlignment"] = "TOP"
        for side in ("Top", "Bottom", "Left", "Right"):
            style[f"padding{side}"] = {"magnitude": 5, "unit": "PT"}
    return document


def _set_page(document: Json, style: Json) -> Json:
    tab = obj(obj(array(document["tabs"])[0])["documentTab"])
    obj(tab.setdefault("documentStyle", {})).update(style)
    return document


def _planned(document: Json) -> TableStyleTarget:
    (target,) = plan_table_fonts(document).tables
    return target


def _points(target: TableStyleTarget) -> list[float]:
    return [width / 20 for width in target.widths]


@pytest.mark.parametrize("bordered", [True, False])
def test_pasted_table_gets_brand_cells_and_keeps_its_text_room(*, bordered: bool) -> None:
    source = _pasted(bordered=bordered)
    plan = plan_table_fonts(source)
    (target,) = plan.tables
    assert target.header_rows == 1
    assert _points(target) == [55.75, 44.5]
    actual = apply_table_requests(source, table_font_requests(plan))
    for row in range(3):
        style = cell_style(actual, row, 0)
        assert obj(style["paddingTop"])["magnitude"] == 4
        assert obj(style["paddingLeft"])["magnitude"] == 6
        assert obj(style["borderTop"])["width"] == {"magnitude": 0.5, "unit": "PT"}
    assert project_table_fonts(actual, plan, applied=True) == project_table_fonts(source, plan)
    assert not table_font_proof_matches(source, plan, applied=True)
    assert not plan_table_fonts(actual).tables


def test_pasted_table_that_would_leave_the_page_is_scaled_to_it() -> None:
    target = _planned(_pasted(_ORDERS, _ORDER_WIDTHS))
    widths = _points(target)
    assert sum(widths) == _PAGE_POINTS
    assert widths[-1] > 170
    for old, new in zip(_ORDER_WIDTHS, widths, strict=True):
        assert (new - 12) / 10 >= (old - 2) / 11


@pytest.mark.parametrize(("margin", "expected"), [(36, _PAGE_POINTS), (90, 432)])
def test_pasted_table_fits_the_page_before_and_after_margins_are_reset(
    margin: int, expected: int
) -> None:
    side: Json = {"magnitude": margin, "unit": "PT"}
    document = _set_page(_pasted(_ORDERS, _ORDER_WIDTHS), {"marginLeft": side, "marginRight": side})
    assert sum(_points(_planned(document))) == expected


def test_columns_too_tight_to_scale_are_fitted_to_their_content() -> None:
    rows = (("Q1", "Q2", "Q3", "Q4", "Q5", "Q6", "Q7", "Notes"), *((("1",) * 7 + ("Fine",)),) * 2)
    target = _planned(_pasted(rows, (30.0,) * 7 + (231.0,)))
    assert sum(_points(target)) == _PAGE_POINTS
    assert min(_points(target)) >= 40


def test_pageless_pasted_table_keeps_its_text_room_beyond_the_page_width() -> None:
    document = _set_page(
        _pasted(_ORDERS, _ORDER_WIDTHS), {"documentFormat": {"documentMode": "PAGELESS"}}
    )
    assert _points(_planned(document)) == [width + 10 for width in _ORDER_WIDTHS]


def test_status_colours_and_single_cell_callouts_keep_their_fill() -> None:
    fill: Json = {"color": {"rgbColor": {"red": 1, "green": 0.95, "blue": 0.8}}}
    status = _pasted()
    cell_style(status, 1, 1)["backgroundColor"] = deepcopy(fill)
    callout = as_pasted(
        imported_document((("Switch off the water first.",),), header_rows=0), (441.0,)
    )
    cell_style(callout, 0, 0)["backgroundColor"] = deepcopy(fill)
    for source, row, column in ((status, 1, 1), (callout, 0, 0)):
        plan = plan_table_fonts(source)
        actual = apply_table_requests(source, table_font_requests(plan))
        assert cell_style(actual, row, column)["backgroundColor"] == fill
        assert obj(cell_style(actual, row, column)["paddingLeft"])["magnitude"] == 6
        assert table_font_proof_matches(actual, plan, applied=True)


def test_hidden_edges_of_a_pasted_merge_may_keep_the_pasted_border() -> None:
    source = _merged()
    plan = plan_table_fonts(source)
    assert _points(plan.tables[0]) == [51.25, 92.5]
    actual = apply_table_requests(source, table_font_requests(plan))
    assert table_font_proof_matches(actual, plan, applied=True)
    for row, column, key in (
        (1, 0, "borderBottom"),
        (2, 0, "borderTop"),
        (3, 0, "borderRight"),
        (3, 1, "borderLeft"),
    ):
        cell_style(actual, row, column)[key] = pasted_border()
    assert table_font_proof_matches(actual, plan, applied=True)
    obj(cell_style(actual, 2, 0)["borderTop"])["width"] = {"magnitude": 3, "unit": "PT"}
    assert not table_font_proof_matches(actual, plan, applied=True)
    visible = apply_table_requests(source, table_font_requests(plan))
    cell_style(visible, 1, 1)["borderBottom"] = pasted_border()
    assert not table_font_proof_matches(visible, plan, applied=True)


def test_source_widths_changed_after_planning_are_rejected() -> None:
    source = _pasted()
    plan = plan_table_fonts(source)
    columns = array(obj(obj(table(source)["table"])["tableStyle"])["tableColumnProperties"])
    obj(obj(columns[0])["width"])["magnitude"] = 60
    assert not table_font_proof_matches(source, plan, applied=False)


def _authored_padding(document: Json) -> None:
    cell_style(document, 1, 1)["paddingLeft"] = {"magnitude": 8, "unit": "PT"}


def _authored_border(document: Json) -> None:
    obj(cell_style(document, 1, 1)["borderTop"])["width"] = {"magnitude": 1.5, "unit": "PT"}


def _authored_colour(document: Json) -> None:
    cell_style(document, 1, 1)["borderTop"] = {
        **pasted_border(),
        "color": {"color": {"rgbColor": {"red": 1}}},
    }


def _authored_alignment(document: Json) -> None:
    cell_style(document, 1, 1)["contentAlignment"] = "BOTTOM"


def _shaded_header(document: Json) -> None:
    cell_style(document, 0, 0)["backgroundColor"] = {"color": {"rgbColor": {"blue": 1}}}


def _unknown_width(document: Json) -> None:
    columns = array(obj(obj(table(document)["table"])["tableStyle"])["tableColumnProperties"])
    columns[0] = {"widthType": "EVENLY_DISTRIBUTED"}


@pytest.mark.parametrize(
    "change",
    [
        _authored_padding,
        _authored_border,
        _authored_colour,
        _authored_alignment,
        _shaded_header,
        _unknown_width,
    ],
)
def test_authored_table_styles_are_left_unchanged(change: Callable[[Json], None]) -> None:
    document = _pasted()
    change(document)
    assert not plan_table_fonts(document).tables


def test_borderless_table_without_a_header_row_is_left_unchanged() -> None:
    document = as_pasted(
        imported_document((("Logo", "Address"), ("Phone", "Hours")), header_rows=0),
        (60.0, 200.0),
        bordered=False,
    )
    assert not plan_table_fonts(document).tables


def test_merged_columns_that_cannot_be_scaled_are_left_unchanged() -> None:
    rows = (("A", "B", "C", "D", "E", "F", "G", "H"), ("1", "2", "3", "4", "5", "6", "7", ""))
    document = _pasted(rows, (30.0,) * 7 + (231.0,))
    merge_cells(document, 1, 6, columns=2)
    style = cell_style(document, 1, 7)
    style["contentAlignment"] = "TOP"
    for side in ("Top", "Bottom", "Left", "Right"):
        style[f"padding{side}"] = {"magnitude": 5, "unit": "PT"}
    assert not plan_table_fonts(document).tables
