from collections.abc import Callable

import pytest

from app.document_transform.executor import code_block_anchors
from app.document_transform.ir import BlockKind, parse_google_document
from app.document_transform.native_code import (
    plan_native_code_styles,
    project_native_code_styles,
    verify_native_code_styles,
)
from app.document_transform.native_table_font import (
    TableFontPlan,
    plan_table_fonts,
    project_table_fonts,
    script_font_proof_document,
    table_font_requests,
)
from app.document_transform.readability_json import array, obj
from tests.native_table_style_support import (
    Json,
    apply_table_requests,
    body_content,
    fenced_code_document,
    paragraph_parts,
    paragraph_text,
    run_style,
    text_run,
)
from tests.test_native_table_font import imported_document


_COURIER: Json = {"fontFamily": "Courier New", "weight": 400}
_FENCE = ("```toml", "[queue]", '\tlabel = "مرحبا 😀"', "", "opened = 2026-12-22", "```")


def _source(*lines: str) -> Json:
    return fenced_code_document(imported_document, lines or _FENCE)


def _lines(document: Json) -> list[Json]:
    return [obj(value) for value in body_content(document)[-len(_FENCE) - 1 : -1]]


def _plan(source: Json) -> TableFontPlan:
    document = parse_google_document(source, title="Queue")
    return plan_table_fonts(source, code_block_starts=code_block_anchors(document))


def _fonts(element: Json) -> list[object]:
    return [run_style(part).get("weightedFontFamily") for part in paragraph_parts(element)]


def test_every_fenced_line_gets_the_code_font_in_one_exact_write() -> None:
    source = _source()
    plan = _plan(source)
    requests = table_font_requests(plan)
    applied = apply_table_requests(source, requests)

    assert len(plan.code_blocks) == len(_FENCE)
    assert [name for request in requests for name in request][-2:] == [
        "updateParagraphStyle",
        "updateTextStyle",
    ]
    assert [paragraph_text(line) for line in _lines(applied)] == [f"{line}\n" for line in _FENCE]
    for line in _lines(applied):
        style = obj(obj(line["paragraph"])["paragraphStyle"])
        assert _fonts(line) == [_COURIER]
        assert (style["alignment"], style["keepLinesTogether"]) == ("START", True)
        assert "backgroundColor" in obj(style["shading"])
    assert body_content(applied)[-1] == body_content(source)[-1]
    assert project_table_fonts(applied, plan, applied=True) is not None
    assert project_table_fonts(source, plan, applied=True) is None
    restored = script_font_proof_document(applied, plan, applied=True)
    assert _lines(restored) == _lines(source)
    assert not _plan(applied).code_blocks


@pytest.mark.parametrize("marker", ["```", "~~~"])
def test_a_fence_typed_with_soft_breaks_ends_at_its_own_closing_line(marker: str) -> None:
    text = f"{marker}yaml\vqueue:\v  wait: 35\v{marker}"
    source = _source(text)
    document = parse_google_document(source, title="Queue")
    plan = _plan(source)
    applied = apply_table_requests(source, table_font_requests(plan))

    *_, code, closing = document.blocks
    assert (code.kind, code.text) == (BlockKind.CODE, text)
    assert (closing.kind, closing.editable) == (BlockKind.PARAGRAPH, True)
    assert len(plan.code_blocks) == 1
    assert _fonts(obj(body_content(applied)[-2])) == [_COURIER]
    assert project_table_fonts(applied, plan, applied=True) is not None


def test_other_soft_break_fences_are_not_restyled(subtests: pytest.Subtests) -> None:
    for case, text in [
        ("open", "```yaml\vqueue: 1"),
        ("text-after-close", "```yaml\vqueue: 1\v```\vMore prose."),
        ("text-before-open", "Use this:\v```\vqueue: 1\v```"),
        ("short-close", "````\vqueue: 1\v```"),
    ]:
        with subtests.test(case):
            assert not _plan(_source(text)).code_blocks


