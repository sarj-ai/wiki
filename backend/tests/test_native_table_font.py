from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Literal

import pytest

from app.document_transform.google_gateway import GoogleDocumentGateway
from app.document_transform.ir import parse_google_document
from app.document_transform.native_table_font import (
    TableFontPlan,
    plan_table_fonts,
    project_table_fonts,
    table_font_proof_matches,
    table_font_requests,
)
from app.document_transform.readability_json import array, obj
from app.document_transform.verification import BrandVerification
from tests.native_table_style_support import (
    Json,
    apply_table_requests,
    bold_cells,
    cell_paragraph,
    cell_style,
    html_import_table_document,
    paragraph_parts,
    paragraph_text,
    run_style,
    table,
    table_cell,
    table_rows,
    text_run,
)
from tests.test_document_transform import _branded_google_document
from tests.test_document_transform_repeat import _inspection_snapshot


def _document(text: str = "Alpha") -> dict[str, Any]:
    document = _branded_google_document()
    document["documentId"] = "source"
    end = 103 + len(text.encode("utf-16-le")) // 2 + 1
    paragraph = {
        "startIndex": 103,
        "endIndex": end,
        "paragraph": {
            "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"},
            "elements": [
                {
                    "startIndex": 103,
                    "endIndex": end,
                    "textRun": {
                        "content": text + "\n",
                        "textStyle": {
                            "weightedFontFamily": {"fontFamily": "Arial"},
                            "bold": True,
                            "link": {"url": "https://example.test/private"},
                        },
                    },
                }
            ],
        },
    }
    table = {
        "startIndex": 100,
        "endIndex": end + 1,
        "table": {
            "rows": 1,
            "columns": 2,
            "tableStyle": {
                "tableColumnProperties": [
                    {"widthType": "FIXED_WIDTH", "columnWidth": {"unit": "PT", "magnitude": 120}}
                ]
            },
            "tableRows": [
                {
                    "startIndex": 101,
                    "endIndex": end + 1,
                    "tableCells": [
                        {
                            "startIndex": 102,
                            "endIndex": end + 1,
                            "tableCellStyle": {
                                "columnSpan": 2,
                                "rowSpan": 1,
                                "backgroundColor": {"color": {"rgbColor": {"red": 1}}},
                            },
                            "content": [paragraph],
                        }
                    ],
                }
            ],
        },
    }
    document["tabs"][0]["documentTab"]["body"]["content"].append(table)
    return document


def _paragraph(document: dict[str, Any]) -> dict[str, Any]:
    return document["tabs"][0]["documentTab"]["body"]["content"][-1]["table"]["tableRows"][0][
        "tableCells"
    ][0]["content"][0]


_NUNITO_400: Json = {"fontFamily": "Nunito", "weight": 400}
_TINT_FOREGROUND = {"red": 0x4D / 255, "green": 0x3D / 255, "blue": 0x80 / 255}
_TABLE_SIZE: Json = {"magnitude": 10, "unit": "PT"}


def imported_document(
    rows: tuple[tuple[str, ...], ...] = (("Name", "Value"), ("Alpha", "Beta")),
    *,
    header_rows: int = 1,
    text_style: Json | None = None,
    padding_pt: float | None = None,
) -> Json:
    return html_import_table_document(
        _branded_google_document(),
        rows,
        header_rows=header_rows,
        text_style=text_style,
        padding_pt=padding_pt,
    )


@dataclass(frozen=True, slots=True)
class _Styled:
    plan: TableFontPlan
    document: Json


def _styled(source: Json) -> _Styled:
    plan = plan_table_fonts(source)
    return _Styled(plan, apply_table_requests(source, table_font_requests(plan)))


def _visible_styles(document: Json, row: int, cell: int) -> list[Json]:
    return [
        run_style(part)
        for part in paragraph_parts(cell_paragraph(document, row, cell))
        if text_run(part)["content"] != "\n"
    ]


