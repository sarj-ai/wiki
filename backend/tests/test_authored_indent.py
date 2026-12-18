from pydantic import JsonValue
import pytest

from app.document_transform.ir import ParagraphIndent, authored_paragraph_indent


def _pt(magnitude: float) -> JsonValue:
    return {"magnitude": magnitude, "unit": "PT"}


@pytest.mark.parametrize(
    ("paragraph", "expected"),
    [
        pytest.param(
            {
                "paragraphStyle": {
                    "indentStart": _pt(30),
                    "indentEnd": _pt(30),
                    "indentFirstLine": _pt(30),
                }
            },
            ParagraphIndent(30, 30, 30),
            id="markdown-quote",
        ),
        pytest.param(
            {"paragraphStyle": {"indentStart": {"unit": "PT"}, "indentFirstLine": _pt(36)}},
            ParagraphIndent(0, 0, 36),
            id="first-line-only",
        ),
        pytest.param(
            {"paragraphStyle": {"indentStart": {"unit": "PT"}, "indentFirstLine": {"unit": "PT"}}},
            None,
            id="explicit-zero",
        ),
        pytest.param({"paragraphStyle": {}}, None, id="no-indent"),
        pytest.param(
            {"bullet": {"listId": "l"}, "paragraphStyle": {"indentStart": _pt(36)}},
            None,
            id="list-item",
        ),
        pytest.param(
            {"paragraphStyle": {"indentStart": {"magnitude": 1, "unit": "INCH"}}},
            None,
            id="unknown-unit",
        ),
        pytest.param(
            {"paragraphStyle": {"indentStart": {"magnitude": True, "unit": "PT"}}},
            None,
            id="non-numeric",
        ),
    ],
)
def test_authored_paragraph_indent_is_read_exactly(
    paragraph: dict[str, JsonValue], expected: ParagraphIndent | None
) -> None:
    assert authored_paragraph_indent(paragraph) == expected
