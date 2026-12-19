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
