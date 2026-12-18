from copy import deepcopy

from pydantic import JsonValue
import pytest

from app.document_transform.brand import with_list_closers
from app.document_transform.ir import BlockKind, DocumentIR, SourceRange, TextBlock
from app.document_transform.native_table_font import (
    TableFontPlan,
    TableRunRange,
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
    arabic_document,
    body_content,
    cell_paragraph,
    paragraph_parts,
    paragraph_text,
    run_style,
    text_run,
)
from tests.test_native_table_font import imported_document


_TAB = DocsTabId("tab-a")
_TAJAWAL: Json = {"fontFamily": "Tajawal", "weight": 400}
_NUNITO: Json = {"fontFamily": "Nunito", "weight": 400}


def _source() -> Json:
    return arabic_document(imported_document)


def _body_paragraph(document: Json, offset: int) -> Json:
    return obj(body_content(document)[offset])


def _plan(source: Json) -> TableFontPlan:
    starts = frozenset(
        (_TAB, integer(_body_paragraph(source, offset)["startIndex"])) for offset in (-2, -1)
    )
    return plan_table_fonts(source, script_starts=starts)


def _families(element: Json) -> list[JsonValue]:
    return [
        run_style(part).get("weightedFontFamily")
        for part in paragraph_parts(element)
        if text_run(part)["content"] != "\n"
    ]


def test_arabic_runs_get_tajawal_and_latin_runs_stay_nunito() -> None:
    source = _source()
    plan = _plan(source)
    mixed = plan.paragraphs[1]

    assert [len(target.runs) for target in plan.paragraphs] == [1, 3]
    assert [(run.family, run.bold) for run in mixed.runs] == [
        (None, None),
        ("Tajawal", True),
        (None, True),
    ]
    assert any(run.family == "Tajawal" for target in plan.targets for run in target.runs)

    applied = apply_table_requests(source, table_font_requests(plan))

    assert _families(_body_paragraph(applied, -2)) == [_TAJAWAL]
    assert _families(_body_paragraph(applied, -1)) == [_NUNITO, _TAJAWAL, _NUNITO]
    assert _families(cell_paragraph(applied, 1, 1)) == [_TAJAWAL]
    assert _families(cell_paragraph(applied, 1, 0)) == [_NUNITO]
    styles = [
        obj(obj(_body_paragraph(applied, offset)["paragraph"])["paragraphStyle"])
        for offset in (-2, -1)
    ]
    assert [style["direction"] for style in styles] == ["RIGHT_TO_LEFT", "LEFT_TO_RIGHT"]
    assert all(style["lineSpacing"] == 115 for style in styles)
    assert [paragraph_text(_body_paragraph(applied, o)) for o in (-2, -1)] == [
        paragraph_text(_body_paragraph(source, o)) for o in (-2, -1)
    ]
    assert project_table_fonts(source, plan) is not None
    assert project_table_fonts(applied, plan, applied=True) is not None
    restored = script_font_proof_document(applied, plan, applied=True)
    assert [_body_paragraph(restored, o) for o in (-2, -1)] == [
        _body_paragraph(source, o) for o in (-2, -1)
    ]


def _family_swap(document: Json) -> None:
    run_style(paragraph_parts(_body_paragraph(document, -1))[0])["weightedFontFamily"] = deepcopy(
        _TAJAWAL
    )


def _bold_lost(document: Json) -> None:
    run_style(paragraph_parts(_body_paragraph(document, -1))[1]).pop("bold")


def _spacing_lost(document: Json) -> None:
    obj(obj(_body_paragraph(document, -2)["paragraph"])["paragraphStyle"]).pop("lineSpacing")


def _direction_changed(document: Json) -> None:
    obj(obj(_body_paragraph(document, -2)["paragraph"])["paragraphStyle"])["direction"] = (
        "LEFT_TO_RIGHT"
    )


def _cell_family_lost(document: Json) -> None:
    run_style(paragraph_parts(cell_paragraph(document, 1, 1))[0])["weightedFontFamily"] = deepcopy(
        _NUNITO
    )


@pytest.mark.parametrize(
    "tamper",
    [
        pytest.param(_family_swap, id="latin-in-tajawal"),
        pytest.param(_bold_lost, id="bold-lost"),
        pytest.param(_spacing_lost, id="line-spacing-lost"),
        pytest.param(_direction_changed, id="direction-changed"),
        pytest.param(_cell_family_lost, id="cell-arabic-in-nunito"),
    ],
)
def test_arabic_font_projection_rejects_any_other_output(tamper: object) -> None:
    source = _source()
    plan = _plan(source)
    applied = apply_table_requests(source, table_font_requests(plan))
    assert callable(tamper)
    tamper(applied)

    assert project_table_fonts(applied, plan, applied=True) is None
    assert script_font_proof_document(applied, plan, applied=True) == applied


def test_formatted_arabic_is_not_planned_again() -> None:
    source = _source()
    applied = apply_table_requests(source, table_font_requests(_plan(source)))

    assert _plan(applied).paragraphs == ()


@pytest.mark.parametrize(
    "text", [pytest.param("Привет мир", id="cyrillic"), pytest.param("Plain text", id="latin")]
)
def test_only_arabic_paragraphs_become_script_targets(text: str) -> None:
    source = _source()
    paragraph = _body_paragraph(source, -2)
    part = paragraph_parts(paragraph)[0]
    text_run(part)["content"] = text + "\n"
    part["endIndex"] = integer(part["startIndex"]) + len(text) + 1
    paragraph["endIndex"] = part["endIndex"]
    body_content(source).pop()

    assert _plan(source).paragraphs == ()


def _block(block_id: str, text: str, start: int, *, preserved: bool) -> TextBlock:
    return TextBlock(
        id=block_id,
        kind=BlockKind.PARAGRAPH,
        text=text,
        source_range=SourceRange(start, start + len(text), _TAB),
        editable=not preserved,
        preserved_font_family=preserved,
    )


@pytest.mark.parametrize(
    ("text", "gap"),
    [
        pytest.param("\u0645\u0631\u062d\u0628\u0627", False, id="arabic-has-its-own-spacing"),
        pytest.param("Kept code", True, id="other-preserved-prose"),
    ],
)
def test_body_after_arabic_gets_no_extra_gap(text: str, *, gap: bool) -> None:
    following = _block("b2", "English body.", 1 + len(text) + 1, preserved=False)
    document = DocumentIR(
        title="Doc",
        blocks=(_block("b1", text, 1, preserved=True), following),
        source_format="google_doc",
    )

    assert with_list_closers(document).blocks[1].follows_unstyled_paragraph is gap


def test_latin_runs_keep_the_default_family() -> None:
    plan = plan_table_fonts(imported_document())

    assert all(run.family is None for target in plan.targets for run in target.runs)
    assert (
        TableRunRange.model_validate(
            {"start": 1, "end": 2, "font": True, "header": False, "color": False}
        ).family
        is None
    )
