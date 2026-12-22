from collections.abc import Callable

import pytest

from app.document_transform.code_syntax import is_indented_yaml
from app.document_transform.ir import BlockKind, parse_google_document
from app.document_transform.native_chips.protection import protected_native_chip_ranges
from app.document_transform.native_code import (
    plan_native_code_styles,
    project_native_code_styles,
    verify_native_code_styles,
)
from app.document_transform.native_table_font import (
    CodeBlockTarget,
    TableFontPlan,
    plan_table_fonts,
    project_table_fonts,
    script_font_proof_document,
    table_font_requests,
)
from app.document_transform.readability_json import integer, obj
from app.identifiers import DocsTabId
from tests.native_table_style_support import (
    PLAIN_YAML,
    Json,
    apply_table_requests,
    body_content,
    paragraph_parts,
    paragraph_text,
    plain_yaml_document,
    run_style,
    text_run,
)
from tests.test_native_table_font import imported_document


_COURIER: Json = {"fontFamily": "Courier New", "weight": 400}
_POSTMORTEM = """trunk_pools:
  ruh:
    - carrier: stc-primary
      weight: 100
  riyadh:
    - carrier: mobily-fallback
      weight: 0"""
_FULL_SYNTAX = """---
# Shared settings
defaults: &defaults
  retries: 3
  "on call": 'yes'
jobs:
- name: nightly
  <<: *defaults
  steps:
    - checkout
    - run tests
  script: |
    Owner: this line is literal
      deeper text, kept as written
  notes: >-
    folded text

  MAX_CALLS: 4 # per minute
...
---
greeting:
  text: "مرحبا"
  enabled: true"""


def _yaml(document: Json) -> Json:
    return obj(body_content(document)[-2])


def _style(document: Json) -> Json:
    return obj(obj(_yaml(document)["paragraph"])["paragraphStyle"])


def _plan(source: Json) -> TableFontPlan:
    start = integer(_yaml(source)["startIndex"])
    return plan_table_fonts(source, code_block_starts=frozenset({(DocsTabId("tab-a"), start)}))


@pytest.mark.parametrize(
    "text",
    [PLAIN_YAML.replace("\v", "\n"), _POSTMORTEM, _FULL_SYNTAX],
    ids=["queue", "pools", "full"],
)
def test_nested_yaml_is_recognized(text: str) -> None:
    assert is_indented_yaml(text)


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("Owner: catalog team.\nDecision: standby only.", id="labels"),
        pytest.param("Owner:\n  Name: Sara\n  Budget: 35\n  Team: Catalog", id="titlecase-notes"),
        pytest.param("latency:\n  p50: the median\n  p99: the slowest", id="definitions"),
        pytest.param("agenda:\n  - 9:00 standup\n  - 9:30 demo\n  - 10:00 review", id="agenda"),
        pytest.param("timeout: 35\nretries: 3\nlimit: 120", id="flat-settings"),
        pytest.param("The rose:\n  is red\n    and 3 are blue", id="poem"),
        pytest.param("Sarj AI\n  12 King Road\n  Riyadh: 12345", id="address"),
        pytest.param("a:\n  b: 1\n   c: 2\n  d: 3", id="indent-under-a-value"),
        pytest.param("a:\n    b: 1\n  c: 2\n  d: 3", id="indent-between-levels"),
        pytest.param("a:\n  - b: 1\n  c: 2\n  d: 3", id="list-mixed-with-keys"),
        pytest.param("a:\n\tb: 1\n\tc: 2\n\td: 3", id="tab-indent"),
        pytest.param("task build:\n  uses: 3\n  runs: 4\n  ends: 5", id="other-language"),
        pytest.param("a: 1\n  and then we stop.\nb: 2\nc: 3", id="wrapped-sentence"),
        pytest.param("a:\n" + "  b: 1\n" * 6_000, id="over-the-size-limit"),
    ],
)
def test_other_line_broken_text_is_not_yaml(text: str) -> None:
    assert not is_indented_yaml(text)


def test_only_the_yaml_becomes_protected_code() -> None:
    source = plain_yaml_document(imported_document)
    document = parse_google_document(source, title="Catalog")
    *_, block, prose = document.blocks

    assert (block.kind, block.editable, block.text) == (BlockKind.CODE, False, PLAIN_YAML)
    assert (prose.kind, prose.editable) == (BlockKind.PARAGRAPH, True)
    assert [item.source for item in protected_native_chip_ranges(document)] == [block.source_range]


def test_lost_monospace_is_restored_with_an_exact_projection() -> None:
    source = plain_yaml_document(imported_document)
    plan = _plan(source)
    (target,) = plan.code_blocks
    assert target.restore_font
    assert CodeBlockTarget.model_validate_json(target.model_dump_json()) == target

    requests = table_font_requests(plan)
    applied = apply_table_requests(source, requests)
    assert paragraph_text(_yaml(applied)) == PLAIN_YAML + "\n"
    visible, _terminator = paragraph_parts(_yaml(applied))
    assert run_style(visible) == {"weightedFontFamily": _COURIER}
    assert _style(applied)["alignment"] == "START"
    assert _style(applied)["keepLinesTogether"] is True
    assert body_content(applied)[-1] == body_content(source)[-1]
    assert project_table_fonts(applied, plan, applied=True) is not None
    assert project_table_fonts(source, plan, applied=True) is None
    restored = script_font_proof_document(applied, plan, applied=True)
    assert _yaml(restored) == _yaml(source)
    assert not _plan(applied).code_blocks


