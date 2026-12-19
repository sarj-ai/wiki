import pytest

from app.document_transform.native_table_font import (
    plan_table_fonts,
    project_table_fonts,
    table_font_proof_matches,
    table_font_requests,
)
from app.document_transform.readability_json import obj
from tests.native_table_style_support import Json, apply_table_requests, cell_paragraph
from tests.test_native_table_font import imported_document


PRICES = (
    ("Item", "Qty", "Total (SAR)"),
    ("Platform fee", "12", "144,000"),
    ("Call minutes", "480,000", "216,000"),
    ("Total, year one", "", "410,000"),
)


def _alignment(document: Json, row: int, cell: int) -> object:
    return obj(obj(cell_paragraph(document, row, cell)["paragraph"])["paragraphStyle"]).get(
        "alignment"
    )


def _set_alignment(document: Json, row: int, cell: int, alignment: str) -> Json:
    paragraph = obj(cell_paragraph(document, row, cell)["paragraph"])
    paragraph["paragraphStyle"] = {
        **obj(paragraph.get("paragraphStyle", {})),
        "alignment": alignment,
    }
    return document


def test_number_columns_are_end_aligned_and_verified_exactly() -> None:
    source = imported_document(PRICES)
    plan = plan_table_fonts(source)
    aligned = {(target.row, target.cell) for target in plan.targets if target.align_end}
    assert aligned == {(0, 1), (0, 2), (1, 1), (1, 2), (2, 1), (2, 2), (3, 2)}
    actual = apply_table_requests(source, table_font_requests(plan))
    assert [_alignment(actual, row, 2) for row in range(4)] == ["END"] * 4
    assert _alignment(actual, 1, 0) is None
    projected = project_table_fonts(source, plan)
    assert projected is not None
    assert project_table_fonts(actual, plan, applied=True) == projected
    assert table_font_proof_matches(actual, plan, applied=True)
    assert not table_font_proof_matches(source, plan, applied=True)


@pytest.mark.parametrize("alignment", ["CENTER", "START", "JUSTIFIED"])
def test_lost_or_changed_number_alignment_fails_the_proof(alignment: str) -> None:
    source = imported_document(PRICES)
    plan = plan_table_fonts(source)
    actual = apply_table_requests(source, table_font_requests(plan))
    assert not table_font_proof_matches(_set_alignment(actual, 2, 2, alignment), plan, applied=True)


@pytest.mark.parametrize(
    "rows",
    [
        pytest.param((("Name", "Value"), ("Alpha", "12"), ("Beta", "n/a text")), id="mixed-text"),
        pytest.param((("Name", "Value"), ("Alpha", "12"), ("Beta", "")), id="single-number"),
    ],
)
def test_columns_without_a_clear_number_shape_keep_their_alignment(
    rows: tuple[tuple[str, ...], ...],
) -> None:
    plan = plan_table_fonts(imported_document(rows))
    assert plan.targets
    assert not any(target.align_end for target in plan.targets)


def test_authored_cell_alignment_is_kept() -> None:
    source = _set_alignment(imported_document(PRICES), 1, 2, "CENTER")
    plan = plan_table_fonts(source)
    aligned = {(target.row, target.cell) for target in plan.targets if target.align_end}
    assert (1, 2) not in aligned
    assert (2, 2) in aligned
    actual = apply_table_requests(source, table_font_requests(plan))
    assert _alignment(actual, 1, 2) == "CENTER"
    assert table_font_proof_matches(actual, plan, applied=True)


UNIT_PRICES = (
    ("Item", "Unit price (SAR)", "Owner"),
    ("Platform fee", "12,000 / month", "Sales"),
    ("Call minutes", "0.45 / minute", "Ops"),
    ("Integration", "35,000", "Eng"),
)


def test_amounts_per_unit_are_end_aligned_with_plain_numbers() -> None:
    source = imported_document(UNIT_PRICES)
    plan = plan_table_fonts(source)
    actual = apply_table_requests(source, table_font_requests(plan))
    assert [_alignment(actual, row, 1) for row in range(4)] == ["END"] * 4
    assert [_alignment(actual, row, 2) for row in range(4)] == [None] * 4
    assert table_font_proof_matches(actual, plan, applied=True)
    assert not table_font_proof_matches(_set_alignment(actual, 1, 1, "START"), plan, applied=True)


@pytest.mark.parametrize(
    "value",
    [
        "12,000 / month and setup",
        "Q3 / Q4",
        "about / month",
        "12 / month / year",
        "12,000 per month",
    ],
)
def test_per_unit_shape_must_be_a_number_over_one_word(value: str) -> None:
    rows = (("Item", "Price"), ("Alpha", "12"), ("Beta", value))
    plan = plan_table_fonts(imported_document(rows))
    assert not any(target.align_end for target in plan.targets)


WAIT_TIMES = (
    ("Metric", "Before", "After"),
    ("Missed calls", "28%", "<5%"),
    ("Avg. wait time", "2m 40s", "0s"),
    ("Front-desk hours", "6h/day", "2h/day"),
)


def test_durations_written_in_parts_are_end_aligned_like_the_column_beside_them() -> None:
    source = imported_document(WAIT_TIMES)
    plan = plan_table_fonts(source)
    actual = apply_table_requests(source, table_font_requests(plan))
    assert [_alignment(actual, row, 1) for row in range(4)] == ["END"] * 4
    assert [_alignment(actual, row, 2) for row in range(4)] == ["END"] * 4
    assert [_alignment(actual, row, 0) for row in range(4)] == [None] * 4
    assert table_font_proof_matches(actual, plan, applied=True)


@pytest.mark.parametrize("value", ["2m and 40s", "2m 40s 3ms 1h", "2 minutes 40 seconds", "m 40s"])
def test_duration_shape_must_be_numbers_with_time_units(value: str) -> None:
    rows = (("Item", "Wait"), ("Alpha", "1h 30m"), ("Beta", value))
    plan = plan_table_fonts(imported_document(rows))
    assert not any(target.align_end for target in plan.targets)


KEY_METRICS = (
    ("Metric", "Q3", "Q4", "Change"),
    ("ARR ($M)", "3.66", "4.80", "+31%"),
    ("Net revenue retention", "121%", "128%", "+7 pts"),
    ("Monthly burn ($K)", "610", "585", "-4%"),
    ("Churn", "1.2%", "0.9%", "-30 bps"),
)


def test_changes_given_in_points_are_end_aligned_with_the_numbers_beside_them() -> None:
    source = imported_document(KEY_METRICS)
    plan = plan_table_fonts(source)
    actual = apply_table_requests(source, table_font_requests(plan))
    assert [_alignment(actual, row, 3) for row in range(5)] == ["END"] * 5
    assert [_alignment(actual, row, 0) for row in range(5)] == [None] * 5
    assert table_font_proof_matches(actual, plan, applied=True)


@pytest.mark.parametrize("value", ["7 pts", "+7 points", "+7 pts up", "pts", "+ pts", "+7 ppl"])
def test_point_change_needs_a_sign_a_number_and_a_point_unit(value: str) -> None:
    rows = (("Item", "Change"), ("Alpha", "+3 pts"), ("Beta", value))
    plan = plan_table_fonts(imported_document(rows))
    assert not any(target.align_end for target in plan.targets)