def test_authored_code_font_is_kept_while_the_block_is_shaded() -> None:
    source = _source()
    authored: Json = {
        "weightedFontFamily": {"fontFamily": "Roboto Mono", "weight": 400},
        "fontSize": {"magnitude": 9, "unit": "PT"},
    }
    for part in paragraph_parts(_lines(source)[1]):
        text_run(part)["textStyle"] = authored
    plan = _plan(source)
    applied = apply_table_requests(source, table_font_requests(plan))

    assert [block.restore_font for block in plan.code_blocks] == [
        True,
        False,
        True,
        True,
        True,
        True,
    ]
    assert run_style(paragraph_parts(_lines(applied)[1])[0]) == authored
    assert "backgroundColor" in obj(
        obj(obj(_lines(applied)[1]["paragraph"])["paragraphStyle"])["shading"]
    )
    assert project_table_fonts(applied, plan, applied=True) is not None
    assert not _plan(applied).code_blocks


def _unclosed(document: Json) -> None:
    text_run(paragraph_parts(_lines(document)[-1])[0])["content"] = "~~~\n"


def _linked(document: Json) -> None:
    run_style(paragraph_parts(_lines(document)[1])[0])["link"] = {"url": "https://example.test"}


def _bold(document: Json) -> None:
    run_style(paragraph_parts(_lines(document)[1])[0])["bold"] = True


def _callout(document: Json) -> None:
    obj(obj(_lines(document)[1]["paragraph"])["paragraphStyle"])["shading"] = {
        "backgroundColor": {"color": {"rgbColor": {"red": 0.7, "green": 0.9, "blue": 0.8}}}
    }


def _right_to_left(document: Json) -> None:
    obj(obj(_lines(document)[1]["paragraph"])["paragraphStyle"])["direction"] = "RIGHT_TO_LEFT"


def _bulleted(document: Json) -> None:
    obj(_lines(document)[1]["paragraph"])["bullet"] = {"listId": "kix.list", "textStyle": {}}


@pytest.mark.parametrize("shape", [_unclosed, _linked, _bold, _callout, _right_to_left, _bulleted])
def test_one_authored_or_unclosed_line_leaves_the_whole_fence_alone(
    shape: Callable[[Json], None],
) -> None:
    source = _source()
    shape(source)

    assert not _plan(source).code_blocks


def _indent_lost(document: Json) -> None:
    run = text_run(paragraph_parts(_lines(document)[2])[0])
    run["content"] = str(run["content"]).replace("\t", " ")


def _blank_unshaded(document: Json) -> None:
    obj(obj(_lines(document)[3]["paragraph"])["paragraphStyle"]).pop("shading")


def _nunito(document: Json) -> None:
    run_style(paragraph_parts(_lines(document)[4])[0])["weightedFontFamily"] = {
        "fontFamily": "Nunito",
        "weight": 400,
    }


def _coloured(document: Json) -> None:
    run_style(paragraph_parts(_lines(document)[0])[0])["foregroundColor"] = {
        "color": {"rgbColor": {"red": 0.5}}
    }


_TAMPERS = pytest.mark.parametrize(
    "tamper", [_indent_lost, _blank_unshaded, _nunito, _coloured, _bold]
)


@_TAMPERS
def test_restored_fence_rejects_any_other_output(tamper: Callable[[Json], None]) -> None:
    source = _source()
    plan = _plan(source)
    applied = apply_table_requests(source, table_font_requests(plan))
    tamper(applied)

    assert project_table_fonts(applied, plan, applied=True) is None


@_TAMPERS
def test_copied_fence_in_an_unsupported_language_gets_the_same_font(
    tamper: Callable[[Json], None],
) -> None:
    source = _source()
    document = parse_google_document(source, title="Queue")
    plan = plan_native_code_styles(source, document, document)
    applied = apply_table_requests(source, plan.requests)

    assert [(item.language, item.colors) for item in plan.paragraphs] == [(None, ())] * len(_FENCE)
    assert all(font == _COURIER for line in _lines(applied) for font in _fonts(line))
    assert _lines(project_native_code_styles(source, applied, plan)) == _lines(source)
    tamper(applied)
    assert not verify_native_code_styles(source, applied, plan)


def test_fences_inside_a_document_with_a_native_code_block_are_left_alone() -> None:
    source = _source()
    first = paragraph_parts(obj(array(body_content(source))[-1]))[0]
    content = str(text_run(first)["content"])
    text_run(first)["content"] = "\ue907" + content[1:]

    assert not _plan(source).code_blocks
