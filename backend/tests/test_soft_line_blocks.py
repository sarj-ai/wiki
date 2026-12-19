import pytest

from app.document_transform.brand import paragraph_keep_lines_together, paragraph_keep_with_next
from app.document_transform.ir import BlockKind, TextBlock


_YAML = "trunk_pools:\v  ruh:\v    - carrier: stc-primary\v      weight: 100"


@pytest.mark.parametrize(
    ("block", "kept"),
    [
        pytest.param(TextBlock("b1", BlockKind.PARAGRAPH, _YAML), True, id="preformatted-lines"),
        pytest.param(TextBlock("b1", BlockKind.PARAGRAPH, "Riyadh\vKSA"), True, id="address"),
        pytest.param(
            TextBlock("b1", BlockKind.PARAGRAPH, "One plain sentence."), False, id="no-break"
        ),
        pytest.param(
            TextBlock("b1", BlockKind.PARAGRAPH, "\v".join(["line"] * 31)), False, id="too-many"
        ),
        pytest.param(
            TextBlock("b1", BlockKind.PARAGRAPH, f"{'x' * 1000}\vy"), False, id="too-long"
        ),
        pytest.param(TextBlock("b1", BlockKind.LIST_ITEM, _YAML), False, id="list-item"),
        pytest.param(
            TextBlock("b1", BlockKind.PARAGRAPH, _YAML, editable=False), False, id="font-only"
        ),
    ],
)
def test_short_soft_broken_paragraphs_are_kept_on_one_page(block: TextBlock, kept: bool) -> None:
    assert block.is_short_line_broken_block is kept
    assert paragraph_keep_lines_together(block) is kept
    assert paragraph_keep_with_next(block) is False