def _rgb(style: Json, key: str) -> Json:
    return obj(obj(obj(style[key])["color"])["rgbColor"])


@pytest.mark.parametrize("text", ["Alpha", "A", "😀A", "e\u0301x", "👩‍💻A"])
def test_imported_table_is_restyled_within_utf16_bounds(text: str) -> None:
    source = imported_document((("Name", "Value"), (text, "Beta")))
    styled = _styled(source)
    plan, actual = styled.plan, styled.document
    assert len(plan.tables) == 1
    assert plan.tables[0].header_rows == 1
    assert len(plan.targets) == 4
    assert plan.skipped_paragraphs == 0
    assert TableFontPlan.model_validate(plan.model_dump(mode="json")) == plan
    assert text not in plan.model_dump_json()
    body = next(target for target in plan.targets if (target.row, target.cell) == (1, 0))
    assert [(run.start, run.end) for run in body.runs] == [(body.start, body.end)]
    assert body.weight == 400
    assert not body.header
    assert _visible_styles(actual, 1, 0) == [
        {"weightedFontFamily": _NUNITO_400, "fontSize": _TABLE_SIZE}
    ]
    for style in _visible_styles(actual, 0, 1):
        assert style["bold"] is True
        assert style["weightedFontFamily"] == _NUNITO_400
        assert _rgb(style, "foregroundColor") == pytest.approx(_TINT_FOREGROUND)
    header_cell, body_cell = cell_style(actual, 0, 0), cell_style(actual, 1, 0)
    assert _rgb(header_cell, "backgroundColor")["red"] == pytest.approx(0xEE / 255)
    assert body_cell["backgroundColor"] == {}
    for style in (header_cell, body_cell):
        assert style["paddingLeft"] == {"magnitude": 6, "unit": "PT"}
        assert obj(style["borderTop"])["width"] == {"magnitude": 0.5, "unit": "PT"}
    assert [text_run(part) for part in paragraph_parts(cell_paragraph(actual, 1, 0))] == [
        {
            "content": f"{text}\n",
            "textStyle": {"weightedFontFamily": _NUNITO_400, "fontSize": _TABLE_SIZE},
        }
    ]
    projected_source = project_table_fonts(source, plan)
    assert projected_source is not None
    assert project_table_fonts(actual, plan, applied=True) == projected_source
    assert table_font_proof_matches(actual, plan, applied=False)
    assert not table_font_proof_matches(source, plan, applied=True)
    assert not plan_table_fonts(actual).tables


@pytest.mark.parametrize(
    "header_rows", [pytest.param(0, id="no-header"), pytest.param(1, id="pinned-header")]
)
@pytest.mark.parametrize("row", [0, 1])
def test_table_with_docs_default_padding_is_restyled(header_rows: int, row: int) -> None:
    source = imported_document(header_rows=header_rows, padding_pt=5)
    styled = _styled(source)
    plan, actual = styled.plan, styled.document
    assert [table.header_rows for table in plan.tables] == [header_rows]
    style = cell_style(actual, row, 1)
    assert (style["paddingTop"], style["paddingLeft"]) == (
        {"magnitude": 4, "unit": "PT"},
        {"magnitude": 6, "unit": "PT"},
    )
    assert obj(style["borderTop"])["width"] == {"magnitude": 0.5, "unit": "PT"}
    assert _visible_styles(actual, 1, 0) == [
        {"weightedFontFamily": _NUNITO_400, "fontSize": _TABLE_SIZE}
    ]
    projected_source = project_table_fonts(source, plan)
    assert projected_source is not None
    assert project_table_fonts(actual, plan, applied=True) == projected_source
    assert not table_font_proof_matches(source, plan, applied=True)
    assert not plan_table_fonts(actual).tables


