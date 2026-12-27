from collections.abc import Iterator
from pathlib import Path

from pydantic import BaseModel, JsonValue
import pytest

from app.document_transform.docx_renderer import markdown_import_manifest
from app.document_transform.markdown_import import (
    MarkdownImportVerification,
    verify_markdown_import,
)
from app.document_transform.verification import BrandVerification


class _CapturedImport(BaseModel):
    markdown: str
    document: dict[str, JsonValue]

    def verify(self) -> MarkdownImportVerification:
        manifest = markdown_import_manifest(
            self.markdown,
            title="Private Inline Emphasis Preservation Canary",
            branded=True,
            header_title="Private Inline Emphasis Preservation Canary — Sarj Formatted",
            compact_single_paragraph=True,
        )
        return verify_markdown_import(self.document, manifest)


@pytest.fixture
def captured() -> _CapturedImport:
    path = Path(__file__).parent / "data" / "markdown_inline_emphasis" / "authored_bold.json"
    return _CapturedImport.model_validate_json(path.read_text())


def test_import_keeps_labels_step_titles_and_total_row_bold(captured: _CapturedImport) -> None:
    result = captured.verify()
    assert result.content_preserved
    assert result.structure_preserved
    assert result.brand is BrandVerification.FULL


@pytest.mark.parametrize("text", ["Owner:", "not", "Permits:", "Total", "60,500", "Reminder:"])
def test_import_that_loses_one_authored_bold_span_is_rejected(
    captured: _CapturedImport, text: str
) -> None:
    (style,) = _styles_of(captured.document["tabs"], text)
    style["bold"] = False
    result = captured.verify()
    assert result.content_preserved
    assert not result.structure_preserved
    assert result.brand is BrandVerification.MISMATCH


@pytest.mark.parametrize("text", [" Lina Farouk ", "48,000\n"])
def test_import_that_gains_bold_is_rejected(captured: _CapturedImport, text: str) -> None:
    (style,) = _styles_of(captured.document["tabs"], text)
    style["bold"] = True
    assert captured.verify().brand is BrandVerification.MISMATCH


def _styles_of(value: JsonValue, text: str) -> Iterator[dict[str, JsonValue]]:
    match value:
        case {"textRun": {"content": str() as content, "textStyle": dict() as style}}:
            if content == text:
                yield style
        case dict():
            for child in value.values():
                yield from _styles_of(child, text)
        case list():
            for child in value:
                yield from _styles_of(child, text)
        case _:
            return
