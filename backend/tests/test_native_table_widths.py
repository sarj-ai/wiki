from collections.abc import Callable
from copy import deepcopy

from pydantic import JsonValue
import pytest

from app.document_transform.native_table_font import (
    TableFontPlan,
    TableStyleTarget,
    plan_table_fonts,
    project_table_fonts,
    table_font_proof_matches,
    table_font_requests,
)
from app.document_transform.readability_json import array, obj
from app.document_transform.table_layout import fitted_table_column_widths
from tests.native_table_style_support import (
    Json,
    apply_table_requests,
    html_import_table_document,
    table,
)


_METADATA = (
    ("PRD Title", "AI Recruiter: AI interview screening for every applicant in the pipeline"),
    ("Author", "Yousif AlAali (product owner)"),
    ("Starting Date", "Nov 30, 2026"),
    ("PRD Status", ""),
    ("Linear Ticket", ""),
)
_TIMELINE = (
    ("Milestone", "Target", "What it means"),
    (
        "MVP",
        "Monday, Dec 21",
        (
            "The first time a person outside the team takes the interview, after the "
            "engineers confirm how it connects to the current systems and org setup."
        ),
    ),
    ("V2", "Sunday, Dec 27", "Scope and roadmap still being mapped."),
)
_PAGE_TWIPS = 468 * 20


def _base_document() -> Json:
    return {
        "documentId": "source",
        "title": "Widths",
        "tabs": [
            {
                "tabProperties": {"tabId": "t.0", "index": 0},
                "documentTab": {
                    "body": {
                        "content": [
                            {"endIndex": 1, "sectionBreak": {"sectionStyle": {}}},
                            {
                                "startIndex": 1,
                                "endIndex": 2,
                                "paragraph": {
                                    "elements": [
                                        {
                                            "startIndex": 1,
                                            "endIndex": 2,
                                            "textRun": {"content": "\n", "textStyle": {}},
                                        }
                                    ],
                                    "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"},
                                },
                            },
                        ]
                    },
                    "documentStyle": {
                        "pageSize": {
                            "width": {"magnitude": 612, "unit": "PT"},
                            "height": {"magnitude": 792, "unit": "PT"},
                        },
                        "marginLeft": {"magnitude": 72, "unit": "PT"},
                        "marginRight": {"magnitude": 72, "unit": "PT"},
                    },
                },
            }
        ],
    }


def _fixed(points: float) -> JsonValue:
    return {"widthType": "FIXED_WIDTH", "width": {"magnitude": points, "unit": "PT"}}


def _with_columns(
    rows: tuple[tuple[str, ...], ...], columns: list[JsonValue], *, header_rows: int = 1
) -> Json:
    document = html_import_table_document(_base_document(), rows, header_rows=header_rows)
    obj(table(document)["table"])["tableStyle"] = {"tableColumnProperties": columns}
    return document


def _equal(rows: tuple[tuple[str, ...], ...], *, header_rows: int = 1) -> Json:
    width = 468 / len(rows[0])
    return _with_columns(rows, [_fixed(width) for _ in rows[0]], header_rows=header_rows)


def _column_points(document: Json) -> list[float]:
    style = obj(obj(table(document)["table"])["tableStyle"])
    result: list[float] = []
    for value in array(style["tableColumnProperties"]):
        magnitude = obj(obj(value)["width"])["magnitude"]
        assert isinstance(magnitude, (int, float))
        result.append(float(magnitude))
    return result


def _width_requests(plan: TableFontPlan) -> list[Json]:
    return [
        request for request in table_font_requests(plan) if "updateTableColumnProperties" in request
    ]


def test_equal_imported_columns_are_fitted_to_their_content() -> None:
    source = _equal(_METADATA, header_rows=0)
    plan = plan_table_fonts(source)
    (target,) = plan.tables
    assert sum(target.widths) == _PAGE_TWIPS
    label, value = target.widths
    assert label < value / 2
    assert len(_width_requests(plan)) == 2
    actual = apply_table_requests(source, table_font_requests(plan))
    assert _column_points(actual) == [label / 20, value / 20]
    projected = project_table_fonts(source, plan)
    assert projected is not None
    assert project_table_fonts(actual, plan, applied=True) == projected
    assert not table_font_proof_matches(source, plan, applied=True)
    assert not plan_table_fonts(actual).tables


def test_empty_body_cells_do_not_shrink_the_column_that_holds_the_values() -> None:
    widths = fitted_table_column_widths(_METADATA, total=_PAGE_TWIPS, header_rows=0)
    assert widths is not None
    assert widths[0] < widths[1]


def test_wide_description_column_takes_the_spare_room() -> None:
    plan = plan_table_fonts(_equal(_TIMELINE))
    milestone, target, meaning = plan.tables[0].widths
    assert meaning > target > milestone
    assert sum((milestone, target, meaning)) == _PAGE_TWIPS


def test_native_evenly_distributed_columns_use_the_printable_width() -> None:
    source = _with_columns(_TIMELINE, [{"widthType": "EVENLY_DISTRIBUTED"} for _ in range(3)])
    plan = plan_table_fonts(source)
    assert sum(plan.tables[0].widths) == _PAGE_TWIPS
    actual = apply_table_requests(source, table_font_requests(plan))
    assert table_font_proof_matches(actual, plan, applied=True)