def test_yaml_already_restyled_as_sarj_prose_is_repaired() -> None:
    source = plain_yaml_document(imported_document)
    _style(source).update({"alignment": "JUSTIFIED", "keepLinesTogether": True})
    prose: Json = {
        "weightedFontFamily": {"fontFamily": "Nunito", "weight": 400},
        "fontSize": {"magnitude": 11, "unit": "PT"},
        "bold": False,
    }
    run_style(paragraph_parts(_yaml(source))[0]).update(prose)
    plan = _plan(source)
    applied = apply_table_requests(source, table_font_requests(plan))

    assert len(plan.code_blocks) == 1
    assert "bold" not in run_style(paragraph_parts(_yaml(applied))[0])
    projected = project_table_fonts(applied, plan, applied=True)
    assert projected is not None
    assert _yaml(projected) == _yaml(source)


def _nunito(document: Json) -> None:
    run_style(paragraph_parts(_yaml(document))[0])["weightedFontFamily"] = {
        "fontFamily": "Nunito",
        "weight": 400,
    }


def _indent_lost(document: Json) -> None:
    for part in paragraph_parts(_yaml(document)):
        run = text_run(part)
        run["content"] = str(run["content"]).replace("  ", "\u00a0 ")


def _colored(document: Json) -> None:
    run_style(paragraph_parts(_yaml(document))[0])["foregroundColor"] = {
        "color": {"rgbColor": {"red": 0.5}}
    }


def _bolded(document: Json) -> None:
    run_style(paragraph_parts(_yaml(document))[0])["bold"] = True


def _terminator_font(document: Json) -> None:
    run_style(paragraph_parts(_yaml(document))[-1])["weightedFontFamily"] = {
        "fontFamily": "Nunito",
        "weight": 400,
    }


def _justified(document: Json) -> None:
    _style(document)["alignment"] = "JUSTIFIED"


def _unshaded(document: Json) -> None:
    _style(document)["shading"] = {"backgroundColor": {}}


def _spaced(document: Json) -> None:
    _style(document)["spaceBelow"] = {"magnitude": 6, "unit": "PT"}


_TAMPERS = pytest.mark.parametrize(
    "tamper",
    [_nunito, _indent_lost, _colored, _bolded, _terminator_font, _justified, _unshaded, _spaced],
)


@_TAMPERS
def test_restored_yaml_rejects_any_other_output(tamper: Callable[[Json], None]) -> None:
    source = plain_yaml_document(imported_document)
    plan = _plan(source)
    applied = apply_table_requests(source, table_font_requests(plan))
    tamper(applied)

    assert project_table_fonts(applied, plan, applied=True) is None


@_TAMPERS
def test_copied_yaml_gets_the_same_font_with_an_exact_projection(
    tamper: Callable[[Json], None],
) -> None:
    source = plain_yaml_document(imported_document)
    document = parse_google_document(source, title="Catalog")
    plan = plan_native_code_styles(source, document, document)
    applied = apply_table_requests(source, plan.requests)

    assert [item.language for item in plan.paragraphs] == ["yaml"]
    assert paragraph_text(_yaml(applied)) == PLAIN_YAML + "\n"
    assert all(
        run_style(part)["weightedFontFamily"] == _COURIER
        for part in paragraph_parts(_yaml(applied))
    )
    assert _yaml(project_native_code_styles(source, applied, plan)) == _yaml(source)
    tamper(applied)
    assert not verify_native_code_styles(source, applied, plan)


def test_copied_yaml_too_long_to_color_still_gets_its_font() -> None:
    source = plain_yaml_document(
        imported_document, "queues:" + "".join(f"\v  q_{index}: {index}" for index in range(400))
    )
    document = parse_google_document(source, title="Catalog")
    plan = plan_native_code_styles(source, document, document)
    applied = apply_table_requests(source, plan.requests)

    assert [item.colors for item in plan.paragraphs] == [()]
    assert run_style(paragraph_parts(_yaml(applied))[0])["weightedFontFamily"] == _COURIER
    assert verify_native_code_styles(source, applied, plan)


def _linked(document: Json) -> None:
    run_style(paragraph_parts(_yaml(document))[0])["link"] = {"url": "https://example.test"}


def _shaded_callout(document: Json) -> None:
    _style(document)["shading"] = {
        "backgroundColor": {"color": {"rgbColor": {"red": 0.7, "green": 0.9, "blue": 0.8}}}
    }


def _right_to_left(document: Json) -> None:
    _style(document)["direction"] = "RIGHT_TO_LEFT"


def _bulleted(document: Json) -> None:
    obj(_yaml(document)["paragraph"])["bullet"] = {"listId": "kix.list", "textStyle": {}}


def _heading(document: Json) -> None:
    _style(document)["namedStyleType"] = "HEADING_2"


def _display_font(document: Json) -> None:
    run_style(paragraph_parts(_yaml(document))[0])["weightedFontFamily"] = {
        "fontFamily": "Lobster",
        "weight": 400,
    }


def _broken_family(document: Json) -> None:
    run_style(paragraph_parts(_yaml(document))[0])["weightedFontFamily"] = "Arial"


@pytest.mark.parametrize(
    "shape",
    [
        _linked,
        _bolded,
        _shaded_callout,
        _right_to_left,
        _bulleted,
        _heading,
        _display_font,
        _broken_family,
    ],
)
def test_authored_presentation_keeps_yaml_out_of_the_repair(shape: Callable[[Json], None]) -> None:
    source = plain_yaml_document(imported_document)
    shape(source)

    assert not _plan(source).code_blocks
    if shape is not _broken_family:
        document = parse_google_document(source, title="Catalog")
        assert all(block.kind is not BlockKind.CODE for block in document.blocks)
