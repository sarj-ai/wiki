from collections.abc import Callable

import pytest

from app.document_transform.native_table_font import (
    TableStyleTarget,
    plan_table_fonts,
    project_table_fonts,
    table_font_proof_matches,
    table_font_requests,
)
from app.document_transform.readability_json import obj
from tests.native_table_style_support import Json, apply_table_requests, table_rows
from tests.test_native_table_font import imported_document


_LONG_ANSWER = "word " * 100


def _row_requests(requests: list[Json]) -> list[Json]:
    return [request for request in requests if "updateTableRowStyle" in request]


def _row_style(document: Json, row: int) -> Json:
    return obj(table_rows(document)[row]["tableRowStyle"])


def _qa_document() -> Json:
    return imported_document(
        (("Question", "Answer"), ("Short?", "Yes."), ("Long?", _LONG_ANSWER), ("Last?", "No."))
    )


def test_short_rows_are_kept_whole_across_pages() -> None:
    source = _qa_document()
    plan = plan_table_fonts(source)
    assert plan.tables[0].whole_rows == (0, 1, 3)
    (request,) = _row_requests(table_font_requests(plan))
    assert request == {
        "updateTableRowStyle": {
            "tableStartLocation": {"index": plan.tables[0].start, "tabId": plan.tables[0].tab_id},
            "rowIndices": [0, 1, 3],
            "tableRowStyle": {"preventOverflow": True},
            "fields": "preventOverflow",
        }
    }
    actual = apply_table_requests(source, table_font_requests(plan))
    assert _row_style(actual, 1)["preventOverflow"] is True
    assert "preventOverflow" not in _row_style(actual, 2)
    assert _row_style(actual, 0)["tableHeader"] is True
    assert table_font_proof_matches(actual, plan, applied=True)
    assert project_table_fonts(actual, plan, applied=True) == project_table_fonts(source, plan)
    assert not table_font_proof_matches(source, plan, applied=True)


@pytest.mark.parametrize("authored", [True, False])
def test_authored_row_overflow_setting_is_left_alone(authored: bool) -> None:
    source = _qa_document()
    _row_style(source, 1)["preventOverflow"] = authored
    plan = plan_table_fonts(source)
    assert plan.tables[0].whole_rows == (0, 3)
    actual = apply_table_requests(source, table_font_requests(plan))
    assert _row_style(actual, 1)["preventOverflow"] is authored
    assert table_font_proof_matches(actual, plan, applied=True)


def _dropped(document: Json) -> None:
    _row_style(document, 3).pop("preventOverflow")


def _unplanned(document: Json) -> None:
    _row_style(document, 2)["preventOverflow"] = True


def _header_lost(document: Json) -> None:
    _row_style(document, 0).pop("tableHeader")


@pytest.mark.parametrize(
    "tamper",
    [
        pytest.param(_dropped, id="dropped"),
        pytest.param(_unplanned, id="unplanned-row"),
        pytest.param(_header_lost, id="header-lost"),
    ],
)
def test_row_overflow_must_read_back_exactly(tamper: Callable[[Json], None]) -> None:
    source = _qa_document()
    plan = plan_table_fonts(source)
    actual = apply_table_requests(source, table_font_requests(plan))
    assert table_font_proof_matches(actual, plan, applied=True)
    tamper(actual)
    assert not table_font_proof_matches(actual, plan, applied=True)


def test_checkpointed_table_targets_still_load_without_whole_rows() -> None:
    dumped = plan_table_fonts(_qa_document()).tables[0].model_dump(mode="json")
    dumped.pop("whole_rows")
    assert TableStyleTarget.model_validate(dumped).whole_rows == ()
