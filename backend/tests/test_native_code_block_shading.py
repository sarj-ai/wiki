from collections.abc import Callable

import pytest

from app.document_transform.native_table_font import (
    TableFontPlan,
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
    body_content,
    paragraph_parts,
    pre_code_document,
    run_style,
    text_run,
)
from tests.test_native_table_font import imported_document


_TAB = DocsTabId("tab-a")
_SUBTLE = 0xF5 / 0xFF


def _code(document: Json) -> Json:
    return obj(body_content(document)[-1])


def _plan(source: Json) -> TableFontPlan:
    start = integer(_code(source)["startIndex"])
    return plan_table_fonts(source, code_block_starts=frozenset({(_TAB, start)}))


def _paragraph_style(document: Json) -> Json:
    return obj(obj(_code(document)["paragraph"])["paragraphStyle"])


def _code_requests(plan: TableFontPlan, start: int) -> list[Json]:
    return [
        request
        for request in table_font_requests(plan)
        if obj(obj(next(iter(request.values()))).get("range", {})).get("startIndex") == start
    ]


def test_preformatted_code_is_shaded_and_kept_together() -> None:
    source = pre_code_document(imported_document)
    plan = _plan(source)

    (target,) = plan.code_blocks
    assert _code_requests(plan, target.start) == [
        {
            "updateParagraphStyle": {
                "range": {"tabId": _TAB, "startIndex": target.start, "endIndex": target.end},
                "paragraphStyle": {
                    "keepLinesTogether": True,
                    "shading": {
                        "backgroundColor": {
                            "color": {
                                "rgbColor": {"red": _SUBTLE, "green": _SUBTLE, "blue": _SUBTLE}
                            }
                        }
                    },
                },
                "fields": "keepLinesTogether,shading.backgroundColor",
            }
        }
    ]
    applied = apply_table_requests(source, table_font_requests(plan))
    assert project_table_fonts(applied, plan, applied=True) is not None
    assert project_table_fonts(source, plan, applied=True) is None
    assert script_font_proof_document(applied, plan, applied=True) != applied
    assert not _plan(applied).code_blocks


def _shading_lost(document: Json) -> None:
    _paragraph_style(document)["shading"] = {"backgroundColor": {}}


def _shading_recolored(document: Json) -> None:
    _paragraph_style(document)["shading"] = {
        "backgroundColor": {"color": {"rgbColor": {"red": 1.0, "green": 0.9, "blue": 0.9}}}
    }


def _keep_lost(document: Json) -> None:
    _paragraph_style(document)["keepLinesTogether"] = False


def _alignment_written(document: Json) -> None:
    _paragraph_style(document)["alignment"] = "JUSTIFIED"


def _font_changed(document: Json) -> None:
    run_style(paragraph_parts(_code(document))[0])["weightedFontFamily"] = {
        "fontFamily": "Nunito",
        "weight": 400,
    }


def _text_changed(document: Json) -> None:
    run = text_run(paragraph_parts(_code(document))[0])
    run["content"] = str(run["content"]).replace("primary", "backups")


@pytest.mark.parametrize(
    "tamper",
    [
        pytest.param(_shading_lost, id="shading-lost"),
        pytest.param(_shading_recolored, id="shading-recolored"),
        pytest.param(_keep_lost, id="keep-lost"),
        pytest.param(_alignment_written, id="alignment-written"),
        pytest.param(_font_changed, id="font-changed"),
        pytest.param(_text_changed, id="text-changed"),
    ],
)
def test_code_block_projection_rejects_any_other_output(tamper: Callable[[Json], None]) -> None:
    source = pre_code_document(imported_document)
    plan = _plan(source)
    applied = apply_table_requests(source, table_font_requests(plan))
    tamper(applied)

    assert project_table_fonts(applied, plan, applied=True) is None
    assert script_font_proof_document(applied, plan, applied=True) == applied


def _prose_font(document: Json) -> None:
    part = paragraph_parts(_code(document))[0]
    run_style(part).pop("weightedFontFamily")
    text_run(part)["content"] = str(text_run(part)["content"]).replace(":", ",")


def _syntax_colored(document: Json) -> None:
    run_style(paragraph_parts(_code(document))[0])["foregroundColor"] = {
        "color": {"rgbColor": {"red": 0.2, "green": 0.3, "blue": 0.4}}
    }


def _authored_shading(document: Json) -> None:
    _shading_recolored(document)


def _docs_code_block(document: Json) -> None:
    run = text_run(paragraph_parts(_code(document))[0])
    run["content"] = "\ue907" + str(run["content"])[1:]


@pytest.mark.parametrize(
    "shape",
    [
        pytest.param(_prose_font, id="prose-font"),
        pytest.param(_syntax_colored, id="docs-syntax-colors"),
        pytest.param(_authored_shading, id="authored-shading"),
        pytest.param(_docs_code_block, id="docs-code-block"),
    ],
)
def test_only_plain_unshaded_preformatted_code_is_planned(shape: Callable[[Json], None]) -> None:
    source = pre_code_document(imported_document)
    shape(source)

    assert not _plan(source).code_blocks
