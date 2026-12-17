from io import BytesIO
from zipfile import ZipFile

from defusedxml.ElementTree import fromstring
from pydantic import JsonValue
import pytest

from app.document_transform.brand import SarjBrandProfile, paragraph_spacing
from app.document_transform.brand_manifest import CURRENT_BRAND_MANIFEST
from app.document_transform.docx_renderer import render_markdown_docx
from app.document_transform.ir import BlockKind, parse_google_document, utf16_length


def _heading_document(level: int) -> dict[str, JsonValue]:
    content: list[JsonValue] = []
    cursor = 1
    for text, style in (
        ("Plan", "HEADING_2"),
        ("Some body text.", "NORMAL_TEXT"),
        ("Details", f"HEADING_{level}"),
        ("More body text.", "NORMAL_TEXT"),
    ):
        end = cursor + utf16_length(text) + 1
        content.append(
            {
                "startIndex": cursor,
                "endIndex": end,
                "paragraph": {
                    "paragraphStyle": {"namedStyleType": style},
                    "elements": [
                        {"startIndex": cursor, "endIndex": end, "textRun": {"content": text + "\n"}}
                    ],
                },
            }
        )
        cursor = end
    return {
        "revisionId": "revision",
        "tabs": [
            {"tabProperties": {"tabId": "tab"}, "documentTab": {"body": {"content": content}}}
        ],
    }


@pytest.mark.parametrize("level", [3, 4, 5, 6])
def test_subheadings_sit_closer_to_their_section_than_to_the_previous_one(level: int) -> None:
    document = parse_google_document(_heading_document(level), title="Review")
    heading = next(
        block
        for block in document.blocks
        if block.kind is BlockKind.HEADING and block.level == level
    )
    spacing = paragraph_spacing(heading, SarjBrandProfile())
    section_heading = paragraph_spacing(document.blocks[0], SarjBrandProfile())

    assert spacing.above == section_heading.above
    assert spacing.above == 2 * spacing.below


_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_TWIPS_PER_POINT = 20


@pytest.mark.parametrize("level", [3, 4, 5, 6])
def test_rendered_subheadings_use_the_same_space_above_as_google_docs(level: int) -> None:
    rendered = render_markdown_docx(
        "# Plan\n\n## Section\n\n### Details\n\n#### More\n\n##### Less\n\n###### Least\n\nBody",
        title="Plan",
    )
    with ZipFile(BytesIO(rendered)) as archive:
        styles = fromstring(archive.read("word/styles.xml"))
    spacing = styles.find(
        f"{_WORD}style[@{_WORD}styleId='Heading{level}']/{_WORD}pPr/{_WORD}spacing"
    )

    assert spacing is not None
    assert int(spacing.get(f"{_WORD}before", "0")) == (
        CURRENT_BRAND_MANIFEST.document.paragraph_space_below_pt * 2 * _TWIPS_PER_POINT
    )