def test_unpinned_bold_first_row_is_shaded_as_a_header() -> None:
    source = bold_cells(imported_document(header_rows=0, padding_pt=5), (0,), (0, 1))
    styled = _styled(source)
    plan, actual = styled.plan, styled.document
    assert [table.header_rows for table in plan.tables] == [1]
    assert _rgb(cell_style(actual, 0, 1), "backgroundColor")
    assert cell_style(actual, 1, 1)["backgroundColor"] == {}
    header_runs = _visible_styles(actual, 0, 1)
    assert [(run["bold"], _rgb(run, "foregroundColor")) for run in header_runs] == [
        (True, _TINT_FOREGROUND)
    ]
    assert "tableHeader" not in obj(table_rows(actual)[0]["tableRowStyle"])
    projected_source = project_table_fonts(source, plan)
    assert projected_source is not None
    assert project_table_fonts(actual, plan, applied=True) == projected_source
    assert not table_font_proof_matches(source, plan, applied=True)


_AMBER: Json = {"color": {"rgbColor": {"red": 1, "green": 0.95, "blue": 0.8}}}


@pytest.mark.parametrize("header_rows", [0, 1])
def test_status_shading_in_body_cells_is_kept_while_the_table_is_restyled(
    header_rows: int,
) -> None:
    source = imported_document(header_rows=header_rows, padding_pt=5)
    cell_style(source, 1, 1)["backgroundColor"] = deepcopy(_AMBER)
    styled = _styled(source)
    plan, actual = styled.plan, styled.document
    assert [table.header_rows for table in plan.tables] == [header_rows]
    assert cell_style(actual, 1, 1)["backgroundColor"] == _AMBER
    assert obj(cell_style(actual, 1, 1)["borderTop"])["width"] == {"magnitude": 0.5, "unit": "PT"}
    assert _visible_styles(actual, 1, 1) == [
        {"weightedFontFamily": _NUNITO_400, "fontSize": _TABLE_SIZE}
    ]
    projected_source = project_table_fonts(source, plan)
    assert projected_source is not None
    assert project_table_fonts(actual, plan, applied=True) == projected_source
    assert not plan_table_fonts(actual).tables


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({}, id="shading-lost"),
        pytest.param({"color": {"rgbColor": {"red": 1}}}, id="shading-changed"),
    ],
)
def test_status_shading_must_read_back_exactly(change: Json) -> None:
    source = imported_document(padding_pt=5)
    cell_style(source, 1, 1)["backgroundColor"] = deepcopy(_AMBER)
    styled = _styled(source)
    cell_style(styled.document, 1, 1)["backgroundColor"] = change

    assert project_table_fonts(styled.document, styled.plan, applied=True) is None


@pytest.mark.parametrize(
    "background",
    [
        pytest.param({"color": {"rgbColor": {"red": 2}}}, id="out-of-range"),
        pytest.param({"color": {"themeColor": "ACCENT1"}}, id="theme-color"),
    ],
)
def test_unclear_body_shading_keeps_the_table_unchanged(background: Json) -> None:
    source = imported_document(padding_pt=5)
    cell_style(source, 1, 1)["backgroundColor"] = background

    assert not plan_table_fonts(source).tables


_LABEL_ROWS = (("Name", "Value"), ("Alpha", "Beta"))


@pytest.mark.parametrize(
    ("rows", "bolded_rows", "bolded_columns"),
    [
        pytest.param(_LABEL_ROWS, (0,), (0,), id="partly-bold"),
        pytest.param(_LABEL_ROWS, (0, 1), (0, 1), id="every-row-bold"),
        pytest.param((("Name", "Value"),), (0,), (0, 1), id="single-row"),
        pytest.param((("Name", " "), ("Alpha", "Beta")), (0,), (0, 1), id="blank-cell"),
    ],
)
def test_bold_first_row_needs_a_clear_label_shape(
    rows: tuple[tuple[str, ...], ...],
    bolded_rows: tuple[int, ...],
    bolded_columns: tuple[int, ...],
) -> None:
    source = imported_document(rows, header_rows=0, padding_pt=5)
    bold_cells(source, bolded_rows, bolded_columns)
    plan = plan_table_fonts(source)
    assert [table.header_rows for table in plan.tables] == [0]


