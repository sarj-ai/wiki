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
from app.document_transform.nunito_widths import nunito_bold_width_em
from app.document_transform.readability_json import array, integer, obj
from tests.native_table_style_support import (
    Json,
    apply_table_requests,
    as_pasted,
    bold_cell_text,
    bold_cells,
    cell_paragraph,
    cell_style,
    merge_cells,
    paragraph_parts,
    pasted_border,
    run_style,
    table,
    text_run,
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
_PRICES = (
    ("Item", "Description", "Unit price (SAR)", "Qty", "Total (SAR)"),
    ("Platform fee", "Agent hosting, dashboard, support", "12,000 / month", "12", "144,000"),
    ("Call minutes", "Included bundle, 40,000 minutes per month", "0.45", "480,000", "216,000"),
    ("Total, year one", "", "", "", "360,000"),
)
_PRICE_WIDTHS = (75.0, 180.75, 78.0, 42.0, 59.25)
_STATUSES = (
    ("Workstream", "Owner", "Status", "Notes"),
    ("Latency under 800 ms", "@Faisal", "🟢 Green", "p95 at 740 ms on the Riyadh cluster."),
    ("Zid integration", "@Omar", "🟡 Amber", "Sandbox keys late; new date December 28."),
)
_STATUS_WIDTHS = (100.5, 42.0, 49.5, 253.5)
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
        _hide_pasted(document, row, column)
    return document


def _merge_pasted(document: Json, row: int, column: int, *, columns: int) -> None:
    merge_cells(document, row, column, columns=columns)
    for hidden in range(column + 1, column + columns):
        _hide_pasted(document, row, hidden)


def _hide_pasted(document: Json, row: int, column: int) -> None:
    style = cell_style(document, row, column)
    style["contentAlignment"] = "TOP"
    for side in ("Top", "Bottom", "Left", "Right"):
        style[f"padding{side}"] = {"magnitude": 5, "unit": "PT"}


def _split_mark(document: Json, row: int, column: int) -> Json:
    element = cell_paragraph(document, row, column)
    *before, last = paragraph_parts(element)
    text, end = str(text_run(last)["content"]), integer(last["endIndex"])
    if text != "\n":
        visible = deepcopy(last)
        visible["endIndex"] = end - 1
        text_run(visible)["content"] = text[:-1]
        before.append(visible)
        last["startIndex"] = end - 1
        text_run(last)["content"] = "\n"
    obj(element["paragraph"])["elements"] = [*before, last]
    return run_style(last)


def _mark_style(document: Json, row: int, column: int) -> Json:
    return run_style(paragraph_parts(cell_paragraph(document, row, column))[-1])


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


@pytest.mark.parametrize(
    ("rows", "widths", "column", "text_points"),
    [
        pytest.param(_PRICES, _PRICE_WIDTHS, 3, 38.28, id="480,000"),
        pytest.param(_STATUSES, _STATUS_WIDTHS, 2, 46.2, id="emoji and Amber"),
        pytest.param(_ORDERS, _ORDER_WIDTHS, 4, 39.6, id="Ordered"),
    ],
)
def test_table_narrowed_to_the_page_keeps_numbers_and_short_values_on_one_line(
    rows: tuple[tuple[str, ...], ...], widths: tuple[float, ...], column: int, text_points: float
) -> None:
    fitted = _points(_planned(_pasted(rows, widths)))
    assert sum(fitted) == _PAGE_POINTS
    assert fitted[column] - 12 > text_points


@pytest.mark.parametrize(("margin", "expected"), [(36, _PAGE_POINTS), (90, 432)])
def test_pasted_table_fits_the_page_before_and_after_margins_are_reset(
    margin: int, expected: int
) -> None:
    side: Json = {"magnitude": margin, "unit": "PT"}
    document = _set_page(_pasted(_ORDERS, _ORDER_WIDTHS), {"marginLeft": side, "marginRight": side})
    assert sum(_points(_planned(document))) == expected


def test_wide_column_gives_its_room_to_columns_that_are_too_tight() -> None:
    rows = (("Q1", "Q2", "Q3", "Q4", "Q5", "Q6", "Q7", "Notes"), *((("1",) * 7 + ("Fine",)),) * 2)
    fitted = _points(_planned(_pasted(rows, (30.0,) * 7 + (231.0,))))
    assert sum(fitted) == _PAGE_POINTS
    assert min(fitted) - 12 > nunito_bold_width_em("Q1") * 10


def test_phrases_wrap_before_a_word_is_split() -> None:
    rows = (("Go live date",) * 6, ("480,000",) * 6)
    fitted = _points(_planned(_pasted(rows, (74.0,) * 6)))
    assert sum(fitted) == _PAGE_POINTS
    assert min(fitted) - 12 > nunito_bold_width_em("480,000") * 10


def test_table_whose_words_cannot_fit_the_page_is_left_unchanged() -> None:
    rows = (("Reconciliation",) * 6, ("480,000",) * 6)
    assert not plan_table_fonts(_pasted(rows, (76.0,) * 6)).tables


def test_word_across_merged_columns_keeps_its_room() -> None:
    rows = (("A", "B", "Notes"), ("Reconciliation", "", "Fine"), ("1", "2", "Fine"))
    document = _pasted(rows, (36.0, 36.0, 390.0))
    _merge_pasted(document, 1, 0, columns=2)
    first, second, _ = _points(_planned(document))
    assert first + second - 12 > nunito_bold_width_em("Reconciliation") * 10


def test_code_that_keeps_its_font_keeps_its_wider_room() -> None:
    rows = (("Field", "Notes"), ("consent_given", "Set when the caller agrees. " * 4))
    document = _pasted(rows, (88.0, 390.0))
    (part,) = paragraph_parts(cell_paragraph(document, 1, 0))
    run_style(part)["weightedFontFamily"] = {"fontFamily": "Courier New", "weight": 400}
    assert _points(_planned(document))[0] - 12 > len("consent_given") * 6.6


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


@pytest.mark.parametrize("source_mark", [None, False])
def test_bold_label_column_and_total_row_pass_the_applied_check(
    *, source_mark: bool | None
) -> None:
    source = _pasted(_PRICES, _PRICE_WIDTHS)
    for row, column in ((1, 0), (2, 0), (3, 0), (3, 4)):
        bold_cell_text(source, row, column, mark=source_mark)
    plan = plan_table_fonts(source)
    actual = apply_table_requests(source, table_font_requests(plan))
    for row, column in ((1, 0), (3, 0), (3, 4)):
        assert _mark_style(actual, row, column)["bold"] is True
    assert project_table_fonts(actual, plan, applied=True) == project_table_fonts(source, plan)


def test_bold_paragraph_mark_after_text_that_is_not_all_bold_is_rejected() -> None:
    source = _pasted(_PRICES, _PRICE_WIDTHS)
    bold_cell_text(source, 3, 0, characters=5)
    plan = plan_table_fonts(source)
    actual = apply_table_requests(source, table_font_requests(plan))
    assert table_font_proof_matches(actual, plan, applied=True)
    for row, column in ((3, 0), (1, 1)):
        changed = deepcopy(actual)
        _split_mark(changed, row, column)["bold"] = True
        assert not table_font_proof_matches(changed, plan, applied=True)


@pytest.mark.parametrize("change", [{"italic": True}, {"underline": True}, {"bold": False}])
def test_other_changes_to_the_mark_of_a_bold_cell_are_rejected(change: Json) -> None:
    source = _pasted(_PRICES, _PRICE_WIDTHS)
    bold_cell_text(source, 3, 0)
    plan = plan_table_fonts(source)
    actual = apply_table_requests(source, table_font_requests(plan))
    assert table_font_proof_matches(actual, plan, applied=True)
    _split_mark(actual, 3, 0).update(change)
    assert not table_font_proof_matches(actual, plan, applied=True)


def test_bold_lost_from_the_text_of_a_bold_cell_is_rejected() -> None:
    source = _pasted(_PRICES, _PRICE_WIDTHS)
    bold_cell_text(source, 3, 0)
    plan = plan_table_fonts(source)
    actual = apply_table_requests(source, table_font_requests(plan))
    _split_mark(actual, 3, 0)
    run_style(paragraph_parts(cell_paragraph(actual, 3, 0))[0]).pop("bold")
    assert not table_font_proof_matches(actual, plan, applied=True)
