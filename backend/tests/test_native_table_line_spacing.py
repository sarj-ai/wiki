from collections.abc import Callable

from pydantic import JsonValue, ValidationError
import pytest

from app.document_transform.native_table_font import (
    TABLE_LINE_SPACING_PERCENT,
    TableFontPlan,
    plan_table_fonts,
    project_table_fonts,
    table_font_proof_matches,
    table_font_requests,
)
from app.document_transform.readability_json import array, obj
from tests.native_table_style_support import (
    Json,
    apply_table_requests,
    cell_paragraph,
    with_cell_line_spacing,
)
from tests.test_native_table_font import imported_document


def _line_spacing(document: Json, row: int, cell: int) -> JsonValue:
    return obj(cell_paragraph(document, row, cell)["paragraph"]).get("paragraphStyle", {})


def _spacing_requests(requests: list[Json]) -> list[Json]:
    return [request for request in requests if "updateParagraphStyle" in request]


def _named_normal_text(document: Json, percent: int) -> Json:
    tab = obj(obj(array(document["tabs"])[0])["documentTab"])
    tab["namedStyles"] = {
        "styles": [
            {
                "namedStyleType": "NORMAL_TEXT",
                "paragraphStyle": {"lineSpacing": percent},
                "textStyle": {},
            }
        ]
    }
    return document


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(with_cell_line_spacing(imported_document(), 100), id="explicit-single"),
        pytest.param(_named_normal_text(imported_document(), 100), id="inherited-single"),
    ],
)
def test_single_line_cells_get_the_body_line_spacing(source: Json) -> None:
    plan = plan_table_fonts(source)
    assert plan.targets
    assert all(target.line_spacing for target in plan.targets)
    requests = table_font_requests(plan)
    assert len(_spacing_requests(requests)) == 1
    actual = apply_table_requests(source, requests)
    assert _line_spacing(actual, 1, 0) == {
        "namedStyleType": "NORMAL_TEXT",
        "lineSpacing": TABLE_LINE_SPACING_PERCENT,
    }
    assert table_font_proof_matches(actual, plan, applied=True)
    assert project_table_fonts(actual, plan, applied=True) == project_table_fonts(source, plan)
    assert not table_font_proof_matches(source, plan, applied=True)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(with_cell_line_spacing(imported_document(), 150), id="authored-spacing"),
        pytest.param(_named_normal_text(imported_document(), 115), id="already-spaced"),
        pytest.param(imported_document(), id="unknown-spacing"),
    ],
)
def test_other_cell_line_spacing_is_left_alone(source: Json) -> None:
    plan = plan_table_fonts(source)
    assert plan.targets
    assert not any(target.line_spacing for target in plan.targets)
    assert not _spacing_requests(table_font_requests(plan))


def _unwritten(document: Json) -> None:
    obj(cell_paragraph(document, 1, 1)["paragraph"])["paragraphStyle"] = {
        "namedStyleType": "NORMAL_TEXT",
        "lineSpacing": 100,
    }


def _wrong_value(document: Json) -> None:
    obj(obj(cell_paragraph(document, 0, 0)["paragraph"])["paragraphStyle"])["lineSpacing"] = 200


def _extra_field(document: Json) -> None:
    obj(obj(cell_paragraph(document, 1, 0)["paragraph"])["paragraphStyle"])["spaceAbove"] = {
        "magnitude": 6,
        "unit": "PT",
    }


def _dropped(document: Json) -> None:
    obj(obj(cell_paragraph(document, 0, 1)["paragraph"])["paragraphStyle"]).pop("lineSpacing")


@pytest.mark.parametrize(
    "tamper",
    [
        pytest.param(_unwritten, id="unwritten"),
        pytest.param(_wrong_value, id="wrong-value"),
        pytest.param(_extra_field, id="extra-field"),
        pytest.param(_dropped, id="dropped"),
    ],
)
def test_cell_line_spacing_must_read_back_exactly(tamper: Callable[[Json], None]) -> None:
    source = with_cell_line_spacing(imported_document(), 100)
    plan = plan_table_fonts(source)
    actual = apply_table_requests(source, table_font_requests(plan))
    assert table_font_proof_matches(actual, plan, applied=True)
    tamper(actual)
    assert not table_font_proof_matches(actual, plan, applied=True)


def test_source_spacing_changed_after_planning_is_rejected() -> None:
    source = with_cell_line_spacing(imported_document(), 100)
    plan = plan_table_fonts(source)
    edited = with_cell_line_spacing(imported_document(), 150)
    assert project_table_fonts(edited, plan) is None


def test_checkpointed_table_paragraph_targets_still_load_without_line_spacing() -> None:
    plan = plan_table_fonts(imported_document())
    dumped: Json = plan.model_dump(mode="json")
    obj(array(dumped["targets"])[0]).pop("line_spacing")
    assert not TableFontPlan.model_validate(dumped).targets[0].line_spacing


def test_checkpointed_table_font_agrees_with_its_weight() -> None:
    plan = plan_table_fonts(imported_document())
    dumped: Json = plan.model_dump(mode="json")
    assert TableFontPlan.model_validate(dumped) == plan
    target = obj(array(dumped["targets"])[0])
    assert target["font"] is True
    target["font"] = False
    with pytest.raises(ValidationError):
        TableFontPlan.model_validate(dumped)


def _grid(rows: int, columns: int) -> tuple[tuple[str, ...], ...]:
    return tuple(tuple(f"r{row}c{column}" for column in range(columns)) for row in range(rows))


def test_large_single_spaced_table_gets_one_line_spacing_write() -> None:
    source = with_cell_line_spacing(imported_document(_grid(250, 4)), 100)
    plan = plan_table_fonts(source)
    requests = table_font_requests(plan)
    assert len(plan.targets) == 1000
    assert len(_spacing_requests(requests)) == 1
    assert len(requests) < 2 * len(plan.targets)
    actual = apply_table_requests(source, requests)
    assert table_font_proof_matches(actual, plan, applied=True)


def _blank_middle_cell() -> Json:
    rows = _grid(3, 3)
    blank = (rows[0], (rows[1][0], "", rows[1][2]), rows[2])
    return with_cell_line_spacing(imported_document(blank), 100)


def _authored_middle_cell() -> Json:
    source = with_cell_line_spacing(imported_document(_grid(3, 3)), 100)
    obj(obj(cell_paragraph(source, 1, 1)["paragraph"])["paragraphStyle"])["lineSpacing"] = 150
    return source


@pytest.mark.parametrize(
    ("source", "kept"),
    [
        pytest.param(_blank_middle_cell(), 100, id="blank-cell"),
        pytest.param(_authored_middle_cell(), 150, id="authored-cell"),
    ],
)
def test_line_spacing_writes_stop_at_cells_outside_the_plan(source: Json, kept: int) -> None:
    plan = plan_table_fonts(source)
    requests = table_font_requests(plan)
    assert len(_spacing_requests(requests)) == 2
    actual = apply_table_requests(source, requests)
    assert obj(_line_spacing(actual, 1, 1))["lineSpacing"] == kept
    assert obj(_line_spacing(actual, 2, 2))["lineSpacing"] == TABLE_LINE_SPACING_PERCENT
    assert table_font_proof_matches(actual, plan, applied=True)