@pytest.mark.parametrize(
    "paddings",
    [
        pytest.param((5, 0, 0, 0), id="default-on-one-side"),
        pytest.param((5, 5, 5, 0), id="default-on-three-sides"),
        pytest.param((8, 8, 8, 8), id="uniform-authored"),
        pytest.param((5, 5, 5, 6), id="near-default"),
    ],
)
def test_authored_cell_padding_is_preserved(paddings: tuple[int, ...]) -> None:
    source = imported_document()
    style = cell_style(source, 1, 0)
    sides = ("paddingTop", "paddingBottom", "paddingLeft", "paddingRight")
    style.update(
        {
            side: {"magnitude": points, "unit": "PT"}
            for side, points in zip(sides, paddings, strict=True)
        }
    )
    plan = plan_table_fonts(source)
    assert not plan.tables
    assert not table_font_requests(plan)
    assert project_table_fonts(source, plan) == source


def test_explicit_weight_and_authored_emphasis_are_preserved() -> None:
    source = imported_document(
        text_style={"weightedFontFamily": {"fontFamily": "Arial", "weight": 300}, "bold": True}
    )
    styled = _styled(source)
    plan, actual = styled.plan, styled.document
    body = next(target for target in plan.targets if (target.row, target.cell) == (1, 1))
    assert body.weight == 300
    (style,) = _visible_styles(actual, 1, 1)
    assert style["bold"] is True
    assert style["weightedFontFamily"] == {"fontFamily": "Nunito", "weight": 300}
    assert table_font_proof_matches(actual, plan, applied=True)


def test_bold_label_cells_stay_bold_when_docs_resets_bold_on_family_writes() -> None:
    source = imported_document(
        (("PRD Title", "Interview screening"), ("Author", "Owner")),
        header_rows=0,
        text_style={"bold": True},
    )
    styled = _styled(source)
    label = next(target for target in styled.plan.targets if (target.row, target.cell) == (1, 0))
    assert [run.bold for run in label.runs] == [True]
    for row in (0, 1):
        for cell in (0, 1):
            (style,) = _visible_styles(styled.document, row, cell)
            assert style["bold"] is True
            assert style["weightedFontFamily"] == _NUNITO_400
    assert table_font_proof_matches(styled.document, styled.plan, applied=True)


def test_code_runs_keep_their_family_inside_restyled_paragraphs() -> None:
    source = imported_document((("Name", "Value"), ("Run x", "Beta")), header_rows=0)
    element = cell_paragraph(source, 1, 0)
    start = int(str(element["startIndex"]))
    obj(element["paragraph"])["elements"] = [
        {
            "startIndex": start,
            "endIndex": start + 4,
            "textRun": {"content": "Run ", "textStyle": {}},
        },
        {
            "startIndex": start + 4,
            "endIndex": start + 6,
            "textRun": {
                "content": "x\n",
                "textStyle": {"weightedFontFamily": {"fontFamily": "Roboto Mono", "weight": 400}},
            },
        },
    ]
    styled = _styled(source)
    plan, actual = styled.plan, styled.document
    target = next(target for target in plan.targets if (target.row, target.cell) == (1, 0))
    assert [(run.start, run.end, run.font) for run in target.runs] == [(start, start + 4, True)]
    assert [
        obj(style["weightedFontFamily"])["fontFamily"] for style in _visible_styles(actual, 1, 0)
    ] == ["Nunito", "Roboto Mono"]
    assert table_font_proof_matches(actual, plan, applied=True)


_PROOF_CHANGES = (
    "body_bold",
    "link",
    "size",
    "weight",
    "family",
    "unknown",
    "text",
    "index",
    "header_bold",
    "header_color",
    "terminator",
    "border",
    "padding",
    "body_background",
    "parent",
    "missing",
    "duplicate",
)