@pytest.mark.parametrize(
    "columns",
    [
        pytest.param([_fixed(100), _fixed(146), _fixed(222)], id="authored-unequal"),
        pytest.param([_fixed(156), _fixed(156)], id="column-count-mismatch"),
        pytest.param(
            [{"widthType": "EVENLY_DISTRIBUTED"}, _fixed(234), _fixed(234)], id="mixed-types"
        ),
        pytest.param(
            [_fixed(156), {"widthType": "FIXED_WIDTH"}, _fixed(156)], id="fixed-without-width"
        ),
    ],
)
def test_authored_or_unknown_widths_are_left_unchanged(columns: list[JsonValue]) -> None:
    plan = plan_table_fonts(_with_columns(_TIMELINE, columns))
    assert plan.tables[0].widths == ()
    assert not _width_requests(plan)


def test_balanced_content_keeps_equal_columns() -> None:
    rows = (("Owner", "Status"), ("Fatma", "Open"), ("Somaiya", "Done"))
    plan = plan_table_fonts(_equal(rows))
    assert plan.tables[0].widths == ()


def test_tables_without_room_for_every_column_minimum_are_not_fitted() -> None:
    rows = (tuple(f"Column{index}heading" for index in range(10)),)
    assert fitted_table_column_widths(rows, total=_PAGE_TWIPS, header_rows=1) is None


_VENDORS = (
    ("Vendor", "Start time", "Arabic support", "Notes"),
    ("Vendor A", "Immediately", "Yes", "Built into our hiring system, strongest Arabic voice"),
    ("Vendor B", "2 weeks", "Beta", "Gulf dialects only for now"),
)
_ONE_LINE_ARABIC_SUPPORT_TWIPS = 1749


def test_short_header_labels_get_room_for_one_line() -> None:
    widths = fitted_table_column_widths(_VENDORS, total=_PAGE_TWIPS, header_rows=1)
    assert widths is not None
    assert widths[2] >= _ONE_LINE_ARABIC_SUPPORT_TWIPS
    assert widths[3] == max(widths)
    assert sum(widths) == _PAGE_TWIPS


def test_unwrapped_labels_give_way_when_the_table_is_too_narrow() -> None:
    rows = (
        tuple(f"Owner of review {index}" for index in range(6)),
        tuple("Done" for _ in range(6)),
    )
    widths = fitted_table_column_widths(rows, total=_PAGE_TWIPS, header_rows=1)
    assert widths is not None
    assert sum(widths) == _PAGE_TWIPS


_STATUS = (
    ("Workstream", "Owner", "Status", "Notes"),
    ("Latency under 800 ms", "@Faisal", "🟢 Green", "p95 at 740 ms on the Riyadh cluster."),
    ("Zid integration", "@Omar", "🟡 Amber", "Sandbox keys late; new date December 28."),
    ("Arabic ASR retrain", "@Lina", "🔴 Red", "Labelled data short by 40 hours."),
)
_ONE_LINE_STATUS_TWIPS = 1160


def test_short_status_values_get_room_for_one_line() -> None:
    widths = fitted_table_column_widths(_STATUS, total=_PAGE_TWIPS, header_rows=1)
    assert widths is not None
    assert widths[2] >= _ONE_LINE_STATUS_TWIPS
    assert widths[3] == max(widths)
    assert sum(widths) == _PAGE_TWIPS


def test_body_rows_are_not_treated_as_labels() -> None:
    rows = (("Vendor", "Start time", "Arabic dialect coverage", "Notes"), *_VENDORS[1:])
    assert fitted_table_column_widths(
        rows, total=_PAGE_TWIPS, header_rows=0
    ) != fitted_table_column_widths(rows, total=_PAGE_TWIPS, header_rows=1)


def _columns(document: Json) -> list[JsonValue]:
    return array(obj(obj(table(document)["table"])["tableStyle"])["tableColumnProperties"])


def _unwritten(actual: Json, source: Json) -> None:
    _columns(actual)[:] = deepcopy(_columns(source))


def _wrong_width(actual: Json, _: Json) -> None:
    width = obj(obj(_columns(actual)[0])["width"])
    width["magnitude"] = 1 + float(str(width["magnitude"]))


def _wrong_type(actual: Json, _: Json) -> None:
    obj(_columns(actual)[0])["widthType"] = "EVENLY_DISTRIBUTED"


def _equalized(actual: Json, _: Json) -> None:
    _columns(actual)[:] = [_fixed(156) for _ in range(3)]


def _extra_key(actual: Json, _: Json) -> None:
    obj(_columns(actual)[0])["unexpected"] = True


@pytest.mark.parametrize(
    "tamper",
    [
        pytest.param(_unwritten, id="unwritten"),
        pytest.param(_wrong_width, id="wrong-width"),
        pytest.param(_wrong_type, id="wrong-type"),
        pytest.param(_equalized, id="equalized"),
        pytest.param(_extra_key, id="extra-key"),
    ],
)
def test_fitted_widths_must_read_back_exactly(tamper: Callable[[Json, Json], None]) -> None:
    source = _equal(_TIMELINE)
    plan = plan_table_fonts(source)
    actual = apply_table_requests(source, table_font_requests(plan))
    assert table_font_proof_matches(actual, plan, applied=True)
    tamper(actual, source)
    assert not table_font_proof_matches(actual, plan, applied=True)


def test_source_widths_changed_after_planning_are_rejected() -> None:
    source = _equal(_TIMELINE)
    plan = plan_table_fonts(source)
    edited = deepcopy(source)
    obj(obj(table(edited)["table"])["tableStyle"])["tableColumnProperties"] = [
        _fixed(100),
        _fixed(168),
        _fixed(200),
    ]
    assert project_table_fonts(edited, plan) is None


def test_checkpointed_table_targets_without_widths_still_load() -> None:
    target = TableStyleTarget.model_validate(
        {
            "tab_id": "t.0",
            "body_ordinal": 3,
            "start": 100,
            "rows": 2,
            "columns": 2,
            "header_rows": 1,
        }
    )
    assert target.widths == ()