@pytest.mark.parametrize("change", _PROOF_CHANGES)
def test_table_proof_rejects_every_unplanned_change_and_incomplete_proof(change: str) -> None:
    source = imported_document()
    styled = _styled(source)
    plan, actual = styled.plan, styled.document
    part = paragraph_parts(cell_paragraph(actual, 1, 0))[0]
    style = run_style(part)
    header_style = run_style(paragraph_parts(cell_paragraph(actual, 0, 0))[0])
    body_cell = cell_style(actual, 1, 0)
    match change:
        case "body_bold":
            style["bold"] = True
        case "link":
            style["link"] = {"url": "https://example.test/changed"}
        case "size":
            style["fontSize"] = {"unit": "PT", "magnitude": 48}
        case "weight":
            obj(style["weightedFontFamily"])["weight"] = 700
        case "family":
            obj(style["weightedFontFamily"])["fontFamily"] = "Arial"
        case "unknown":
            style["unknown"] = True
        case "text":
            text_run(part)["content"] = "Other"
        case "index":
            part["startIndex"] = int(str(part["startIndex"])) + 1
        case "header_bold":
            header_style["bold"] = False
        case "header_color":
            header_style["foregroundColor"] = {"color": {"rgbColor": {"red": 1}}}
        case "terminator":
            run_style(paragraph_parts(cell_paragraph(actual, 1, 0))[-1])["italic"] = True
        case "border":
            body_cell.pop("borderLeft")
        case "padding":
            body_cell["paddingTop"] = {"magnitude": 9, "unit": "PT"}
        case "body_background":
            body_cell["backgroundColor"] = {"color": {"rgbColor": {"red": 1}}}
        case "parent":
            actual["namedStyles"] = {"styles": []}
        case "missing":
            plan = plan.model_copy(update={"targets": plan.targets[1:]})
        case _:
            plan = plan.model_copy(update={"targets": (*plan.targets, *plan.targets)})
    assert project_table_fonts(actual, plan, applied=True) is None


_UNSUPPORTED = (
    "bullet",
    "image",
    "suggestion",
    "unknown",
    "mono",
    "family_without_weight",
    "cyrillic",
    "mixed",
)


@pytest.mark.parametrize("change", _UNSUPPORTED)
def test_unsupported_table_paragraphs_keep_their_font(change: str) -> None:
    text = "Привет" if change == "cyrillic" else "Alpha"
    source = imported_document((("Name", "Value"), (text, "Beta")))
    element = cell_paragraph(source, 1, 0)
    paragraph = obj(element["paragraph"])
    part = paragraph_parts(element)[0]
    match change:
        case "bullet":
            paragraph["bullet"] = {"listId": "list-1"}
        case "image":
            paragraph["elements"] = [
                {
                    "startIndex": part["startIndex"],
                    "endIndex": part["endIndex"],
                    "inlineObjectElement": {"inlineObjectId": "image-1"},
                }
            ]
        case "suggestion":
            part["suggestedInsertionIds"] = ["suggestion-1"]
        case "unknown":
            paragraph["unknown"] = {}
        case "mono":
            run_style(part)["weightedFontFamily"] = {"fontFamily": "Courier New"}
        case "family_without_weight":
            run_style(part)["weightedFontFamily"] = {"fontFamily": "Arial"}
        case "mixed":
            start = int(str(element["startIndex"]))
            paragraph["elements"] = [
                {"startIndex": start, "endIndex": start + 2, "textRun": {"content": "Al"}},
                {
                    "startIndex": start + 2,
                    "endIndex": element["endIndex"],
                    "textRun": {
                        "content": "pha\n",
                        "textStyle": {"weightedFontFamily": {"fontFamily": "Arial", "weight": 700}},
                    },
                },
            ]
        case _:
            pass
    before = deepcopy(element)
    styled = _styled(source)
    plan, actual = styled.plan, styled.document
    assert len(plan.tables) == 1
    assert not any((t.row, t.cell) == (1, 0) and t.font for t in plan.targets)
    assert plan.skipped_paragraphs == 1
    assert cell_paragraph(actual, 1, 0) == before
    assert table_font_proof_matches(actual, plan, applied=True)


@pytest.mark.parametrize(
    "change", ["background", "border", "padding", "merged", "nested", "late_header"]
)
def test_authored_table_design_is_preserved(change: str) -> None:
    source = imported_document()
    rows = table_rows(source)
    cell = table_cell(source, 1, 0)
    style = cell_style(source, 1, 0)
    match change:
        case "background":
            cell_style(source, 0, 0)["backgroundColor"] = {"color": {"rgbColor": {"red": 1}}}
        case "border":
            style["borderTop"] = {"width": {"magnitude": 2, "unit": "PT"}}
        case "padding":
            style["paddingTop"] = {"magnitude": 3, "unit": "PT"}
        case "merged":
            style["columnSpan"] = 2
        case "nested":
            cell["content"] = [table(imported_document())]
        case _:
            rows[0]["tableRowStyle"] = {}
            obj(rows[1]["tableRowStyle"])["tableHeader"] = True
    plan = plan_table_fonts(source)
    assert not plan.tables
    assert not plan.targets
    assert plan.skipped_paragraphs > 0
    assert not table_font_requests(plan)
    assert project_table_fonts(source, plan) == source


def test_authored_fixture_table_is_preserved() -> None:
    source = _document()
    plan = plan_table_fonts(source)
    assert not plan.tables
    assert plan.skipped_paragraphs == 1
    assert project_table_fonts(source, plan) == source


async def test_public_gateway_requires_explicit_table_proof_without_weakening_default() -> None:
    source = imported_document()
    gateway = object.__new__(GoogleDocumentGateway)
    gateway._logo_uri = "https://example.test/logo.png"
    styled = _styled(source)
    plan, actual = styled.plan, styled.document
    inspection = await gateway.inspect_in_place(
        snapshot=_inspection_snapshot(source), title="Decision", table_font_plan=plan
    )
    expected = parse_google_document(source, title="Decision")
    unproven = await gateway.verify_in_place(
        document=actual,
        title="Decision",
        expected=expected,
        structural_sha256=inspection.structural_sha256,
        protected_structure_sha256=inspection.protected_structure_sha256,
        verify_brand=True,
    )
    assert not unproven.structure_preserved
    verification = await gateway.verify_in_place(
        document=actual,
        title="Decision",
        expected=expected,
        structural_sha256=inspection.structural_sha256,
        protected_structure_sha256=inspection.protected_structure_sha256,
        verify_brand=True,
        table_font_plan=plan,
    )
    assert verification.content_preserved
    assert verification.structure_preserved
    assert verification.brand is BrandVerification.FULL
    assert paragraph_text(cell_paragraph(actual, 1, 0)) == "Alpha\n"


@pytest.mark.parametrize(
    "change",
    ["cell_bounds", "row_bounds", "unknown_table", "unknown_cell", "boolean_index", "overlap"],
)
def test_ambiguous_enclosing_topology_is_not_a_style_target(
    change: Literal[
        "cell_bounds", "row_bounds", "unknown_table", "unknown_cell", "boolean_index", "overlap"
    ],
) -> None:
    source = imported_document()
    element = table(source)
    row = table_rows(source)[0]
    cell = table_cell(source, 0, 0)
    match change:
        case "cell_bounds":
            cell["endIndex"] = int(str(cell["startIndex"])) + 1
        case "row_bounds":
            row["startIndex"] = 900
        case "unknown_table":
            element["suggestedInsertionIds"] = ["private-suggestion"]
        case "unknown_cell":
            cell["unknown"] = {}
        case "boolean_index":
            cell["startIndex"] = True
        case "overlap":
            content = array(cell["content"])
            content.append(deepcopy(content[0]))
    plan = plan_table_fonts(source)
    assert not plan.tables
    assert not plan.targets
    assert plan.skipped_paragraphs > 0
    assert project_table_fonts(source, plan) == source
